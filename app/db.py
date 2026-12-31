"""État durable SQLite (écriture tout ou rien, reprise après redémarrage)."""
from __future__ import annotations

import logging
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .architecture import MODULE_BY_ID, MODULE_IDS, VALID_STATUSES

log = logging.getLogger(__name__)

SCHEMA_VERSION = 8

_SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS modules (
    id TEXT PRIMARY KEY,
    label TEXT NOT NULL,
    group_name TEXT NOT NULL,
    sort_order INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'idle',
    activity TEXT,
    progress REAL,
    error_detail TEXT,
    started_at TEXT,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS ip_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    old_ip TEXT,
    new_ip TEXT NOT NULL,
    detected_at TEXT NOT NULL,
    acknowledged_at TEXT
);

CREATE TABLE IF NOT EXISTS catalog_meta (
    key TEXT PRIMARY KEY,
    value TEXT
);

CREATE TABLE IF NOT EXISTS catalog_categories (
    category_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    is_french INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS catalog_streams (
    stream_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    category_id TEXT,
    category_name TEXT,
    is_french INTEGER NOT NULL DEFAULT 0,
    parsed_title TEXT,
    parsed_year INTEGER,
    norm_title TEXT,
    quality_hint TEXT,
    quality_rank INTEGER,
    language_hint TEXT,
    tags TEXT,
    ext TEXT,
    rating REAL,
    added INTEGER,
    stream_type TEXT,
    is_cam_ts INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_catalog_streams_film
    ON catalog_streams(norm_title, parsed_year);
CREATE INDEX IF NOT EXISTS idx_catalog_streams_french
    ON catalog_streams(is_french);

CREATE TABLE IF NOT EXISTS tmdb_cache (
    cache_key TEXT PRIMARY KEY,
    fetched_at TEXT NOT NULL,
    payload TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS plan_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    week_start TEXT NOT NULL,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    status TEXT NOT NULL,
    notes TEXT
);

CREATE TABLE IF NOT EXISTS plan_entries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    week_start TEXT NOT NULL,
    kind TEXT NOT NULL CHECK(kind IN ('plan', 'spare')),
    position INTEGER NOT NULL,
    day_date TEXT,
    tmdb_id INTEGER NOT NULL,
    title TEXT,
    original_title TEXT,
    year INTEGER,
    release_date TEXT,
    vote_average REAL,
    vote_count INTEGER,
    popularity REAL,
    original_language TEXT,
    is_animation INTEGER NOT NULL DEFAULT 0,
    genre_ids TEXT,
    destination TEXT NOT NULL,
    stream_id TEXT NOT NULL,
    stream_name TEXT,
    quality_label TEXT,
    quality_class TEXT,
    pre_exam TEXT,
    created_at TEXT NOT NULL,
    UNIQUE(week_start, kind, position)
);
CREATE INDEX IF NOT EXISTS idx_plan_entries_week ON plan_entries(week_start);

CREATE TABLE IF NOT EXISTS plan_rejects (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    week_start TEXT NOT NULL,
    tmdb_id INTEGER,
    title TEXT,
    stream_id TEXT,
    reason TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS night_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    night_date TEXT NOT NULL UNIQUE,
    week_start TEXT,
    entry_id INTEGER,
    tmdb_id INTEGER,
    title TEXT,
    original_title TEXT,
    year INTEGER,
    stream_id TEXT,
    status TEXT NOT NULL,
    step TEXT,
    started_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    finished_at TEXT,
    reason TEXT,
    published_path TEXT,
    delme_path TEXT,
    work_json TEXT
);
CREATE INDEX IF NOT EXISTS idx_night_runs_date ON night_runs(night_date DESC);

CREATE TABLE IF NOT EXISTS plex_item_cache (
    rating_key TEXT PRIMARY KEY,
    updated_at TEXT,
    payload_json TEXT NOT NULL,
    fetched_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS repair_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    status TEXT NOT NULL,
    notes TEXT,
    total_items INTEGER DEFAULT 0,
    matched_items INTEGER DEFAULT 0,
    line_count INTEGER DEFAULT 0
);

CREATE TABLE IF NOT EXISTS repair_lines (
    rating_key TEXT PRIMARY KEY,
    inspected_at TEXT NOT NULL,
    library TEXT,
    plex_title TEXT,
    original_title TEXT,
    year INTEGER,
    tmdb_id INTEGER,
    file_path TEXT,
    local_path TEXT,
    container TEXT,
    width INTEGER,
    height INTEGER,
    bitrate_kbps INTEGER,
    video_codec TEXT,
    audio_json TEXT,
    subtitle_json TEXT,
    panel_match_json TEXT,
    status TEXT NOT NULL,
    cases_json TEXT,
    signals_json TEXT,
    actions_json TEXT,
    result_status TEXT,
    result_message TEXT,
    result_at TEXT,
    result_json TEXT
);

CREATE TABLE IF NOT EXISTS repair_queue (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    rating_key TEXT NOT NULL,
    gesture TEXT NOT NULL,
    title TEXT,
    year INTEGER,
    library TEXT,
    status TEXT NOT NULL DEFAULT 'pending',
    created_at TEXT NOT NULL,
    started_at TEXT,
    finished_at TEXT,
    message TEXT,
    delme_path TEXT
);

CREATE TABLE IF NOT EXISTS rename_proposals (
    rating_key TEXT PRIMARY KEY,
    library TEXT,
    old_path TEXT,
    new_path TEXT,
    old_name TEXT,
    new_name TEXT,
    original_title TEXT,
    year INTEGER,
    tmdb_id INTEGER,
    status TEXT NOT NULL DEFAULT 'proposed',
    message TEXT,
    created_at TEXT NOT NULL,
    applied_at TEXT
);

CREATE TABLE IF NOT EXISTS wishes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tmdb_id INTEGER NOT NULL UNIQUE,
    title TEXT,
    original_title TEXT,
    year INTEGER,
    release_date TEXT,
    vote_average REAL,
    vote_count INTEGER,
    popularity REAL,
    original_language TEXT,
    genre_ids TEXT,
    status TEXT NOT NULL DEFAULT 'active',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    last_reason TEXT,
    last_evaluated_at TEXT,
    placed_week TEXT,
    placed_date TEXT
);
"""


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class DatabaseError(RuntimeError):
    pass


def db_path(state_dir: Path) -> Path:
    return Path(state_dir) / "state.db"


def connect(state_dir: Path) -> sqlite3.Connection:
    state_dir = Path(state_dir)
    state_dir.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path(state_dir), timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def init_db(state_dir: Path, modules: tuple | list | None = None) -> None:
    """Crée le schéma si besoin et enregistre les modules du schéma vivant."""
    from .architecture import MODULES

    modules = MODULES if modules is None else modules
    with connect(state_dir) as conn:
        conn.executescript(_SCHEMA)
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(plan_entries)").fetchall()}
        if "original_language" not in cols:
            conn.execute("ALTER TABLE plan_entries ADD COLUMN original_language TEXT")
        rcols = {r["name"] for r in conn.execute("PRAGMA table_info(repair_lines)").fetchall()}
        if rcols and "actions_json" not in rcols:
            conn.execute("ALTER TABLE repair_lines ADD COLUMN actions_json TEXT")
        mcols = {r["name"] for r in conn.execute("PRAGMA table_info(modules)").fetchall()}
        if "error_detail" not in mcols:
            conn.execute("ALTER TABLE modules ADD COLUMN error_detail TEXT")
        if "started_at" not in mcols:
            conn.execute("ALTER TABLE modules ADD COLUMN started_at TEXT")
        conn.execute(
            "INSERT INTO meta(key, value) VALUES('schema_version', ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (str(SCHEMA_VERSION),),
        )
        now = utc_now()
        for spec in modules:
            conn.execute(
                """
                INSERT INTO modules(id, label, group_name, sort_order, status, updated_at)
                VALUES(?, ?, ?, ?, 'idle', ?)
                ON CONFLICT(id) DO UPDATE SET
                    label=excluded.label,
                    group_name=excluded.group_name,
                    sort_order=excluded.sort_order
                """,
                (spec.id, spec.label, spec.group, spec.sort_order, now),
            )
        conn.commit()


def reset_transient_modules(state_dir) -> int:
    """Au demarrage : remet a idle les modules restes working/waiting d'un processus precedent."""
    with connect(state_dir) as conn:
        rows = conn.execute(
            "SELECT id FROM modules WHERE status IN ('working','waiting')").fetchall()
        if rows:
            conn.execute(
                "UPDATE modules SET status='idle', activity=NULL, progress=NULL, error_detail=NULL, "
                "started_at=NULL, updated_at=? WHERE status IN ('working','waiting')", (utc_now(),))
            conn.commit()
    return len(rows)


