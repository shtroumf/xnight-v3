from pathlib import Path

from app.config import Config
from app.db import init_db
from app.repair_queue import RepairQueueWorker
from app.repair_store import (claim_next_repair_queue_item, enqueue_repair_action,
                              get_repair_queue, remove_repair_queue_item,
                              save_repair_lines)


def make_cfg(tmp_path: Path) -> Config:
    return Config.from_env(env={
        "STATE_DIR": str(tmp_path / "state"), "WORK_DIR": str(tmp_path / "work"),
        "DELME_DIR": str(tmp_path / "delme"), "PLEX_MOVIES_DIR": str(tmp_path / "Movies"),
        "PLEX_ANIME_DIR": str(tmp_path / "Anime"), "TZ": "America/Toronto",
        "TMDB_API_KEY": "k", "PLEX_TOKEN": "t", "PANEL_STREAM_USER": "u", "PANEL_STREAM_PASS": "p",
    }, base_dir=tmp_path)


def seed(tmp_path):
    cfg = make_cfg(tmp_path)
    init_db(cfg.state_dir)
    save_repair_lines(cfg.state_dir, [{
        "rating_key": "1", "library": "Movies", "plex_title": "Les Goonies",
        "original_title": "The Goonies", "year": 1985, "local_path": str(tmp_path / "Movies" / "x.mkv"),
        "file_path": "/x", "width": 1280, "height": 720, "bitrate_kbps": 2000,
        "audio": [{"language": "fr", "channels": 2}], "subtitles": [],
        "panel_match": {}, "status": "améliorable",
        "cases": [{"key": "audio_channels", "gesture": "improve_audio", "label": "x",
                   "candidate": {"stream_id": "1"}}],
        "signals": [], "actions": [],
    }])
    return cfg


def test_queue_fifo_process_and_remove(tmp_path):
    cfg = seed(tmp_path)
    id1 = enqueue_repair_action(cfg.state_dir, "1", "improve_audio", "Les Goonies", 1985, "Movies")
    id2 = enqueue_repair_action(cfg.state_dir, "1", "relabel", "Les Goonies", 1985, "Movies")
    q = get_repair_queue(cfg.state_dir)
    assert [i["id"] for i in q["pending"]] == [id1, id2]
    ok, _ = remove_repair_queue_item(cfg.state_dir, id2)
    assert ok and [i["id"] for i in q["pending"]] == [id1, id2]  # instantané précédent
    assert [i["id"] for i in get_repair_queue(cfg.state_dir)["pending"]] == [id1]

    calls = []

    def fake_apply(config, rating_key, gesture):
        calls.append((rating_key, gesture))
        return {"ok": True, "message": "fait"}

    worker = RepairQueueWorker(cfg, apply_fn=fake_apply)
    assert worker.process_once() is True
    assert calls == [("1", "improve_audio")]
    q = get_repair_queue(cfg.state_dir)
    assert q["pending"] == [] and q["running"] == []
    assert q["recent"][0]["status"] == "success" and q["recent"][0]["message"] == "fait"
    assert worker.process_once() is False

    # Une action en cours ne peut pas être retirée ; une panne la remet en attente.
    id3 = enqueue_repair_action(cfg.state_dir, "1", "relabel", "Les Goonies", 1985, "Movies")
    item = claim_next_repair_queue_item(cfg.state_dir)
    assert item["id"] == id3 and item["status"] == "running"
    ok, msg = remove_repair_queue_item(cfg.state_dir, id3)
    assert not ok and "en cours" in msg
    from app.repair_store import recover_repair_queue
    assert recover_repair_queue(cfg.state_dir) == 1
    assert get_repair_queue(cfg.state_dir)["pending"][0]["id"] == id3


def test_queue_records_failure(tmp_path):
    cfg = seed(tmp_path)
    enqueue_repair_action(cfg.state_dir, "1", "relabel", "Les Goonies", 1985, "Movies")
    worker = RepairQueueWorker(cfg, apply_fn=lambda c, rk, g: {"ok": False, "message": "raté",
                                                               "delme_path": "/delme/echecs/x"})
    assert worker.process_once() is True
    recent = get_repair_queue(cfg.state_dir)["recent"][0]
    assert recent["status"] == "failed" and recent["message"] == "raté"
    assert recent["delme_path"] == "/delme/echecs/x"
