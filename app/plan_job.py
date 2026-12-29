"""Travail du dimanche : catalogue -> TMDB -> selection -> pre-examen -> plan fige."""
from __future__ import annotations

import logging
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from types import SimpleNamespace

from .catalog_parse import normalize_title
from .catalog_query import get_declinaisons_for_film, get_french_film_candidates
from .catalog_store import Declinaison, FilmCandidate, save_catalog_snapshot
from .db import set_module_status, utc_now
from .gateway import Pacer, PanelGateway, TimeBudgetExceeded
from .panel_client import PanelClient
from .plan_store import save_plan
from .planning import PlanSelector, RankedCandidate, rank_candidates
from .plex import PlexClient
from .preexam import run_preexam
from .tmdb import TmdbClient
from .wishes import active_wishes, update_wish, wish_to_plan_entry

log = logging.getLogger(__name__)


def _wish_candidate(wish: dict, state_dir) -> FilmCandidate | None:
    decls = get_declinaisons_for_film(state_dir, [normalize_title(wish.get("title") or ""),
                                                  normalize_title(wish.get("original_title") or "")], wish.get("year"))
    usable = [d for d in decls if d.get("language_hint") == "vf" and d.get("quality_rank") in (0, 1)]
    if not usable:
        return None
    qval = {"4K": 3, "FHD": 2, "HD": 1, None: 0}
    best = min(usable, key=lambda d: (-qval.get(d.get("quality_hint"), 0), d.get("quality_rank") or 1, str(d.get("stream_id"))))
    decl = Declinaison(stream_id=str(best["stream_id"]), name=best.get("name") or "",
                       category_name=best.get("category_name") or "", ext=best.get("ext") or "mp4",
                       quality_label=best.get("quality_hint"),
                       quality_value=None, quality_rank=int(best.get("quality_rank") or 1),
                       language_hint="vf")
    return FilmCandidate(normalize_title(wish.get("title") or best.get("parsed_title") or ""),
                         wish.get("title") or best.get("parsed_title") or "", int(wish.get("year") or best.get("parsed_year")), [decl])


def _status(state_dir, module: str, status: str, activity: str | None = None, progress: float | None = None) -> None:
    try:
        set_module_status(state_dir, module, status, activity, progress)
    except Exception:
        log.exception("impossible de mettre a jour le module " + module)


def entry_from(rc: RankedCandidate, pre_exam: dict) -> dict:
    t = rc.tmdb
    return {
        "tmdb_id": rc.tmdb_id, "title": rc.title, "original_title": rc.original_title,
        "year": rc.year, "release_date": t.get("release_date"),
        "vote_average": t.get("vote_average"), "vote_count": t.get("vote_count"),
        "popularity": t.get("popularity"), "original_language": t.get("original_language"),
        "is_animation": rc.is_animation,
        "genre_ids": t.get("genre_ids") or [], "destination": rc.destination,
        "stream_id": pre_exam.get("stream_id") or rc.candidate.best.stream_id,
        "stream_name": pre_exam.get("stream_name") or rc.candidate.best.name,
        "quality_label": rc.candidate.quality_label,
        "quality_class": "FHD" if rc.quality_rank == 0 else "HD",
        "pre_exam": pre_exam,
    }


def window_deadline(now_local: datetime, config) -> float | None:
    hh, mm = (int(x) for x in config.sunday_end.split(":"))
    end = now_local.replace(hour=hh, minute=mm, second=0, microsecond=0)
    if end <= now_local:
        end = end + timedelta(days=1)
    return end.timestamp()


