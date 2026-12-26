import importlib.util
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "measure_panel.py"
spec = importlib.util.spec_from_file_location("measure_panel", SCRIPT)
mp = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mp)

SAMPLE = """Input #0, mpegts, from 'http://host/movie/SECRET/TOKEN/1.mp4?token=XYZ':
  Duration: 01:43:06.17, start: 0.101000, bitrate: 1491 kb/s
  Program 1
  Stream #0:0[0x100]: Video: h264 (High), yuv420p, 1720x720, 24 fps
  Stream #0:1[0x101]: Audio: aac (LC), 44100 Hz, stereo, fltp, 173 kb/s
  Stream #0:2[0x102]: Data: timed_id3
"""


def test_parse_ffmpeg_info_extracts_tracks_and_masks_url():
    info = mp.parse_ffmpeg_info(SAMPLE)
    assert info["format"] == "mpegts"
    assert info["duration"] == "01:43:06.17"
    assert info["bitrate_kbps"] == 1491
    assert [s["type"] for s in info["streams"]] == ["Video", "Audio", "Data"]
    assert "Video: h264" in info["streams"][0]["raw"]
    assert "SECRET" not in str(info)
    assert "XYZ" not in str(info)


def test_mask_text_and_query_hide_credentials():
    s = "GET http://h/movie/A/B/1.mp4?token=TOP&fid=1 password=HIDE"
    out = mp.mask_query(mp.mask_text(s))
    assert "http" not in out
    assert "TOP" not in out
    assert "HIDE" not in out
