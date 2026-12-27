from pathlib import Path

import httpx

import app.ip_watch as ipw
from app.config import Config
from app.db import get_active_ip_alert, init_db
from app.wishes import active_wishes, add_wish, cancel_wish, get_wish, list_wishes


def make_cfg(tmp_path: Path) -> Config:
    return Config.from_env(env={
        "STATE_DIR": str(tmp_path / "state"), "WORK_DIR": str(tmp_path / "work"),
        "DELME_DIR": str(tmp_path / "delme"), "TZ": "America/Toronto",
        "TMDB_API_KEY": "k", "PLEX_TOKEN": "t", "PANEL_STREAM_USER": "u", "PANEL_STREAM_PASS": "p",
    }, base_dir=tmp_path)


def test_wish_add_cancel_and_duplicate(tmp_path):
    state = tmp_path / "state"
    init_db(state)
    movie = {"id": 999, "title": "Wish Film", "original_title": "Wish Film", "release_date": "2024-05-01",
             "vote_average": 5.0, "vote_count": 10, "popularity": 2.0, "original_language": "fr",
             "genre_ids": [28]}
    res = add_wish(state, movie)
    assert res["ok"] is True and res["wish"]["status"] == "active"
    w = res["wish"]
    assert add_wish(state, movie)["ok"] is False
    assert len(active_wishes(state)) == 1
    assert cancel_wish(state, w["id"])["ok"] is True
    assert get_wish(state, w["id"])["status"] == "cancelled"
    assert cancel_wish(state, w["id"])["ok"] is False
    assert len(list_wishes(state)) == 1


def test_ip_watch_baseline_change_ack_and_history(tmp_path, monkeypatch):
    cfg = make_cfg(tmp_path); init_db(cfg.state_dir)
    seq = iter(["198.51.100.10", "198.51.100.10", "203.0.113.47"])

    class Resp:
        status_code = 200
        text = ""

    def fake_get(url, timeout=None):
        r = Resp(); r.text = next(seq); return r

    monkeypatch.setattr(ipw.httpx, "get", fake_get)
    r1 = ipw.check_public_ip(cfg); assert r1["ok"] and r1["changed"] is False
    r2 = ipw.check_public_ip(cfg); assert r2["ok"] and r2["changed"] is False
    r3 = ipw.check_public_ip(cfg); assert r3["ok"] and r3["changed"] is True and r3["new_ip"] == "203.0.113.47"
    alert = get_active_ip_alert(cfg.state_dir)
    assert alert and alert["old_ip"] == "198.51.100.10" and alert["new_ip"] == "203.0.113.47"
    assert len(ipw.list_ip_events(cfg.state_dir)) == 1
    assert ipw.ack_ip_alert(cfg.state_dir) == 1
    assert get_active_ip_alert(cfg.state_dir) is None
    ev = ipw.list_ip_events(cfg.state_dir)[0]
    assert ev["acknowledged_at"] is not None
    # fichier IP injoignable : pas d'erreur, pas de changement
    monkeypatch.setattr(ipw.httpx, "get", lambda *a, **k: (_ for _ in ()).throw(httpx.ConnectError("x")))
    r4 = ipw.check_public_ip(cfg); assert r4["ok"] is False