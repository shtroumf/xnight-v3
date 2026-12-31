from pathlib import Path

import pytest

from app.architecture import MODULE_IDS, MODULES
from app.db import (
    DatabaseError,
    connect,
    get_modules,
    init_db,
    set_module_status,
)


def test_init_db_seeds_all_modules_idle(tmp_path: Path):
    init_db(tmp_path)
    modules = get_modules(tmp_path)
    assert [m["id"] for m in modules] == list(MODULE_IDS)
    assert len(modules) == len(MODULES)
    assert all(m["status"] == "idle" for m in modules)


def test_module_status_survives_reconnection(tmp_path: Path):
    """Invariant : l'état d'un module est durable (survit à un redémarrage)."""
    init_db(tmp_path)
    set_module_status(
        tmp_path, "telechargement", "working", "Coyote vs Acme — 1,2 Go / 2,7 Go", 0.44
    )
    # nouvelle connexion = simulation d'un redémarrage du serveur
    modules = {m["id"]: m for m in get_modules(tmp_path)}
    m = modules["telechargement"]
    assert m["status"] == "working"
    assert m["activity"] == "Coyote vs Acme — 1,2 Go / 2,7 Go"
    assert m["progress"] == pytest.approx(0.44)
    assert m["updated_at"]


def test_active_started_at_is_preserved_while_active_and_cleared_on_idle(tmp_path: Path):
    from app.db import connect
    init_db(tmp_path)
    set_module_status(tmp_path, "telechargement", "working", "Début", 0.1)
    first = {m["id"]: m for m in get_modules(tmp_path)}["telechargement"]["started_at"]
    assert first
    with connect(tmp_path) as conn:
        conn.execute("UPDATE modules SET started_at=? WHERE id='telechargement'",
                     ("2020-01-01T00:00:00+00:00",))
        conn.commit()
    set_module_status(tmp_path, "telechargement", "working", "Suite", 0.4)
    m = {x["id"]: x for x in get_modules(tmp_path)}["telechargement"]
    assert m["started_at"] == "2020-01-01T00:00:00+00:00"
    set_module_status(tmp_path, "telechargement", "waiting", "Pause")
    assert {x["id"]: x for x in get_modules(tmp_path)}["telechargement"]["started_at"] == "2020-01-01T00:00:00+00:00"
    set_module_status(tmp_path, "telechargement", "idle")
    assert {x["id"]: x for x in get_modules(tmp_path)}["telechargement"]["started_at"] is None


def test_invalid_module_or_status_is_rejected(tmp_path: Path):
    init_db(tmp_path)
    with pytest.raises(DatabaseError):
        set_module_status(tmp_path, "inconnu", "working")
    with pytest.raises(DatabaseError):
        set_module_status(tmp_path, "telechargement", "explose")


def test_progress_is_clamped(tmp_path: Path):
    init_db(tmp_path)
    set_module_status(tmp_path, "publication", "working", progress=1.7)
    m = {x["id"]: x for x in get_modules(tmp_path)}["publication"]
    assert m["progress"] == 1.0


def test_modules_expose_tooltip_metadata_and_error_details(tmp_path: Path):
    init_db(tmp_path)
    modules = {m["id"]: m for m in get_modules(tmp_path)}
    m = modules["telechargement"]
    assert m["description"] and len(m["examples"]) >= 2
    assert m["how"] and m["error_hint"]
    assert m["error_detail"] is None
    set_module_status(tmp_path, "telechargement", "error", "Échec du téléchargement",
                      error_detail="Raison : coupure réseau\nDossier : /delme/echecs/x")
    m = {x["id"]: x for x in get_modules(tmp_path)}["telechargement"]
    assert m["status"] == "error"
    assert "coupure réseau" in m["error_detail"]
    set_module_status(tmp_path, "telechargement", "idle")
    m = {x["id"]: x for x in get_modules(tmp_path)}["telechargement"]
    assert m["error_detail"] is None
