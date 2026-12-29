from pathlib import Path

import app.repair_actions as ra
from app.config import Config
from app.db import get_modules, init_db
from app.repair_store import get_repair_line, update_repair_line_result


def make_cfg(tmp_path: Path) -> Config:
    return Config.from_env(env={
        "STATE_DIR": str(tmp_path / "state"), "WORK_DIR": str(tmp_path / "work"),
        "DELME_DIR": str(tmp_path / "delme"), "PLEX_MOVIES_DIR": str(tmp_path / "Movies"),
        "PLEX_ANIME_DIR": str(tmp_path / "Anime"), "TZ": "America/Toronto",
        "TMDB_API_KEY": "k", "PLEX_TOKEN": "t", "PANEL_STREAM_USER": "u", "PANEL_STREAM_PASS": "p",
    }, base_dir=tmp_path)


def test_norm_entries_puts_french_audio_first_and_single_default():
    entries = [
        {"type": "v", "type_index": 0},
        {"type": "a", "type_index": 0, "language": "eng", "default": True},
        {"type": "a", "type_index": 1, "language": "fra", "default": False},
        {"type": "a", "type_index": 2, "language": "fra", "default": True},
        {"type": "s", "type_index": 0, "language": "fra"},
    ]
    out = ra._norm_entries(entries, "fra")
    assert [e["type"] for e in out] == ["v", "a", "a", "a", "s"]
    audios = [e for e in out if e["type"] == "a"]
    assert audios[0]["language"] == "fra" and audios[0]["default"] is True
    assert sum(1 for e in audios if e.get("default")) == 1


def test_replace_existing_backs_up_and_installs(tmp_path):
    cfg = make_cfg(tmp_path)
    orig = tmp_path / "Movies" / "Film (2024).mkv"; orig.parent.mkdir(parents=True)
    orig.write_bytes(b"old")
    new = tmp_path / "work" / "new.mkv"; new.parent.mkdir(parents=True)
    new.write_bytes(b"new")
    line = {"local_path": str(orig), "plex_title": "Film", "year": 2024}
    backup = ra._replace_existing(cfg, line, new)
    assert orig.read_bytes() == b"new" and backup.read_bytes() == b"old"
    assert "remplaces" in str(backup) and backup.exists()


def _seed_line(cfg, tmp_path):
    from app.repair_store import save_repair_lines
    init_db(cfg.state_dir)
    orig = tmp_path / "Movies" / "Film (2024).mkv"; orig.parent.mkdir(parents=True)
    orig.write_bytes(b"original")
    line = {"rating_key": "42", "library": "Movies", "plex_title": "Film", "original_title": "Film",
            "year": 2024, "tmdb_id": 1, "file_path": "/x", "local_path": str(orig), "container": "mkv",
            "width": 1280, "height": 720, "bitrate_kbps": 2000, "video_codec": "h264",
            "audio": [{"language": "en", "channels": 2}], "subtitles": [],
            "panel_match": {}, "status": "améliorable",
            "cases": [{"key": "missing_fr_audio", "gesture": "add_fr_audio", "label": "x",
                       "candidate": {"stream_id": "100", "ext": "mkv", "quality_label": "FHD"}}],
            "signals": []}
    save_repair_lines(cfg.state_dir, [line])
    return orig


def _fake_probe(path, ffprobe=None):
    if str(path).endswith("panel.mkv"):
        streams = [{"index": 0, "codec_type": "video", "width": 1920, "height": 1080},
                   {"index": 1, "codec_type": "audio", "tags": {"language": "fra"}}]
    else:
        streams = [{"index": 0, "codec_type": "video", "width": 1280, "height": 720},
                   {"index": 1, "codec_type": "audio", "tags": {"language": "eng"}}]
    return {"format": {"duration": "6000"}, "streams": streams}


