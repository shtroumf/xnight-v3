from pathlib import Path

from fastapi.testclient import TestClient

from app.config import Config
from app.db import init_db, set_module_status
from app.web import STATIC_DIR, create_app


def make_client(tmp_path: Path) -> TestClient:
    env = {
        "STATE_DIR": str(tmp_path / "state"),
        "TMDB_API_KEY": "tmdb-secret-0123456789",
        "PLEX_TOKEN": "plex-secret-abcdef",
        "PANEL_ACCOUNT_PASS": "account-pass-xyz",
        "PANEL_STREAM_PASS": "stream-pass-xyz",
    }
    cfg = Config.from_env(env=env, base_dir=tmp_path)
    return TestClient(create_app(cfg))


def test_index_page_has_two_tabs_and_live_schema(tmp_path: Path):
    client = make_client(tmp_path)
    res = client.get("/")
    assert res.status_code == 200
    html = res.text
    assert 'data-tab="acquisition"' in html
    assert 'data-tab="reprise"' in html
    assert "Schéma de l'architecture — en direct" in html
    assert "Reprise Plex" in html
    assert "Inspecter" in html


def test_api_state_exposes_modules_but_no_secret(tmp_path: Path):
    client = make_client(tmp_path)
    set_module_status(tmp_path / "state", "telechargement", "working", "Essai", 0.5)
    res = client.get("/api/state")
    assert res.status_code == 200
    body = res.text
    state = res.json()
    assert state["groups"] == ["Pilotage", "Plan du dimanche", "Chaîne de nuit", "Reprise Plex"]
    assert len(state["modules"]) == 16
    mod = {m["id"]: m for m in state["modules"]}["telechargement"]
    assert mod["status"] == "working"
    assert mod["activity"] == "Essai"
    for secret in (
        "tmdb-secret-0123456789",
        "plex-secret-abcdef",
        "account-pass-xyz",
        "stream-pass-xyz",
    ):
        assert secret not in body


def test_healthz(tmp_path: Path):
    client = make_client(tmp_path)
    res = client.get("/healthz")
    assert res.status_code == 200
    assert res.json()["status"] == "ok"


def test_js_polling_stops_when_tab_hidden_or_unfocused():
    js = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    assert "const POLL_MS = 3000" in js
    assert "document.visibilityState === \"visible\"" in js
    assert "document.hasFocus()" in js
    assert "visibilitychange" in js
    assert "window.addEventListener(\"focus\"" in js
    assert "window.addEventListener(\"blur\"" in js
    assert "clearInterval(pollTimer)" in js
