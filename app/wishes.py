"""Souhaits : demande prioritaire pour le plan du dimanche suivant."""
from __future__ import annotations

import json
import logging

from .db import connect, utc_now

log = logging.getLogger(__name__)


def _row(row) -> dict:
    d = dict(row)
    try:
        d["genre_ids"] = json.loads(d.get("genre_ids") or "[]")
    except Exception:
        d["genre_ids"] = []
    return d


def list_wishes(state_dir, statuses: tuple[str, ...] | None = None) -> list[dict]:
    with connect(state_dir) as conn:
        if statuses:
            ph = ",".join("?" * len(statuses))
            rows = conn.execute("SELECT * FROM wishes WHERE status IN (" + ph + ") ORDER BY created_at, id", statuses).fetchall()
        else:
            rows = conn.execute("SELECT * FROM wishes ORDER BY CASE status WHEN 'active' THEN 0 ELSE 1 END, created_at, id").fetchall()
    return [_row(r) for r in rows]


def active_wishes(state_dir) -> list[dict]:
    return list_wishes(state_dir, ("active",))


def get_wish(state_dir, wish_id: int) -> dict | None:
    with connect(state_dir) as conn:
        r = conn.execute("SELECT * FROM wishes WHERE id=?", (int(wish_id),)).fetchone()
    return _row(r) if r else None


def add_wish(state_dir, movie: dict) -> dict:
    now = utc_now()
    try:
        year = int(str(movie.get("release_date") or "")[:4]) or None
    except ValueError:
        year = None
    tmdb_id = int(movie["id"])
    with connect(state_dir) as conn:
        existing = conn.execute("SELECT * FROM wishes WHERE tmdb_id=?", (tmdb_id,)).fetchone()
        if existing:
            return {"ok": False, "error": "Ce film est déjà dans tes souhaits (" + str(existing["status"]) + ")."}
        cur = conn.execute(
            "INSERT INTO wishes(tmdb_id, title, original_title, year, release_date, vote_average, vote_count, popularity, original_language, genre_ids, status, created_at, updated_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,'active',?,?)",
            (tmdb_id, movie.get("title"), movie.get("original_title"), year, movie.get("release_date"),
             movie.get("vote_average"), movie.get("vote_count"), movie.get("popularity"),
             movie.get("original_language"), json.dumps(movie.get("genre_ids") or []), now, now),
        )
        conn.commit()
        wish_id = int(cur.lastrowid)
    log.info("souhait ajouté : %s (%s) — TMDB %s", movie.get("title"), year, tmdb_id)
    return {"ok": True, "wish": get_wish(state_dir, wish_id)}


def update_wish(state_dir, wish_id: int, **fields) -> None:
    allowed = {"status", "last_reason", "last_evaluated_at", "placed_week", "placed_date"}
    fields = {k: v for k, v in fields.items() if k in allowed}
    if not fields:
        return
    fields["updated_at"] = utc_now()
    sets = ",".join(k + "=?" for k in fields)
    with connect(state_dir) as conn:
        conn.execute("UPDATE wishes SET " + sets + " WHERE id=?", list(fields.values()) + [int(wish_id)])
        conn.commit()


def cancel_wish(state_dir, wish_id: int) -> dict:
    wish = get_wish(state_dir, wish_id)
    if not wish:
        return {"ok": False, "error": "souhait introuvable"}
    if wish["status"] != "active":
        return {"ok": False, "error": "seul un souhait actif peut être annulé (statut actuel : " + wish["status"] + ")"}
    update_wish(state_dir, wish_id, status="cancelled", last_reason="Annulé par l'utilisateur le " + utc_now()[:10])
    log.info("souhait annulé : %s (%s)", wish.get("title"), wish.get("year"))
    return {"ok": True}


def wish_to_plan_entry(wish: dict, tmdb_item: dict, pre_exam: dict) -> dict:
    """Construit l'entree de plan (meme forme qu'une entree plan_job)."""
    year = wish.get("year")
    genres = wish.get("genre_ids") or tmdb_item.get("genre_ids") or []
    is_anim = 16 in genres
    return {
        "tmdb_id": int(wish["tmdb_id"]), "title": wish.get("title") or tmdb_item.get("title"),
        "original_title": wish.get("original_title") or tmdb_item.get("original_title"),
        "year": year, "release_date": wish.get("release_date"),
        "vote_average": wish.get("vote_average"), "vote_count": wish.get("vote_count"),
        "popularity": wish.get("popularity"), "original_language": wish.get("original_language"),
        "is_animation": is_anim, "genre_ids": genres,
        "destination": "anime" if is_anim else "movies",
        "stream_id": pre_exam.get("stream_id"), "stream_name": pre_exam.get("stream_name"),
        "quality_label": pre_exam.get("declared_quality"),
        "quality_class": "FHD" if str(pre_exam.get("declared_quality")) in ("FHD", "4K") else "HD",
        "pre_exam": pre_exam, "wish_id": wish["id"], "source": "souhait",
    }