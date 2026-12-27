from datetime import date
from pathlib import Path

import pytest

from app.db import init_db
from app.plan_store import get_plan, replace_with_spare, save_plan


def entry(tid, title, stream_id):
    return {"tmdb_id": tid, "title": title, "original_title": title, "year": 2024,
            "release_date": "2024-05-01", "vote_average": 7.8, "vote_count": 1200,
            "popularity": 20.0, "is_animation": False, "genre_ids": [28],
            "destination": "movies", "stream_id": str(stream_id),
            "stream_name": "FR ★ " + title + " - 2024 [FHD]", "quality_label": "FHD",
            "quality_class": "FHD", "pre_exam": {"ok": True, "stream_id": str(stream_id)}}


def test_save_and_get_plan_with_spares(tmp_path: Path):
    init_db(tmp_path)
    ws = date(2026, 12, 28)
    plan = [entry(1, "Film A", 10), entry(2, "Film B", 11)]
    spares = [entry(3, "Film C", 12)]
    run_id = save_plan(tmp_path, ws, plan, spares, "2026-12-27T22:00:00+00:00",
                       "2026-12-27T23:00:00+00:00", "partial", "note")
    assert run_id > 0
    got = get_plan(tmp_path)
    assert got["week_start"] == "2026-12-28"
    assert [p["day_date"] for p in got["plan"]] == ["2026-12-28", "2026-12-29"]
    assert got["plan"][0]["title"] == "Film A"
    assert got["plan"][0]["pre_exam"]["ok"] is True
    assert got["spares"][0]["title"] == "Film C"
    assert got["runs"][0]["status"] == "partial"


def test_replace_with_spare_swaps_day_and_spare(tmp_path: Path):
    init_db(tmp_path)
    ws = date(2026, 12, 28)
    save_plan(tmp_path, ws, [entry(1, "Film A", 10), entry(2, "Film B", 11)],
              [entry(3, "Film C", 12)], "s", "f", "ready")
    replace_with_spare(tmp_path, "2026-12-28", "2026-12-29", 1)
    got = get_plan(tmp_path)
    assert [p["title"] for p in got["plan"]] == ["Film A", "Film C"]
    assert got["plan"][1]["day_date"] == "2026-12-29"
    assert [s["title"] for s in got["spares"]] == ["Film B"]
    assert got["spares"][0]["day_date"] is None
    with pytest.raises(ValueError):
        replace_with_spare(tmp_path, "2026-12-28", "2026-01-01", 1)
