"""段卷统计面板数据。

页槽健康条口径与解码/投喂共用 :mod:`walseg.wal.policy`：只要段卷存在
任何 ``LEN_PAST_PAGE`` 隔离行，页槽即判为异常，绝不显示「页内齐套」。
"""

from __future__ import annotations

import json
from typing import Any

from walseg.store.repos import QuarantineRepo, SegmentRepo, VolumeRepo
from walseg.store.sqlite_store import SqliteStore
from walseg.wal.policy import (
    PAGE_OVERFLOW_ERROR,
    PAGE_OVERFLOW_POLICY,
    SLOT_EMPTY,
    SLOT_FAULT,
    SLOT_OK,
    slot_health,
)


def volume_dashboard(store: SqliteStore, vol_key: str) -> dict[str, Any] | None:
    vol_repo = VolumeRepo(store)
    vol = vol_repo.by_key(vol_key)
    if vol is None:
        return None
    volume_id = int(vol["id"])
    segments = SegmentRepo(store).list_for_volume(volume_id)
    quarantine = QuarantineRepo(store).list_for_volume(volume_id)
    formal_pages = sum(int(s.get("page_count") or 0) for s in segments if s.get("formal_status") == "formal")
    mixed_pages = sum(int(s.get("page_count") or 0) for s in segments if s.get("formal_status") == "mixed")
    used = int(vol["used_pages"])
    quota = int(vol["quota_pages"])
    headroom = max(0, quota - used)
    overflow_rows = sum(1 for q in quarantine if q.get("error_code") == PAGE_OVERFLOW_ERROR)
    health = _health(segments, quarantine, overflow_rows)
    return {
        "vol_key": vol_key,
        "shard_id": int(vol["shard_id"]),
        "quota_pages": quota,
        "used_pages": used,
        "headroom_pages": headroom,
        "segment_count": len(segments),
        "formal_page_estimate": formal_pages,
        "mixed_page_estimate": mixed_pages,
        "quarantine_rows": len(quarantine),
        "overflow_quarantine_rows": overflow_rows,
        "policy": PAGE_OVERFLOW_POLICY,
        "slot_health": health,
        "status": vol["status"],
        "note": vol["note"],
    }


def _health(segments: list[dict], quarantine: list[dict], overflow_rows: int) -> dict[str, str]:
    if overflow_rows > 0:
        return slot_health(
            SLOT_FAULT,
            f"{PAGE_OVERFLOW_ERROR}×{overflow_rows}：越界页整页拒收，未落任何半截条目",
        )
    if not segments and not quarantine:
        return slot_health(SLOT_EMPTY, "该卷尚无段文件与隔离行")
    if quarantine:
        return slot_health(SLOT_FAULT, f"隔离廊有 {len(quarantine)} 行，页槽非齐套")
    return slot_health(SLOT_OK, "正式段页槽齐套")


def all_volume_cards(store: SqliteStore) -> list[dict[str, Any]]:
    cards: list[dict[str, Any]] = []
    for vol in VolumeRepo(store).list_volumes():
        board = volume_dashboard(store, vol["vol_key"])
        if board is not None:
            cards.append(board)
    return cards


def quota_state(used: int, quota: int) -> str:
    if quota <= 0:
        return "unknown"
    ratio = used / quota
    if ratio >= 1.0:
        return "full"
    if ratio >= 0.85:
        return "warn"
    return "ok"


def narrate_quota(used: int, quota: int) -> str:
    state = quota_state(used, quota)
    if state == "full":
        return "段卷已达配额上限，新投喂将被拒绝"
    if state == "warn":
        return "段卷接近配额，请优先清理混收段"
    return "段卷配额充足"


def quarantine_breakdown(store: SqliteStore, vol_key: str) -> dict[str, int]:
    vol = VolumeRepo(store).by_key(vol_key)
    if vol is None:
        return {}
    rows = QuarantineRepo(store).list_for_volume(int(vol["id"]))
    out: dict[str, int] = {}
    for row in rows:
        code = str(row.get("error_code") or "UNKNOWN")
        out[code] = out.get(code, 0) + 1
    return out


def quarantine_details(store: SqliteStore, vol_key: str) -> list[dict]:
    vol = VolumeRepo(store).by_key(vol_key)
    if vol is None:
        return []
    rows = QuarantineRepo(store).list_for_volume(int(vol["id"]))
    out: list[dict] = []
    for row in rows:
        payload = dict(row)
        try:
            payload["details"] = json.loads(payload.get("details_json") or "{}")
        except json.JSONDecodeError:
            payload["details"] = {}
        out.append(payload)
    return out
