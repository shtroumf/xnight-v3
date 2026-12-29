from pathlib import Path

import pytest

import app.media as media_mod
import app.night_job as nj
from app.catalog_store import save_catalog_snapshot
from app.config import Config
from app.db import get_modules, init_db
from app.night_store import create_night_run, get_night_run, list_recent_nights, update_night_run


class FakePanel:
    def stream_url(self, stream_id, ext="mp4"):
        return f"http://example.invalid/private/{stream_id}.{ext}"


class FakePlex:
    def __init__(self, present=None):
        self.present = present

    def find_movie(self, title, year, original_title=None):
        return self.present


def make_cfg(tmp_path: Path, **over) -> Config:
    env = {"STATE_DIR": str(tmp_path / "state"), "WORK_DIR": str(tmp_path / "work"),
           "DELME_DIR": str(tmp_path / "delme"), "PLEX_MOVIES_DIR": str(tmp_path / "Movies"),
           "PLEX_ANIME_DIR": str(tmp_path / "Anime"), "MIN_FREE_GB": "0.001",
           "TZ": "America/Toronto", "TMDB_API_KEY": "k", "PLEX_TOKEN": "t",
           "PANEL_STREAM_USER": "u", "PANEL_STREAM_PASS": "p"}
    env.update(over)
    return Config.from_env(env=env, base_dir=tmp_path)


def prepare_state(cfg: Config):
    init_db(cfg.state_dir)
    save_catalog_snapshot(cfg.state_dir,
                          [{"category_id": "1", "category_name": "FR ✪ ACTION"}],
                          [{"stream_id": 100, "name": "FR ★ Film Test - 2024 [FHD]",
                            "category_id": "1", "container_extension": "mkv", "rating": "8", "added": "1"}])


def make_entry():
    return {"id": 1, "tmdb_id": 1, "title": "Film Test", "original_title": "Original Test",
            "year": 2024, "destination": "movies", "original_language": "en",
            "stream_id": "100", "stream_name": "FR ★ Film Test - 2024 [FHD]",
            "quality_label": "FHD", "quality_class": "FHD", "pre_exam": {"ok": True}}


def patch_pipeline(monkeypatch, calls, lang_ok=True):
    def fake_probe_stream(ffmpeg, url):
        calls.append("probe_stream")
        return {"video": {"width": 1920, "height": 1080}, "bitrate_kbps": 4000,
                "duration_s": 6000.0, "audio": [{"raw": "aac"}], "subtitles": []}

    def fake_download(url, dest_dir, sid, ext, progress=None):
        calls.append("download")
        p = Path(dest_dir) / f"{sid}.source.{ext}"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"source-data")
        if progress:
            progress(11, 11, 0.0)
        return {"path": str(p), "size": 11, "resumed_bytes": 0, "total_bytes": 11}

    def fake_probe_media(path, ffprobe=None):
        calls.append("probe_media")
        return {"format": {"duration": "6000"}}

    def fake_select_tracks(probe, original_language):
        return {"video": {"index": 0}, "audio_fr": {"index": 1}, "audio_vo": None,
                "subs_fr": [], "subs_en": [], "audio_all": [{"index": 1, "tags": {}}], "subtitles_all": []}

    def fake_merge(src, dst, selection, title, original_language=None, **kwargs):
        calls.append("merge")
        Path(dst).parent.mkdir(parents=True, exist_ok=True)
        Path(dst).write_bytes(b"merged-mkv-" + str(title).encode())

    def fake_struct(path):
        calls.append("verify_structure")
        return {"ok": True, "reason": None, "residual_ms": {"audio:1": 0.0}, "max_residual_ms": 0.0}

    def fake_lang(path, probe, config, tmp):
        calls.append("verify_language")
        if lang_ok:
            return {"ok": True, "reason": None, "extracts": []}
        return {"ok": False, "reason": "langue non francaise detectee (en)", "extracts": []}

    monkeypatch.setattr(media_mod, "probe_stream", fake_probe_stream)
    monkeypatch.setattr(nj, "download_stream", fake_download)
    monkeypatch.setattr(nj, "probe_media", fake_probe_media)
    monkeypatch.setattr(nj, "select_tracks", fake_select_tracks)
    monkeypatch.setattr(nj, "merge_tracks", fake_merge)
    monkeypatch.setattr(nj, "verify_output_structure", fake_struct)
    monkeypatch.setattr(nj, "verify_language_file", fake_lang)


def test_night_success_publishes_flat_mkv_and_cleans_work(tmp_path, monkeypatch):
    cfg = make_cfg(tmp_path); prepare_state(cfg)
    calls = []; patch_pipeline(monkeypatch, calls)
    run = nj.run_night_job(cfg, "2026-12-28", make_entry(), "2026-12-28", client=FakePanel(), plex=FakePlex())
    assert run["status"] == "success"
    dest = tmp_path / "Movies" / "Original Test (2024).mkv"
    assert dest.exists() and dest.read_bytes().startswith(b"merged-mkv")
    assert run["published_path"] == str(dest)
    assert "download" in calls and "merge" in calls and "verify_language" in calls
    assert not (tmp_path / "work" / "downloads" / "100.source.mkv").exists()
    assert not (tmp_path / "work" / "merged" / "100.mkv").exists()
    assert not (tmp_path / "delme" / "echecs").exists()
    assert all(m["status"] == "idle" for m in get_modules(cfg.state_dir))
    nights = list_recent_nights(cfg.state_dir)
    assert nights[0]["night_date"] == "2026-12-28" and nights[0]["status"] == "success"


