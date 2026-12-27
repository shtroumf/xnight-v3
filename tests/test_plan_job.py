from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import app.plan_job as plan_job
from app.config import Config
from app.db import get_modules, init_db
from app.gateway import TimeBudgetExceeded
from app.plan_store import get_plan
from app.wishes import add_wish, get_wish


class FakePanel:
    def vod_categories(self):
        return [{"category_id": "1", "category_name": "FR ✪ ACTION"}]

    def vod_streams(self):
        streams = []
        for i in range(14):
            streams.append({"stream_id": 100 + i, "name": f"FR ★ Film {i:02d} - 2024 [FHD]",
                            "category_id": "1", "container_extension": "mp4",
                            "rating": "8", "added": "1"})
        streams.append({"stream_id": 999, "name": "FR ★ Wish Film - 2024 [HD]",
                        "category_id": "1", "container_extension": "mp4", "rating": "5", "added": "1"})
        return streams

    def stream_url(self, stream_id, ext="mp4"):
        return f"http://example.invalid/movie/u/p/{stream_id}.{ext}"


class FakeTmdb:
    def lookup_many(self, items, progress=None):
        out = {}
        for idx, (title, year) in enumerate(items):
            if title == "Wish Film":
                out[(title.lower(), year)] = {
                    "id": 5000, "title": title, "original_title": title,
                    "release_date": f"{year}-06-01", "vote_average": 5.0,
                    "vote_count": 50, "popularity": 1.0, "genre_ids": [28],
                    "original_language": "fr",
                }
                continue
            num = int(title.split()[-1])
            genres = [16] if num < 4 else [28]
            out[(title.lower(), year)] = {
                "id": 1000 + num, "title": title, "original_title": title,
                "release_date": f"{year}-06-01", "vote_average": 8.5 - num * 0.05,
                "vote_count": 2000, "popularity": 15.0, "genre_ids": genres,
                "original_language": "en",
            }
            if progress:
                progress(idx + 1, len(items))
        return out


class FakePlex:
    def __init__(self, present=()):
        self.present = set(present)

    def find_movie(self, title, year, original_title=None):
        if title in self.present:
            return {"title": title, "year": year, "library": "Movies"}
        return None


def make_config(tmp_path: Path) -> Config:
    return Config.from_env(env={
        "STATE_DIR": str(tmp_path / "state"), "WORK_DIR": str(tmp_path / "work"),
        "TZ": "America/Toronto", "TMDB_API_KEY": "k", "PLEX_TOKEN": "t",
        "PANEL_STREAM_USER": "u", "PANEL_STREAM_PASS": "p",
    }, base_dir=tmp_path)


def fake_ok(client, candidate, config, work_dir, gateway, pacer, deadline=None):
    return {"ok": True, "reason": None, "stream_id": candidate.best.stream_id,
            "stream_name": candidate.best.name, "declared_quality": "FHD",
            "measured": {"width": 1920, "height": 1080, "bitrate_kbps": 4000,
                         "audio_tracks": 1, "subtitle_tracks": 0},
            "extracts": [{"language": "fr", "language_probability": 0.99, "has_speech": True},
                         {"language": "fr", "language_probability": 0.98, "has_speech": True}],
            "language_verdict": "fr_prouve"}


def test_build_plan_produces_seven_nights_two_animations_and_spares(tmp_path, monkeypatch):
    monkeypatch.setattr(plan_job, "run_preexam", fake_ok)
    cfg = make_config(tmp_path)
    init_db(cfg.state_dir)
    now = datetime(2026, 12, 27, 22, 5, tzinfo=ZoneInfo("America/Toronto"))
    res = plan_job.build_plan(cfg, now_local=now, client=FakePanel(), tmdb=FakeTmdb(),
                              plex=FakePlex(), pacing_enabled=False)
    assert res["status"] == "ready" and res["week_start"] == "2026-12-28"
    assert len(res["plan"]) == 7 and len(res["spares"]) == 3
    assert sum(1 for e in res["plan"] if e["is_animation"]) == 2
    got = get_plan(cfg.state_dir)
    assert len(got["plan"]) == 7 and got["plan"][0]["day_date"] == "2026-12-28"
    assert all(m["status"] == "idle" for m in get_modules(cfg.state_dir))


