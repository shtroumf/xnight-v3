from pathlib import Path

from app.catalog_store import save_catalog_snapshot
from app.config import Config
from app.db import init_db
from app.force_job import build_force_entry


def make_cfg(tmp_path: Path) -> Config:
    return Config.from_env(env={
        "STATE_DIR": str(tmp_path / "state"), "WORK_DIR": str(tmp_path / "work"),
        "DELME_DIR": str(tmp_path / "delme"), "TZ": "America/Toronto",
        "TMDB_API_KEY": "k", "PLEX_TOKEN": "t", "PANEL_STREAM_USER": "u", "PANEL_STREAM_PASS": "p",
    }, base_dir=tmp_path)


class FakeTmdb:
    def lookup(self, title, year):
        return {"id": 42, "title": "Titre FR", "original_title": "Original Title",
                "release_date": f"{year}-01-01", "genre_ids": [16, 28], "original_language": "en"}


class FakeTmdbNone:
    def lookup(self, title, year):
        return None


def _seed(cfg):
    init_db(cfg.state_dir)
    save_catalog_snapshot(cfg.state_dir,
                          [{"category_id": "1", "category_name": "FR ✪ ANIME"}],
                          [{"stream_id": 555, "name": "FR ★ Un Film - 2024 [FHD]", "category_id": "1",
                            "container_extension": "mkv", "rating": "7", "added": "1"}])


def test_build_force_entry_uses_tmdb_metadata(tmp_path):
    cfg = make_cfg(tmp_path); _seed(cfg)
    e = build_force_entry(cfg, "555", tmdb=FakeTmdb())
    assert e["title"] == "Titre FR" and e["original_title"] == "Original Title"
    assert e["destination"] == "anime" and e["original_language"] == "en" and e["forced"] is True
    assert e["stream_id"] == "555"


def test_build_force_entry_fallback_without_tmdb(tmp_path):
    cfg = make_cfg(tmp_path); _seed(cfg)
    e = build_force_entry(cfg, "555", tmdb=FakeTmdbNone())
    assert e["title"] == "Un Film" and e["destination"] == "anime" and e["tmdb_id"] is None
    assert build_force_entry(cfg, "999", tmdb=FakeTmdb()) is None