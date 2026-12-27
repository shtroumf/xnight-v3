"""Serveur web du dashboard xnight-v3 (réseau local uniquement)."""
from __future__ import annotations

import logging
import threading
from datetime import date, datetime, time
from pathlib import Path
from zoneinfo import ZoneInfo

from fastapi import FastAPI
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import __version__
from .architecture import GROUPS
from .config import Config
from .db import (
    get_active_ip_alert,
    get_meta,
    get_modules,
    init_db,
    utc_now,
)
from .night_store import list_recent_nights
from .plan_store import get_plan, replace_with_spare
from .repair_actions import ACTIONS as REPAIR_ACTIONS, apply_repair_action
from .repair_inspect import run_inspection
from .repair_rename import apply_all_renames, apply_rename, build_rename_proposals
from .repair_store import (get_rename_proposals, get_repair_line, get_repair_state)

log = logging.getLogger(__name__)

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"


class ReplaceRequest(BaseModel):
    week_start: str
    day_date: str
    spare_position: int


class RepairActionRequest(BaseModel):
    rating_key: str
    gesture: str


class RenameApplyRequest(BaseModel):
    rating_key: str | None = None
    apply_all: bool = False


def create_app(config: Config) -> FastAPI:
    app = FastAPI(title="xnight-v3", version=__version__, docs_url=None, redoc_url=None)
    app.state.config = config
    job_lock = threading.Lock()
    app.state.job_lock = job_lock
    init_db(config.state_dir)

    def _start_job(fn, *args, **kwargs) -> bool:
        if not job_lock.acquire(blocking=False):
            return False
        def _run():
            try:
                fn(*args, **kwargs)
            except Exception:
                log.exception("tache de reprise en echec")
            finally:
                job_lock.release()
        threading.Thread(target=_run, daemon=True, name="xnight-repair-job").start()
        return True

    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html", headers={"Cache-Control": "no-store"})

    def _state_payload() -> dict:
        modules = get_modules(config.state_dir)
        meta = get_meta(config.state_dir)
        plan_state = get_plan(config.state_dir)
        latest_run = plan_state["runs"][0] if plan_state["runs"] else None
        repair_state = get_repair_state(config.state_dir, limit=200)
        renames = get_rename_proposals(config.state_dir)
        return {
            "now": utc_now(),
            "version": __version__,
            "schema_version": meta.get("schema_version"),
            "groups": list(GROUPS),
            "modules": modules,
            "ip_alert": get_active_ip_alert(config.state_dir),
            "settings": config.public_settings(),
            "acquisition": {
                "current": None,
                "week_start": plan_state["week_start"],
                "plan_status": latest_run.get("status") if latest_run else None,
                "plan_started_at": latest_run.get("started_at") if latest_run else None,
                "plan_finished_at": latest_run.get("finished_at") if latest_run else None,
                "plan_notes": latest_run.get("notes") if latest_run else None,
                "plan": plan_state["plan"],
                "spares": plan_state["spares"],
                "last_nights": list_recent_nights(config.state_dir, 14),
                "wishes": [],
            },
            "repair": {
                "available": bool(repair_state["run"]),
                "last_inspection": repair_state["run"],
                "lines": repair_state["lines"],
                "counts": repair_state["counts"],
                "total_lines": repair_state["total_lines"],
                "renames": renames[:200],
                "renames_total": len(renames),
                "job_running": job_lock.locked(),
            },
        }

    @app.get("/api/state")
    def api_state() -> JSONResponse:
        return JSONResponse(_state_payload(), headers={"Cache-Control": "no-store"})

    def _night_started(day_date: str) -> bool:
        tz = ZoneInfo(config.tz)
        hh, mm = (int(x) for x in config.night_time.split(":"))
        deadline = datetime.combine(date.fromisoformat(day_date), time(hh, mm), tzinfo=tz)
        return datetime.now(tz) >= deadline

    @app.post("/api/plan/replace")
    def api_plan_replace(req: ReplaceRequest) -> JSONResponse:
        try:
            if _night_started(req.day_date):
                return JSONResponse({"ok": False, "error": "La nuit de ce film a deja commence : remplacement impossible."}, status_code=409)
            replace_with_spare(config.state_dir, req.week_start, req.day_date, req.spare_position)
        except ValueError as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=404)
        payload = _state_payload()
        payload["ok"] = True
        return JSONResponse(payload, headers={"Cache-Control": "no-store"})

    @app.post("/api/repair/inspect")
    def api_repair_inspect() -> JSONResponse:
        if not _start_job(run_inspection, config):
            return JSONResponse({"ok": False, "error": "Une inspection ou une réparation est déjà en cours."}, status_code=409)
        return JSONResponse({"ok": True, "started": True}, status_code=202)

    @app.post("/api/repair/action")
    def api_repair_action(req: RepairActionRequest) -> JSONResponse:
        if req.gesture not in REPAIR_ACTIONS:
            return JSONResponse({"ok": False, "error": "geste inconnu"}, status_code=400)
        if get_repair_line(config.state_dir, req.rating_key) is None:
            return JSONResponse({"ok": False, "error": "ligne introuvable"}, status_code=404)
        if not _start_job(apply_repair_action, config, req.rating_key, req.gesture):
            return JSONResponse({"ok": False, "error": "Une inspection ou une réparation est déjà en cours."}, status_code=409)
        return JSONResponse({"ok": True, "started": True}, status_code=202)

    @app.post("/api/repair/renames/prepare")
    def api_repair_renames_prepare() -> JSONResponse:
        if not _start_job(build_rename_proposals, config):
            return JSONResponse({"ok": False, "error": "Une inspection ou une réparation est déjà en cours."}, status_code=409)
        return JSONResponse({"ok": True, "started": True}, status_code=202)

    @app.post("/api/repair/renames/apply")
    def api_repair_renames_apply(req: RenameApplyRequest) -> JSONResponse:
        if req.apply_all:
            if not _start_job(apply_all_renames, config):
                return JSONResponse({"ok": False, "error": "Une inspection ou une réparation est déjà en cours."}, status_code=409)
            return JSONResponse({"ok": True, "started": True}, status_code=202)
        if not req.rating_key:
            return JSONResponse({"ok": False, "error": "rating_key requis"}, status_code=400)
        if not _start_job(apply_rename, config, req.rating_key):
            return JSONResponse({"ok": False, "error": "Une inspection ou une réparation est déjà en cours."}, status_code=409)
        return JSONResponse({"ok": True, "started": True}, status_code=202)

    @app.get("/api/repair/renames")
    def api_repair_renames() -> JSONResponse:
        proposals = get_rename_proposals(config.state_dir)
        proven = [p for p in proposals if p["status"] in ("proposed", "applied", "failed")]
        return JSONResponse({"count": len(proven), "proposals": proven}, headers={"Cache-Control": "no-store"})

    @app.get("/healthz")
    def healthz() -> JSONResponse:
        return JSONResponse({"status": "ok", "version": __version__})

    if STATIC_DIR.exists():
        app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    return app
