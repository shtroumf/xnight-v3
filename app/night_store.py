"""Persistance des nuits (reprise apres panne, historique, raisons d'echec)."""
from __future__ import annotations

import json

from .db import connect, utc_now

_COLUMNS = ("night_date", "week_start", "entry_id", "tmdb_id", "title", "original_title",
            "year", "stream_id", "status", "step", "started_at", "updated_at", "finished_at",
            "reason", "published_path", "delme_path", "work_json")


def _row(row) -> dict | None:
    if row is None:
        return None
    d = dict(row)
    try:
        d["work"] = json.loads(d.get("work_json") or "{}")
    except Exception:
        d["work"] = {}
    return d


def get_night_run(state_dir, night_date: str) -> dict | None:
    with connect(state_dir) as conn:
        r = conn.execute("SELECT * FROM night_runs WHERE night_date=?", (night_date,)).fetchone()
    return _row(r)


def latest_in_progress(state_dir) -> dict | None:
    with connect(state_dir) as conn:
        r = conn.execute("SELECT * FROM night_runs WHERE status='in_progress' ORDER BY id DESC LIMIT 1").fetchone()
    return _row(r)


def get_active_run(state_dir) -> dict | None:
    """Dernière nuit (ou forçage) en cours, pour l'indicateur d'étapes en temps réel."""
    return latest_in_progress(state_dir)


def create_night_run(state_dir, night_date: str, entry: dict | None, week_start: str | None,
                     status: str = "in_progress", step: str = "debut", reason: str | None = None) -> dict:
    now = utc_now()
    e = entry or {}
    cols = ["night_date", "week_start", "entry_id", "tmdb_id", "title", "original_title",
            "year", "stream_id", "status", "step", "started_at", "updated_at", "reason", "work_json"]
    vals = [night_date, week_start, e.get("id"), e.get("tmdb_id"), e.get("title"),
            e.get("original_title"), e.get("year"), e.get("stream_id"), status, step, now, now,
            reason, "{}"]
    sql = "INSERT OR IGNORE INTO night_runs(" + ",".join(cols) + ") VALUES(" + ",".join("?" for _ in cols) + ")"
    with connect(state_dir) as conn:
        conn.execute(sql, vals)
        conn.commit()
    return get_night_run(state_dir, night_date)


def update_night_run(state_dir, night_date: str, **fields) -> None:
    fields = dict(fields)
    work = fields.pop("work", None)
    if work is not None:
        fields["work_json"] = json.dumps(work, ensure_ascii=False)
    fields["updated_at"] = utc_now()
    if fields.get("status") in ("success", "failed", "already_present", "empty"):
        fields.setdefault("finished_at", utc_now())
    for k in fields:
        if k not in _COLUMNS:
            raise ValueError("colonne inconnue : " + k)
    sets = ",".join(k + "=?" for k in fields)
    vals = list(fields.values()) + [night_date]
    with connect(state_dir) as conn:
        conn.execute("UPDATE night_runs SET " + sets + " WHERE night_date=?", vals)
        conn.commit()


def list_recent_nights(state_dir, limit: int = 14) -> list[dict]:
    with connect(state_dir) as conn:
        rows = conn.execute(
            "SELECT night_date, week_start, tmdb_id, title, original_title, year, stream_id, "
            "status, step, started_at, finished_at, reason, published_path, delme_path "
            "FROM night_runs WHERE night_date NOT LIKE 'force-%' ORDER BY night_date DESC LIMIT ?", (int(limit),)
        ).fetchall()
    return [dict(r) for r in rows]


def list_recent_forced(state_dir, limit: int = 5) -> list[dict]:
    with connect(state_dir) as conn:
        rows = conn.execute(
            "SELECT night_date, title, original_title, year, stream_id, status, step, started_at, "
            "finished_at, reason, published_path, delme_path FROM night_runs "
            "WHERE night_date LIKE 'force-%' ORDER BY id DESC LIMIT ?", (int(limit),)
        ).fetchall()
    return [dict(r) for r in rows]
