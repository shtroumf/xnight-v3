"""Lecture de la bibliotheque Plex (sections Movies/Anime, metadonnees, cache SQLite)."""
from __future__ import annotations

import json
import time
from pathlib import Path

import httpx

from .config import mask_url, redact
from .db import connect, utc_now


class PlexLibraryError(RuntimeError):
    pass


class PlexLibraryClient:
    def __init__(self, url: str, token: str, timeout: float = 30.0) -> None:
        self._url = (url or "").rstrip("/")
        self._token = token or ""
        self._timeout = timeout

    def _clean(self, text: str) -> str:
        return mask_url(redact(text, (self._token,)))

    def _get(self, path: str, params: dict | None = None, timeout: float | None = None) -> dict:
        if not self._url or not self._token:
            raise PlexLibraryError("Plex non configure")
        for attempt in range(3):
            try:
                r = httpx.get(self._url + path, params=params or {},
                              headers={"X-Plex-Token": self._token, "Accept": "application/json"},
                              timeout=timeout or self._timeout)
                if r.status_code != 200:
                    raise PlexLibraryError("Plex HTTP " + str(r.status_code))
                return r.json()
            except PlexLibraryError:
                raise
            except Exception as exc:
                if attempt == 2:
                    raise PlexLibraryError("Plex injoignable: " + self._clean(type(exc).__name__)) from exc
                time.sleep(1 + attempt)
        raise PlexLibraryError("Plex injoignable")

    def movie_sections(self, allowed: tuple[str, ...]) -> list[dict]:
        data = self._get("/library/sections")
        dirs = ((data or {}).get("MediaContainer") or {}).get("Directory") or []
        out = []
        for d in dirs:
            if d.get("type") == "movie" and d.get("title") in allowed:
                out.append({"key": str(d.get("key")), "title": d.get("title")})
        return out

    def section_items(self, section_key: str) -> list[dict]:
        data = self._get(f"/library/sections/{section_key}/all", timeout=60)
        return ((data or {}).get("MediaContainer") or {}).get("Metadata") or []

    def item_details(self, rating_key: str, updated_at: str | None = None) -> dict:
        data = self._get(f"/library/metadata/{rating_key}",
                         params={"includeStreams": "1", "includeGuids": "1"}, timeout=45)
        mc = (data or {}).get("MediaContainer") or {}
        meta = mc.get("Metadata") or []
        if meta:
            return meta[0]
        return mc


def norm_language(tag: str | None, name: str | None = None) -> str | None:
    for raw in (tag, name):
        if not raw:
            continue
        v = str(raw).strip().lower()
        if v.startswith("fr"):
            return "fr"
        if v.startswith("en"):
            return "en"
        if v.startswith("ja") or v.startswith("jp"):
            return "ja"
        if v in ("français", "french"):
            return "fr"
        if v in ("english", "anglais"):
            return "en"
        base = v.split("-")[0]
        if len(base) == 2 and base.isalpha():
            return base
    return None


def summarize_item(detail: dict, library: str) -> dict:
    media = (detail.get("Media") or [{}])[0]
    part = (media.get("Part") or [{}])[0]
    streams = part.get("Stream") or []
    audio, subs = [], []
    for s in streams:
        st = s.get("streamType")
        lang = norm_language(s.get("languageTag"), s.get("language"))
        if st == 2:
            audio.append({"index": s.get("index"), "language": lang, "channels": s.get("channels"),
                          "codec": s.get("codec"), "language_tag": s.get("languageTag")})
        elif st == 3:
            subs.append({"index": s.get("index"), "language": lang, "forced": bool(s.get("forced")),
                         "codec": s.get("codec"), "language_tag": s.get("languageTag")})
    tmdb_id = None
    for g in detail.get("Guid") or []:
        gid = str(g.get("id") or "")
        if gid.startswith("tmdb://"):
            try:
                tmdb_id = int(gid.split("://", 1)[1])
            except ValueError:
                pass
    return {
        "rating_key": str(detail.get("ratingKey") or ""), "library": library,
        "title": detail.get("title") or "", "original_title": detail.get("originalTitle") or "",
        "year": int(detail.get("year") or 0) or None, "tmdb_id": tmdb_id,
        "file_path": part.get("file") or "", "container": part.get("container") or media.get("container") or "",
        "width": media.get("width"), "height": media.get("height"),
        "bitrate_kbps": media.get("bitrate"), "video_codec": media.get("videoCodec"),
        "audio": audio, "subtitles": subs, "updated_at": detail.get("updatedAt"),
    }


def video_class(width: int | None, height: int | None) -> int:
    w = int(width or 0); h = int(height or 0)
    if w >= 3800 or h >= 2000:
        return 2160
    if w >= 1900 or h >= 1000:
        return 1080
    if h >= 700 or w >= 1250:
        return 720
    return 480 if (w or h) else 0


def get_cached_details(state_dir, plex: PlexLibraryClient, rating_key: str,
                       updated_at: str | None = None) -> dict | None:
    with connect(state_dir) as conn:
        row = conn.execute("SELECT updated_at, payload_json FROM plex_item_cache WHERE rating_key=?",
                           (str(rating_key),)).fetchone()
    if row is not None and (updated_at is None or row["updated_at"] == updated_at):
        try:
            return json.loads(row["payload_json"])
        except Exception:
            pass
    try:
        detail = plex.item_details(str(rating_key), updated_at)
    except PlexLibraryError:
        if row is not None:
            try:
                return json.loads(row["payload_json"])
            except Exception:
                return None
        return None
    try:
        with connect(state_dir) as conn:
            conn.execute("INSERT INTO plex_item_cache(rating_key, updated_at, payload_json, fetched_at) VALUES(?,?,?,?) "
                         "ON CONFLICT(rating_key) DO UPDATE SET updated_at=excluded.updated_at, payload_json=excluded.payload_json, fetched_at=excluded.fetched_at",
                         (str(rating_key), str(updated_at or detail.get("updatedAt") or ""),
                          json.dumps(detail, ensure_ascii=False), utc_now()))
            conn.commit()
    except Exception:
        pass
    return detail


def resolve_local_path(plex_file: str, library: str, config) -> Path:
    roots = {"Movies": Path(config.plex_movies_dir), "Anime": Path(config.plex_anime_dir)}
    root = roots.get(library, Path(config.plex_movies_dir))
    p = str(plex_file or "").replace("\\", "/")
    marker = "/" + library + "/"
    idx = p.rfind(marker)
    if idx >= 0:
        tail = p[idx + len(marker):]
        cand = root / tail
        if cand.exists():
            return cand
        flat = root / Path(tail).name
        if flat.exists():
            return flat
        return cand
    return root / Path(p).name
