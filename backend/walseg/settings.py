"""运行时路径与环境变量。"""

from __future__ import annotations

import os
from pathlib import Path


def repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def db_path() -> Path:
    raw = os.environ.get("WALSEG_DB", "data/walseg.sqlite")
    path = Path(raw)
    if not path.is_absolute():
        path = repo_root() / path
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def fixtures_dir() -> Path:
    raw = os.environ.get("WALSEG_FIXTURES", "fixtures")
    path = Path(raw)
    if not path.is_absolute():
        path = repo_root() / path
    return path


SESSION_COOKIE = "walseg_session"
SESSION_TTL_SECONDS = 8 * 3600

# 投喂流水线按块读取上传，任意时刻只保留一块与一页，内存不随段长增长。
INGEST_CHUNK_BYTES = int(os.environ.get("WALSEG_INGEST_CHUNK_BYTES", str(32 * 1024)))
# 值班红线：扫描/投喂流的工作缓冲峰值不得超过该值。
MEMORY_REDLINE_BYTES = int(os.environ.get("WALSEG_MEMORY_REDLINE_BYTES", str(4 * 1024 * 1024)))
# 解码预览最多回显的页数，避免风暴样本把整段结果堆进内存。
PREVIEW_MAX_PAGES = int(os.environ.get("WALSEG_PREVIEW_MAX_PAGES", "256"))
