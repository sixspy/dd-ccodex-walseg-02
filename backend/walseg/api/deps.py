"""依赖注入。"""

from __future__ import annotations

import threading
from pathlib import Path

from fastapi import Cookie, HTTPException

from walseg.security.auth import AuthService
from walseg.settings import SESSION_COOKIE, db_path
from walseg.store.bootstrap import ensure_seeded
from walseg.store.sqlite_store import SqliteStore

_store: SqliteStore | None = None
_store_path: Path | None = None
_store_lock = threading.Lock()


def get_store() -> SqliteStore:
    """按当前环境变量返回进程级单例；测试切换 DB 路径时自动重建。"""
    global _store, _store_path
    path = db_path()
    if _store is None or _store_path != path:
        with _store_lock:
            if _store is None or _store_path != path:
                store = SqliteStore(path)
                ensure_seeded(store)
                _store = store
                _store_path = path
    return _store


def get_auth() -> AuthService:
    return AuthService(get_store())


def require_operator(token: str | None = Cookie(default=None, alias=SESSION_COOKIE)) -> dict:
    profile = get_auth().resolve(token)
    if profile is None:
        raise HTTPException(status_code=401, detail="未登录或会话失效")
    return profile
