"""Persistance du plan du dimanche (plan + suppleantes) et remplacement."""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from typing import Any

from .db import connect, utc_now


def week_start_for(dt: datetime) -> date:
    return dt.date() - timedelta(days=dt.weekday())


def _entry_row(week_start: str, entry: dict, kind: str, position: int, day_date: str | None,
               created_at: str, pre_exam_json: str) -> tuple:
    return (
        week_start, kind, position, day_date,
        int(entry["tmdb_id"]), entry.get("title"), entry.get("original_title"),
        entry.get("year"), entry.get("release_date"), entry.get("vote_average"),
        entry.get("vote_count"), entry.get("popularity"), entry.get("original_language"),
        1 if entry.get("is_animation") else 0, json.dumps(entry.get("genre_ids") or []),
        entry.get("destination") or "movies",
        str(entry.get("stream_id")), entry.get("stream_name"),
        entry.get("quality_label"), entry.get("quality_class"),
        pre_exam_json, created_at,
    )


def save_plan(state_dir, week_start: date, plan_entries: list[dict], spares: list[dict],
              started_at: str, finished_at: str, status: str, notes: str | None = None) -> int:
    ws = week_start.isoformat()
    now = utc_now()
    conn = connect(state_dir)
    try:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("DELETE FROM plan_entries WHERE week_start=?", (ws,))
        cols = ("week_start,kind,position,day_date,tmdb_id,title,original_title,year,"
                "release_date,vote_average,vote_count,popularity,original_language,is_animation,genre_ids,"
                "destination,stream_id,stream_name,quality_label,quality_class,pre_exam,created_at")
        sql = "INSERT INTO plan_entries(" + cols + ") VALUES (" + ",".join("?" for _ in range(22)) + ")"
        rows = []
        for i, e in enumerate(plan_entries, start=1):
            day = (week_start + timedelta(days=i - 1)).isoformat()
            rows.append(_entry_row(ws, e, "plan", i, day, now, json.dumps(e.get("pre_exam") or {}, ensure_ascii=False)))
        for i, e in enumerate(spares, start=1):
            rows.append(_entry_row(ws, e, "spare", i, None, now, json.dumps(e.get("pre_exam") or {}, ensure_ascii=False)))
        conn.executemany(sql, rows)
        cur = conn.execute(
            "INSERT INTO plan_runs(week_start, started_at, finished_at, status, notes) VALUES(?,?,?,?,?)",
            (ws, started_at, finished_at, status, notes),
        )
        conn.commit()
        return int(cur.lastrowid)
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _row_to_entry(row) -> dict:
    d = dict(row)
    try:
        d["pre_exam"] = json.loads(d.get("pre_exam") or "{}")
    except Exception:
        d["pre_exam"] = {}
    try:
        d["genre_ids"] = json.loads(d.get("genre_ids") or "[]")
    except Exception:
        d["genre_ids"] = []
    d["is_animation"] = bool(d.get("is_animation"))
    return d


def get_plan(state_dir, week_start: date | None = None) -> dict[str, Any]:
    conn = connect(state_dir)
    try:
        if week_start is None:
            row = conn.execute("SELECT MAX(week_start) AS ws FROM plan_entries").fetchone()
            ws = row["ws"] if row and row["ws"] else None
            if not ws:
                row = conn.execute("SELECT MAX(week_start) AS ws FROM plan_runs").fetchone()
                ws = row["ws"] if row and row["ws"] else None
        else:
            ws = week_start.isoformat()
        if not ws:
            return {"week_start": None, "plan": [], "spares": [], "runs": []}
        rows = conn.execute(
            "SELECT * FROM plan_entries WHERE week_start=? ORDER BY kind, position", (ws,)
        ).fetchall()
        runs = conn.execute(
            "SELECT * FROM plan_runs WHERE week_start=? ORDER BY id DESC LIMIT 5", (ws,)
        ).fetchall()
    finally:
        conn.close()
    entries = [_row_to_entry(r) for r in rows]
    return {
        "week_start": ws,
        "plan": [e for e in entries if e["kind"] == "plan"],
        "spares": [e for e in entries if e["kind"] == "spare"],
        "runs": [dict(r) for r in runs],
    }


def replace_with_spare(state_dir, week_start: str, day_date: str, spare_position: int) -> dict:
    conn = connect(state_dir)
    try:
        conn.execute("BEGIN IMMEDIATE")
        plan_row = conn.execute(
            "SELECT * FROM plan_entries WHERE week_start=? AND kind='plan' AND day_date=?",
            (week_start, day_date),
        ).fetchone()
        spare_row = conn.execute(
            "SELECT * FROM plan_entries WHERE week_start=? AND kind='spare' AND position=?",
            (week_start, int(spare_position)),
        ).fetchone()
        if plan_row is None or spare_row is None:
            conn.rollback()
            raise ValueError("plan ou suppleante introuvable")
        plan_pos = plan_row["position"]
        sp_pos = spare_row["position"]
        conn.execute("UPDATE plan_entries SET position=99 WHERE id=?", (plan_row["id"],))
        conn.execute(
            "UPDATE plan_entries SET kind='plan', position=?, day_date=? WHERE id=?",
            (plan_pos, day_date, spare_row["id"]),
        )
        conn.execute(
            "UPDATE plan_entries SET kind='spare', position=?, day_date=NULL WHERE id=?",
            (sp_pos, plan_row["id"]),
        )
        conn.commit()
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass
        raise
    finally:
        conn.close()
    return get_plan(state_dir, date.fromisoformat(week_start))