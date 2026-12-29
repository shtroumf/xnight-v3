from pathlib import Path

import app.repair_inspect as ri
from app.catalog_store import save_catalog_snapshot
from app.config import Config
from app.db import init_db
from app.plex_library import summarize_item, video_class
from app.repair_store import get_repair_state


def make_detail(rk, title, year, audio, subs, width=1920, height=800, bitrate=5000, file="/mnt/unraid/Videos/Movies/x.mkv"):
    streams = []
    idx = 0
    for a in audio:
        idx += 1
        streams.append({"index": idx, "streamType": 2, "languageTag": a[0], "channels": a[1], "codec": "ac3"})
    for s in subs:
        idx += 1
        streams.append({"index": idx, "streamType": 3, "languageTag": s, "codec": "srt"})
    return {
        "ratingKey": rk, "title": title, "originalTitle": title, "year": year,
        "Guid": [{"id": "tmdb://12345"}],
        "Media": [{"width": width, "height": height, "bitrate": bitrate, "videoCodec": "h264",
                   "Part": [{"file": file, "container": "mkv", "Stream": streams}]}],
    }


def make_cfg(tmp_path: Path) -> Config:
    return Config.from_env(env={
        "STATE_DIR": str(tmp_path / "state"), "WORK_DIR": str(tmp_path / "work"),
        "DELME_DIR": str(tmp_path / "delme"), "PLEX_MOVIES_DIR": str(tmp_path / "Movies"),
        "PLEX_ANIME_DIR": str(tmp_path / "Anime"), "TZ": "America/Toronto",
        "TMDB_API_KEY": "k", "PLEX_TOKEN": "t", "PANEL_STREAM_USER": "u", "PANEL_STREAM_PASS": "p",
    }, base_dir=tmp_path)


def seed_catalog(state):
    init_db(state)
    cats = [
        {"category_id": "1", "category_name": "FR ✪ ACTION"},
        {"category_id": "2", "category_name": "FR ✪ FILMS [VOSTFR]"},
        {"category_id": "3", "category_name": "EN ✪ MULTI-SUB [2025]"},
    ]
    streams = [
        {"stream_id": 1, "name": "FR ★ Film Test - 2024 [FHD]", "category_id": "1", "container_extension": "mkv"},
        {"stream_id": 2, "name": "FR ★ Film Test - 2024 [4K]", "category_id": "1", "container_extension": "mkv"},
        {"stream_id": 3, "name": "FR ★ Film Test - 2024 [HD]", "category_id": "2", "container_extension": "mkv"},
        {"stream_id": 4, "name": "EN ★ Film Test - 2024 [FHD]", "category_id": "3", "container_extension": "mkv"},
    ]
    save_catalog_snapshot(state, cats, streams)


def test_summarize_item_and_video_class():
    s = summarize_item(make_detail("1", "Film Test", 2024, [["fr-FR", 2], ["en-US", 2]], ["fr-FR"]), "Movies")
    assert s["tmdb_id"] == 12345 and s["audio"][0]["language"] == "fr"
    assert s["audio"][1]["language"] == "en" and s["subtitles"][0]["language"] == "fr"
    assert video_class(1920, 800) == 1080 and video_class(3840, 1606) == 2160 and video_class(1280, 720) == 720


def test_evaluate_film_cases_et_signaux(tmp_path):
    cfg = make_cfg(tmp_path); seed_catalog(cfg.state_dir)
    decls = ri.match_declinaisons(cfg.state_dir, "Film Test", "Film Test", 2024)
    assert len(decls) == 4
    # 1080p, stéréo FR + VO EN, aucun sous-titre -> image 4K, canaux possibles, sous-titres
    summary = summarize_item(make_detail("1", "Film Test", 2024, [["fr-FR", 2], ["en-US", 6]], []), "Movies")
    line = ri.evaluate_film(summary, tmp_path / "Movies" / "Film Test (2024).mkv", decls)
    keys = {c["key"] for c in line["cases"]}
    assert {"image", "audio_channels", "missing_subs"} <= keys
    assert line["status"] == "améliorable"
    # pas de piste française mais sous-titres FR -> améliorable + signal
    summary2 = summarize_item(make_detail("2", "Film Test", 2024, [["en-US", 6]], ["fr-FR"]), "Movies")
    line2 = ri.evaluate_film(summary2, tmp_path / "x.mkv", decls)
    keys2 = {c["key"] for c in line2["cases"]}
    assert "missing_fr_audio" in keys2
    assert {s["key"] for s in line2["signals"]} >= {"fr_subs_no_fr_voice"}


