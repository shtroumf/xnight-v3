"""Persistance de l'inspection Plex, des actions de reparation et des renommages."""
from __future__ import annotations

import json
import unicodedata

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


def get_repair_summary(state_dir) -> dict:
    """Resume leger pour /api/state (sans envoyer les lignes, trop volumineuses)."""
    with connect(state_dir) as conn:
        run = conn.execute("SELECT * FROM repair_runs ORDER BY id DESC LIMIT 1").fetchone()
        counts_rows = conn.execute("SELECT status, COUNT(*) AS n FROM repair_lines GROUP BY status").fetchall()
        agg = conn.execute(
            "SELECT COUNT(*) AS n, MAX(result_at) AS max_result_at, "
            "COALESCE(SUM(LENGTH(COALESCE(result_message,''))),0) AS msg_len, "
            "COALESCE(SUM(CASE WHEN result_status='running' THEN 1 ELSE 0 END),0) AS n_running, "
            "COALESCE(SUM(CASE WHEN result_status='success' THEN 1 ELSE 0 END),0) AS n_success, "
            "COALESCE(SUM(CASE WHEN result_status='failed' THEN 1 ELSE 0 END),0) AS n_failed "
            "FROM repair_lines"
        ).fetchone()
    run_d = dict(run) if run else None
    total = int(agg["n"] or 0)
    stamp_parts = [
        run_d.get("id") if run_d else None,
        run_d.get("status") if run_d else None,
        total,
        agg["max_result_at"],
        agg["msg_len"],
        agg["n_running"],
        agg["n_success"],
        agg["n_failed"],
    ]
    return {"run": run_d, "counts": {r["status"]: r["n"] for r in counts_rows},
            "total_lines": total, "lines_stamp": "|".join(str(x) for x in stamp_parts)}


def _norm_text(value) -> str:
    text = unicodedata.normalize("NFD", str(value or ""))
    return "".join(c for c in text if unicodedata.category(c) != "Mn").lower()


