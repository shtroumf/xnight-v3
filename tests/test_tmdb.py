from pathlib import Path

from app.db import connect, init_db
from app.tmdb import TmdbClient


class Resp:
    status_code = 200

    def __init__(self, data):
        self._data = data

    def json(self):
        return self._data


def test_search_cache_version_ignores_old_entries_and_keeps_poster_overview(tmp_path: Path, monkeypatch):
    state = tmp_path / "state"; init_db(state)
    # ancienne entree de cache (sans poster_path/overview)
    with connect(state) as conn:
        conn.execute("INSERT INTO tmdb_cache(cache_key, fetched_at, payload) VALUES(?,?,?)",
                     ("aigle de fer|", "2026-01-01", '[{"id": 11037, "title": "Aigle de fer"}]'))
        conn.commit()
    calls = []

    def fake_get(url, params=None, timeout=None):
        calls.append(dict(params or {}))
        if "/search/movie" in url:
            return Resp({"results": [{"id": 11037, "title": "Aigle de fer", "original_title": "Iron Eagle",
                                      "release_date": "1986-01-17", "vote_average": 5.5, "vote_count": 100,
                                      "popularity": 5.0, "genre_ids": [28], "original_language": "en",
                                      "poster_path": "/p.jpg", "overview": "Un film."}]})
        return Resp({"id": 11037, "title": "Aigle de fer", "original_title": "Iron Eagle",
                     "release_date": "1986-01-17", "poster_path": "/p.jpg", "overview": "Un film."})

    monkeypatch.setattr("app.tmdb.httpx.get", fake_get)
    client = TmdbClient("key", state, min_interval=0, workers=1)
    res = client.search_movie("aigle de fer", None)
    assert res[0]["poster_path"] == "/p.jpg" and res[0]["overview"] == "Un film."
    assert len(calls) == 1
    # deuxieme appel : cache v2 utilise, pas de nouvel appel reseau
    res2 = client.search_movie("aigle de fer", None)
    assert res2[0]["overview"] == "Un film." and len(calls) == 1
    detail = client.movie_details(11037, "fr-FR")
    assert detail["poster_path"] == "/p.jpg" and len(calls) == 2