"""Point d'entrée du conteneur : serveur web + (plus tard) chef d'orchestre."""
from __future__ import annotations

import logging

import uvicorn

from .config import Config
from .db import init_db, reset_transient_modules
from .logging_setup import setup_logging
from .web import create_app


def main() -> None:
    config = Config.from_env()
    for directory in (config.state_dir, config.work_dir):
        directory.mkdir(parents=True, exist_ok=True)
    setup_logging(config.secret_values(), log_file=config.state_dir / "logs" / "xnight.log")
    log = logging.getLogger("xnight")
    log.info(
        "Démarrage xnight-v3 — interface http://0.0.0.0:%s (réseau local, sans mot de passe)",
        config.web_port,
    )
    init_db(config.state_dir)
    stale = reset_transient_modules(config.state_dir)
    if stale:
        log.warning("%s module(s) resté(s) en travail après l'arrêt précédent : remis à idle", stale)
    from .orchestrator import Orchestrator

    orchestrator = Orchestrator(config)
    orchestrator.start()
    app = create_app(config)
    from .repair_queue import RepairQueueWorker

    queue_worker = RepairQueueWorker(config, job_lock=app.state.job_lock)
    queue_worker.start()
    try:
        uvicorn.run(app, host="0.0.0.0", port=config.web_port, log_level="info", access_log=False,
                    log_config=None)
    finally:
        queue_worker.stop()
        orchestrator.stop()


if __name__ == "__main__":
    main()
