from datetime import date
from pathlib import Path

from fastapi.testclient import TestClient

from app.config import Config
from app.db import init_db, set_module_status
from app.plan_store import save_plan
from app.web import STATIC_DIR, create_app


def make_client(tmp_path: Path) -> TestClient:
    env = {
        "STATE_DIR": str(tmp_path / "state"),
        "TMDB_API_KEY": "tmdb-secret-0123456789",
        "PLEX_TOKEN": "plex-secret-abcdef",
        "PANEL_ACCOUNT_PASS": "account-pass-xyz",
        "PANEL_STREAM_USER": "u",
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
    assert mod["description"] and mod["examples"] and mod["how"] and mod["error_hint"]
    set_module_status(tmp_path / "state", "publication", "error", "Échec",
                      error_detail="Raison : disque plein (token=stream-pass-xyz)\nDossier : /delme/echecs/test")
    res2 = client.get("/api/state")
    body2 = res2.text
    pub = {m["id"]: m for m in res2.json()["modules"]}["publication"]
    assert pub["status"] == "error" and "disque plein" in pub["error_detail"]
    assert "stream-pass-xyz" not in body2 and "token=***" in pub["error_detail"]
    for secret in (
        "tmdb-secret-0123456789",
        "plex-secret-abcdef",
        "account-pass-xyz",
        "stream-pass-xyz",
    ):
        assert secret not in body and secret not in body2


def test_state_exposes_live_events_and_active_run(tmp_path: Path):
    from app.night_store import create_night_run, update_night_run
    client = make_client(tmp_path)
    state_dir = tmp_path / "state"
    log_path = state_dir / "logs" / "xnight.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    log_path.write_text(
        "2026-12-31 10:00:00,000 INFO xnight.night — étape probe terminée plex-secret-abcdef\n",
        encoding="utf-8",
    )
    entry = {"title": "Film Test", "year": 2024, "stream_id": "42"}
    create_night_run(state_dir, "2026-12-31", entry, "2026-12-28", status="in_progress", step="debut")
    update_night_run(state_dir, "2026-12-31", step="probe",
                     work={"entry": entry, "steps": {"plex_check": "x", "prepare": "x", "probe": "x"},
                           "force_language": False})
    set_module_status(state_dir, "telechargement", "working", "Téléchargement — Film Test", 0.5)
    res = client.get("/api/state")
    assert res.status_code == 200
    state = res.json()
    run = state["acquisition"]["active_run"]
    assert run["title"] == "Film Test" and run["step"] == "probe"
    assert run["steps_done"] == ["plex_check", "prepare", "probe"]
    assert run["forced"] is False
    assert any("étape probe terminée" in line for line in state["events"])
    assert "plex-secret-abcdef" not in res.text
    mod = {m["id"]: m for m in state["modules"]}["telechargement"]
    assert mod["started_at"]


def test_healthz(tmp_path: Path):
    client = make_client(tmp_path)
    res = client.get("/healthz")
    assert res.status_code == 200
    assert res.json()["status"] == "ok"


def test_plan_is_exposed_and_spare_replacement_works(tmp_path: Path):
    client = make_client(tmp_path)

    def entry(tid, title, sid):
        return {"tmdb_id": tid, "title": title, "original_title": title, "year": 2024,
                "release_date": "2024-05-01", "vote_average": 7.8, "vote_count": 1200,
                "popularity": 20.0, "is_animation": False, "genre_ids": [28],
                "destination": "movies", "stream_id": str(sid),
                "stream_name": "FR ★ " + title + " - 2024 [FHD]", "quality_label": "FHD",
                "quality_class": "FHD",
                "pre_exam": {"ok": True, "stream_id": str(sid),
                             "measured": {"width": 1920, "height": 1080, "bitrate_kbps": 4000,
                                          "audio_tracks": 1, "subtitle_tracks": 0},
                             "extracts": [{"language": "fr", "language_probability": 0.99, "has_speech": True}]}}

    save_plan(tmp_path / "state", date(2099, 1, 5), [entry(1, "Film A", 10), entry(2, "Film B", 11)],
              [entry(3, "Film C", 12)], "s", "f", "ready")
    state = client.get("/api/state").json()
    assert state["acquisition"]["week_start"] == "2099-01-05"
    assert len(state["acquisition"]["plan"]) == 2 and len(state["acquisition"]["spares"]) == 1
    res = client.post("/api/plan/replace", json={"week_start": "2099-01-05", "day_date": "2099-01-06", "spare_position": 1})
    assert res.status_code == 200 and res.json()["ok"] is True
    assert [p["title"] for p in res.json()["acquisition"]["plan"]] == ["Film A", "Film C"]


