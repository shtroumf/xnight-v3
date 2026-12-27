"""Chef d'orchestre : plan du dimanche automatique (22:00 -> 00:55)."""
from __future__ import annotations

import logging
import threading
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from .config import Config
from .db import connect
from .plan_job import build_plan

log = logging.getLogger(__name__)


def _sunday_window_week(now_local: datetime, config: Config):
    """Retourne le lundi de la semaine ciblee si on est dans la fenetre du dimanche, sinon None."""
    sh, sm = (int(x) for x in config.sunday_start.split(":"))
    eh, em = (int(x) for x in config.sunday_end.split(":"))
    start_t = time(sh, sm)
    end_t = time(eh, em)
    today = now_local.date()
    t = now_local.time()
    if now_local.weekday() == 6 and t >= start_t:
        return today + timedelta(days=1)
    if now_local.weekday() == 0 and t <= end_t:
        return today
    return None


def _week_already_planned(state_dir, week_start) -> bool:
    with connect(state_dir) as conn:
        row = conn.execute(
            "SELECT 1 FROM plan_runs WHERE week_start=? LIMIT 1", (week_start.isoformat(),)
        ).fetchone()
    return row is not None


class Orchestrator:
    def __init__(self, config: Config, poll_seconds: float = 20.0) -> None:
        self.config = config
        self._poll = poll_seconds
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._running_plan = False

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="xnight-orchestrator", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=5)

    def _loop(self) -> None:
        tz = ZoneInfo(self.config.tz)
        while not self._stop.wait(self._poll):
            try:
                now = datetime.now(tz)
                self._tick(now)
            except Exception:
                log.exception("erreur du chef d'orchestre")

    def _tick(self, now: datetime) -> None:
        week_start = _sunday_window_week(now, self.config)
        if week_start is None or self._running_plan:
            return
        if _week_already_planned(self.config.state_dir, week_start):
            return
        self._running_plan = True
        try:
            log.info("dimanche : demarrage du plan de la semaine du %s", week_start)
            result = build_plan(self.config, now_local=now, pacing_enabled=True)
            log.info("plan %s : %s (%s films, %s suppleantes)",
                     result["week_start"], result["status"], len(result["plan"]), len(result["spares"]))
        finally:
            self._running_plan = False