def build_plan(config, now_local: datetime | None = None, client: PanelClient | None = None,
               tmdb: TmdbClient | None = None, plex: PlexClient | None = None,
               pacing_enabled: bool = True, deadline: float | None = None,
               rng=None, max_candidates: int | None = None) -> dict:
    tz = ZoneInfo(config.tz)
    now_local = now_local or datetime.now(tz)
    if now_local.weekday() == 6:
        week_start = now_local.date() + timedelta(days=1)
    else:
        week_start = now_local.date() - timedelta(days=now_local.weekday())
    started_at = utc_now()
    state = config.state_dir
    client = client or PanelClient(config.panel_base_url, config.panel_stream_user, config.panel_stream_pass)
    tmdb = tmdb or TmdbClient(config.tmdb_api_key, state)
    plex = plex or PlexClient(config.plex_url, config.plex_token)
    gateway = PanelGateway(state)
    if deadline is None and pacing_enabled:
        deadline = window_deadline(now_local, config)
    pacer = Pacer(deadline=deadline, openings_planned=42,
                  min_delay_s=config.random_delay_min * 60, max_delay_s=config.random_delay_max * 60,
                  enabled=pacing_enabled, rng=rng)
    plan: list[dict] = []
    spares: list[dict] = []
    notes: list[str] = []
    status = "empty"
    reviewed = 0
    log.info("plan du dimanche : début pour la semaine du %s", week_start.isoformat())
    try:
        _status(state, "catalogue", "working", "Catalogue du panel (dimanche)")
        with gateway.lock("catalogue panel"):
            categories = client.vod_categories()
            streams = client.vod_streams()
        stats = save_catalog_snapshot(state, categories, streams)
        _status(state, "catalogue", "idle")
        log.info("catalogue : %s flux, %s categories", stats["streams"], stats["categories"])

        candidates = get_french_film_candidates(state)
        _status(state, "tmdb", "working", "Recherche TMDB (" + str(len(candidates)) + " films francais declares)")
        items = [(c.parsed_title, c.year) for c in candidates]
        matches = tmdb.lookup_many(
            items,
            progress=lambda d, t: _status(state, "tmdb", "working",
                                          "TMDB " + str(d) + "/" + str(t) + " films", d / max(1, t)),
        )
        _status(state, "tmdb", "idle")
        anim, live = rank_candidates(candidates, matches)
        log.info("selection : %s animations, %s films eligible", len(anim), len(live))
        selector = PlanSelector(anim, live)
        deadline_hit = False
        today_iso = now_local.date().isoformat()
        wish_by_tmdb: dict[int, int] = {}
        for wish in active_wishes(state):
            if len(plan) >= 7:
                break
            if deadline is not None and time.time() >= deadline:
                deadline_hit = True
                notes.append("fenetre du dimanche terminee avant les souhaits")
                break
            activity = str(wish.get("title") or "?") + " (" + str(wish.get("year") or "?") + ")"
            _status(state, "planificateur", "working", "Souhait — " + activity)
            try:
                present = plex.find_movie(wish.get("title"), wish.get("year"), wish.get("original_title"))
            except Exception:
                present = None
            if present:
                update_wish(state, wish["id"], status="satisfied", last_evaluated_at=utc_now(),
                            last_reason="Déjà dans Plex (" + str(present.get("library") or "?") + ") le " + today_iso)
                notes.append("Souhait " + activity + " deja dans Plex")
                continue
            cand = _wish_candidate(wish, state)
            if cand is None:
                update_wish(state, wish["id"], last_evaluated_at=utc_now(),
                            last_reason="Aucune version française déclarée au panel le " + today_iso)
                notes.append("Souhait " + activity + " : aucune version francaise au panel")
                continue
            _status(state, "pre_examen", "working", activity)
            _status(state, "ecoute_langue", "working", "Extraits — " + activity)
            try:
                result = run_preexam(client, cand, config, config.work_dir, gateway, pacer, deadline)
            except TimeBudgetExceeded:
                update_wish(state, wish["id"], last_evaluated_at=utc_now(),
                            last_reason="Fenêtre du dimanche terminée avant l'examen (" + today_iso + ")")
                notes.append("fenetre du dimanche terminee pendant un souhait")
                deadline_hit = True
                break
            finally:
                for mod in ("pre_examen", "ecoute_langue", "planificateur"):
                    _status(state, mod, "idle")
            if result.get("ok"):
                entry = wish_to_plan_entry(wish, wish, result)
                plan.append(entry)
                selector.accepted_plan.append(SimpleNamespace(is_animation=entry["is_animation"], sort_key=(-1,)))
                wish_by_tmdb[int(wish["tmdb_id"])] = int(wish["id"])
                update_wish(state, wish["id"], status="placed", placed_week=week_start.isoformat(),
                            last_evaluated_at=utc_now(), last_reason="Retenu au plan du dimanche " + today_iso)
                notes.append("Souhait retenu : " + activity)
            else:
                update_wish(state, wish["id"], last_evaluated_at=utc_now(),
                            last_reason="Pré-examen du " + today_iso + " : " + str(result.get("reason")))
                notes.append("Souhait " + activity + " : " + str(result.get("reason")))
        if deadline_hit:
            selector.anim = []
            selector.live = []
        while True:
            if max_candidates is not None and reviewed >= max_candidates:
                notes.append("limite d'essai atteinte")
                break
            nxt = selector.next_candidate()
            if nxt is None:
                break
            rc, kind = nxt
            reviewed += 1
            activity = rc.title + " (" + str(rc.year) + ")"
            _status(state, "plex_search", "working", "Presence Plex — " + activity)
            try:
                present = plex.find_movie(rc.title, rc.year, rc.original_title)
            except Exception:
                present = None
            _status(state, "plex_search", "idle")
            if present:
                notes.append(activity + " deja dans Plex (" + str(present.get("library")) + ")")
                continue
            _status(state, "planificateur", "working", "Pre-examen — " + activity)
            _status(state, "pre_examen", "working", activity)
            _status(state, "ecoute_langue", "working", "Extraits — " + activity)
            try:
                result = run_preexam(client, rc.candidate, config, config.work_dir, gateway, pacer, deadline)
            except TimeBudgetExceeded:
                notes.append("fenetre du dimanche terminee pendant le pre-examen")
                break
            finally:
                for mod in ("pre_examen", "ecoute_langue", "planificateur"):
                    _status(state, mod, "idle")
            if result.get("ok"):
                entry = entry_from(rc, result)
                selector.accept(rc, kind)
                if kind == "plan":
                    plan.append(entry)
                else:
                    spares.append(entry)
            else:
                notes.append(activity + " : " + str(result.get("reason")))
            if len(plan) >= 7 and len(spares) >= 3:
                break
        for idx, entry in enumerate(plan, start=1):
            wid = wish_by_tmdb.get(int(entry.get("tmdb_id") or 0))
            if wid:
                day = (week_start + timedelta(days=idx - 1)).isoformat()
                update_wish(state, wid, placed_date=day, last_evaluated_at=utc_now(),
                            last_reason="Planifié le " + day + " (semaine du " + week_start.isoformat() + ")")
        if len(plan) >= 7:
            status = "ready"
        elif plan:
            status = "partial"
        else:
            status = "empty"
    finally:
        for mod in ("catalogue", "tmdb", "plex_search", "planificateur", "pre_examen",
                    "ecoute_langue", "passerelle_panel"):
            _status(state, mod, "idle")
    save_plan(state, week_start, plan, spares, started_at, utc_now(), status,
              "; ".join(notes[-20:]) if notes else None)
    log.info("plan du dimanche : terminé — statut %s, %s film(s), %s suppléante(s), notes : %s",
             status, len(plan), len(spares), " ; ".join(notes[-20:]) if notes else "aucune")
    return {"week_start": week_start.isoformat(), "status": status,
            "plan": plan, "spares": spares, "notes": notes, "reviewed": reviewed}