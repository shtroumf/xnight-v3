"""Chef d'orchestre : plan du dimanche (22:00 -> 00:55) et nuit quotidienne (01:00)."""
from __future__ import annotations

import logging
import threading
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from .config import Config
from .db import connect, set_module_status
from .ip_watch import check_public_ip, get_meta_value, set_meta_value
from .night_job import run_night_job
from .night_store import create_night_run, get_night_run, latest_in_progress
from .plan_job import build_plan
from .plan_store import get_plan, week_start_for

log = logging.getLogger(__name__)


def _sunday_window_week(now_local: datetime, config: Config):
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


def _in_night_window(now_local: datetime, config: Config) -> bool:
    nh, nm = (int(x) for x in config.night_time.split(":"))
    eh, em = (int(x) for x in config.night_end.split(":"))
    t = now_local.time()
    if nh < eh:
        return time(nh, nm) <= t <= time(eh, em)
    return t >= time(nh, nm) or t <= time(eh, em)


class Orchestrator:
    def __init__(self, config: Config, poll_seconds: float = 20.0) -> None:
        self.config = config
        self._poll = poll_seconds
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._busy = False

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
                self._tick(datetime.now(tz))
            except Exception:
                log.exception("erreur du chef d'orchestre")

    def _tick(self, now: datetime) -> None:
        if self._busy:
            return
        state = self.config.state_dir
        ih, im = (int(x) for x in self.config.ip_check_time.split(":"))
        today = now.date().isoformat()
        if now.time() >= time(ih, im) and get_meta_value(state, "ip_daily_date") != today:
            try:
                check_public_ip(self.config)
            finally:
                set_meta_value(state, "ip_daily_date", today)
        week_start = _sunday_window_week(now, self.config)
        if week_start is not None and not _week_already_planned(state, week_start):
            self._busy = True
            try:
                log.info("dimanche : demarrage du plan de la semaine du %s", week_start)
                try:
                    check_public_ip(self.config)
                except Exception:
                    pass
                result = build_plan(self.config, now_local=now, pacing_enabled=True)
                log.info("plan %s : %s (%s films, %s suppleantes)", result["week_start"],
                         result["status"], len(result["plan"]), len(result["spares"]))
            finally:
                self._busy = False
            return
        in_progress = latest_in_progress(state)
        if in_progress:
            self._busy = True
            try:
                log.info("reprise de la nuit %s laissee en cours", in_progress["night_date"])
                run_night_job(self.config, in_progress["night_date"])
            finally:
                self._busy = False
            return
        if not _in_night_window(now, self.config):
            return
        today = now.date().isoformat()
        if get_night_run(state, today):
            return
        ws = week_start_for(now)
        plan_state = get_plan(state, ws)
        entry_today = next((e for e in plan_state["plan"] if e.get("day_date") == today), None)
        if entry_today is None:
            if plan_state["runs"]:
                create_night_run(state, today, None, ws.isoformat(), status="empty", step="plan",
                                 reason="Nuit vide — aucun film retenu au plan pour ce jour.")
                set_module_status(state, "orchestrateur", "idle")
            else:
                try:
                    set_module_status(state, "orchestrateur", "waiting", "En attente du plan de la semaine")
                except Exception:
                    pass
            return
        self._busy = True
        try:
            log.info("nuit %s : demarrage pour %s", today, entry_today.get("title"))
            try:
                check_public_ip(self.config)
            except Exception:
                pass
            run_night_job(self.config, today, entry_today, ws.isoformat())
        finally:
            self._busy = False