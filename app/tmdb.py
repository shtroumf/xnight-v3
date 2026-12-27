"""Client TMDB (notes, votes, popularite, genres, annee) avec cache SQLite."""
from __future__ import annotations

import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from difflib import SequenceMatcher

import httpx

from .catalog_parse import normalize_title
from .config import redact
from .db import connect, utc_now

API_BASE = "https://api.themoviedb.org/3"
FIELDS = ("id", "title", "original_title", "release_date", "vote_average",
          "vote_count", "popularity", "genre_ids", "original_language",
          "poster_path", "overview")


class TmdbError(RuntimeError):
    pass


class TmdbClient:
    def __init__(self, api_key: str, state_dir, min_interval: float = 0.045,
                 workers: int = 8, timeout: float = 20.0) -> None:
        self._key = api_key or ""
        self._state_dir = state_dir
        self._min_interval = min_interval
        self._workers = workers
        self._timeout = timeout
        self._lock = threading.Lock()
        self._last_call = 0.0

    def _clean(self, text: str) -> str:
        return redact(text, (self._key,))

    def _cache_get(self, key: str):
        with connect(self._state_dir) as conn:
            row = conn.execute("SELECT payload FROM tmdb_cache WHERE cache_key=?", (key,)).fetchone()
        if row is None:
            return None
        try:
            return json.loads(row["payload"])
        except Exception:
            return None

    def _cache_put(self, key: str, results: list) -> None:
        with connect(self._state_dir) as conn:
            conn.execute(
                "INSERT INTO tmdb_cache(cache_key, fetched_at, payload) VALUES(?,?,?) "
                "ON CONFLICT(cache_key) DO UPDATE SET fetched_at=excluded.fetched_at, payload=excluded.payload",
                (key, utc_now(), json.dumps(results, ensure_ascii=False)),
            )
            conn.commit()

    def _rate_wait(self) -> None:
        with self._lock:
            now = time.monotonic()
            wait = self._min_interval - (now - self._last_call)
            if wait > 0:
                time.sleep(wait)
            self._last_call = time.monotonic()

    def search_movie(self, query: str, year: int | None = None) -> list[dict]:
        # v2 : les anciennes entrees de cache peuvent dater d'avant poster_path/overview.
        key = "v2|" + normalize_title(query) + "|" + (str(year) if year else "")
        cached = self._cache_get(key)
        if cached is not None and all(("poster_path" in it and "overview" in it) for it in cached):
            return cached
        params = {"api_key": self._key, "query": query, "language": "fr-FR", "include_adult": "false"}
        if year:
            params["year"] = str(year)
        results = []
        for attempt in range(4):
            self._rate_wait()
            try:
                r = httpx.get(API_BASE + "/search/movie", params=params, timeout=self._timeout)
            except Exception as exc:
                if attempt == 3:
                    raise TmdbError("TMDB injoignable: " + type(exc).__name__)
                time.sleep(1 + attempt)
                continue
            if r.status_code == 429:
                time.sleep(2 + attempt * 2)
                continue
            if r.status_code != 200:
                raise TmdbError("TMDB HTTP " + str(r.status_code))
            data = r.json()
            for item in data.get("results", []):
                results.append({k: item.get(k) for k in FIELDS})
            break
        self._cache_put(key, results)
        return results

    def movie_details(self, tmdb_id: int, language: str = "en-US") -> dict | None:
        key = "v2:details:" + str(int(tmdb_id)) + ":" + language
        cached = self._cache_get(key)
        if cached is not None:
            return cached or None
        params = {"api_key": self._key, "language": language}
        for attempt in range(4):
            self._rate_wait()
            try:
                r = httpx.get(f"{API_BASE}/movie/{int(tmdb_id)}", params=params, timeout=self._timeout)
            except Exception:
                if attempt == 3:
                    return None
                time.sleep(1 + attempt)
                continue
            if r.status_code == 429:
                time.sleep(2 + attempt * 2)
                continue
            if r.status_code != 200:
                self._cache_put(key, {})
                return None
            data = r.json() or {}
            item = {k: data.get(k) for k in ("id", "title", "original_title", "release_date",
                                             "vote_average", "vote_count", "popularity",
                                             "original_language", "genre_ids", "poster_path", "overview")}
            self._cache_put(key, item)
            return item
        return None

    def lookup(self, title: str, year: int) -> dict | None:
        res = self.search_movie(title, year)
        m = match_tmdb(title, year, res)
        if m is not None:
            return m
        res2 = self.search_movie(title, None)
        return match_tmdb(title, year, res2)

    def lookup_many(self, items: list[tuple[str, int]], progress=None) -> dict[tuple[str, int], dict | None]:
        """items = [(titre, annee)]. Retourne le match (ou None) par cle (norm_title, annee)."""
        out: dict[tuple[str, int], dict | None] = {}
        total = len(items)
        done = 0
        with ThreadPoolExecutor(max_workers=self._workers) as pool:
            futures = {pool.submit(self.lookup, t, y): (normalize_title(t), y) for t, y in items}
            for fut in as_completed(futures):
                key = futures[fut]
                try:
                    out[key] = fut.result()
                except Exception:
                    out[key] = None
                done += 1
                if progress is not None and (done % 25 == 0 or done == total):
                    progress(done, total)
        return out


def match_tmdb(title: str, year: int, results: list[dict]) -> dict | None:
    nt = normalize_title(title)
    best = None
    best_score = -1.0
    for item in results or []:
        rel = str(item.get("release_date") or "")
        try:
            ry = int(rel[:4])
        except ValueError:
            ry = None
        if ry is None or abs(ry - year) > 1:
            continue
        names = [normalize_title(str(item.get(k) or "")) for k in ("title", "original_title")]
        sim = max((SequenceMatcher(None, nt, n).ratio() for n in names if n), default=0.0)
        if sim < 0.90:
            continue
        score = sim + (1.0 if ry == year else 0.0) + min(0.2, (item.get("vote_count") or 0) / 50000.0)
        if score > best_score:
            best_score = score
            best = dict(item)
    if best is not None:
        best["_match_score"] = round(best_score, 4)
    return best
