"""Serveur web du dashboard xnight-v3 (réseau local uniquement)."""
from __future__ import annotations

import logging
import threading
import time as time_module
from datetime import date, datetime, time
from pathlib import Path
from zoneinfo import ZoneInfo

from fastapi import FastAPI
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import __version__
from .architecture import GROUPS
from .config import Config, redact
import sqlite3

from urllib.parse import quote

from .catalog_parse import normalize_title
from .catalog_query import get_streams_by_id
from .catalogue_refresh import refresh_catalogue
from .catalogue_view import build_catalogue_payload
from .db import (
    connect,
    get_active_ip_alert,
    get_meta,
    get_modules,
    init_db,
    utc_now,
)
from .force_job import run_forced_download
from .gateway import PanelGateway
from .ip_watch import ack_ip_alert, list_ip_events
from .logs_view import log_file_path, tail_log
from .night_store import get_active_run, list_recent_forced, list_recent_nights
from .panel_client import PanelClient
from .plan_store import get_plan, replace_with_spare
from .tmdb import TmdbClient
from .wishes import add_wish, cancel_wish, list_wishes
from .repair_actions import ACTIONS as REPAIR_ACTIONS
from .repair_inspect import run_inspection
from .repair_duplicates import merge_duplicate_proposals, preview_duplicate_merges
from .repair_rename import (apply_all_renames, apply_rename, apply_renames,
                            build_rename_proposals)
from .repair_store import (enqueue_repair_action, find_active_repair_queue_item,
                           get_rename_proposals, get_repair_line, get_repair_queue,
                           get_repair_state, get_repair_summary, query_repair_lines,
                           remove_repair_queue_item)

log = logging.getLogger(__name__)

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"


class ReplaceRequest(BaseModel):
    week_start: str
    day_date: str
    spare_position: int


class RepairActionRequest(BaseModel):
    rating_key: str
    gesture: str


class QueueRemoveRequest(BaseModel):
    id: int


class RenameApplyRequest(BaseModel):
    rating_key: str | None = None
    rating_keys: list[str] | None = None
    apply_all: bool = False


class DuplicateMergeRequest(BaseModel):
    rating_keys: list[str] | None = None
    apply_all: bool = False


class WishAddRequest(BaseModel):
    tmdb_id: int


class WishCancelRequest(BaseModel):
    wish_id: int


class ForceRequest(BaseModel):
    stream_id: str