def test_apply_add_fr_audio_success_replaces_and_backs_up(tmp_path, monkeypatch):
    cfg = make_cfg(tmp_path); orig = _seed_line(cfg, tmp_path)
    panel = tmp_path / "work" / "panel.mkv"; panel.parent.mkdir(parents=True); panel.write_bytes(b"panel")
    monkeypatch.setattr(ra, "_download_candidate", lambda config, cand, label, progress=None, ctx=None: {"path": str(panel), "stream_id": "100", "cand": cand})
    monkeypatch.setattr(ra, "probe_media", _fake_probe)
    monkeypatch.setattr(ra, "verify_language_file", lambda *a, **k: {"ok": True, "reason": None})
    monkeypatch.setattr(ra, "verify_output_structure", lambda p: {"ok": True, "reason": None, "residual_ms": {}})
    def fake_graft(out, entries, title, **kwargs):
        Path(out).write_bytes(b"grafted:" + ",".join(e["type"] + ":" + str(e.get("language")) for e in entries).encode())
    monkeypatch.setattr(ra, "graft_remux", fake_graft)
    res = ra.apply_repair_action(cfg, "42", "add_fr_audio")
    assert res["ok"] is True
    assert orig.read_bytes().startswith(b"grafted:") and b"a:fra" in orig.read_bytes()
    line = get_repair_line(cfg.state_dir, "42")
    assert line["result_status"] == "success"
    backups = list((tmp_path / "delme" / "remplaces").rglob("*.mkv"))
    assert backups and backups[0].read_bytes() == b"original"


def _seed_improve_video_line(cfg, tmp_path):
    from app.repair_store import save_repair_lines
    init_db(cfg.state_dir)
    orig = tmp_path / "Anime" / "Film (2010).mkv"; orig.parent.mkdir(parents=True)
    orig.write_bytes(b"original")
    cand = {"stream_id": "100", "ext": "mp4", "quality_label": "FHD"}
    line = {"rating_key": "77", "library": "Anime", "plex_title": "Film", "original_title": "Film",
            "year": 2010, "tmdb_id": 1, "file_path": "/x", "local_path": str(orig), "container": "mkv",
            "width": 720, "height": 400, "bitrate_kbps": 2223, "video_codec": "h264",
            "audio": [{"language": "fr", "channels": 6}], "subtitles": [],
            "panel_match": {"best_video": cand, "best_fr": None, "best_sub": None},
            "status": "améliorable",
            "cases": [{"key": "image", "gesture": "improve_video", "label": "x", "candidate": cand}],
            "signals": []}
    save_repair_lines(cfg.state_dir, [line])
    return orig


