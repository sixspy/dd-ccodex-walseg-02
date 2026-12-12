"""段文件顺序扫页。

扫描以流式迭代器实现：任意时刻只持有一页原始字节，避免越界 TLV 风暴下
把所有页行同时堆在内存里。``PageScanRow.raw`` 保留该页原始字节供隔离廊
留证，调用方处理完即可丢弃。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import BinaryIO, Iterator

from walseg.wal.constants import PAGE_SIZE
from walseg.wal.page_codec import PageCodecError, WalPage, decode_page, summarize_records
from walseg.wal.policy import (
    PAGE_OVERFLOW_ERROR,
    PAGE_OVERFLOW_POLICY,
    SLOT_FAULT,
    SLOT_OK,
    slot_health,
)


@dataclass(slots=True)
class PageScanRow:
    index: int
    offset: int
    ok: bool
    code: str | None
    page: WalPage | None
    raw: bytes = b""
    details: dict = field(default_factory=dict)


def _decode_row(index: int, offset: int, chunk: bytes, strict_crc: bool) -> PageScanRow:
    try:
        page = decode_page(chunk, strict_crc=strict_crc)
        return PageScanRow(
            index=index, offset=offset, ok=True, code=None, page=page, raw=chunk
        )
    except PageCodecError as exc:
        return PageScanRow(
            index=index,
            offset=offset,
            ok=False,
            code=exc.code,
            page=None,
            raw=chunk,
            details=exc.details,
        )


def iter_page_rows(data: bytes, strict_crc: bool = True) -> Iterator[PageScanRow]:
    """逐页产出扫描结果；末尾不足一页的残片按页大小错误记一行。"""
    if not data:
        return
    total = len(data)
    index = 0
    for offset in range(0, total - total % PAGE_SIZE, PAGE_SIZE):
        yield _decode_row(index, offset, data[offset : offset + PAGE_SIZE], strict_crc)
        index += 1
    remainder = total % PAGE_SIZE
    if remainder:
        tail = data[total - remainder :]
        yield PageScanRow(
            index=index,
            offset=total - remainder,
            ok=False,
            code="PAGE_SIZE",
            page=None,
            raw=tail,
            details={"available_bytes": remainder},
        )


def _read_exact(stream: BinaryIO, size: int) -> bytes:
    parts: list[bytes] = []
    remaining = size
    while remaining > 0:
        chunk = stream.read(remaining)
        if not chunk:
            break
        parts.append(chunk)
        remaining -= len(chunk)
    return b"".join(parts)


def iter_page_rows_from_stream(stream: BinaryIO, strict_crc: bool = True) -> Iterator[PageScanRow]:
    """逐页读取文件对象并产出；内存峰值恒为单页 ``PAGE_SIZE`` 字节。"""
    index = 0
    offset = 0
    while True:
        chunk = _read_exact(stream, PAGE_SIZE)
        if not chunk:
            break
        if len(chunk) < PAGE_SIZE:
            yield PageScanRow(
                index=index,
                offset=offset,
                ok=False,
                code="PAGE_SIZE",
                page=None,
                raw=chunk,
                details={"available_bytes": len(chunk)},
            )
            break
        yield _decode_row(index, offset, chunk, strict_crc)
        offset += PAGE_SIZE
        index += 1


def scan_segment_bytes(data: bytes, strict_crc: bool = True) -> list[PageScanRow]:
    return list(iter_page_rows(data, strict_crc=strict_crc))


def scan_segment_file(path: Path, strict_crc: bool = True) -> list[PageScanRow]:
    return scan_segment_bytes(path.read_bytes(), strict_crc=strict_crc)


def _row_slot_health(row: PageScanRow) -> dict[str, str]:
    if row.ok and row.page is not None:
        return slot_health(SLOT_OK, f"页内 {len(row.page.records)} 条记录齐套")
    detail = row.code or "UNKNOWN"
    if row.code == PAGE_OVERFLOW_ERROR:
        available = row.details.get("available_bytes")
        declared = row.details.get("declared_length")
        if declared is not None and available is not None:
            detail = f"声明 {declared} 字节，页内仅余 {available} 字节，整页连坐作废"
    return slot_health(SLOT_FAULT, detail)


def row_to_api(row: PageScanRow) -> dict:
    health = _row_slot_health(row)
    if row.ok and row.page is not None:
        header = row.page.header
        return {
            "index": row.index,
            "offset": row.offset,
            "ok": True,
            "page_type": header.page_type,
            "epoch": header.epoch,
            "lsn": header.lsn,
            "flags": header.flags,
            "crc_ok": row.page.crc_ok,
            "records": summarize_records(row.page.records),
            "slot_health": health,
        }
    return {
        "index": row.index,
        "offset": row.offset,
        "ok": False,
        "error_code": row.code,
        "error_details": row.details,
        "policy": PAGE_OVERFLOW_POLICY,
        "slot_health": health,
    }


def scan_to_api(rows: list[PageScanRow]) -> list[dict]:
    return [row_to_api(row) for row in rows]
