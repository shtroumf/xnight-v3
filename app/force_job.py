"""Telechargement force d'un flux du catalogue (meme chaine qu'une nuit, langue declaree)."""
from __future__ import annotations

import logging
from datetime import datetime
from zoneinfo import ZoneInfo

from .catalog_query import get_streams_by_id
from .config import Config
from .ip_watch import check_public_ip
from .night_job import run_night_job
from .tmdb import TmdbClient

log = logging.getLogger(__name__)


def build_force_entry(config: Config, stream_id: str, tmdb: TmdbClient | None = None) -> dict | None:
    sid = str(stream_id)
    rows = get_streams_by_id(config.state_dir, [sid])
    if sid not in rows:
        return None
    row = rows[sid]
    parsed_title = row.get("parsed_title") or row.get("name") or "film"
    year = row.get("parsed_year")
    tmdb_item = None
    if year:
        tmdb = tmdb or TmdbClient(config.tmdb_api_key, config.state_dir)
        try:
            tmdb_item = tmdb.lookup(str(parsed_title), int(year))
        except Exception:
            tmdb_item = None
    if tmdb_item:
        genres = tmdb_item.get("genre_ids") or []
        is_anim = 16 in genres
        title = tmdb_item.get("title") or parsed_title
        original_title = tmdb_item.get("original_title") or title
        destination = "anime" if is_anim else "movies"
        original_language = tmdb_item.get("original_language")
        tmdb_id = tmdb_item.get("id")
    else:
        title = str(parsed_title)
        original_title = title
        destination = "anime" if "ANIME" in str(row.get("category_name") or "").upper() else "movies"
        original_language = None
        tmdb_id = None
    english_title = None
    if (tmdb_id and str(original_language or "").strip().lower() not in ("en", "fr")
            and getattr(tmdb, "movie_details", None)):
        try:
            en = tmdb.movie_details(int(tmdb_id), "en-US")
            if en:
                english_title = en.get("title")
        except Exception:
            english_title = None
    return {
        "tmdb_id": tmdb_id, "title": title, "original_title": original_title,
        "english_title": english_title, "year": year,
        "destination": destination, "original_language": original_language,
        "stream_id": sid, "stream_name": row.get("name") or row.get("name"),
        "quality_label": row.get("quality_hint"), "quality_class": "FHD" if row.get("quality_rank") == 0 else "HD",
        "forced": True,
    }


def run_forced_download(config: Config, stream_id: str, tmdb: TmdbClient | None = None) -> dict:
    entry = build_force_entry(config, stream_id, tmdb)
    if entry is None:
        return {"ok": False, "error": "flux introuvable dans le catalogue du dimanche"}
    try:
        check_public_ip(config)
    except Exception:
        pass
    tz = ZoneInfo(config.tz)
    stamp = datetime.now(tz).strftime("%Y%m%d-%H%M%S")
    night_date = "force-" + stamp + "-" + str(stream_id)
    log.info("forçage : flux #%s (%s) — %s — début", stream_id, entry.get("title"), entry.get("year"))
    run = run_night_job(config, night_date, entry, None, force_language=True)
    ok = bool(run and run.get("status") == "success")
    log.info("forçage : flux #%s — %s — statut %s", stream_id, entry.get("title"),
             run.get("status") if run else "?")
    return {"ok": ok, "run": run}
