"""État durable SQLite (écriture tout ou rien, reprise après redémarrage)."""
from __future__ import annotations

import logging
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .architecture import MODULE_IDS, VALID_STATUSES

log = logging.getLogger(__name__)

SCHEMA_VERSION = 1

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
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS ip_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    old_ip TEXT,
    new_ip TEXT NOT NULL,
    detected_at TEXT NOT NULL,
    acknowledged_at TEXT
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


def set_module_status(
    state_dir: Path,
    module_id: str,
    status: str,
    activity: str | None = None,
    progress: float | None = None,
) -> None:
    if module_id not in MODULE_IDS:
        raise DatabaseError(f"module inconnu : {module_id}")
    if status not in VALID_STATUSES:
        raise DatabaseError(f"statut inconnu : {status}")
    if progress is not None:
        progress = max(0.0, min(1.0, float(progress)))
    with connect(state_dir) as conn:
        cur = conn.execute(
            """
            UPDATE modules
               SET status = ?, activity = ?, progress = ?, updated_at = ?
             WHERE id = ?
            """,
            (status, activity, progress, utc_now(), module_id),
        )
        if cur.rowcount == 0:
            raise DatabaseError(f"module absent de la base : {module_id}")
        conn.commit()


def reset_modules(state_dir: Path) -> None:
    """Remet tous les modules à l'état repos (utilisé au démarrage / en test)."""
    with connect(state_dir) as conn:
        conn.execute(
            "UPDATE modules SET status='idle', activity=NULL, progress=NULL, updated_at=?",
            (utc_now(),),
        )
        conn.commit()


def get_modules(state_dir: Path) -> list[dict[str, Any]]:
    with connect(state_dir) as conn:
        rows = conn.execute(
            "SELECT id, label, group_name, sort_order, status, activity, progress, updated_at "
            "FROM modules ORDER BY sort_order"
        ).fetchall()
    return [dict(r) for r in rows]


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
