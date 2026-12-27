"""Serveur web du dashboard xnight-v3 (réseau local uniquement)."""
from __future__ import annotations

import logging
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

log = logging.getLogger(__name__)

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"


class ReplaceRequest(BaseModel):
    week_start: str
    day_date: str
    spare_position: int


def create_app(config: Config) -> FastAPI:
    app = FastAPI(title="xnight-v3", version=__version__, docs_url=None, redoc_url=None)
    app.state.config = config
    init_db(config.state_dir)

    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html", headers={"Cache-Control": "no-store"})

    def _state_payload() -> dict:
        modules = get_modules(config.state_dir)
        meta = get_meta(config.state_dir)
        plan_state = get_plan(config.state_dir)
        latest_run = plan_state["runs"][0] if plan_state["runs"] else None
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
                "available": False,
                "last_inspection": None,
                "lines": [],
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

    @app.get("/healthz")
    def healthz() -> JSONResponse:
        return JSONResponse({"status": "ok", "version": __version__})

    if STATIC_DIR.exists():
        app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    return app
