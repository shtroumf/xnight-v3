"""Passerelle panel : verrou unique (une seule connexion) et rythme aleatoire."""
from __future__ import annotations

import random
import threading
import time
from contextlib import contextmanager
from pathlib import Path

from .db import set_module_status


class TimeBudgetExceeded(RuntimeError):
    pass


class PanelGateway:
    """Un seul verrou pour tout acces panel (processus + fichier pour l'hote)."""

    def __init__(self, state_dir) -> None:
        self._state_dir = Path(state_dir)
        self._lock = threading.Lock()
        self._lock_file = self._state_dir / "panel.lock"

    @contextmanager
    def lock(self, label: str = "acces panel"):
        self._lock.acquire()
        fh = None
        try:
            self._state_dir.mkdir(parents=True, exist_ok=True)
            fh = open(self._lock_file, "a+b")
            self._os_lock(fh)
            try:
                set_module_status(self._state_dir, "passerelle_panel", "working", label)
            except Exception:
                pass
            yield
        finally:
            try:
                set_module_status(self._state_dir, "passerelle_panel", "idle", None)
            except Exception:
                pass
            if fh is not None:
                try:
                    self._os_unlock(fh)
                finally:
                    fh.close()
            self._lock.release()

    @staticmethod
    def _os_lock(fh) -> None:
        try:
            import fcntl
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
        except ImportError:
            import msvcrt
            msvcrt.locking(fh.fileno(), msvcrt.LK_LOCK, 1)

    @staticmethod
    def _os_unlock(fh) -> None:
        try:
            import fcntl
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
        except ImportError:
            import msvcrt
            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)


class Pacer:
    """Espace les ouvertures de flux dans la fenetre avec des delais aleatoires."""

    def __init__(self, deadline: float | None, openings_planned: int,
                 min_delay_s: float, max_delay_s: float, enabled: bool = True,
                 rng: random.Random | None = None) -> None:
        self.deadline = deadline
        self.total = max(1, int(openings_planned))
        self.done = 0
        self.min_delay_s = max(0.0, float(min_delay_s))
        self.max_delay_s = max(self.min_delay_s, float(max_delay_s))
        self.enabled = enabled
        self._rng = rng or random.Random()

    def before_open(self) -> None:
        if not self.enabled:
            self.done += 1
            return
        now = time.time()
        if self.deadline is not None and now >= self.deadline:
            raise TimeBudgetExceeded("fenetre terminee")
        if self.done > 0:
            remaining_slots = max(1, self.total - self.done)
            gap = self._rng.uniform(self.min_delay_s, self.max_delay_s)
            if self.deadline is not None:
                remaining_time = max(0.0, self.deadline - now)
                cap = remaining_time / remaining_slots
                gap = min(gap, cap)
            if gap > 0:
                time.sleep(gap)
            if self.deadline is not None and time.time() >= self.deadline:
                raise TimeBudgetExceeded("fenetre terminee")
        self.done += 1