def test_evaluate_film_rien_a_signaler_renvoie_none(tmp_path):
    cfg = make_cfg(tmp_path); seed_catalog(cfg.state_dir)
    # declinaisons seulement 1080p FR et EN : fichier 4K avec FR 5.1 et sous-titres FR/EN
    init_db(cfg.state_dir)
    save_catalog_snapshot(cfg.state_dir, [{"category_id": "1", "category_name": "FR ✪ ACTION"}],
                          [{"stream_id": 1, "name": "FR ★ Film Test - 2024 [FHD]", "category_id": "1", "container_extension": "mkv"}])
    decls = ri.match_declinaisons(cfg.state_dir, "Film Test", "Film Test", 2024)
    summary = summarize_item(make_detail("3", "Film Test", 2024, [["fr-FR", 6], ["en-US", 6]], ["fr-FR", "en-US"], width=3840, height=1606), "Movies")
    assert ri.evaluate_film(summary, tmp_path / "x.mkv", decls) is None


class FakePlex:
    def __init__(self, url, token):
        pass

    def movie_sections(self, allowed):
        return [{"key": "2", "title": "Movies"}]

    def section_items(self, key):
        return [
            {"ratingKey": "1", "title": "Film Test", "originalTitle": "Film Test", "year": 2024, "updatedAt": "1"},
            {"ratingKey": "9", "title": "Inconnu au panel", "year": 1999, "updatedAt": "1"},
        ]


def test_run_inspection_saves_lines_and_handles_empty_catalog(tmp_path, monkeypatch):
    cfg = make_cfg(tmp_path)
    init_db(cfg.state_dir)
    res = ri.run_inspection(cfg)
    assert res["ok"] is False and "catalogue" in res["notes"]
    seed_catalog(cfg.state_dir)
    monkeypatch.setattr(ri, "PlexLibraryClient", FakePlex)
    detail = make_detail("1", "Film Test", 2024, [["fr-FR", 2]], [])
    monkeypatch.setattr(ri, "get_cached_details", lambda state, plex, rk, upd=None: detail if rk == "1" else None)
    res = ri.run_inspection(cfg)
    assert res["ok"] is True and res["lines"] == 1
    st = get_repair_state(cfg.state_dir)
    assert st["run"]["status"] == "success" and st["run"]["total_items"] == 2 and st["run"]["matched_items"] == 1
    assert len(st["lines"]) == 1 and st["lines"][0]["rating_key"] == "1"
    assert st["counts"]["améliorable"] == 1


def test_query_repair_lines_filters_sorts_and_paginates():
    from app.repair_store import query_repair_lines
    lines = [
        {"rating_key": "1", "plex_title": "Les Goonies", "original_title": "The Goonies", "year": 1985,
         "library": "Movies", "status": "améliorable", "width": 1920, "height": 1080,
         "bitrate_kbps": 5000, "audio": [{"language": "fr", "channels": 2}],
         "subtitles": [{"language": "fr"}], "cases": [{"key": "image", "label": "Image supérieure"}],
         "signals": [], "result_status": None},
        {"rating_key": "2", "plex_title": "Another Film", "original_title": "Another Film", "year": 2001,
         "library": "Anime", "status": "signalé", "width": 1280, "height": 720,
         "bitrate_kbps": 2000, "audio": [{"language": "fr", "channels": 6}, {"language": "en", "channels": 6}],
         "subtitles": [], "cases": [], "signals": [{"key": "missing_vo", "label": "VO absente"}],
         "result_status": "failed"},
    ]
    allr = query_repair_lines(lines, limit=1)
    assert allr["all_total"] == 2 and allr["total"] == 2 and len(allr["lines"]) == 1
    assert query_repair_lines(lines, q="goonies")["lines"][0]["rating_key"] == "1"
    assert query_repair_lines(lines, q="GOONIES")["total"] == 1
    assert query_repair_lines(lines, resolution="2160")["total"] == 0
    assert query_repair_lines(lines, resolution="1080")["lines"][0]["rating_key"] == "1"
    assert query_repair_lines(lines, audio_min=2)["lines"][0]["rating_key"] == "2"
    assert query_repair_lines(lines, channels_min=6)["total"] == 1
    assert query_repair_lines(lines, reason="missing_vo")["lines"][0]["rating_key"] == "2"
    assert query_repair_lines(lines, result="none")["lines"][0]["rating_key"] == "1"
    assert query_repair_lines(lines, year_min=2000)["lines"][0]["rating_key"] == "2"
    assert query_repair_lines(lines, sort="year", direction="desc")["lines"][0]["rating_key"] == "2"
    assert query_repair_lines(lines, sort="title", direction="asc")["lines"][0]["rating_key"] == "2"
    page2 = query_repair_lines(lines, limit=1, offset=1)
    assert page2["offset"] == 1 and len(page2["lines"]) == 1