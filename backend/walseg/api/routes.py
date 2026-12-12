"""应用路由注册。"""

from __future__ import annotations

from fastapi import Depends, FastAPI, File, Form, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from walseg.api.deps import get_auth, get_store, require_operator
from walseg.api.help_text import help_bundle
from walseg.ingest.pipeline import IngestPipeline
from walseg.ingest.validators import validate_byte_size, validate_source_name
from walseg.journal.replay import ReplayPlanner, format_journal_row
from walseg.settings import PREVIEW_MAX_PAGES, SESSION_COOKIE, repo_root
from walseg.slotbook.registry import discover_faults
from walseg.store.repos import IngestRepo, SegmentRepo, VolumeRepo
from walseg.store.volume_stats import (
    all_volume_cards,
    quarantine_breakdown,
    quarantine_details,
    volume_dashboard,
)
from walseg.wal.policy import PAGE_OVERFLOW_ERROR, PAGE_OVERFLOW_POLICY
from walseg.wal.presentation import build_decode_summary
from walseg.wal.record_lexicon import export_flat, lexicon_stats
from walseg.wal.segment_scan import iter_page_rows_from_stream, row_to_api


def _stream_size(stream) -> int:
    pos = stream.tell()
    stream.seek(0, 2)
    size = stream.tell()
    stream.seek(pos)
    return size


def create_app() -> FastAPI:
    app = FastAPI(title="WAL 段实验室", version="0.1.0")
    static_root = repo_root() / "static"

    @app.get("/api/health")
    def health():
        return {"ok": True, "service": "walseg"}

    @app.get("/api/help")
    def help_index():
        return {"ok": True, "items": help_bundle()}

    @app.post("/api/auth/login")
    async def login(payload: dict):
        login_name = str(payload.get("login", "")).strip()
        password = str(payload.get("password", ""))
        result = get_auth().login(login_name, password)
        if result is None:
            return {"ok": False, "message": "账号或口令错误"}
        token, profile = result
        from fastapi.responses import JSONResponse

        resp = JSONResponse({"ok": True, "profile": profile})
        resp.set_cookie(SESSION_COOKIE, token, httponly=True, samesite="lax")
        return resp

    @app.get("/api/auth/me")
    def me(profile: dict = Depends(require_operator)):
        return {"ok": True, "profile": profile}

    @app.get("/api/volumes")
    def list_volumes(profile: dict = Depends(require_operator)):
        store = get_store()
        rows = VolumeRepo(store).list_volumes()
        return {"ok": True, "items": rows}

    @app.get("/api/volumes/{vol_key}/segments")
    def list_segments(vol_key: str, profile: dict = Depends(require_operator)):
        store = get_store()
        vol = VolumeRepo(store).by_key(vol_key)
        if vol is None:
            return {"ok": False, "message": "段卷不存在"}
        segs = SegmentRepo(store).list_for_volume(int(vol["id"]))
        return {"ok": True, "items": segs}
    @app.get("/api/journal/recent")
    def journal_recent(profile: dict = Depends(require_operator)):
        store = get_store()
        rows = ReplayPlanner(store).recent_feed(60)
        return {"ok": True, "items": [format_journal_row(row) for row in rows]}

    @app.get("/api/quarantine/{vol_key}")
    def quarantine_list(vol_key: str, profile: dict = Depends(require_operator)):
        store = get_store()
        vol = VolumeRepo(store).by_key(vol_key)
        if vol is None:
            return {"ok": False, "message": "段卷不存在"}
        rows = quarantine_details(store, vol_key)
        return {
            "ok": True,
            "items": rows,
            "breakdown": quarantine_breakdown(store, vol_key),
            "policy": PAGE_OVERFLOW_POLICY,
        }

    @app.post("/api/ingest/upload")
    async def ingest_upload(
        vol_key: str = Form(...),
        source_name: str = Form(...),
        strict_crc: bool = Form(True),
        file: UploadFile = File(...),
        profile: dict = Depends(require_operator),
    ):
        store = get_store()
        vol = VolumeRepo(store).by_key(vol_key)
        if vol is None:
            return {"ok": False, "message": "段卷不存在"}
        stream = file.file
        size = _stream_size(stream)
        ok_len, msg = validate_byte_size(size)
        if not ok_len:
            return {"ok": False, "message": msg}
        # 配额由流水线按「好页」核计：越界/坏页不占正式段卷配额，
        # 不能在入口按原始页数一刀切拒投，否则越界样本会被误报为配额不足。
        ok_name, name_or_msg = validate_source_name(source_name)
        if not ok_name:
            return {"ok": False, "message": name_or_msg}
        # 直接流式消费上传临时文件，不把整段字节读进内存。
        outcome = IngestPipeline(store).run(
            int(profile["id"]),
            vol_key,
            name_or_msg,
            stream,
            size,
            strict_crc=strict_crc,
        )
        return {"ok": True, "outcome": outcome.to_api()}

    @app.get("/api/ingest/jobs/{job_key}")
    def ingest_job(job_key: str, profile: dict = Depends(require_operator)):
        detail = IngestRepo(get_store()).job_detail(job_key)
        if detail is None:
            return {"ok": False, "message": "作业不存在"}
        return {"ok": True, "job": detail}

    @app.post("/api/decode/preview")
    async def decode_preview(file: UploadFile = File(...), profile: dict = Depends(require_operator)):
        stream = file.file
        # 流式逐页产出，且只回显前 PREVIEW_MAX_PAGES 页，风暴样本不整段落内存。
        # 统计（健康条）必须覆盖全部页，不能只统计回显的那几页。
        pages: list[dict] = []
        total = 0
        ok_pages = 0
        rejected_pages = 0
        overflow_pages = 0
        truncated = False
        for row in iter_page_rows_from_stream(stream, strict_crc=True):
            total += 1
            if row.ok:
                ok_pages += 1
            else:
                rejected_pages += 1
                if row.code == PAGE_OVERFLOW_ERROR:
                    overflow_pages += 1
            if len(pages) < PREVIEW_MAX_PAGES:
                pages.append(row_to_api(row))
            else:
                truncated = True
            row.page = None  # 及时释放已回显页的原始字节
            row.raw = b""
        summary = build_decode_summary(
            total=total,
            ok_pages=ok_pages,
            rejected_pages=rejected_pages,
            overflow_pages=overflow_pages,
        )
        return {
            "ok": True,
            "pages": pages,
            "total_pages": total,
            "truncated": truncated,
            "summary": summary,
            "policy": PAGE_OVERFLOW_POLICY,
        }

    @app.get("/api/slotbook/faults")
    def slotbook_faults(profile: dict = Depends(require_operator)):
        return {"ok": True, "items": discover_faults()}

    @app.get("/api/volumes/board")
    def volumes_board(profile: dict = Depends(require_operator)):
        return {"ok": True, "items": all_volume_cards(get_store())}

    @app.get("/api/volumes/{vol_key}/board")
    def volume_board(vol_key: str, profile: dict = Depends(require_operator)):
        board = volume_dashboard(get_store(), vol_key)
        if board is None:
            return {"ok": False, "message": "段卷不存在"}
        return {"ok": True, "board": board}

    @app.get("/api/lexicon/samples")
    def lexicon_samples(profile: dict = Depends(require_operator)):
        return {"ok": True, "stats": lexicon_stats(), "items": export_flat()[:40]}

    app.mount("/assets", StaticFiles(directory=str(static_root / "assets")), name="assets")

    @app.get("/")
    def index_page():
        return FileResponse(static_root / "index.html")

    return app
