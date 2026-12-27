from pathlib import Path

from app.config import Config
from app.db import init_db
from app.repair_rename import apply_rename, choose_original_title, is_latin
from app.repair_store import get_rename_proposals, replace_rename_proposals


def make_cfg(tmp_path: Path) -> Config:
    return Config.from_env(env={
        "STATE_DIR": str(tmp_path / "state"), "WORK_DIR": str(tmp_path / "work"),
        "DELME_DIR": str(tmp_path / "delme"), "PLEX_MOVIES_DIR": str(tmp_path / "Movies"),
        "PLEX_ANIME_DIR": str(tmp_path / "Anime"), "TZ": "America/Toronto",
    }, base_dir=tmp_path)


def test_choose_original_title_latin_and_non_latin():
    assert choose_original_title("The Godfather", "The Godfather", "Le Parrain") == "The Godfather"
    assert choose_original_title("千と千尋の神隠し", "Spirited Away", "Le Voyage de Chihiro") == "Spirited Away"
    assert choose_original_title("Le Fabuleux Destin d'Amélie Poulain", "", "Amélie") == "Le Fabuleux Destin d'Amélie Poulain"
    assert is_latin("Amélie") is True and is_latin("千と千尋") is False


def test_apply_rename_moves_file_and_refuses_collision(tmp_path):
    cfg = make_cfg(tmp_path); init_db(cfg.state_dir)
    old = tmp_path / "Movies" / "Le Parrain.mkv"; old.parent.mkdir(parents=True)
    old.write_bytes(b"film")
    target = tmp_path / "Movies" / "The Godfather (1972).mkv"
    replace_rename_proposals(cfg.state_dir, [{
        "rating_key": "1", "library": "Movies", "old_path": str(old), "new_path": str(target),
        "old_name": old.name, "new_name": target.name, "original_title": "The Godfather",
        "year": 1972, "tmdb_id": 238}])
    res = apply_rename(cfg, "1")
    assert res["ok"] is True and target.exists() and not old.exists()
    assert get_rename_proposals(cfg.state_dir)[0]["status"] == "applied"
    # collision : un autre fichier existe deja a la destination
    old2 = tmp_path / "Movies" / "Autre nom.mkv"; old2.write_bytes(b"autre")
    replace_rename_proposals(cfg.state_dir, [{
        "rating_key": "2", "library": "Movies", "old_path": str(old2), "new_path": str(target),
        "old_name": old2.name, "new_name": target.name, "original_title": "The Godfather",
        "year": 1972, "tmdb_id": 238}])
    res2 = apply_rename(cfg, "2")
    assert res2["ok"] is False and old2.exists()
    assert get_rename_proposals(cfg.state_dir)[0]["status"] == "failed"