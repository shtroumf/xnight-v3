from pathlib import Path

import app.repair_duplicates as rd
from app.config import Config
from app.db import init_db
from app.repair_store import (get_rename_proposals, replace_rename_proposals,
                              update_rename_proposal)


def make_cfg(tmp_path: Path) -> Config:
    return Config.from_env(env={
        "STATE_DIR": str(tmp_path / "state"), "WORK_DIR": str(tmp_path / "work"),
        "DELME_DIR": str(tmp_path / "delme"), "PLEX_MOVIES_DIR": str(tmp_path / "Movies"),
        "PLEX_ANIME_DIR": str(tmp_path / "Anime"), "TZ": "America/Toronto",
    }, base_dir=tmp_path)


def fake_info(path, *, w=1920, h=1080, br=5000, dur=6000.0, fps=23.976, audio=None,
              subs=None, vcodec="hevc", vstart=0.0):
    return {
        "path": str(path), "probe": {}, "duration": dur, "format_bitrate": br,
        "video_index": 0,
        "video": {"width": w, "height": h, "codec_name": vcodec, "bit_rate": str(br)},
        "width": w, "height": h, "video_bitrate": br, "video_codec": vcodec,
        "fps": fps, "video_start": vstart,
        "audio": audio or [],
        "subtitles": subs or [],
    }


def audio(idx, lang, ch=6, br=448, codec="ac3", default=0):
    return {"index": idx, "language": lang, "channels": ch, "bitrate": br, "codec": codec,
            "title": "", "default": default, "start": 0.0}


def sub(idx, lang, codec="subrip", forced=0):
    return {"index": idx, "language": lang, "codec": codec, "title": "", "forced": forced,
            "start": 0.0}


def test_analyze_audio_sync_combines_best_video_best_audio_and_subs(tmp_path, monkeypatch):
    info_a = fake_info("A.mkv", br=9000, audio=[audio(0, "fra", 2, 128), audio(1, "eng", 6, 448)],
                       subs=[sub(0, "fra")])
    info_b = fake_info("B.mkv", br=5000, audio=[audio(0, "fra", 6, 448), audio(1, "eng", 2, 128)],
                       subs=[sub(0, "eng")])
    monkeypatch.setattr(rd, "_inspect_file", lambda p: info_a if str(p) == "A.mkv" else info_b)
    monkeypatch.setattr(rd, "estimate_audio_delay",
                        lambda *a, **k: {"ok": True, "delay_s": 0.5, "confidence": 0.9, "spread_s": 0.01})
    plan = rd.analyze_duplicate_pair("A.mkv", "B.mkv", tmp_path / "tmp")
    assert plan["mergeable"] is True and plan["method"] == "audio_sync"
    assert plan["chosen"] == "source" and plan["video"]["bitrate"] == 9000
    # B est en retard de 0.5 s sur A -> A decale de +0.5 s, B a 0
    assert plan["offsets"] == {"source": 0.5, "target": 0.0}
    audios = [e for e in plan["entries"] if e["type"] == "a"]
    # meilleur francais = B (6 canaux), meilleur anglais = A (6 canaux)
    fra = next(e for e in audios if e["language"] == "fra")
    eng = next(e for e in audios if e["language"] == "eng")
    assert fra["path"] == "B.mkv" and fra["offset_s"] == 0.0
    assert eng["path"] == "A.mkv" and eng["offset_s"] == 0.5
    assert audios[0]["language"] == "fra" and audios[0]["default"] is True
    subs = [e for e in plan["entries"] if e["type"] == "s"]
    assert {(s["path"], s["language"]) for s in subs} == {("A.mkv", "fra"), ("B.mkv", "eng")}


def test_analyze_3d_penalized_and_suspicious_refused(tmp_path, monkeypatch):
    info_3d = fake_info("Film (2020) 3D.mkv", w=3840, h=2160, br=20000, audio=[audio(0, "fra")])
    info_2d = fake_info("Film (2020).mkv", w=1920, h=1080, br=5000, audio=[audio(0, "fra")])
    monkeypatch.setattr(rd, "_inspect_file", lambda p: info_3d if "3D" in str(p) else info_2d)
    monkeypatch.setattr(rd, "estimate_audio_delay",
                        lambda *a, **k: {"ok": True, "delay_s": 0.0, "confidence": 0.9, "spread_s": 0.0})
    plan = rd.analyze_duplicate_pair("Film (2020) 3D.mkv", "Film (2020).mkv", tmp_path / "tmp")
    assert plan["mergeable"] is True and plan["chosen"] == "target"

    other = fake_info("Autre (1990).mkv", dur=3000.0, audio=[audio(0, "eng")])
    monkeypatch.setattr(rd, "_inspect_file", lambda p: info_2d if str(p) == "Film (2020).mkv" else other)
    monkeypatch.setattr(rd, "estimate_audio_delay",
                        lambda *a, **k: {"ok": False, "reason": "correlation insuffisante"})
    monkeypatch.setattr(rd, "_frames_match", lambda *a, **k: False)
    plan2 = rd.analyze_duplicate_pair("Autre (1990).mkv", "Film (2020).mkv", tmp_path / "tmp2")
    assert plan2["mergeable"] is False and "non confirmé" in plan2["reason"]


