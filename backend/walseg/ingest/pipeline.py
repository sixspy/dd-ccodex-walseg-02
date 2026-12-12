"""投喂作业：扫页、记账、隔离。

甲路径（见 :mod:`walseg.wal.policy`）：任意一页内只要出现一条声明长度穿出
页界的 TLV，该页所有记录连坐作废——不产生任何半截条目，该页原始字节整页
进入隔离廊留证；同一批中边界合规且解码通过的其它页照常入正式段卷（甲路径
以「页」为连坐单位，与乙路径「剥离畸形块、同页其余记录照常入卷」互斥）。

扫描与哈希均以流式进行：无论段多长，内存中始终只有一页字节，满足越界
TLV 风暴下的内存峰值红线。同一段卷重复/并发投喂同一内容只入账一次；
配额按「好页」核计，越界页不占配额也不入正式段。
"""

from __future__ import annotations

import hashlib
import io
import secrets
import sqlite3
from dataclasses import asdict, dataclass
from typing import BinaryIO

from walseg.store.repos import (
    IngestRepo,
    JournalRepo,
    QuarantineRepo,
    SegmentRepo,
    VolumeRepo,
)
from walseg.store.sqlite_store import SqliteStore
from walseg.wal.page_codec import summarize_records
from walseg.wal.policy import PAGE_OVERFLOW_ERROR, PAGE_OVERFLOW_POLICY
from walseg.wal.segment_scan import PageScanRow, iter_page_rows_from_stream


@dataclass(slots=True)
class IngestOutcome:
    job_key: str
    good_pages: int
    bad_pages: int
    state: str
    policy: str = PAGE_OVERFLOW_POLICY
    formal_pages_written: int = 0
    quarantined_pages: int = 0
    segment_no: int | None = None
    duplicate: bool = False
    overflow_pages: int = 0
    detail: str = ""

    def to_api(self) -> dict:
        return asdict(self)


@dataclass(slots=True)
class _ScanSummary:
    total: int = 0
    good: int = 0
    bad: int = 0
    overflow: int = 0
    max_epoch: int = 0
    max_lsn: int = 0


