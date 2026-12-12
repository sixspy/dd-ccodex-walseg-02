"""连接管理与迁移。"""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from walseg.store.schema import SCHEMA_SQL

# 并发投喂时让 SQLite 等待写锁，而不是立刻抛 database is locked。
BUSY_TIMEOUT_MS = 30_000


class SqliteStore:
    def __init__(self, path: Path) -> None:
        self.path = path
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(
            self.path,
            check_same_thread=False,
            timeout=BUSY_TIMEOUT_MS / 1000,
            isolation_level=None,  # 自己管理事务，便于投喂整批原子提交。
        )
        conn.row_factory = sqlite3.Row
        conn.execute(f"PRAGMA busy_timeout={BUSY_TIMEOUT_MS}")
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.executescript(SCHEMA_SQL)
            _migrate(conn)
            conn.commit()

    @contextmanager
    def connection(self) -> Iterator[sqlite3.Connection]:
        conn = self._connect()
        try:
            yield conn
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()

    @contextmanager
    def session(self) -> Iterator[sqlite3.Connection]:
        """单连接会话：调用方在同一连接上连续读写，最后统一提交。"""
        conn = self._connect()
        try:
            yield conn
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        """写事务：BEGIN IMMEDIATE 先取写锁，段号分配等读改写不被并发插队。"""
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            yield conn
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()

    def execute(self, sql: str, params: tuple = ()) -> None:
        with self.connection() as conn:
            conn.execute(sql, params)

    def fetchone(self, sql: str, params: tuple = ()) -> sqlite3.Row | None:
        with self.connection() as conn:
            cur = conn.execute(sql, params)
            return cur.fetchone()

    def fetchall(self, sql: str, params: tuple = ()) -> list[sqlite3.Row]:
        with self.connection() as conn:
            cur = conn.execute(sql, params)
            return list(cur.fetchall())


def _columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}


def _migrate(conn: sqlite3.Connection) -> None:
    """对旧库做幂等补列；新库建表时已包含这些列。"""
    segment_cols = _columns(conn, "segment_files")
    if "rejected_pages" not in segment_cols:
        conn.execute(
            "ALTER TABLE segment_files ADD COLUMN rejected_pages INTEGER NOT NULL DEFAULT 0"
        )
    job_cols = _columns(conn, "ingest_jobs")
    if "content_sha256" not in job_cols:
        conn.execute("ALTER TABLE ingest_jobs ADD COLUMN content_sha256 TEXT")
    page_cols = _columns(conn, "ingest_page_rows")
    if "error_detail" not in page_cols:
        conn.execute("ALTER TABLE ingest_page_rows ADD COLUMN error_detail TEXT")
    quarantine_cols = _columns(conn, "quarantine_rows")
    if "details_json" not in quarantine_cols:
        conn.execute(
            "ALTER TABLE quarantine_rows ADD COLUMN details_json TEXT NOT NULL DEFAULT '{}'"
        )
    # 并发投喂同一越界记录：同卷同内容只入账一次。索引须在补列之后建立。
    conn.execute(
        """
        CREATE UNIQUE INDEX IF NOT EXISTS ux_ingest_jobs_content
        ON ingest_jobs(volume_id, content_sha256)
        WHERE content_sha256 IS NOT NULL
        """
    )
