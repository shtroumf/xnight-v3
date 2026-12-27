"""Persistance de l'inspection Plex, des actions de reparation et des renommages."""
from __future__ import annotations

import json

from .db import connect, utc_now


def start_repair_run(state_dir) -> int:
    with connect(state_dir) as conn:
        cur = conn.execute("INSERT INTO repair_runs(started_at, status) VALUES(?, 'running')", (utc_now(),))
        conn.commit()
        return int(cur.lastrowid)


def finish_repair_run(state_dir, run_id: int, status: str, notes: str | None,
                      total_items: int, matched_items: int, line_count: int) -> None:
    with connect(state_dir) as conn:
        conn.execute(
            "UPDATE repair_runs SET finished_at=?, status=?, notes=?, total_items=?, matched_items=?, line_count=? WHERE id=?",
            (utc_now(), status, notes, total_items, matched_items, line_count, run_id),
        )
        conn.commit()


def save_repair_lines(state_dir, lines: list[dict]) -> None:
    rows = []
    now = utc_now()
    for ln in lines:
        rows.append((
            str(ln["rating_key"]), now, ln.get("library"), ln.get("plex_title"),
            ln.get("original_title"), ln.get("year"), ln.get("tmdb_id"), ln.get("file_path"),
            ln.get("local_path"), ln.get("container"), ln.get("width"), ln.get("height"),
            ln.get("bitrate_kbps"), ln.get("video_codec"),
            json.dumps(ln.get("audio") or [], ensure_ascii=False),
            json.dumps(ln.get("subtitles") or [], ensure_ascii=False),
            json.dumps(ln.get("panel_match") or {}, ensure_ascii=False),
            ln.get("status") or "améliorable",
            json.dumps(ln.get("cases") or [], ensure_ascii=False),
            json.dumps(ln.get("signals") or [], ensure_ascii=False),
            json.dumps(ln.get("actions") or [], ensure_ascii=False),
        ))
    cols = ("rating_key,inspected_at,library,plex_title,original_title,year,tmdb_id,file_path,"
            "local_path,container,width,height,bitrate_kbps,video_codec,audio_json,subtitle_json,"
            "panel_match_json,status,cases_json,signals_json,actions_json")
    sql = "INSERT INTO repair_lines(" + cols + ") VALUES(" + ",".join("?" for _ in range(21)) + ")"
    with connect(state_dir) as conn:
        conn.execute("DELETE FROM repair_lines")
        if rows:
            conn.executemany(sql, rows)
        conn.commit()


def _parse_line(row) -> dict:
    d = dict(row)
    for col, key, default in (("audio_json", "audio", []), ("subtitle_json", "subtitles", []),
                              ("panel_match_json", "panel_match", {}), ("cases_json", "cases", []),
                              ("signals_json", "signals", []), ("actions_json", "actions", []),
                              ("result_json", "result", None)):
        try:
            d[key] = json.loads(d.get(col) or ("null" if default is None else json.dumps(default)))
        except Exception:
            d[key] = default
    return d


def get_repair_line(state_dir, rating_key: str) -> dict | None:
    with connect(state_dir) as conn:
        row = conn.execute("SELECT * FROM repair_lines WHERE rating_key=?", (str(rating_key),)).fetchone()
    return _parse_line(row) if row else None


def update_repair_line_result(state_dir, rating_key: str, status: str, message: str, result: dict | None = None) -> None:
    with connect(state_dir) as conn:
        conn.execute(
            "UPDATE repair_lines SET result_status=?, result_message=?, result_at=?, result_json=? WHERE rating_key=?",
            (status, message, utc_now(), json.dumps(result or {}, ensure_ascii=False), str(rating_key)),
        )
        conn.commit()


def get_repair_state(state_dir, limit: int | None = None) -> dict:
    with connect(state_dir) as conn:
        run = conn.execute("SELECT * FROM repair_runs ORDER BY id DESC LIMIT 1").fetchone()
        counts_rows = conn.execute("SELECT status, COUNT(*) AS n FROM repair_lines GROUP BY status").fetchall()
        sql = "SELECT * FROM repair_lines ORDER BY CASE status WHEN 'améliorable' THEN 0 ELSE 1 END, library, plex_title"
        params: list = []
        if limit is not None:
            sql += " LIMIT ?"
            params.append(int(limit))
        rows = conn.execute(sql, params).fetchall()
    counts = {r["status"]: r["n"] for r in counts_rows}
    return {"run": dict(run) if run else None, "lines": [_parse_line(r) for r in rows],
            "counts": counts, "total_lines": sum(counts.values())}


def replace_rename_proposals(state_dir, proposals: list[dict]) -> None:
    now = utc_now()
    with connect(state_dir) as conn:
        conn.execute("DELETE FROM rename_proposals")
        for p in proposals:
            conn.execute(
                "INSERT OR REPLACE INTO rename_proposals(rating_key, library, old_path, new_path, old_name, new_name, original_title, year, tmdb_id, status, message, created_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,'proposed',?,?)",
                (str(p["rating_key"]), p.get("library"), p.get("old_path"), p.get("new_path"),
                 p.get("old_name"), p.get("new_name"), p.get("original_title"), p.get("year"),
                 p.get("tmdb_id"), p.get("message"), now),
            )
        conn.commit()


def get_rename_proposals(state_dir) -> list[dict]:
    with connect(state_dir) as conn:
        rows = conn.execute("SELECT * FROM rename_proposals ORDER BY status, library, old_name").fetchall()
    return [dict(r) for r in rows]


def update_rename_proposal(state_dir, rating_key: str, status: str, message: str | None = None,
                           new_path: str | None = None, old_path: str | None = None) -> None:
    with connect(state_dir) as conn:
        fields = {"status": status, "message": message}
        if new_path is not None:
            fields["new_path"] = new_path
        if old_path is not None:
            fields["old_path"] = old_path
        if status in ("applied", "failed"):
            fields["applied_at"] = utc_now()
        sets = ",".join(k + "=?" for k in fields)
        conn.execute("UPDATE rename_proposals SET " + sets + " WHERE rating_key=?",
                     list(fields.values()) + [str(rating_key)])
        conn.commit()