class IngestPipeline:
    def __init__(self, store: SqliteStore) -> None:
        self.store = store
        self.jobs = IngestRepo(store)
        self.volumes = VolumeRepo(store)
        self.segments = SegmentRepo(store)
        self.journal = JournalRepo(store)
        self.quarantine = QuarantineRepo(store)

    def run_bytes(
        self,
        operator_id: int,
        vol_key: str,
        source_name: str,
        raw: bytes,
        strict_crc: bool = True,
    ) -> IngestOutcome:
        return self.run(
            operator_id,
            vol_key,
            source_name,
            io.BytesIO(raw),
            len(raw),
            strict_crc=strict_crc,
        )

    def run(
        self,
        operator_id: int,
        vol_key: str,
        source_name: str,
        stream: BinaryIO,
        byte_size: int,
        strict_crc: bool = True,
        content_sha256: str | None = None,
    ) -> IngestOutcome:
        volume = self.volumes.by_key(vol_key)
        if volume is None:
            raise ValueError("段卷不存在")
        volume_id = int(volume["id"])
        if content_sha256 is None:
            content_sha256 = _sha256_stream(stream)

        duplicate = self.jobs.find_duplicate(volume_id, content_sha256)
        if duplicate is not None:
            return self._duplicate_outcome(duplicate)

        job_key = f"ing-{secrets.token_hex(6)}"
        try:
            return self._run_claimed(
                job_key,
                operator_id,
                volume_id,
                int(volume["used_pages"]),
                int(volume["quota_pages"]),
                source_name,
                stream,
                byte_size,
                strict_crc,
                content_sha256,
            )
        except _DuplicateContent:
            existing = self.jobs.find_duplicate(volume_id, content_sha256)
            return self._duplicate_outcome(existing or job_key)

    def _run_claimed(
        self,
        job_key: str,
        operator_id: int,
        volume_id: int,
        used_pages: int,
        quota_pages: int,
        source_name: str,
        stream: BinaryIO,
        byte_size: int,
        strict_crc: bool,
        content_sha256: str,
    ) -> IngestOutcome:
        # 第一遍：流式统计，只保留计数与最大 epoch/LSN，不保留页字节。
        summary = _scan_summary(stream, strict_crc)

        # 甲路径连坐单位是「页」：越界页整页作废（零条入卷、整页入隔离廊），
        # 同批其它边界合规的页照常入正式段卷。任一越界页都绝不贡献半截条目。
        # 配额按好页核计；坏页/越界页不占正式段卷配额。
        if summary.good > 0 and used_pages + summary.good > quota_pages:
            return self._reject_without_write(
                job_key,
                operator_id,
                volume_id,
                source_name,
                content_sha256,
                summary,
                state="quota_rejected",
                detail=f"好页 {summary.good} 页将超配额 {used_pages}/{quota_pages}，未落账",
            )

        good = bad = overflow = 0
        total = 0
        max_epoch = 0
        max_lsn = 0
        seg_no: int | None = None

        _seek_start(stream)
        try:
            # 单事务：整批页账、隔离、段行、页计数、日志要么全落，要么全不落。
            with self.store.transaction() as conn:
                job_id = self.jobs.create_job(
                    job_key, operator_id, volume_id, source_name, content_sha256, conn=conn
                )
                for row in iter_page_rows_from_stream(stream, strict_crc=strict_crc):
                    total += 1
                    if row.ok and row.page is not None:
                        good += 1
                        header = row.page.header
                        max_epoch = max(max_epoch, header.epoch)
                        max_lsn = max(max_lsn, header.lsn)
                        self.jobs.add_page_row(
                            job_id,
                            row.index,
                            header.lsn,
                            "accept",
                            None,
                            summarize_records(row.page.records),
                            conn=conn,
                        )
                    else:
                        bad += 1
                        if row.code == PAGE_OVERFLOW_ERROR:
                            overflow += 1
                        # 整页原始字节留证；绝不落半截记录。
                        self._quarantine_row(volume_id, row, row.raw, conn)
                        self.jobs.add_page_row(
                            job_id,
                            row.index,
                            None,
                            "reject",
                            row.code or "UNKNOWN",
                            [],
                            error_detail=_detail_for(row),
                            conn=conn,
                        )
                    row.page = None
                    row.raw = b""

                if overflow:
                    state = "rejected_overflow"
                elif bad:
                    state = "done_with_rejects"
                else:
                    state = "done"
                self.jobs.finish_job(job_id, state, good, bad, conn=conn)

                if good > 0:
                    self.volumes.bump_used_pages(volume_id, good, conn=conn)
                    seg_no = self.segments.next_seg_no(volume_id, conn=conn)
                    self.segments.upsert_segment(
                        volume_id,
                        seg_no=seg_no,
                        epoch=max_epoch or 1,
                        path_label=source_name,
                        byte_size=byte_size,
                        page_count=good,
                        formal_status="formal" if bad == 0 else "mixed",
                        rejected_pages=bad,
                        conn=conn,
                    )
                else:
                    # 全是坏页：正式段卷零增，连段行都不落。
                    seg_no = None

                if overflow:
                    detail = (
                        f"{source_name}:{PAGE_OVERFLOW_ERROR}×{overflow} 整页连坐作废，"
                        f"正式入卷 {good} 页，无半截条目"
                    )
                else:
                    detail = f"{source_name}:{good}/{total}"
                self.journal.append(
                    volume_id,
                    seg_no or 0,
                    max_lsn,
                    "ingest",
                    detail,
                    conn=conn,
                )
        except Exception as exc:
            if _is_unique_violation(exc):
                raise _DuplicateContent from exc
            raise

        return IngestOutcome(
            job_key=job_key,
            good_pages=good,
            bad_pages=bad,
            state=state,
            policy=PAGE_OVERFLOW_POLICY,
            formal_pages_written=good,
            quarantined_pages=bad,
            segment_no=seg_no,
            overflow_pages=overflow,
        )

    def _reject_without_write(
        self,
        job_key: str,
        operator_id: int,
        volume_id: int,
        source_name: str,
        content_sha256: str,
        summary: _ScanSummary,
        state: str,
        detail: str,
    ) -> IngestOutcome:
        """在落任何账之前拒绝；仍留一条作业行供审计，但不切段、不增页。"""
        with self.store.transaction() as conn:
            job_id = self.jobs.create_job(
                job_key, operator_id, volume_id, source_name, content_sha256, conn=conn
            )
            self.jobs.finish_job(job_id, state, 0, summary.total, conn=conn)
            self.journal.append(
                volume_id,
                0,
                0,
                "ingest_rejected",
                f"{source_name}:{detail}",
                conn=conn,
            )
        return IngestOutcome(
            job_key=job_key,
            good_pages=0,
            bad_pages=summary.total,
            state=state,
            policy=PAGE_OVERFLOW_POLICY,
            formal_pages_written=0,
            quarantined_pages=0,
            segment_no=None,
            overflow_pages=summary.overflow,
            detail=detail,
        )

    def _quarantine_row(
        self, volume_id: int, row: PageScanRow, chunk: bytes, conn: sqlite3.Connection
    ) -> None:
        self.quarantine.add(
            volume_id,
            row.index,
            row.code or "UNKNOWN",
            chunk.hex(),
            details=row.details,
            conn=conn,
        )

    def _duplicate_outcome(self, job_key: str) -> IngestOutcome:
        detail = self.jobs.job_detail(job_key)
        if detail is None:
            good = bad = 0
        else:
            good = int(detail.get("good_pages") or 0)
            bad = int(detail.get("bad_pages") or 0)
        return IngestOutcome(
            job_key=job_key,
            good_pages=good,
            bad_pages=bad,
            state="duplicate_ignored",
            formal_pages_written=0,
            quarantined_pages=0,
            duplicate=True,
            detail="相同内容已入账，本次不重复落卷",
        )


