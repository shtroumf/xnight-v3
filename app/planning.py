"""Selection du plan : seuils TMDB, classement, equilibre films / animation."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from .catalog_store import FilmCandidate

MIN_VOTE_AVERAGE = 7.0
MIN_VOTE_COUNT = 200
TARGET_ANIM = 2
MAX_ANIM_PLAN = 3
TARGET_LIVE = 5
PLAN_NIGHTS = 7
SPARES = 3


def is_good_film(tmdb_item: dict) -> bool:
    try:
        return (float(tmdb_item.get("vote_average") or 0) >= MIN_VOTE_AVERAGE
                and int(tmdb_item.get("vote_count") or 0) >= MIN_VOTE_COUNT)
    except (TypeError, ValueError):
        return False


def _release_ordinal(item: dict) -> int:
    try:
        return date.fromisoformat(str(item.get("release_date") or "")[:10]).toordinal()
    except ValueError:
        return 0


def _year(item: dict) -> int | None:
    try:
        return int(str(item.get("release_date") or "")[:4])
    except ValueError:
        return None


@dataclass
class RankedCandidate:
    candidate: FilmCandidate
    tmdb: dict

    @property
    def tmdb_id(self) -> int:
        return int(self.tmdb["id"])

    @property
    def title(self) -> str:
        return str(self.tmdb.get("title") or self.candidate.parsed_title)

    @property
    def original_title(self) -> str:
        return str(self.tmdb.get("original_title") or self.title)

    @property
    def year(self) -> int:
        return _year(self.tmdb) or self.candidate.year

    @property
    def is_animation(self) -> bool:
        return 16 in (self.tmdb.get("genre_ids") or [])

    @property
    def quality_rank(self) -> int:
        return self.candidate.quality_rank

    @property
    def sort_key(self) -> tuple:
        return (
            self.quality_rank,
            -float(self.tmdb.get("vote_average") or 0),
            -int(self.tmdb.get("vote_count") or 0),
            -float(self.tmdb.get("popularity") or 0),
            -_release_ordinal(self.tmdb),
        )

    @property
    def destination(self) -> str:
        return "anime" if self.is_animation else "movies"


def rank_candidates(candidates: list[FilmCandidate], tmdb_matches: dict) -> tuple[list[RankedCandidate], list[RankedCandidate]]:
    seen_ids: set[int] = set()
    anim: list[RankedCandidate] = []
    live: list[RankedCandidate] = []
    for cand in candidates:
        item = tmdb_matches.get((cand.norm_title, cand.year))
        if not item or not is_good_film(item):
            continue
        tid = item.get("id")
        if tid in seen_ids:
            continue
        seen_ids.add(tid)
        rc = RankedCandidate(cand, item)
        (anim if rc.is_animation else live).append(rc)
    anim.sort(key=lambda r: r.sort_key)
    live.sort(key=lambda r: r.sort_key)
    return anim, live


class PlanSelector:
    """Choisit le prochain candidat a pre-examiner en gardant l'equilibre 2 anim / 5 films."""

    def __init__(self, anim: list[RankedCandidate], live: list[RankedCandidate]) -> None:
        self.anim = list(anim)
        self.live = list(live)
        self.accepted_plan: list[RankedCandidate] = []
        self.accepted_spares: list[RankedCandidate] = []
        self.rejected_keys: set[tuple[str, int, str]] = set()

    def _pop(self, queue: list[RankedCandidate], key: str) -> RankedCandidate | None:
        while queue:
            rc = queue.pop(0)
            if (rc.candidate.norm_title, rc.candidate.year, key) in self.rejected_keys:
                continue
            return rc
        return None

    def accept(self, rc: RankedCandidate, kind: str) -> None:
        if kind == "plan":
            self.accepted_plan.append(rc)
        else:
            self.accepted_spares.append(rc)

    def next_candidate(self) -> tuple[RankedCandidate, str] | None:
        plan = self.accepted_plan
        if len(plan) < PLAN_NIGHTS:
            live_n = sum(1 for r in plan if not r.is_animation)
            anim_n = len(plan) - live_n
            want_anim = None
            if not self.live:
                want_anim = True
            elif not self.anim:
                want_anim = False
            elif live_n < TARGET_LIVE or anim_n < TARGET_ANIM:
                if live_n >= TARGET_LIVE:
                    want_anim = True
                elif anim_n >= TARGET_ANIM:
                    want_anim = False
                else:
                    dl = (TARGET_LIVE - live_n) / TARGET_LIVE
                    da = (TARGET_ANIM - anim_n) / TARGET_ANIM
                    want_anim = da > dl
            else:
                # cibles atteintes (5 + 2 = 7) normalement deja complet
                want_anim = anim_n < MAX_ANIM_PLAN
            if want_anim is True:
                rc = self._pop(self.anim, "plan")
                if rc is not None:
                    return rc, "plan"
                rc = self._pop(self.live, "plan")
                return (rc, "plan") if rc else None
            if want_anim is False:
                rc = self._pop(self.live, "plan")
                if rc is not None:
                    return rc, "plan"
                if anim_n < MAX_ANIM_PLAN:
                    rc = self._pop(self.anim, "plan")
                    return (rc, "plan") if rc else None
                return None
        if len(self.accepted_spares) >= SPARES:
            return None
        best = None
        source = None
        for queue, name in ((self.live, "live"), (self.anim, "anim")):
            if queue and (best is None or queue[0].sort_key < best.sort_key):
                best = queue[0]
                source = queue
        if best is None:
            return None
        source.pop(0)
        return best, "spare"
