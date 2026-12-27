"""Client Plex : recherche de presence par titre + annee (lecture seule)."""
from __future__ import annotations

from difflib import SequenceMatcher

import httpx

from .catalog_parse import normalize_title
from .config import mask_url, redact


class PlexError(RuntimeError):
    pass


class PlexClient:
    def __init__(self, url: str, token: str, timeout: float = 15.0) -> None:
        self._url = (url or "").rstrip("/")
        self._token = token or ""
        self._timeout = timeout

    def _clean(self, text: str) -> str:
        return mask_url(redact(text, (self._token,)))

    def search(self, query: str, limit: int = 10) -> list[dict]:
        if not self._url or not self._token:
            raise PlexError("Plex non configure (PLEX_URL ou PLEX_TOKEN manquant)")
        try:
            r = httpx.get(
                f"{self._url}/search",
                params={"query": query},
                headers={"X-Plex-Token": self._token, "Accept": "application/json"},
                timeout=self._timeout,
            )
        except Exception as exc:
            raise PlexError("Plex injoignable: " + self._clean(type(exc).__name__)) from exc
        if r.status_code != 200:
            raise PlexError("Plex HTTP " + str(r.status_code))
        data = r.json()
        mc = data.get("MediaContainer", {}) if isinstance(data, dict) else {}
        metas = mc.get("Metadata") or []
        if not metas:
            for hub in mc.get("Hub") or []:
                metas.extend(hub.get("Metadata") or [])
        return metas[: limit * 3]

    def find_movie(self, title: str, year: int, original_title: str | None = None) -> dict | None:
        queries = [q for q in (title, original_title) if q]
        accepted = {normalize_title(title), normalize_title(original_title or "")}
        accepted.discard("")
        for q in queries:
            try:
                results = self.search(q)
            except PlexError:
                results = []
            for it in results:
                if it.get("type") != "movie":
                    continue
                try:
                    ry = int(it.get("year"))
                except (TypeError, ValueError):
                    continue
                if abs(ry - int(year)) > 1:
                    continue
                rt = normalize_title(str(it.get("title") or ""))
                if not rt:
                    continue
                if rt in accepted or max(SequenceMatcher(None, rt, a).ratio() for a in accepted) >= 0.92:
                    return {
                        "rating_key": it.get("ratingKey"),
                        "title": it.get("title"),
                        "year": ry,
                        "library": it.get("librarySectionTitle"),
                        "guid": it.get("guid"),
                    }
        return None