def test_js_renders_plan_and_replacement_and_polling():
    js = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    assert "const POLL_MS = 3000" in js
    assert "document.visibilityState === \"visible\"" in js
    assert "document.hasFocus()" in js
    assert "visibilitychange" in js
    assert "window.addEventListener(\"focus\"" in js
    assert "window.addEventListener(\"blur\"" in js
    assert "clearInterval(pollTimer)" in js
    assert "function renderPlan(" in js
    assert "/api/plan/replace" in js
    assert "Fiche" in js or "fiche-line" in js
    assert "function renderRepair(" in js and "/api/repair/queue/add" in js
    assert "function renderRepairQueue(" in js and "/api/repair/queue/remove" in js
    assert "/api/repair/renames/prepare" in js and "/api/repair/inspect" in js
    assert "function loadCatalogue(" in js and "/api/catalogue" in js
    assert "tmdb-link" in js and "showTmdbHover" in js
    assert "buildModuleTooltip" in js and "showModuleTooltip" in js and "hideModuleTooltip" in js
    assert "error_detail" in js and "error_hint" in js and "Comment le logiciel arrive ici" in js
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    assert 'data-tab="catalogue"' in html and "panel-catalogue" in html
    assert "tmdb-hover-card" in html and "catalog-table" in html
    assert 'id="module-tooltip"' in html
    assert "/static/app.js?v=" in html and "/static/style.css?v=" in html


def test_static_assets_are_not_cached(tmp_path: Path):
    client = make_client(tmp_path)
    for path in ("/static/app.js", "/static/style.css"):
        res = client.get(path)
        assert res.status_code == 200
        assert res.headers.get("cache-control") == "no-store"


def test_frontend_js_is_syntactically_valid():
    import esprima
    js = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    esprima.parseScript(js)  # leve une exception si le JS est invalide


def test_repair_endpoints_validation_and_state(tmp_path: Path):
    client = make_client(tmp_path)
    state = client.get("/api/state").json()
    assert "repair" in state and state["repair"]["available"] is False
    assert "lines" in state["repair"] and "renames" in state["repair"]
    assert "wishes" in state["acquisition"] and "forced_runs" in state["acquisition"]
    r = client.post("/api/repair/action", json={"rating_key": "1", "gesture": "inconnu"})
    assert r.status_code == 400
    r = client.post("/api/repair/action", json={"rating_key": "1", "gesture": "add_fr_audio"})
    assert r.status_code == 404
    assert client.post("/api/force", json={"stream_id": "999"}).status_code == 404


def test_repair_queue_endpoints(tmp_path):
    from app.repair_store import save_repair_lines
    client = make_client(tmp_path)
    state_dir = tmp_path / "state"
    init_db(state_dir)
    save_repair_lines(state_dir, [{
        "rating_key": "7", "library": "Movies", "plex_title": "Les Goonies",
        "original_title": "The Goonies", "year": 1985, "local_path": "/x.mkv", "file_path": "/x.mkv",
        "width": 1280, "height": 720, "bitrate_kbps": 2000, "audio": [], "subtitles": [],
        "panel_match": {}, "status": "améliorable", "cases": [], "signals": [], "actions": [],
    }])
    r1 = client.post("/api/repair/queue/add", json={"rating_key": "7", "gesture": "relabel"})
    assert r1.status_code == 202
    r2 = client.post("/api/repair/queue/add", json={"rating_key": "7", "gesture": "assemble"})
    assert r2.status_code == 202
    dup = client.post("/api/repair/queue/add", json={"rating_key": "7", "gesture": "relabel"})
    assert dup.status_code == 409
    q = client.get("/api/state").json()["repair"]["queue"]
    assert len(q["pending"]) == 2
    qid = q["pending"][0]["id"]
    rem = client.post("/api/repair/queue/remove", json={"id": qid})
    assert rem.status_code == 200 and len(rem.json()["queue"]["pending"]) == 1
    assert client.post("/api/repair/queue/remove", json={"id": 9999}).status_code == 404
    assert client.post("/api/repair/renames/apply", json={}).status_code == 400
    assert client.post("/api/repair/renames/apply", json={"rating_keys": []}).status_code == 400
    assert client.post("/api/repair/renames/merge-duplicates", json={}).status_code == 400
    prev = client.post("/api/repair/renames/duplicates/preview", json={})
    assert prev.status_code == 200 and prev.json()["count"] == 0


