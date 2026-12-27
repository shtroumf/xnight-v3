"""Veille de l'IPv4 publique : alerte informative, acquittement, historique."""
from __future__ import annotations

import ipaddress
import logging

import httpx

from .config import Config
from .db import connect, set_module_status, utc_now

log = logging.getLogger(__name__)


def _status(config: Config, status: str, activity: str | None = None) -> None:
    try:
        set_module_status(config.state_dir, "veille_ip", status, activity)
    except Exception:
        pass


def get_meta_value(state_dir, key: str) -> str | None:
    with connect(state_dir) as conn:
        r = conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    return r["value"] if r else None


def set_meta_value(state_dir, key: str, value: str) -> None:
    with connect(state_dir) as conn:
        conn.execute("INSERT INTO meta(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))
        conn.commit()


def list_ip_events(state_dir, limit: int = 10) -> list[dict]:
    with connect(state_dir) as conn:
        rows = conn.execute("SELECT * FROM ip_events ORDER BY id DESC LIMIT ?", (int(limit),)).fetchall()
    return [dict(r) for r in rows]


def check_public_ip(config: Config) -> dict:
    state = config.state_dir
    _status(config, "working", "Vérification de l'IPv4 publique")
    try:
        r = httpx.get(config.public_ip_url, timeout=12)
        raw = (r.text or "").strip()
        if r.status_code != 200:
            raise ValueError("HTTP " + str(r.status_code))
        ip = str(ipaddress.IPv4Address(raw))
    except Exception as exc:
        log.warning("verification IP publique impossible (%s)", type(exc).__name__)
        _status(config, "idle")
        return {"ok": False, "error": type(exc).__name__}
    now = utc_now()
    old = get_meta_value(state, "public_ip")
    set_meta_value(state, "public_ip_checked_at", now)
    if not old:
        set_meta_value(state, "public_ip", ip)
        _status(config, "idle")
        return {"ok": True, "changed": False, "ip": ip}
    if old == ip:
        _status(config, "idle")
        return {"ok": True, "changed": False, "ip": ip}
    with connect(state) as conn:
        cur = conn.execute("INSERT INTO ip_events(old_ip, new_ip, detected_at) VALUES(?,?,?)", (old, ip, now))
        conn.commit()
        event_id = int(cur.lastrowid)
    set_meta_value(state, "public_ip", ip)
    _status(config, "idle")
    return {"ok": True, "changed": True, "old_ip": old, "new_ip": ip, "event_id": event_id}


def ack_ip_alert(state_dir, event_id: int | None = None) -> int:
    now = utc_now()
    with connect(state_dir) as conn:
        if event_id is None:
            cur = conn.execute("UPDATE ip_events SET acknowledged_at=? WHERE acknowledged_at IS NULL", (now,))
        else:
            cur = conn.execute("UPDATE ip_events SET acknowledged_at=? WHERE id=? AND acknowledged_at IS NULL", (now, int(event_id)))
        conn.commit()
        return cur.rowcount