"""Serveur web du dashboard xnight-v3 (réseau local uniquement)."""
from __future__ import annotations

import logging
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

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

log = logging.getLogger(__name__)

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"


def create_app(config: Config) -> FastAPI:
    app = FastAPI(title="xnight-v3", version=__version__, docs_url=None, redoc_url=None)
    app.state.config = config
    init_db(config.state_dir)

    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html", headers={"Cache-Control": "no-store"})

    @app.get("/api/state")
    def api_state() -> JSONResponse:
        modules = get_modules(config.state_dir)
        meta = get_meta(config.state_dir)
        payload = {
            "now": utc_now(),
            "version": __version__,
            "schema_version": meta.get("schema_version"),
            "groups": list(GROUPS),
            "modules": modules,
            "ip_alert": get_active_ip_alert(config.state_dir),
            "settings": config.public_settings(),
            # Blocs alimentés aux étapes suivantes (2, 3, 4, 5)
            "acquisition": {
                "current": None,
                "plan": [],
                "last_nights": [],
                "wishes": [],
            },
            "repair": {
                "available": False,
                "last_inspection": None,
                "lines": [],
            },
        }
        return JSONResponse(payload, headers={"Cache-Control": "no-store"})

    @app.get("/healthz")
    def healthz() -> JSONResponse:
        return JSONResponse({"status": "ok", "version": __version__})

    if STATIC_DIR.exists():
        app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    return app