def set_module_status(
    state_dir: Path,
    module_id: str,
    status: str,
    activity: str | None = None,
    progress: float | None = None,
    error_detail: str | None = None,
) -> None:
    if module_id not in MODULE_IDS:
        raise DatabaseError(f"module inconnu : {module_id}")
    if status not in VALID_STATUSES:
        raise DatabaseError(f"statut inconnu : {status}")
    if progress is not None:
        progress = max(0.0, min(1.0, float(progress)))
    detail = (error_detail or activity) if status == "error" else None
    now = utc_now()
    with connect(state_dir) as conn:
        if status in ("working", "waiting"):
            # Conserve l'heure de début tant que le module reste actif ; sinon la fixe maintenant.
            cur = conn.execute(
                """
                UPDATE modules
                   SET status = ?, activity = ?, progress = ?, error_detail = ?, updated_at = ?,
                       started_at = CASE
                           WHEN status IN ('working','waiting') AND started_at IS NOT NULL THEN started_at
                           ELSE ?
                       END
                 WHERE id = ?
                """,
                (status, activity, progress, detail, now, now, module_id),
            )
        else:
            cur = conn.execute(
                """
                UPDATE modules
                   SET status = ?, activity = ?, progress = ?, error_detail = ?, updated_at = ?,
                       started_at = NULL
                 WHERE id = ?
                """,
                (status, activity, progress, detail, now, module_id),
            )
        if cur.rowcount == 0:
            raise DatabaseError(f"module absent de la base : {module_id}")
        conn.commit()


