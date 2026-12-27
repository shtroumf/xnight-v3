from pathlib import Path

from app.catalog_parse import is_french_category, normalize_title, parse_stream_name
from app.catalog_query import get_french_film_candidates
from app.catalog_store import save_catalog_snapshot
from app.db import init_db


def test_parse_stream_name_quality_language_and_tags():
    p = parse_stream_name("FR ★ I, Robot - 2004 [4K]", "FR ✪ FILMS[4K]")
    assert p["parsed_title"] == "I, Robot" and p["parsed_year"] == 2004
    assert p["quality_label"] == "4K" and p["quality_rank"] == 0
    assert p["language_hint"] == "vf" and p["is_cam_ts"] == 0
    p2 = parse_stream_name("FR ★ Winter on Fire: Ukraine's Fight for Freedom - 2015 [VOSTFR] [SD]", "FR ✪ FILMS [VOSTFR]")
    assert p2["language_hint"] == "vostfr" and p2["quality_label"] == "SD" and p2["quality_rank"] == 2
    p3 = parse_stream_name("FR ✪ Mutant - 2024 [HD]", "FR ✪ ACTION")
    assert p3["quality_label"] == "HD" and p3["quality_rank"] == 1
    p4 = parse_stream_name("EN ★ Coyote vs. Acme - 2026 [FHD]", "EN ✪ MULTI-SUB")
    assert p4["language_hint"] == "en" and p4["quality_label"] == "FHD"
    p5 = parse_stream_name("FR ★ Pirate - 2023 [CAM]", "FR ✪ ACTION")
    assert p5["is_cam_ts"] == 1


def test_parse_rejects_unparsable_or_bad_category():
    assert parse_stream_name("Chaîne en direct", "FR ✪ ACTION") is None
    assert is_french_category("FR ✪ ACTION") is True
    assert is_french_category("EN ✪ ACTION") is False
    assert is_french_category("CA ✪ QUEBEC FILMS") is True
    assert normalize_title("L'Été & l'Amour!") == "l ete and l amour"


def _snapshot(state_dir: Path):
    init_db(state_dir)
    cats = [
        {"category_id": "1", "category_name": "FR ✪ ACTION"},
        {"category_id": "2", "category_name": "FR ✪ FILMS [VOSTFR]"},
        {"category_id": "3", "category_name": "EN ✪ ACTION"},
    ]
    streams = [
        {"stream_id": 10, "name": "FR ★ Film A - 2024 [HD]", "category_id": "1", "container_extension": "mp4", "rating": "7.5", "added": "1"},
        {"stream_id": 11, "name": "FR ★ Film A - 2024 [FHD]", "category_id": "1", "container_extension": "mkv", "rating": "7.5", "added": "2"},
        {"stream_id": 12, "name": "FR ★ Film B - 2020 [SD]", "category_id": "1", "container_extension": "mp4", "rating": "8", "added": "3"},
        {"stream_id": 13, "name": "FR ★ Film C - 2021 [HD]", "category_id": "2", "container_extension": "mp4", "rating": "8", "added": "4"},
        {"stream_id": 14, "name": "FR ★ Film D - 2022 [CAM]", "category_id": "1", "container_extension": "mp4", "rating": "8", "added": "5"},
        {"stream_id": 15, "name": "EN ★ Film A - 2024 [FHD]", "category_id": "3", "container_extension": "mkv", "rating": "7.5", "added": "6"},
    ]
    return save_catalog_snapshot(state_dir, cats, streams)


def test_catalog_snapshot_groups_french_vf_candidates(tmp_path: Path):
    stats = _snapshot(tmp_path)
    assert stats["categories"] == 3 and stats["streams"] == 6
    cands = get_french_film_candidates(tmp_path)
    assert len(cands) == 1
    c = cands[0]
    assert c.parsed_title == "Film A" and c.year == 2024
    # meilleure declinaison FHD d'abord
    assert [d.stream_id for d in c.declinaisons] == ["11", "10"]
    assert c.quality_label == "FHD"