def test_improve_video_adds_vo_track_and_syncs_french_audio(tmp_path, monkeypatch):
    cfg = make_cfg(tmp_path); orig = _seed_improve_video_line(cfg, tmp_path)
    panel = tmp_path / "work" / "panel.mp4"; panel.parent.mkdir(parents=True); panel.write_bytes(b"panel")
    monkeypatch.setattr(ra, "_download_candidate", lambda config, cand, label, progress=None, ctx=None: {"path": str(panel), "stream_id": "100", "cand": cand})

    def fake_probe(path, ffprobe=None):
        if str(path).endswith("panel.mp4"):
            return {"format": {"duration": "4994", "bit_rate": "2668000", "start_time": "0.101000"},
                    "streams": [{"index": 0, "codec_type": "video", "width": 1920, "height": 1080, "start_time": "0.184422"},
                                {"index": 1, "codec_type": "audio", "tags": {"language": "eng"}, "start_time": "0.101000"}]}
        return {"format": {"duration": "5000", "bit_rate": "2223000", "start_time": "0.000000"},
                "streams": [{"index": 0, "codec_type": "video", "width": 720, "height": 400, "start_time": "0.000000"},
                            {"index": 1, "codec_type": "audio", "tags": {"language": "fre"}, "start_time": "0.000000"}]}

    monkeypatch.setattr(ra, "probe_media", fake_probe)
    monkeypatch.setattr(ra, "estimate_audio_delay", lambda *a, **k: {"ok": True, "delay_s": 0.971, "confidence": 0.7})
    monkeypatch.setattr(ra, "_vo_language", lambda *a, **k: "eng")
    captured = {}

    def fake_graft(out, entries, title, expected_residuals_ms=None):
        captured["entries"] = entries
        captured["expected"] = expected_residuals_ms
        Path(out).write_bytes(b"grafted")

    monkeypatch.setattr(ra, "graft_remux_synced", fake_graft)
    monkeypatch.setattr(ra, "verify_output_structure", lambda p, expected_residuals_ms=None: (captured.__setitem__("checked", expected_residuals_ms) or {"ok": True, "reason": None, "residual_ms": {}}))
    monkeypatch.setattr(ra, "verify_language_file", lambda *a, **k: {"ok": True, "reason": None})
    res = ra.apply_repair_action(cfg, "77", "improve_video")
    assert res["ok"] is True
    assert "eng" in res["message"] and "971" in res["message"]
    entries = captured["entries"]
    audios = [e for e in entries if e["type"] == "a"]
    assert audios[0]["language"] == "fra" and audios[0]["default"] is True
    assert audios[0].get("offset_s") in (None, 0, 0.0)
    assert audios[1]["language"] == "eng" and audios[1]["default"] is False
    assert audios[1]["offset_s"] == 0.971
    video = next(e for e in entries if e["type"] == "v")
    assert video["offset_s"] == 0.971
    assert abs(captured["expected"]["a:0"] - (-1054.422)) <= 0.01
    assert abs(captured["expected"]["a:1"] - (-83.422)) <= 0.01
    assert orig.read_bytes() == b"grafted"


def test_improve_video_pal_fallback_uses_panel_french_audio_and_vo(tmp_path, monkeypatch):
    cfg = make_cfg(tmp_path)
    from app.repair_store import save_repair_lines
    init_db(cfg.state_dir)
    orig = tmp_path / "Anime" / "Film (1996).mkv"; orig.parent.mkdir(parents=True)
    orig.write_bytes(b"original")
    bv = {"stream_id": "100", "ext": "mp4", "quality_label": "HD"}
    bf = {"stream_id": "200", "ext": "mkv", "quality_label": "HD"}
    line = {"rating_key": "88", "library": "Anime", "plex_title": "Film", "original_title": "Film",
            "year": 1996, "tmdb_id": 2, "file_path": "/x", "local_path": str(orig), "container": "mkv",
            "width": 720, "height": 576, "bitrate_kbps": 1212, "video_codec": "msmpeg4",
            "audio": [{"language": "fr", "channels": 2}], "subtitles": [],
            "panel_match": {"best_video": bv, "best_fr": bf, "best_sub": None},
            "status": "améliorable",
            "cases": [{"key": "image", "gesture": "improve_video", "label": "x", "candidate": bv}],
            "signals": []}
    save_repair_lines(cfg.state_dir, [line])
    panel = tmp_path / "work" / "panel.mp4"; panel.parent.mkdir(parents=True); panel.write_bytes(b"panel")
    fr = tmp_path / "work" / "fr.mkv"; fr.write_bytes(b"french")
    calls = []
    def fake_dl(config, cand, label, progress=None, ctx=None):
        calls.append(str(cand["stream_id"]))
        return {"path": str(fr if cand["stream_id"] == "200" else panel), "stream_id": str(cand["stream_id"]), "cand": cand}
    monkeypatch.setattr(ra, "_download_candidate", fake_dl)

    def fake_probe(path, ffprobe=None):
        if str(path) == str(fr):
            return {"format": {"duration": "4902", "start_time": "0", "bit_rate": "1800000"},
                    "streams": [{"index": 0, "codec_type": "video", "width": 1280, "height": 720, "start_time": "0"},
                                {"index": 1, "codec_type": "audio", "tags": {"language": "fra"}, "start_time": "0"}]}
        if str(path).endswith("panel.mp4"):
            return {"format": {"duration": "4902", "start_time": "0", "bit_rate": "2429000"},
                    "streams": [{"index": 0, "codec_type": "video", "width": 1422, "height": 800, "start_time": "0"},
                                {"index": 1, "codec_type": "audio", "tags": {"language": "und"}, "start_time": "0"}]}
        return {"format": {"duration": "4692", "start_time": "0", "bit_rate": "1215000"},
                "streams": [{"index": 0, "codec_type": "video", "width": 720, "height": 576, "start_time": "0"},
                            {"index": 1, "codec_type": "audio", "tags": {"language": "fre"}, "start_time": "0"}]}

    monkeypatch.setattr(ra, "probe_media", fake_probe)
    monkeypatch.setattr(ra, "verify_language_file", lambda *a, **k: {"ok": True, "reason": None})
    monkeypatch.setattr(ra, "_vo_language", lambda *a, **k: "eng")
    captured = {}
    def fake_graft(out, entries, title, expected_residuals_ms=None):
        captured["entries"] = entries; Path(out).write_bytes(b"grafted")
    monkeypatch.setattr(ra, "graft_remux_synced", fake_graft)
    monkeypatch.setattr(ra, "verify_output_structure", lambda p, expected_residuals_ms=None: {"ok": True, "reason": None, "residual_ms": {}})
    res = ra.apply_repair_action(cfg, "88", "improve_video")
    assert res["ok"] is True
    assert "cadence differente" in res["message"] and "eng" in res["message"]
    assert calls == ["100", "200"]
    audios = [e for e in captured["entries"] if e["type"] == "a"]
    assert audios[0]["language"] == "fra" and audios[0]["path"] == str(fr) and audios[0]["default"] is True
    assert audios[1]["language"] == "eng" and audios[1]["path"] == str(panel)
    assert orig.read_bytes() == b"grafted"


