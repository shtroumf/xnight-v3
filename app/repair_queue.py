"""File d'attente des gestes de reprise Plex, executes un par un en arriere-plan."""
from __future__ import annotations

import logging
import threading

from .config import Config
from .repair_actions import apply_repair_action
from .repair_store import (claim_next_repair_queue_item, finish_repair_queue_item,
                           recover_repair_queue)

log = logging.getLogger(__name__)


class RepairQueueWorker:
    """Traite la file FIFO ; partage le verrou des taches avec l'API web."""

    def __init__(self, config: Config, job_lock=None, poll_seconds: float = 1.0, apply_fn=None) -> None:
        self.config = config
        self._job_lock = job_lock
        self._poll = max(0.2, float(poll_seconds))
        self._apply = apply_fn or apply_repair_action
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        try:
            recovered = recover_repair_queue(self.config.state_dir)
            if recovered:
                log.info("file de reparation : %s action(s) interrompue(s) remise(s) en attente", recovered)
        except Exception:
            log.exception("recuperation de la file de reparation impossible")
        self._thread = threading.Thread(target=self._loop, name="xnight-repair-queue", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=5)

    def _loop(self) -> None:
        while not self._stop.wait(self._poll):
            try:
                self.process_once()
            except Exception:
                log.exception("erreur de la file de reparation")

    def process_once(self) -> bool:
        """Execute au plus une action en attente. Renvoie True si une action a ete traitee."""
        lock = self._job_lock
        if lock is not None and not lock.acquire(blocking=False):
            return False
        try:
            item = claim_next_repair_queue_item(self.config.state_dir)
            if not item:
                return False
            log.info("file réparations : action #%s — %s (%s) — %s — début",
                     item.get("id"), item.get("title"), item.get("year"), item.get("gesture"))
            try:
                res = self._apply(self.config, item["rating_key"], item["gesture"])
            except Exception as exc:
                log.exception("action de reparation %s en echec", item.get("id"))
                res = {"ok": False, "message": "erreur interne (" + type(exc).__name__ + ")"}
            ok = bool(res.get("ok"))
            message = str(res.get("message") or ("Réparation effectuée." if ok else "Échec"))
            finish_repair_queue_item(
                self.config.state_dir, item["id"],
                "success" if ok else "failed", message, res.get("delme_path"),
            )
            log.info("file réparations : action #%s — %s — %s",
                     item.get("id"), "réussie" if ok else "échec", message)
            return True
        finally:
            if lock is not None:
                lock.release()