def test_night_publication_uses_english_title_for_non_en_fr(tmp_path, monkeypatch):
    cfg = make_cfg(tmp_path); prepare_state(cfg)
    calls = []; patch_pipeline(monkeypatch, calls)
    entry = make_entry()
    entry.update({"title": "Even If This Love Disappears Tonight",
                  "original_title": "오늘 밤, 세계에서 이 사랑이 사라진다 해도",
                  "original_language": "ko", "english_title": "Even If This Love Disappears Tonight",
                  "year": 2025})
    run = nj.run_night_job(cfg, "2026-12-28", entry, "2026-12-28", client=FakePanel(), plex=FakePlex())
    assert run["status"] == "success"
    dest = tmp_path / "Movies" / "Even If This Love Disappears Tonight (2025).mkv"
    assert dest.exists() and run["published_path"] == str(dest)


def test_night_already_in_plex_downloads_nothing(tmp_path, monkeypatch):
    cfg = make_cfg(tmp_path); prepare_state(cfg)
    calls = []; patch_pipeline(monkeypatch, calls)
    run = nj.run_night_job(cfg, "2026-12-28", make_entry(), "2026-12-28", client=FakePanel(),
                           plex=FakePlex(present={"title": "Film Test", "library": "Movies"}))
    assert run["status"] == "already_present"
    assert calls == []
    assert not (tmp_path / "Movies").exists()


def test_night_failure_keeps_artifacts_in_delme_and_never_publishes(tmp_path, monkeypatch):
    cfg = make_cfg(tmp_path); prepare_state(cfg)
    calls = []; patch_pipeline(monkeypatch, calls, lang_ok=False)
    run = nj.run_night_job(cfg, "2026-12-28", make_entry(), "2026-12-28", client=FakePanel(), plex=FakePlex())
    assert run["status"] == "failed"
    assert "langue non francaise" in run["reason"]
    assert not (tmp_path / "Movies").exists()
    event = Path(run["delme_path"])
    assert event.exists() and (event / "explication.txt").exists()
    assert (event / "100.source.mkv").exists() and (event / "100.mkv").exists()
    assert not (tmp_path / "work" / "downloads" / "100.source.mkv").exists()
    # pas de nouvelle tentative automatique le meme jour
    n = len(calls)
    run2 = nj.run_night_job(cfg, "2026-12-28", make_entry(), "2026-12-28", client=FakePanel(), plex=FakePlex())
    assert run2["status"] == "failed" and len(calls) == n
    err = [m for m in get_modules(cfg.state_dir) if m["status"] == "error"]
    assert len(err) == 1 and err[0]["id"] == "verification"
    assert "Film Test (2024)" in err[0]["error_detail"]
    assert "langue non francaise" in err[0]["error_detail"]
    assert str(event) in err[0]["error_detail"]


def test_night_resumes_after_crash_without_redownloading(tmp_path, monkeypatch):
    cfg = make_cfg(tmp_path); prepare_state(cfg)
    calls = []; patch_pipeline(monkeypatch, calls)
    entry = make_entry()
    work = {"entry": entry, "steps": {"plex_check": "x", "prepare": "x", "probe": "x",
                                      "download": "x", "analyze": "x", "merge": "x"},
            "ext": "mkv", "source_path": str(tmp_path / "work" / "downloads" / "100.source.mkv"),
            "merged_path": str(tmp_path / "work" / "merged" / "100.mkv")}
    src = Path(work["source_path"]); src.parent.mkdir(parents=True); src.write_bytes(b"src")
    merged = Path(work["merged_path"]); merged.parent.mkdir(parents=True); merged.write_bytes(b"mkv")
    create_night_run(cfg.state_dir, "2026-12-28", entry, "2026-12-28")
    update_night_run(cfg.state_dir, "2026-12-28", status="in_progress", step="merge", work=work)
    run = nj.run_night_job(cfg, "2026-12-28", client=FakePanel(), plex=FakePlex())
    assert run["status"] == "success"
    assert "download" not in calls and "merge" not in calls
    assert "verify_structure" in calls and "verify_language" in calls
    assert (tmp_path / "Movies" / "Original Test (2024).mkv").exists()


def test_night_insufficient_space_fails_cleanly(tmp_path, monkeypatch):
    cfg = make_cfg(tmp_path, MIN_FREE_GB="999999"); prepare_state(cfg)
    calls = []; patch_pipeline(monkeypatch, calls)
    run = nj.run_night_job(cfg, "2026-12-28", make_entry(), "2026-12-28", client=FakePanel(), plex=FakePlex())
    assert run["status"] == "failed" and "espace libre insuffisant" in run["reason"]
    assert calls == []
    assert Path(run["delme_path"], "explication.txt").exists()