def reset_modules(state_dir: Path) -> None:
    """Remet tous les modules à l'état repos (utilisé au démarrage / en test)."""
    with connect(state_dir) as conn:
        conn.execute(
            "UPDATE modules SET status='idle', activity=NULL, progress=NULL, error_detail=NULL, "
            "started_at=NULL, updated_at=?",
            (utc_now(),),
        )
        conn.commit()


def get_modules(state_dir: Path) -> list[dict[str, Any]]:
    with connect(state_dir) as conn:
        rows = conn.execute(
            "SELECT id, label, group_name, sort_order, status, activity, progress, error_detail, "
            "started_at, updated_at FROM modules ORDER BY sort_order"
        ).fetchall()
    modules = []
    for row in rows:
        item = dict(row)
        spec = MODULE_BY_ID.get(item["id"])
        if spec is not None:
            item.update({
                "description": spec.description,
                "examples": list(spec.examples),
                "how": spec.how,
                "error_hint": spec.error_hint,
            })
        modules.append(item)
    return modules


def get_meta(state_dir: Path) -> dict[str, str]:
    with connect(state_dir) as conn:
        rows = conn.execute("SELECT key, value FROM meta").fetchall()
    return {r["key"]: r["value"] for r in rows}


def get_active_ip_alert(state_dir: Path) -> dict[str, Any] | None:
    """Dernier changement d'IP non acquitté (bandeau en attente)."""
    with connect(state_dir) as conn:
        row = conn.execute(
            "SELECT id, old_ip, new_ip, detected_at, acknowledged_at "
            "FROM ip_events WHERE acknowledged_at IS NULL ORDER BY id DESC LIMIT 1"
        ).fetchone()
    return dict(row) if row else None