class _DuplicateContent(Exception):
    """并发插队：另一会话已用相同内容抢先建账。"""


def _scan_summary(stream: BinaryIO, strict_crc: bool) -> _ScanSummary:
    summary = _ScanSummary()
    _seek_start(stream)
    for row in iter_page_rows_from_stream(stream, strict_crc=strict_crc):
        summary.total += 1
        if row.ok and row.page is not None:
            summary.good += 1
            summary.max_epoch = max(summary.max_epoch, row.page.header.epoch)
            summary.max_lsn = max(summary.max_lsn, row.page.header.lsn)
        else:
            summary.bad += 1
            if row.code == PAGE_OVERFLOW_ERROR:
                summary.overflow += 1
        row.page = None
        row.raw = b""
    _seek_start(stream)
    return summary


def _sha256_stream(stream: BinaryIO) -> str:
    _seek_start(stream)
    digest = hashlib.sha256()
    while True:
        chunk = stream.read(64 * 1024)
        if not chunk:
            break
        digest.update(chunk)
    _seek_start(stream)
    return digest.hexdigest()


def _seek_start(stream: BinaryIO) -> None:
    stream.seek(0)


def _detail_for(row: PageScanRow) -> str | None:
    if not row.details:
        return row.code
    declared = row.details.get("declared_length")
    available = row.details.get("available_bytes")
    if declared is not None and available is not None:
        return f"声明 {declared} 字节，页内仅余 {available} 字节"
    return row.code


def _is_unique_violation(exc: Exception) -> bool:
    """并发同内容插队：唯一索引冲突转成重复投喂语义。"""
    if isinstance(exc, sqlite3.IntegrityError):
        return "UNIQUE constraint failed" in str(exc)
    return False