def _int_or_none(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _video_class(width, height) -> int:
    w = _int_or_none(width) or 0
    h = _int_or_none(height) or 0
    if w >= 3800 or h >= 2000:
        return 2160
    if w >= 1900 or h >= 1000:
        return 1080
    if h >= 700 or w >= 1250:
        return 720
    return 480 if (w or h) else 0


def _line_title(ln: dict) -> str:
    return ln.get("plex_title") or ln.get("original_title") or ""


def _line_reasons(ln: dict) -> list[dict]:
    return list(ln.get("cases") or []) + list(ln.get("signals") or [])


def _line_reason_text(ln: dict) -> str:
    return " · ".join(str(c.get("label") or "") for c in _line_reasons(ln))


def _line_max_channels(ln: dict) -> int:
    return max((_int_or_none(a.get("channels")) or 0 for a in (ln.get("audio") or [])), default=0)


_REPAIR_STATUS_RANK = {"améliorable": 0, "signalé": 1, "non traité": 2}


def query_repair_lines(lines: list[dict], *, q: str = "", status: str = "", reason: str = "",
                       resolution: str = "", library: str = "", result: str = "",
                       year_min: int | None = None, year_max: int | None = None,
                       audio_min: int | None = None, channels_min: int | None = None,
                       subs_min: int | None = None, sort: str = "status",
                       direction: str = "asc", offset: int = 0, limit: int = 50) -> dict:
    """Filtre, trie et pagine les lignes d'inspection (tout le jeu, pas seulement 200)."""
    qn = _norm_text(q)
    filtered: list[dict] = []
    for ln in lines:
        if qn:
            haystack = _norm_text(" ".join(str(x or "") for x in (
                ln.get("plex_title"), ln.get("original_title"), ln.get("local_path"), ln.get("file_path"))))
            if qn not in haystack:
                continue
        if status and ln.get("status") != status:
            continue
        if reason and not any(c.get("key") == reason for c in _line_reasons(ln)):
            continue
        if resolution != "" and str(_video_class(ln.get("width"), ln.get("height"))) != str(resolution):
            continue
        if library and ln.get("library") != library:
            continue
        result_status = ln.get("result_status") or ""
        if result == "none":
            if result_status:
                continue
        elif result and result_status != result:
            continue
        year = _int_or_none(ln.get("year")) or 0
        if year_min is not None or year_max is not None:
            if not year:
                continue
            if year_min is not None and year < year_min:
                continue
            if year_max is not None and year > year_max:
                continue
        if audio_min is not None and len(ln.get("audio") or []) < audio_min:
            continue
        if channels_min is not None and _line_max_channels(ln) < channels_min:
            continue
        if subs_min is not None and len(ln.get("subtitles") or []) < subs_min:
            continue
        filtered.append(ln)

    # Tri secondaire stable (titre, annee recente, rating_key), puis tri primaire.
    filtered.sort(key=lambda ln: (_norm_text(_line_title(ln)), -(_int_or_none(ln.get("year")) or 0),
                                  str(ln.get("rating_key") or "")))

    def primary(ln: dict):
        if sort == "title":
            return _norm_text(_line_title(ln))
        if sort == "year":
            return _int_or_none(ln.get("year")) or 0
        if sort == "library":
            return _norm_text(ln.get("library") or "")
        if sort == "status":
            return _REPAIR_STATUS_RANK.get(ln.get("status") or "", 9)
        if sort == "reason":
            return _norm_text(_line_reason_text(ln))
        if sort == "resolution":
            return _video_class(ln.get("width"), ln.get("height"))
        if sort == "bitrate":
            return _int_or_none(ln.get("bitrate_kbps")) or 0
        if sort == "audio":
            return len(ln.get("audio") or [])
        if sort == "channels":
            return _line_max_channels(ln)
        if sort == "subs":
            return len(ln.get("subtitles") or [])
        if sort == "result":
            return _norm_text(ln.get("result_status") or "")
        return 0

    filtered.sort(key=primary, reverse=(str(direction).lower() == "desc"))
    try:
        offset = max(0, int(offset))
    except (TypeError, ValueError):
        offset = 0
    try:
        limit = max(1, min(int(limit), 500))
    except (TypeError, ValueError):
        limit = 50
    return {"lines": filtered[offset:offset + limit], "total": len(filtered),
            "all_total": len(lines), "offset": offset, "limit": limit,
            "sort": sort, "dir": "desc" if str(direction).lower() == "desc" else "asc"}


def enqueue_repair_action(state_dir, rating_key: str, gesture: str, title: str | None,
                          year: int | None, library: str | None) -> int:
    with connect(state_dir) as conn:
        cur = conn.execute(
            "INSERT INTO repair_queue(rating_key, gesture, title, year, library, status, created_at) "
            "VALUES(?,?,?,?,?,'pending',?)",
            (str(rating_key), str(gesture), title, year, library, utc_now()),
        )
        conn.commit()
        return int(cur.lastrowid)


def find_active_repair_queue_item(state_dir, rating_key: str, gesture: str) -> dict | None:
    with connect(state_dir) as conn:
        row = conn.execute(
            "SELECT * FROM repair_queue WHERE rating_key=? AND gesture=? "
            "AND status IN ('pending','running') ORDER BY id LIMIT 1",
            (str(rating_key), str(gesture)),
        ).fetchone()
    return dict(row) if row else None


def get_repair_queue(state_dir, history_limit: int = 15) -> dict:
    with connect(state_dir) as conn:
        pending = [dict(r) for r in conn.execute(
            "SELECT * FROM repair_queue WHERE status='pending' ORDER BY id").fetchall()]
        running = [dict(r) for r in conn.execute(
            "SELECT * FROM repair_queue WHERE status='running' ORDER BY id").fetchall()]
        recent = [dict(r) for r in conn.execute(
            "SELECT * FROM repair_queue WHERE status IN ('success','failed','cancelled') "
            "ORDER BY COALESCE(finished_at, created_at) DESC, id DESC LIMIT ?",
            (int(history_limit),)).fetchall()]
        counts = {r["status"]: r["n"] for r in conn.execute(
            "SELECT status, COUNT(*) AS n FROM repair_queue GROUP BY status").fetchall()}
    return {"running": running, "pending": pending, "recent": recent, "counts": counts}


def claim_next_repair_queue_item(state_dir) -> dict | None:
    with connect(state_dir) as conn:
        row = conn.execute(
            "SELECT * FROM repair_queue WHERE status='pending' ORDER BY id LIMIT 1").fetchone()
        if not row:
            return None
        now = utc_now()
        conn.execute(
            "UPDATE repair_queue SET status='running', started_at=?, message='En cours…' WHERE id=?",
            (now, row["id"]),
        )
        conn.commit()
        item = dict(row)
        item["status"] = "running"
        item["started_at"] = now
        item["message"] = "En cours…"
        return item


def finish_repair_queue_item(state_dir, item_id: int, status: str, message: str | None,
                             delme_path: str | None = None) -> None:
    with connect(state_dir) as conn:
        conn.execute(
            "UPDATE repair_queue SET status=?, message=?, delme_path=?, finished_at=? WHERE id=?",
            (status, message, delme_path, utc_now(), int(item_id)),
        )
        conn.commit()


def recover_repair_queue(state_dir) -> int:
    with connect(state_dir) as conn:
        cur = conn.execute(
            "UPDATE repair_queue SET status='pending', started_at=NULL, message=NULL "
            "WHERE status='running'")
        conn.commit()
        return int(cur.rowcount or 0)


def remove_repair_queue_item(state_dir, item_id: int) -> tuple[bool, str]:
    with connect(state_dir) as conn:
        row = conn.execute("SELECT status FROM repair_queue WHERE id=?", (int(item_id),)).fetchone()
        if not row:
            return False, "action introuvable"
        if row["status"] == "running":
            return False, "action en cours : impossible de la retirer"
        conn.execute("DELETE FROM repair_queue WHERE id=?", (int(item_id),))
        conn.commit()
        return True, "retirée"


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
        rows = conn.execute(
            "SELECT * FROM rename_proposals ORDER BY CASE status WHEN 'proposed' THEN 0 "
            "WHEN 'failed' THEN 1 ELSE 2 END, library, old_name").fetchall()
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