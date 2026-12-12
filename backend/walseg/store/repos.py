"""仓储读写。

写方法均可显式传入事务连接（``conn``），以便一次投喂的所有账目在同一事务
内原子落库；不传时各自短连接提交。
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from typing import Any

from walseg.store.sqlite_store import SqliteStore


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


class OperatorRepo:
    def __init__(self, store: SqliteStore) -> None:
        self.store = store

    def by_login(self, login: str):
        return self.store.fetchone("SELECT * FROM operators WHERE login = ?", (login,))

    def insert(self, login: str, display_name: str, password_hash: str, role: str = "loader") -> int:
        self.store.execute(
            "INSERT INTO operators(login, display_name, password_hash, role, created_at) VALUES (?,?,?,?,?)",
            (login, display_name, password_hash, role, utc_now()),
        )
        row = self.store.fetchone("SELECT id FROM operators WHERE login = ?", (login,))
        return int(row["id"]) if row else 0


class SessionRepo:
    def __init__(self, store: SqliteStore) -> None:
        self.store = store

    def save(self, token: str, operator_id: int, expires_at: str) -> None:
        self.store.execute(
            "INSERT OR REPLACE INTO sessions(token, operator_id, expires_at) VALUES (?,?,?)",
            (token, operator_id, expires_at),
        )

    def get(self, token: str):
        return self.store.fetchone("SELECT * FROM sessions WHERE token = ?", (token,))


class VolumeRepo:
    def __init__(self, store: SqliteStore) -> None:
        self.store = store

    def list_volumes(self) -> list[dict[str, Any]]:
        rows = self.store.fetchall("SELECT * FROM segment_volumes ORDER BY vol_key")
        return [dict(row) for row in rows]

    def by_key(self, vol_key: str):
        return self.store.fetchone("SELECT * FROM segment_volumes WHERE vol_key = ?", (vol_key,))

    def bump_used_pages(
        self, volume_id: int, delta: int, conn: sqlite3.Connection | None = None
    ) -> None:
        _write(
            self.store,
            conn,
            "UPDATE segment_volumes SET used_pages = used_pages + ? WHERE id = ?",
            (delta, volume_id),
        )


class SegmentRepo:
    def __init__(self, store: SqliteStore) -> None:
        self.store = store

    def list_for_volume(self, volume_id: int) -> list[dict[str, Any]]:
        rows = self.store.fetchall(
            "SELECT * FROM segment_files WHERE volume_id = ? ORDER BY seg_no",
            (volume_id,),
        )
        return [dict(row) for row in rows]

    def next_seg_no(self, volume_id: int, conn: sqlite3.Connection | None = None) -> int:
        sql = "SELECT COALESCE(MAX(seg_no), 0) + 1 AS n FROM segment_files WHERE volume_id = ?"
        if conn is not None:
            row = conn.execute(sql, (volume_id,)).fetchone()
        else:
            row = self.store.fetchone(sql, (volume_id,))
        return int(row["n"]) if row else 1

    def upsert_segment(
        self,
        volume_id: int,
        seg_no: int,
        epoch: int,
        path_label: str,
        byte_size: int,
        page_count: int,
        formal_status: str,
        rejected_pages: int = 0,
        conn: sqlite3.Connection | None = None,
    ) -> None:
        _write(
            self.store,
            conn,
            """
            INSERT INTO segment_files(
                volume_id, seg_no, epoch, path_label,
                byte_size, page_count, rejected_pages, formal_status
            )
            VALUES (?,?,?,?,?,?,?,?)
            ON CONFLICT(volume_id, seg_no) DO UPDATE SET
                epoch=excluded.epoch,
                path_label=excluded.path_label,
                byte_size=excluded.byte_size,
                page_count=excluded.page_count,
                rejected_pages=excluded.rejected_pages,
                formal_status=excluded.formal_status
            """,
            (
                volume_id,
                seg_no,
                epoch,
                path_label,
                byte_size,
                page_count,
                rejected_pages,
                formal_status,
            ),
        )


class IngestRepo:
    def __init__(self, store: SqliteStore) -> None:
        self.store = store

    def find_duplicate(
        self, volume_id: int, content_sha256: str, conn: sqlite3.Connection | None = None
    ) -> str | None:
        sql = "SELECT job_key FROM ingest_jobs WHERE volume_id = ? AND content_sha256 = ?"
        params = (volume_id, content_sha256)
        row = conn.execute(sql, params).fetchone() if conn is not None else self.store.fetchone(sql, params)
        return str(row["job_key"]) if row else None

    def create_job(
        self,
        job_key: str,
        operator_id: int,
        volume_id: int,
        source_name: str,
        content_sha256: str | None = None,
        conn: sqlite3.Connection | None = None,
    ) -> int:
        _write(
            self.store,
            conn,
            """
            INSERT INTO ingest_jobs(
                job_key, operator_id, volume_id, source_name, content_sha256, state, created_at
            )
            VALUES (?,?,?,?,?,'running',?)
            """,
            (job_key, operator_id, volume_id, source_name, content_sha256, utc_now()),
        )
        sql = "SELECT id FROM ingest_jobs WHERE job_key = ?"
        row = conn.execute(sql, (job_key,)).fetchone() if conn is not None else self.store.fetchone(sql, (job_key,))
        return int(row["id"]) if row else 0

    def finish_job(
        self,
        job_id: int,
        state: str,
        good: int,
        bad: int,
        conn: sqlite3.Connection | None = None,
    ) -> None:
        _write(
            self.store,
            conn,
            """
            UPDATE ingest_jobs
            SET state = ?, good_pages = ?, bad_pages = ?, finished_at = ?
            WHERE id = ?
            """,
            (state, good, bad, utc_now(), job_id),
        )

    def add_page_row(
        self,
        job_id: int,
        page_index: int,
        lsn: int | None,
        verdict: str,
        error_code: str | None,
        preview: list[dict],
        error_detail: str | None = None,
        conn: sqlite3.Connection | None = None,
    ) -> None:
        _write(
            self.store,
            conn,
            """
            INSERT INTO ingest_page_rows(job_id, page_index, lsn, verdict, error_code, error_detail, preview_json)
            VALUES (?,?,?,?,?,?,?)
            """,
            (
                job_id,
                page_index,
                lsn,
                verdict,
                error_code,
                error_detail,
                json.dumps(preview, ensure_ascii=False),
            ),
        )

    def job_detail(self, job_key: str) -> dict[str, Any] | None:
        job = self.store.fetchone("SELECT * FROM ingest_jobs WHERE job_key = ?", (job_key,))
        if job is None:
            return None
        pages = self.store.fetchall(
            "SELECT * FROM ingest_page_rows WHERE job_id = ? ORDER BY page_index",
            (job["id"],),
        )
        payload = dict(job)
        payload["pages"] = [dict(row) for row in pages]
        return payload


class JournalRepo:
    def __init__(self, store: SqliteStore) -> None:
        self.store = store

    def append(
        self,
        volume_id: int,
        seg_no: int,
        lsn: int,
        action: str,
        detail: str = "",
        conn: sqlite3.Connection | None = None,
    ) -> None:
        _write(
            self.store,
            conn,
            """
            INSERT INTO journal_entries(volume_id, seg_no, lsn, action, detail, created_at)
            VALUES (?,?,?,?,?,?)
            """,
            (volume_id, seg_no, lsn, action, detail, utc_now()),
        )

    def list_recent(self, limit: int = 50) -> list[dict[str, Any]]:
        rows = self.store.fetchall(
            "SELECT * FROM journal_entries ORDER BY id DESC LIMIT ?",
            (limit,),
        )
        return [dict(row) for row in rows]


class QuarantineRepo:
    def __init__(self, store: SqliteStore) -> None:
        self.store = store

    def add(
        self,
        volume_id: int,
        page_index: int,
        error_code: str,
        raw_hex: str,
        details: dict | None = None,
        conn: sqlite3.Connection | None = None,
    ) -> None:
        _write(
            self.store,
            conn,
            """
            INSERT INTO quarantine_rows(volume_id, page_index, error_code, raw_hex, details_json, created_at)
            VALUES (?,?,?,?,?,?)
            """,
            (
                volume_id,
                page_index,
                error_code,
                raw_hex,
                json.dumps(details or {}, ensure_ascii=False),
                utc_now(),
            ),
        )

    def list_for_volume(self, volume_id: int) -> list[dict[str, Any]]:
        rows = self.store.fetchall(
            "SELECT * FROM quarantine_rows WHERE volume_id = ? ORDER BY id DESC",
            (volume_id,),
        )
        return [dict(row) for row in rows]

    def count_by_code(self, volume_id: int, error_code: str) -> int:
        row = self.store.fetchone(
            "SELECT COUNT(*) AS c FROM quarantine_rows WHERE volume_id = ? AND error_code = ?",
            (volume_id, error_code),
        )
        return int(row["c"]) if row else 0


def _write(
    store: SqliteStore,
    conn: sqlite3.Connection | None,
    sql: str,
    params: tuple,
) -> None:
    if conn is not None:
        conn.execute(sql, params)
    else:
        store.execute(sql, params)