def create_app(config: Config) -> FastAPI:
    app = FastAPI(title="xnight-v3", version=__version__, docs_url=None, redoc_url=None)
    app.state.config = config
    job_lock = threading.Lock()
    app.state.job_lock = job_lock
    init_db(config.state_dir)

    @app.middleware("http")
    async def no_cache_static(request, call_next):
        response = await call_next(request)
        if request.url.path.startswith("/static/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    def _start_job(fn, *args, **kwargs) -> bool:
        if not job_lock.acquire(blocking=False):
            return False
        job_name = getattr(fn, "__name__", str(fn))
        def _run():
            started = None
            try:
                log.info("tâche lancée : %s", job_name)
                started = time_module.monotonic()
                try:
                    fn(*args, **kwargs)
                except Exception:
                    log.exception("tâche %s en échec", job_name)
                finally:
                    elapsed = (time_module.monotonic() - started) if started is not None else 0.0
                    log.info("tâche %s terminée en %.1f s", job_name, elapsed)
            except Exception:
                log.exception("erreur du lanceur de tâche %s", job_name)
            finally:
                job_lock.release()
        threading.Thread(target=_run, daemon=True, name="xnight-repair-job").start()
        return True

    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html", headers={"Cache-Control": "no-store"})

    def _active_run_payload() -> dict | None:
        run = get_active_run(config.state_dir)
        if not run:
            return None
        work = run.get("work") or {}
        steps = work.get("steps") or {}
        return {
            "night_date": run.get("night_date"),
            "title": run.get("title"),
            "year": run.get("year"),
            "status": run.get("status"),
            "step": work.get("step") or run.get("step") or "debut",
            "steps_done": list(steps.keys()),
            "started_at": run.get("started_at"),
            "updated_at": run.get("updated_at"),
            "forced": str(run.get("night_date") or "").startswith("force-"),
            "force_language": bool(work.get("force_language")),
            "source_size": work.get("source_size"),
        }

    def _activity_events(limit: int = 12) -> list[str]:
        """Dernières lignes du journal (masquées) pour le flux d'activité en direct."""
        try:
            payload = tail_log(log_file_path(config.state_dir), max_lines=limit, max_bytes=65536)
        except Exception:
            return []
        secrets = config.secret_values()
        return [redact(line, secrets) for line in payload.get("lines", [])]

    def _state_payload() -> dict:
        modules = get_modules(config.state_dir)
        secrets = config.secret_values()
        for module in modules:
            if module.get("error_detail"):
                module["error_detail"] = redact(module["error_detail"], secrets)
        meta = get_meta(config.state_dir)
        plan_state = get_plan(config.state_dir)
        latest_run = plan_state["runs"][0] if plan_state["runs"] else None
        repair_state = get_repair_summary(config.state_dir)
        renames = get_rename_proposals(config.state_dir)
        rename_proposed = sum(1 for r in renames if r.get("status") == "proposed")
        rename_applied = sum(1 for r in renames if r.get("status") == "applied")
        rename_failed = sum(1 for r in renames if r.get("status") == "failed")
        renames_stamp = "|".join(str(x) for x in (
            len(renames), rename_proposed, rename_applied, rename_failed,
            max((r.get("created_at") or "" for r in renames), default=""),
            max((r.get("applied_at") or "" for r in renames), default=""),
        ))
        return {
            "now": utc_now(),
            "version": __version__,
            "schema_version": meta.get("schema_version"),
            "groups": list(GROUPS),
            "modules": modules,
            "events": _activity_events(),
            "ip_alert": get_active_ip_alert(config.state_dir),
            "settings": config.public_settings(),
            "acquisition": {
                "current": None,
                "active_run": _active_run_payload(),
                "week_start": plan_state["week_start"],
                "plan_status": latest_run.get("status") if latest_run else None,
                "plan_started_at": latest_run.get("started_at") if latest_run else None,
                "plan_finished_at": latest_run.get("finished_at") if latest_run else None,
                "plan_notes": latest_run.get("notes") if latest_run else None,
                "plan": plan_state["plan"],
                "spares": plan_state["spares"],
                "last_nights": list_recent_nights(config.state_dir, 14),
                "wishes": list_wishes(config.state_dir),
                "forced_runs": list_recent_forced(config.state_dir, 5),
                "ip_history": list_ip_events(config.state_dir, 10),
            },
            "repair": {
                "available": bool(repair_state["run"]),
                "last_inspection": repair_state["run"],
                "lines": [],
                "counts": repair_state["counts"],
                "total_lines": repair_state["total_lines"],
                "lines_stamp": repair_state["lines_stamp"],
                "renames": [],
                "renames_total": len(renames),
                "renames_proposed": rename_proposed,
                "renames_applied": rename_applied,
                "renames_failed": rename_failed,
                "renames_stamp": renames_stamp,
                "queue": get_repair_queue(config.state_dir),
                "job_running": job_lock.locked(),
            },
        }

    @app.get("/api/state")
    def api_state() -> JSONResponse:
        return JSONResponse(_state_payload(), headers={"Cache-Control": "no-store"})

    @app.get("/api/logs")
    def api_logs(lines: int = 500) -> JSONResponse:
        limit = max(50, min(int(lines or 500), 2000))
        payload = tail_log(log_file_path(config.state_dir), max_lines=limit)
        secrets = config.secret_values()
        payload["lines"] = [redact(line, secrets) for line in payload["lines"]]
        payload["updated_at"] = utc_now()
        return JSONResponse(payload, headers={"Cache-Control": "no-store"})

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

    @app.get("/api/repair/lines")
    def api_repair_lines(q: str = "", status: str = "", reason: str = "", resolution: str = "",
                         library: str = "", result: str = "", year_min: int | None = None,
                         year_max: int | None = None, audio_min: int | None = None,
                         channels_min: int | None = None, subs_min: int | None = None,
                         sort: str = "status", dir: str = "asc", offset: int = 0,
                         limit: int = 50) -> JSONResponse:
        state = get_repair_state(config.state_dir)
        payload = query_repair_lines(
            state["lines"], q=q, status=status, reason=reason, resolution=resolution,
            library=library, result=result, year_min=year_min, year_max=year_max,
            audio_min=audio_min, channels_min=channels_min, subs_min=subs_min,
            sort=sort, direction=dir, offset=offset, limit=limit,
        )
        return JSONResponse(payload, headers={"Cache-Control": "no-store"})

    @app.post("/api/repair/inspect")
    def api_repair_inspect() -> JSONResponse:
        if not _start_job(run_inspection, config):
            return JSONResponse({"ok": False, "error": "Une inspection ou une réparation est déjà en cours."}, status_code=409)
        return JSONResponse({"ok": True, "started": True}, status_code=202)

    def _enqueue_repair_action(req: RepairActionRequest) -> JSONResponse:
        if req.gesture not in REPAIR_ACTIONS:
            return JSONResponse({"ok": False, "error": "geste inconnu"}, status_code=400)
        line = get_repair_line(config.state_dir, req.rating_key)
        if line is None:
            return JSONResponse({"ok": False, "error": "ligne introuvable"}, status_code=404)
        duplicate = find_active_repair_queue_item(config.state_dir, req.rating_key, req.gesture)
        if duplicate:
            return JSONResponse({"ok": False, "error": "Cette action est déjà dans la file d'attente.",
                                 "queued": duplicate}, status_code=409)
        item_id = enqueue_repair_action(
            config.state_dir, req.rating_key, req.gesture,
            line.get("plex_title") or line.get("original_title"),
            line.get("year"), line.get("library"),
        )
        log.info("file réparations : ajout #%s — %s (%s) — %s", item_id,
                 line.get("plex_title") or line.get("original_title"), line.get("year"), req.gesture)
        return JSONResponse({"ok": True, "queued": {"id": item_id, "rating_key": req.rating_key,
                                                    "gesture": req.gesture}}, status_code=202)

    @app.post("/api/repair/action")
    def api_repair_action(req: RepairActionRequest) -> JSONResponse:
        return _enqueue_repair_action(req)

    @app.post("/api/repair/queue/add")
    def api_repair_queue_add(req: RepairActionRequest) -> JSONResponse:
        return _enqueue_repair_action(req)

    @app.post("/api/repair/queue/remove")
    def api_repair_queue_remove(req: QueueRemoveRequest) -> JSONResponse:
        ok, message = remove_repair_queue_item(config.state_dir, req.id)
        if not ok:
            code = 404 if "introuvable" in message else 409
            return JSONResponse({"ok": False, "error": message}, status_code=code)
        log.info("file réparations : action #%s retirée", req.id)
        return JSONResponse({"ok": True, "message": message,
                             "queue": get_repair_queue(config.state_dir)},
                            headers={"Cache-Control": "no-store"})

    @app.get("/api/repair/queue")
    def api_repair_queue() -> JSONResponse:
        return JSONResponse(get_repair_queue(config.state_dir), headers={"Cache-Control": "no-store"})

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
        if req.rating_keys:
            keys = [str(k) for k in req.rating_keys if str(k or "").strip()]
            if not keys:
                return JSONResponse({"ok": False, "error": "rating_keys vide"}, status_code=400)
            if not _start_job(apply_renames, config, keys):
                return JSONResponse({"ok": False, "error": "Une inspection ou une réparation est déjà en cours."}, status_code=409)
            return JSONResponse({"ok": True, "started": True, "count": len(keys)}, status_code=202)
        if not req.rating_key:
            return JSONResponse({"ok": False, "error": "rating_key ou rating_keys requis"}, status_code=400)
        if not _start_job(apply_rename, config, req.rating_key):
            return JSONResponse({"ok": False, "error": "Une inspection ou une réparation est déjà en cours."}, status_code=409)
        return JSONResponse({"ok": True, "started": True}, status_code=202)

    @app.post("/api/repair/renames/merge-duplicates")
    def api_repair_merge_duplicates(req: DuplicateMergeRequest) -> JSONResponse:
        keys = [str(k) for k in (req.rating_keys or []) if str(k or "").strip()]
        if not req.apply_all and not keys:
            return JSONResponse({"ok": False, "error": "rating_keys ou apply_all requis"}, status_code=400)
        if not _start_job(merge_duplicate_proposals, config, keys, req.apply_all):
            return JSONResponse({"ok": False, "error": "Une inspection ou une réparation est déjà en cours."}, status_code=409)
        return JSONResponse({"ok": True, "started": True, "count": len(keys)}, status_code=202)

    @app.post("/api/repair/renames/duplicates/preview")
    def api_repair_duplicates_preview(req: DuplicateMergeRequest) -> JSONResponse:
        keys = [str(k) for k in (req.rating_keys or []) if str(k or "").strip()]
        payload = preview_duplicate_merges(config, keys, req.apply_all)
        return JSONResponse(payload, headers={"Cache-Control": "no-store"})

    @app.get("/api/repair/renames")
    def api_repair_renames() -> JSONResponse:
        proposals = get_rename_proposals(config.state_dir)
        proven = [p for p in proposals if p["status"] in ("proposed", "applied", "failed")]
        return JSONResponse({"count": len(proven), "proposals": proven}, headers={"Cache-Control": "no-store"})

    @app.get("/api/wishes/search")
    def api_wishes_search(q: str = "") -> JSONResponse:
        query = (q or "").strip()
        if len(query) < 2:
            return JSONResponse({"results": []})
        tmdb = TmdbClient(config.tmdb_api_key, config.state_dir)
        try:
            raw = tmdb.search_movie(query, None)
        except Exception:
            return JSONResponse({"results": [], "error": "recherche TMDB indisponible"}, status_code=502)
        results = []
        seen = set()
        for it in raw:
            if not it.get("id") or it["id"] in seen:
                continue
            seen.add(it["id"])
            results.append({k: it.get(k) for k in ("id", "title", "original_title", "release_date",
                                                    "vote_average", "vote_count", "poster_path", "overview")})
            if len(results) >= 10:
                break
        # Secours : si un resultat n'a ni affiche ni description, on complete par la fiche du film.
        for r in results:
            if not r.get("poster_path") or not r.get("overview"):
                extra = tmdb.movie_details(int(r["id"]), "fr-FR") or {}
                for k in ("poster_path", "overview"):
                    if not r.get(k) and extra.get(k):
                        r[k] = extra.get(k)
        return JSONResponse({"results": results}, headers={"Cache-Control": "no-store"})

    @app.post("/api/wishes")
    def api_wishes_add(req: WishAddRequest) -> JSONResponse:
        tmdb = TmdbClient(config.tmdb_api_key, config.state_dir)
        try:
            movie = tmdb.movie_details(req.tmdb_id, "fr-FR")
        except Exception:
            movie = None
        if not movie:
            return JSONResponse({"ok": False, "error": "Film introuvable sur TMDB."}, status_code=404)
        res = add_wish(config.state_dir, movie)
        if not res.get("ok"):
            return JSONResponse(res, status_code=409)
        payload = _state_payload()
        payload["ok"] = True
        return JSONResponse(payload, headers={"Cache-Control": "no-store"})

    @app.post("/api/wishes/cancel")
    def api_wishes_cancel(req: WishCancelRequest) -> JSONResponse:
        res = cancel_wish(config.state_dir, req.wish_id)
        if not res.get("ok"):
            return JSONResponse(res, status_code=400)
        payload = _state_payload()
        payload["ok"] = True
        return JSONResponse(payload, headers={"Cache-Control": "no-store"})

    @app.get("/api/catalog/search")
    def api_catalog_search(q: str = "") -> JSONResponse:
        tokens = [t for t in normalize_title(q or "").split() if t]
        if not tokens:
            return JSONResponse({"results": [], "total": 0})
        where = " AND ".join(["norm_title LIKE ?"] * len(tokens))
        params = ["%" + t + "%" for t in tokens]
        with connect(config.state_dir) as conn:
            try:
                total = conn.execute("SELECT COUNT(*) AS n FROM catalog_streams WHERE " + where, params).fetchone()["n"]
                rows = conn.execute(
                    "SELECT stream_id, name, parsed_title, parsed_year, quality_hint, quality_rank, "
                    "language_hint, category_name, ext, tags FROM catalog_streams WHERE " + where +
                    " ORDER BY CASE WHEN quality_rank IS NULL THEN 9 ELSE quality_rank END, parsed_year DESC, name LIMIT 80",
                    params,
                ).fetchall()
            except sqlite3.Error:
                total, rows = 0, []
        client = PanelClient(config.panel_base_url, config.panel_stream_user, config.panel_stream_pass)
        results = []
        for r in rows:
            d = dict(r)
            d["url"] = client.stream_url(d["stream_id"], d.get("ext") or "mp4")
            d.pop("ext", None)
            results.append(d)
        return JSONResponse({"results": results, "total": total}, headers={"Cache-Control": "no-store"})

    @app.get("/api/catalogue")
    def api_catalogue() -> JSONResponse:
        payload = build_catalogue_payload(config)
        if config.panel_stream_user and config.panel_stream_pass:
            prefixe = (config.panel_base_url.rstrip("/") + "/movie/" +
                       quote(config.panel_stream_user, safe="") + "/" +
                       quote(config.panel_stream_pass, safe="") + "/")
            payload["panel"] = {"prefixe": prefixe}
        else:
            payload["panel"] = {"raison": "Identifiants de flux panel non configurés"}
        return JSONResponse(payload, headers={"Cache-Control": "no-store"})

    @app.post("/api/catalogue/refresh")
    def api_catalogue_refresh() -> JSONResponse:
        busy_ids = ("catalogue", "orchestrateur", "telechargement", "inspection_plex", "reparation", "renommage")
        busy = any(m["id"] in busy_ids and m["status"] in ("working", "waiting") for m in get_modules(config.state_dir))
        if busy or job_lock.locked():
            return JSONResponse({"ok": False, "error": "Un travail est déjà en cours (plan, nuit, inspection ou réparation) : réessaie quand il aura fini."}, status_code=409)
        if not _start_job(refresh_catalogue, config):
            return JSONResponse({"ok": False, "error": "Un travail est déjà en cours."}, status_code=409)
        return JSONResponse({"ok": True, "started": True}, status_code=202)

    @app.post("/api/force")
    def api_force(req: ForceRequest) -> JSONResponse:
        if str(req.stream_id) not in get_streams_by_id(config.state_dir, [str(req.stream_id)]):
            return JSONResponse({"ok": False, "error": "Flux introuvable dans le catalogue du dimanche."}, status_code=404)
        if not _start_job(run_forced_download, config, str(req.stream_id)):
            return JSONResponse({"ok": False, "error": "Un travail est déjà en cours (nuit, inspection ou réparation)."}, status_code=409)
        payload = _state_payload()
        payload["ok"] = True
        return JSONResponse(payload, status_code=202, headers={"Cache-Control": "no-store"})

    @app.get("/api/panel/status")
    def api_panel_status() -> JSONResponse:
        try:
            client = PanelClient(config.panel_base_url, config.panel_stream_user, config.panel_stream_pass)
            with PanelGateway(config.state_dir).lock("état de la ligne"):
                status = client.account_status()
            return JSONResponse({"ok": True, "status": status}, headers={"Cache-Control": "no-store"})
        except Exception:
            return JSONResponse({"ok": False, "error": "État de la ligne indisponible"}, status_code=502)

    @app.post("/api/ip/ack")
    def api_ip_ack() -> JSONResponse:
        ack_ip_alert(config.state_dir)
        payload = _state_payload()
        payload["ok"] = True
        return JSONResponse(payload, headers={"Cache-Control": "no-store"})

    @app.get("/healthz")
    def healthz() -> JSONResponse:
        return JSONResponse({"status": "ok", "version": __version__})

    if STATIC_DIR.exists():
        app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    return app
