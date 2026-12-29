from pathlib import Path

import pytest

from app.night_utils import (choose_release_title, move_failed_artifacts, publish_atomic,
                             publish_filename, safe_filename)


def test_choose_release_title_rules():
    korean = "오늘 밤, 세계에서 이 사랑이 사라진다 해도"
    assert choose_release_title(korean, "ko", "Even If This Love Disappears Tonight",
                                "Ce soir-là", "fallback") == "Even If This Love Disappears Tonight"
    assert choose_release_title("El laberinto del fauno", "es", "Pan's Labyrinth",
                                "Le Labyrinthe de Pan", "fallback") == "Pan's Labyrinth"
    assert choose_release_title(korean, "ja", "", "Le Voyage de Chihiro",
                                "fallback") == "Le Voyage de Chihiro"
    assert choose_release_title("The Godfather", "en", "The Godfather",
                                "Le Parrain", "fallback") == "The Godfather"
    assert choose_release_title("Le Fabuleux Destin d'Amélie Poulain", "fr", "Amélie",
                                "Le Fabuleux Destin d'Amélie Poulain", "fallback") == "Le Fabuleux Destin d'Amélie Poulain"
    assert choose_release_title(korean, "ko", "", "", "Fallback") == "Fallback"


def test_filenames_and_atomic_publish(tmp_path: Path):
    assert publish_filename("The Godfather", "Le Parrain", 1972) == "The Godfather (1972).mkv"
    assert publish_filename("Spirited Away", "Le Voyage de Chihiro", 2001) == "Spirited Away (2001).mkv"
    assert safe_filename('Dune: Part Two / 2024?') == "Dune - Part Two - 2024"
    src = tmp_path / "work" / "a.mkv"; src.parent.mkdir()
    src.write_bytes(b"merged")
    dest_dir = tmp_path / "Movies"
    dest = publish_atomic(src, dest_dir, "Film (2024).mkv")
    assert dest.read_bytes() == b"merged" and not src.exists()
    other = tmp_path / "work" / "b.mkv"; other.write_bytes(b"x")
    with pytest.raises(RuntimeError):
        publish_atomic(other, dest_dir, "Film (2024).mkv")
    assert other.exists() and dest.read_bytes() == b"merged"


def test_failed_artifacts_kept_in_delme_echecs_with_explanation(tmp_path: Path):
    src = tmp_path / "downloads" / "1.source.mp4"; src.parent.mkdir(parents=True)
    src.write_bytes(b"bad")
    merged = tmp_path / "merged" / "1.mkv"; merged.parent.mkdir(parents=True)
    merged.write_bytes(b"badmkv")
    entry = {"title": "Batman", "year": 2022}
    event = move_failed_artifacts(tmp_path / "delme", entry, "2026-12-28", "verify", "langue non prouvee : en", [src, merged])
    assert event.parent == tmp_path / "delme" / "echecs"
    assert "Batman (2022)" in event.name and "2026-12-28" in event.name
    assert not src.exists() and not merged.exists()
    assert (event / "1.source.mp4").exists() and (event / "1.mkv").exists()
    txt = (event / "explication.txt").read_text(encoding="utf-8")
    assert "Rien n'a été publié dans Plex" in txt and "langue non prouvee" in txt
