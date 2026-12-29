import logging
from pathlib import Path

from app.logging_setup import setup_logging
from app.logs_view import log_file_path, tail_log


def test_setup_logging_writes_redacted_file_and_tail_newest_first(tmp_path):
    log_file = log_file_path(tmp_path)
    setup_logging(("super-secret",), log_file=log_file)
    logger = logging.getLogger("xnight.test")
    logger.info("premier événement")
    logger.warning("second avec super-secret dans le texte")
    for h in logging.getLogger().handlers:
        h.flush()
    assert log_file.exists()
    raw = log_file.read_text(encoding="utf-8")
    assert "premier événement" in raw and "super-secret" not in raw and "***" in raw
    data = tail_log(log_file, max_lines=10)
    assert data["exists"] is True and data["returned"] == 2
    assert data["lines"][0].startswith("202") and "second" in data["lines"][0]
    assert data["lines"][1].endswith("premier événement")
    # remise a plat des handlers pour ne pas polluer les autres tests
    root = logging.getLogger()
    for h in root.handlers[:]:
        try:
            h.close()
        except Exception:
            pass
    root.handlers[:] = []


def test_tail_log_missing_returns_empty(tmp_path):
    data = tail_log(tmp_path / "absent.log", max_lines=5)
    assert data["exists"] is False and data["lines"] == []