def test_analyze_cadence_pal_detected_and_no_import_other(tmp_path, monkeypatch):
    info_a = fake_info("A.mkv", dur=6600.0, fps=23.976, audio=[audio(0, "fra", 6, 640)],
                       subs=[sub(0, "fra")])
    info_b = fake_info("B.mkv", dur=6334.0, fps=25.0, audio=[audio(0, "fra", 2, 192), audio(1, "deu", 2)],
                       subs=[sub(0, "eng")])
    monkeypatch.setattr(rd, "_inspect_file", lambda p: info_a if str(p) == "A.mkv" else info_b)
    monkeypatch.setattr(rd, "estimate_audio_delay",
                        lambda *a, **k: {"ok": False, "reason": "correlation insuffisante"})
    monkeypatch.setattr(rd, "_frames_match", lambda *a, **k: False)
    plan = rd.analyze_duplicate_pair("A.mkv", "B.mkv", tmp_path / "tmp")
    assert plan["mergeable"] is True and plan["method"] == "cadence"
    assert plan["import_other"] is False
    chosen_file = "A.mkv" if plan["chosen"] == "source" else "B.mkv"
    assert all(e["path"] == chosen_file for e in plan["entries"])


def test_merge_duplicate_installs_backs_up_and_resolves_proposals(tmp_path, monkeypatch):
    cfg = make_cfg(tmp_path); init_db(cfg.state_dir)
    movies = tmp_path / "Movies"; movies.mkdir()
    source = movies / "Ancien (2020).mkv"; source.write_bytes(b"source-old")
    target = movies / "Nouveau (2020).mkv"; target.write_bytes(b"target-old")
    replace_rename_proposals(cfg.state_dir, [
        {"rating_key": "1", "library": "Movies", "old_path": str(source), "new_path": str(target),
         "old_name": source.name, "new_name": target.name, "original_title": "Nouveau", "year": 2020,
         "tmdb_id": 1},
        {"rating_key": "2", "library": "Movies", "old_path": str(target),
         "new_path": str(movies / "Autre.mkv"), "old_name": target.name, "new_name": "Autre.mkv",
         "original_title": "Autre", "year": 2020, "tmdb_id": 2},
    ])
    update_rename_proposal(cfg.state_dir, "1", "failed", "un fichier du même nom existe déjà à la destination")
    update_rename_proposal(cfg.state_dir, "2", "failed", "un fichier du même nom existe déjà à la destination")
    entries = [{"path": str(source), "type": "v", "type_index": 0, "offset_s": 0.0, "_start": 0.0},
               {"path": str(source), "type": "a", "type_index": 0, "language": "fra",
                "title": "Français", "default": True, "offset_s": 0.0, "_start": 0.0}]
    plan = {"mergeable": True, "reason": None, "method": "audio_sync", "chosen": "source",
            "delta_s": 0.0, "warnings": [], "video": {"file": "source", "width": 1920, "height": 1080,
                                                      "codec": "hevc", "bitrate": 9000, "fps": 23.976},
            "audio": [{"language": "fra", "origin": "chosen", "channels": 6, "codec": "ac3",
                       "bitrate": 448}],
            "subtitles": [], "import_other": False, "entries": entries}
    monkeypatch.setattr(rd, "analyze_duplicate_pair", lambda *a, **k: plan)
    monkeypatch.setattr(rd, "graft_remux_synced", lambda out, e, title, **k: Path(out).write_bytes(b"merged-new"))
    monkeypatch.setattr(rd, "verify_duplicate_output", lambda *a, **k: {"ok": True, "reason": None})
    prop = next(p for p in get_rename_proposals(cfg.state_dir) if p["rating_key"] == "1")
    res = rd.merge_duplicate_proposal(cfg, prop)
    assert res["ok"] is True
    assert target.read_bytes() == b"merged-new" and not source.exists()
    backups = {p.name: p.read_bytes() for p in (tmp_path / "delme" / "remplaces").rglob("*.mkv")}
    assert backups[source.name] == b"source-old" and backups[target.name] == b"target-old"
    by_key = {p["rating_key"]: p for p in get_rename_proposals(cfg.state_dir)}
    assert by_key["1"]["status"] == "applied" and "doublons fusionnés" in by_key["1"]["message"]
    assert by_key["2"]["status"] == "applied" and "fusionné" in by_key["2"]["message"]


def test_merge_failure_keeps_originals_and_marks_message(tmp_path, monkeypatch):
    cfg = make_cfg(tmp_path); init_db(cfg.state_dir)
    movies = tmp_path / "Movies"; movies.mkdir()
    source = movies / "Ancien (2020).mkv"; source.write_bytes(b"source-old")
    target = movies / "Nouveau (2020).mkv"; target.write_bytes(b"target-old")
    replace_rename_proposals(cfg.state_dir, [{
        "rating_key": "1", "library": "Movies", "old_path": str(source), "new_path": str(target),
        "old_name": source.name, "new_name": target.name, "original_title": "Nouveau",
        "year": 2020, "tmdb_id": 1}])
    update_rename_proposal(cfg.state_dir, "1", "failed", "un fichier du même nom existe déjà à la destination")
    monkeypatch.setattr(rd, "analyze_duplicate_pair", lambda *a, **k: {"mergeable": False, "reason": "contenu différent"})
    prop = get_rename_proposals(cfg.state_dir)[0]
    res = rd.merge_duplicate_proposal(cfg, prop)
    assert res["ok"] is False and "contenu différent" in res["message"]
    assert source.read_bytes() == b"source-old" and target.read_bytes() == b"target-old"
    p = get_rename_proposals(cfg.state_dir)[0]
    assert p["status"] == "failed" and "existe déjà" in p["message"] and "fusion impossible" in p["message"]
