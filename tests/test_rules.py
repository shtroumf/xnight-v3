from app.media import choose_positions, evaluate_language, parse_probe
from app.tmdb import match_tmdb

SAMPLE = """Input #0, mpegts, from 'http://h/x':
  Duration: 01:43:06.17, start: 0.10, bitrate: 1491 kb/s
  Stream #0:0[0x100]: Video: h264 (High), yuv420p, 1720x720, 24 fps
  Stream #0:1[0x101]: Audio: aac (LC), 44100 Hz, stereo, 173 kb/s (fra)
  Stream #0:2[0x102]: Subtitle: subrip (eng)
"""


def test_parse_probe_measures_resolution_tracks_and_languages():
    info = parse_probe(SAMPLE)
    assert info["format"] == "mpegts" and round(info["duration_s"], 2) == 6186.17
    assert info["bitrate_kbps"] == 1491
    assert info["video"]["width"] == 1720 and info["video"]["height"] == 720
    assert info["audio"][0]["language"] == "fra"
    assert info["subtitles"][0]["language"] == "eng"


def test_rule_c_language_verdicts():
    fr = {"language": "fr", "language_probability": 0.98, "has_speech": True}
    en = {"language": "en", "language_probability": 0.95, "has_speech": True}
    silence = {"language": "en", "language_probability": 0.37, "has_speech": False}
    assert evaluate_language([fr, fr, silence])[0] == "pass"
    assert evaluate_language([fr, en, fr])[0] == "fail"
    assert evaluate_language([fr, silence, silence])[0] == "need_more"
    assert evaluate_language([fr, silence, silence, silence, silence])[0] == "fail"


def test_choose_positions_default_and_extra():
    p = choose_positions(6186)
    assert p[:3] == [300, 2700, 4500]
    assert len(p) == 5 and len(set(p)) == 5
    assert len(choose_positions(300)) >= 3


def test_match_tmdb_requires_title_and_year_proximity():
    res = [
        {"id": 1, "title": "Dune", "original_title": "Dune", "release_date": "1984-12-14", "vote_count": 9000},
        {"id": 2, "title": "Dune", "original_title": "Dune", "release_date": "2021-09-15", "vote_count": 15000},
        {"id": 3, "title": "Dune : Deuxième partie", "original_title": "Dune: Part Two", "release_date": "2024-02-27", "vote_count": 8000},
    ]
    assert match_tmdb("Dune", 2021, res)["id"] == 2
    assert match_tmdb("Dune", 1984, res)["id"] == 1
    assert match_tmdb("Dune", 1999, res) is None
    assert match_tmdb("Dune : Deuxième partie", 2024, res)["id"] == 3
    assert match_tmdb("Dune", 2024, res) is None