def test_improve_video_pal_prefers_resampling_original_french_audio(tmp_path, monkeypatch):
    cfg = make_cfg(tmp_path)
    from app.repair_store import save_repair_lines
    init_db(cfg.state_dir)
    orig = tmp_path / "Anime" / "Film (1996).mkv"; orig.parent.mkdir(parents=True)
    orig.write_bytes(b"original")
    bv = {"stream_id": "100", "ext": "mp4", "quality_label": "HD"}
    bf = {"stream_id": "200", "ext": "mkv", "quality_label": "HD"}
    line = {"rating_key": "89", "library": "Anime", "plex_title": "Film", "original_title": "Film",
            "year": 1996, "tmdb_id": 2, "file_path": "/x", "local_path": str(orig), "container": "mkv",
            "width": 720, "height": 576, "bitrate_kbps": 1212, "video_codec": "msmpeg4",
            "audio": [{"language": "fr", "channels": 2}], "subtitles": [],
            "panel_match": {"best_video": bv, "best_fr": bf, "best_sub": None},
            "status": "améliorable",
            "cases": [{"key": "image", "gesture": "improve_video", "label": "x", "candidate": bv}],
            "signals": []}
    save_repair_lines(cfg.state_dir, [line])
    panel = tmp_path / "work" / "panel.mp4"; panel.parent.mkdir(parents=True); panel.write_bytes(b"panel")
    resampled = tmp_path / "work" / "fr_resampled.mka"; resampled.write_bytes(b"audio")
    calls = []
    def fake_dl(config, cand, label, progress=None, ctx=None):
        calls.append(str(cand["stream_id"]))
        return {"path": str(panel), "stream_id": str(cand["stream_id"]), "cand": cand}
    monkeypatch.setattr(ra, "_download_candidate", fake_dl)
    def fake_probe(path, ffprobe=None):
        if str(path).endswith("panel.mp4"):
            return {"format": {"duration": "4902", "start_time": "0", "bit_rate": "2429000"},
                    "streams": [{"index": 0, "codec_type": "video", "width": 1422, "height": 800, "start_time": "0"},
                                {"index": 1, "codec_type": "audio", "tags": {"language": "und"}, "start_time": "0"}]}
        return {"format": {"duration": "4692", "start_time": "0", "bit_rate": "1215000"},
                "streams": [{"index": 0, "codec_type": "video", "width": 720, "height": 576, "start_time": "0"},
                            {"index": 1, "codec_type": "audio", "tags": {"language": "fre"}, "start_time": "0"}]}
    monkeypatch.setattr(ra, "probe_media", fake_probe)
    monkeypatch.setattr(ra, "verify_language_file", lambda *a, **k: {"ok": True, "reason": None})
    monkeypatch.setattr(ra, "_vo_language", lambda *a, **k: "eng")
    monkeypatch.setattr(ra, "_resample_french_audio", lambda *a, **k: {
        "path": str(resampled), "q": 0.959, "delay_s": 0.33, "confidence": 0.7,
        "spread_s": 0.01, "fps_local": 25.0, "fps_panel": 23.976})
    captured = {}
    def fake_graft(out, entries, title, expected_residuals_ms=None):
        captured["entries"] = entries; Path(out).write_bytes(b"grafted")
    monkeypatch.setattr(ra, "graft_remux_synced", fake_graft)
    monkeypatch.setattr(ra, "verify_output_structure", lambda p, expected_residuals_ms=None: {"ok": True, "reason": None, "residual_ms": {}})
    res = ra.apply_repair_action(cfg, "89", "improve_video")
    assert res["ok"] is True
    assert "reechantillonne" in res["message"] and "eng" in res["message"]
    assert calls == ["100"]
    audios = [e for e in captured["entries"] if e["type"] == "a"]
    assert audios[0]["language"] == "fra" and audios[0]["path"] == str(resampled) and audios[0]["default"] is True
    assert audios[1]["language"] == "eng" and audios[1]["path"] == str(panel)
    assert orig.read_bytes() == b"grafted"