def test_rename_apply_job_runs_without_leaking_job_lock(tmp_path):
    import time
    from app.db import get_modules
    from app.repair_store import get_rename_proposals, replace_rename_proposals
    client = make_client(tmp_path)
    state_dir = tmp_path / "state"
    init_db(state_dir)
    movies = tmp_path / "Movies"; movies.mkdir()
    old = movies / "Ancien (2020).mkv"; old.write_bytes(b"film")
    new = movies / "Nouveau (2020).mkv"
    replace_rename_proposals(state_dir, [{
        "rating_key": "1", "library": "Movies", "old_path": str(old), "new_path": str(new),
        "old_name": old.name, "new_name": new.name, "original_title": "Nouveau",
        "year": 2020, "tmdb_id": 1}])
    r = client.post("/api/repair/renames/apply", json={"rating_key": "1"})
    assert r.status_code == 202
    deadline = time.time() + 5.0
    while time.time() < deadline:
        st = client.get("/api/state").json()
        if new.exists() and not st["repair"]["job_running"]:
            break
        time.sleep(0.05)
    st = client.get("/api/state").json()
    assert new.exists() and not old.exists()
    assert st["repair"]["job_running"] is False
    assert get_rename_proposals(state_dir)[0]["status"] == "applied"
    assert {m["id"]: m for m in get_modules(state_dir)}["renommage"]["status"] == "idle"


def test_reset_transient_modules_on_startup(tmp_path):
    from app.db import get_modules, reset_transient_modules
    from app.db import set_module_status
    state = tmp_path / "state"
    init_db(state)
    set_module_status(state, "renommage", "working", "Assemblage doublons — Elemental", 0.4)
    assert reset_transient_modules(state) == 1
    mod = {m["id"]: m for m in get_modules(state)}["renommage"]
    assert mod["status"] == "idle" and mod["activity"] is None and mod["progress"] is None
    assert reset_transient_modules(state) == 0


def test_logs_endpoint_returns_newest_first_and_redacts(tmp_path):
    client = make_client(tmp_path)
    log_path = tmp_path / "state" / "logs" / "xnight.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    log_path.write_text(
        "2026-12-29 10:00:00,000 INFO xnight.test — ancien événement\n"
        "2026-12-29 10:00:01,000 WARNING xnight.test — fuite plex-secret-abcdef\n",
        encoding="utf-8",
    )
    res = client.get("/api/logs?lines=50")
    assert res.status_code == 200
    data = res.json()
    assert data["exists"] is True and data["returned"] == 2
    assert "WARNING" in data["lines"][0] and "***" in data["lines"][0]
    assert "plex-secret-abcdef" not in res.text
    assert data["lines"][1].endswith("ancien événement")


def test_catalogue_projection_endpoint_groups_films(tmp_path: Path):
    from app.catalog_store import save_catalog_snapshot
    client = make_client(tmp_path)
    init_db(tmp_path / "state")
    save_catalog_snapshot(tmp_path / "state",
                          [{"category_id": "1", "category_name": "FR ✪ ACTION"},
                           {"category_id": "2", "category_name": "EN ✪ ACTION"}],
                          [{"stream_id": 1, "name": "FR ★ Film Test - 2024 [FHD]", "category_id": "1", "container_extension": "mkv"},
                           {"stream_id": 2, "name": "FR ★ Film Test - 2024 [4K]", "category_id": "1", "container_extension": "mkv"},
                           {"stream_id": 3, "name": "EN ★ Film Test - 2024 [FHD]", "category_id": "2", "container_extension": "mkv"},
                           {"stream_id": 4, "name": "FR ★ Autre Film - 2020 [HD]", "category_id": "1", "container_extension": "mp4"}])
    res = client.get("/api/catalogue")
    assert res.status_code == 200
    data = res.json()
    assert data["catalogue"]["entrees"] == 4 and data["catalogue"]["lignes"] == 2
    line = next(l for l in data["lignes"] if l["t"] == "Film Test")
    assert line["y"] == 2024 and set(line["q"]) == {"FHD", "4K"}
    assert len(line["d"]) == 3 and all(len(x.split("|")) == 4 for x in line["d"])
    assert data["panel"]["prefixe"].endswith("/movie/u/stream-pass-xyz/")


def test_catalog_search_endpoint_reads_snapshot(tmp_path: Path):
    from app.catalog_store import save_catalog_snapshot
    client = make_client(tmp_path)
    save_catalog_snapshot(tmp_path / "state",
                          [{"category_id": "1", "category_name": "FR ✪ ACTION"}],
                          [{"stream_id": 777, "name": "FR ★ Coyote Test - 2024 [FHD]", "category_id": "1",
                            "container_extension": "mp4", "rating": "7", "added": "1"}])
    res = client.get("/api/catalog/search?q=coyote")
    assert res.status_code == 200
    data = res.json()
    assert data["total"] == 1 and data["results"][0]["stream_id"] == "777"
    assert "/movie/" in data["results"][0]["url"]
    # pas de resultat vide
    assert client.get("/api/catalog/search?q=").json()["results"] == []