def test_build_plan_skips_plex_present_and_replaces_rejected(tmp_path, monkeypatch):
    calls = []
    rejected = {"Film 05", "Film 08"}

    def fake(client, candidate, config, work_dir, gateway, pacer, deadline=None):
        calls.append(candidate.parsed_title)
        if candidate.parsed_title in rejected:
            return {"ok": False, "reason": "langue non francaise detectee (en)"}
        return fake_ok(client, candidate, config, work_dir, gateway, pacer, deadline)

    monkeypatch.setattr(plan_job, "run_preexam", fake)
    cfg = make_config(tmp_path)
    init_db(cfg.state_dir)
    now = datetime(2026, 12, 27, 22, 5, tzinfo=ZoneInfo("America/Toronto"))
    res = plan_job.build_plan(cfg, now_local=now, client=FakePanel(), tmdb=FakeTmdb(),
                              plex=FakePlex(present={"Film 02"}), pacing_enabled=False)
    assert res["status"] == "ready"
    assert "Film 02" not in calls  # deja dans Plex : jamais pre-examine
    planned = [e["title"] for e in res["plan"] + res["spares"]]
    assert "Film 05" not in planned and "Film 08" not in planned
    assert any("langue non francaise" in n for n in res["notes"])
    assert any("deja dans Plex" in n for n in res["notes"])


def test_build_plan_stops_cleanly_when_window_ends(tmp_path, monkeypatch):
    count = {"n": 0}

    def fake(client, candidate, config, work_dir, gateway, pacer, deadline=None):
        count["n"] += 1
        if count["n"] > 2:
            raise TimeBudgetExceeded("fenetre terminee")
        return fake_ok(client, candidate, config, work_dir, gateway, pacer, deadline)

    monkeypatch.setattr(plan_job, "run_preexam", fake)
    cfg = make_config(tmp_path)
    init_db(cfg.state_dir)
    now = datetime(2026, 12, 27, 23, 50, tzinfo=ZoneInfo("America/Toronto"))
    res = plan_job.build_plan(cfg, now_local=now, client=FakePanel(), tmdb=FakeTmdb(),
                              plex=FakePlex(), pacing_enabled=False)
    assert res["status"] == "partial" and len(res["plan"]) == 2
    assert any("fenetre du dimanche" in n for n in res["notes"])
    got = get_plan(cfg.state_dir)
    assert len(got["plan"]) == 2 and got["week_start"] == "2026-12-28"


def test_build_plan_wish_bypasses_note_threshold_and_is_placed(tmp_path, monkeypatch):
    monkeypatch.setattr(plan_job, "run_preexam", fake_ok)
    cfg = make_config(tmp_path)
    init_db(cfg.state_dir)
    res = add_wish(cfg.state_dir, {"id": 5000, "title": "Wish Film", "original_title": "Wish Film",
                                   "release_date": "2024-05-01", "vote_average": 5.0, "vote_count": 50,
                                   "popularity": 1.0, "original_language": "fr", "genre_ids": [28]})
    assert res["ok"]
    now = datetime(2026, 12, 27, 22, 5, tzinfo=ZoneInfo("America/Toronto"))
    out = plan_job.build_plan(cfg, now_local=now, client=FakePanel(), tmdb=FakeTmdb(),
                              plex=FakePlex(), pacing_enabled=False)
    assert out["status"] == "ready" and len(out["plan"]) == 7
    wish_entries = [e for e in out["plan"] if e["tmdb_id"] == 5000]
    assert len(wish_entries) == 1 and wish_entries[0]["title"] == "Wish Film"
    assert any("Souhait retenu" in n for n in out["notes"])
    w = get_wish(cfg.state_dir, res["wish"]["id"])
    assert w["status"] == "placed" and w["placed_date"] == "2026-12-28"
    assert sum(1 for e in out["plan"] if e["is_animation"]) == 2