def test_apply_action_failure_keeps_original_and_stores_artifacts(tmp_path, monkeypatch):
    cfg = make_cfg(tmp_path); orig = _seed_line(cfg, tmp_path)
    panel = tmp_path / "work" / "panel.mkv"; panel.parent.mkdir(parents=True); panel.write_bytes(b"panel")
    monkeypatch.setattr(ra, "_download_candidate", lambda config, cand, label, progress=None, ctx=None: (ctx["paths"].append(str(panel)) if ctx else None) or {"path": str(panel), "stream_id": "100", "cand": cand})
    monkeypatch.setattr(ra, "probe_media", _fake_probe)
    monkeypatch.setattr(ra, "verify_language_file", lambda *a, **k: {"ok": False, "reason": "langue non francaise detectee (en)"})
    res = ra.apply_repair_action(cfg, "42", "add_fr_audio")
    assert res["ok"] is False and "langue" in res["message"]
    assert orig.read_bytes() == b"original"
    event = Path(res["delme_path"])
    assert event.exists() and (event / "explication.txt").exists() and (event / "panel.mkv").exists()
    assert get_repair_line(cfg.state_dir, "42")["result_status"] == "failed"
    mod = next(m for m in get_modules(cfg.state_dir) if m["id"] == "reparation")
    assert mod["status"] == "error"
    assert "Film (2024)" in mod["activity"] and "langue" in mod["activity"]
    assert "Reprise Plex" in mod["activity"]
    assert "Film : Film (2024)" in mod["error_detail"]
    assert "Geste : add_fr_audio" in mod["error_detail"]
    assert "langue non francaise" in mod["error_detail"]
    assert str(event) in mod["error_detail"]