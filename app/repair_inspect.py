"""Inspection de la bibliotheque Plex face au catalogue panel (declare)."""
from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor, as_completed

from .catalog_parse import normalize_title
from .catalog_query import get_declinaisons_for_film
from .config import Config, redact
from .db import connect, set_module_status
from .plex_library import (PlexLibraryClient, get_cached_details, resolve_local_path,
                           summarize_item, video_class)
from .repair_store import finish_repair_run, save_repair_lines, start_repair_run

log = logging.getLogger(__name__)

_QVALUE = {"4K": 2160, "FHD": 1080, "HD": 720, "SD": 480, None: 720}


def _status(config: Config, status: str, activity: str | None = None, progress: float | None = None,
            error_detail: str | None = None) -> None:
    try:
        set_module_status(config.state_dir, "inspection_plex", status, activity, progress,
                          error_detail=error_detail)
    except Exception:
        pass


def _slim(d: dict) -> dict:
    return {
        "stream_id": str(d.get("stream_id")), "name": d.get("name"),
        "ext": d.get("ext") or "mp4", "quality_label": d.get("quality_hint"),
        "quality_rank": d.get("quality_rank"), "language_hint": d.get("language_hint"),
        "category_name": d.get("category_name"), "sub_hint": bool(d.get("sub_hint")),
        "parsed_title": d.get("parsed_title"), "parsed_year": d.get("parsed_year"),
    }


def select_panel(decls: list[dict]) -> dict:
    usable = [d for d in decls if d.get("quality_rank") in (0, 1, None) and d.get("quality_rank") != 2]
    vf = [d for d in usable if d.get("language_hint") == "vf"]
    subs = [d for d in usable if d.get("sub_hint") or d.get("language_hint") == "vostfr"]
    vo = [d for d in usable if d.get("language_hint") not in ("vf", "vostfr", "unknown", None)]
    best_video = max(usable, key=lambda d: (_QVALUE.get(d.get("quality_hint"), 720), -(d.get("quality_rank") or 1)), default=None)
    best_fr = max(vf, key=lambda d: (_QVALUE.get(d.get("quality_hint"), 720), -(d.get("quality_rank") or 1)), default=None)
    best_sub = max(subs, key=lambda d: (_QVALUE.get(d.get("quality_hint"), 720), -(d.get("quality_rank") or 1)), default=None)
    best_vo = max(vo, key=lambda d: (_QVALUE.get(d.get("quality_hint"), 720), -(d.get("quality_rank") or 1)), default=None)
    return {"usable": usable, "vf": vf, "best_video": best_video, "best_fr": best_fr,
            "best_sub": best_sub, "best_vo": best_vo}


def evaluate_film(summary: dict, local_path, decls: list[dict]) -> dict | None:
    sel = select_panel(decls)
    usable = sel["usable"]
    is_avi = str(local_path).lower().endswith(".avi") or str(summary.get("container") or "").lower() == "avi"
    if is_avi:
        return {
            "rating_key": str(summary["rating_key"]), "library": summary.get("library"),
            "plex_title": summary.get("title"), "original_title": summary.get("original_title"),
            "year": summary.get("year"), "tmdb_id": summary.get("tmdb_id"),
            "file_path": summary.get("file_path"), "local_path": str(local_path),
            "container": summary.get("container"), "width": summary.get("width"),
            "height": summary.get("height"), "bitrate_kbps": summary.get("bitrate_kbps"),
            "video_codec": summary.get("video_codec"), "audio": summary.get("audio") or [],
            "subtitles": summary.get("subtitles") or [],
            "panel_match": {"declinaisons_count": len(usable)},
            "status": "non_traité", "cases": [],
            "signals": [{"key": "avi", "gesture": None, "label": "Non traité (format .avi)", "candidate": None}],
            "actions": [],
        }
    if not usable:
        return None
    audio = summary.get("audio") or []
    subs = summary.get("subtitles") or []
    fr_audio = [a for a in audio if a.get("language") == "fr"]
    has_fr_audio = bool(fr_audio)
    max_fr_ch = max((int(a.get("channels") or 0) for a in fr_audio), default=0)
    has_fr_sub = any(s.get("language") == "fr" for s in subs)
    has_en_sub = any(s.get("language") == "en" for s in subs)
    has_nonfr_audio = any(a.get("language") and a.get("language") != "fr" for a in audio)
    cur_class = video_class(summary.get("width"), summary.get("height"))
    cases, signals = [], []

    bv = sel["best_video"]
    if bv is not None and _QVALUE.get(bv.get("quality_hint"), 720) > cur_class:
        cases.append({"key": "image", "gesture": "improve_video",
                      "label": "Image supérieure déclarée par le panel (" + str(bv.get("quality_hint") or "?") + " contre " + str(cur_class) + "p actuel)",
                      "candidate": _slim(bv)})
    bf = sel["best_fr"]
    if has_fr_audio and 0 < max_fr_ch < 6 and bf is not None:
        cases.append({"key": "audio_channels", "gesture": "improve_audio",
                      "label": "Plus de canaux audio français possibles (actuel : " + str(max_fr_ch) + " canaux ; flux panel à mesurer)",
                      "candidate": _slim(bf)})
    if not has_fr_audio and bf is not None:
        cases.append({"key": "missing_fr_audio", "gesture": "add_fr_audio",
                      "label": "Aucune piste française dans ton fichier ; le panel en déclare une",
                      "candidate": _slim(bf)})
    bs = sel["best_sub"]
    if not (has_fr_sub or has_en_sub) and bs is not None:
        cases.append({"key": "missing_subs", "gesture": "add_fr_subs",
                      "label": "Ni sous-titres français ni anglais dans ton fichier ; le panel en déclare",
                      "candidate": _slim(bs)})
    bvo = sel["best_vo"]
    if has_fr_audio and not has_nonfr_audio and bvo is not None:
        signals.append({"key": "missing_vo", "gesture": "add_vo",
                        "label": "Version originale absente de ton fichier (le panel en a une)",
                        "candidate": _slim(bvo)})
    if has_fr_sub and not has_fr_audio:
        signals.append({"key": "fr_subs_no_fr_voice", "gesture": None,
                        "label": "Sous-titres français sans voix française dans ton fichier"})
    if not cases and not signals:
        return None
    return {
        "rating_key": str(summary["rating_key"]), "library": summary.get("library"),
        "plex_title": summary.get("title"), "original_title": summary.get("original_title"),
        "year": summary.get("year"), "tmdb_id": summary.get("tmdb_id"),
        "file_path": summary.get("file_path"), "local_path": str(local_path),
        "container": summary.get("container"), "width": summary.get("width"),
        "height": summary.get("height"), "bitrate_kbps": summary.get("bitrate_kbps"),
        "video_codec": summary.get("video_codec"), "audio": audio, "subtitles": subs,
        "panel_match": {"declinaisons_count": len(usable), "best_video": _slim(bv) if bv else None,
                        "best_fr": _slim(bf) if bf else None, "best_sub": _slim(bs) if bs else None,
                        "best_vo": _slim(bvo) if bvo else None},
        "status": "améliorable" if cases else "signalé", "cases": cases, "signals": signals,
        "actions": ["assemble", "relabel"],
    }


def match_declinaisons(state_dir, title: str | None, original_title: str | None, year: int | None) -> list[dict]:
    titles = [normalize_title(title or ""), normalize_title(original_title or "")]
    return get_declinaisons_for_film(state_dir, titles, year)


def run_inspection(config: Config, max_items: int | None = None, max_workers: int = 6) -> dict:
    state = config.state_dir
    run_id = start_repair_run(state)
    lines_count = 0
    total = 0
    log.info("inspection Plex : début")
    try:
        with connect(state) as conn:
            cat_count = conn.execute("SELECT COUNT(*) AS n FROM catalog_streams").fetchone()["n"]
        if not cat_count:
            finish_repair_run(state, run_id, "failed",
                              "Catalogue du panel vide : il est rafraîchi le dimanche (aucune inspection possible).",
                              0, 0, 0)
            _status(config, "error", "Inspection impossible — catalogue vide",
                    error_detail="Le catalogue du panel est vide.\n"
                                 "Utiliser le bouton « Forcer la mise à jour » dans l'onglet Catalogue, "
                                 "puis relancer « Inspecter ».")
            return {"ok": False, "notes": "catalogue vide"}
        plex = PlexLibraryClient(config.plex_url, config.plex_token)
        sections = plex.movie_sections(tuple(config.plex_sections))
        if not sections:
            finish_repair_run(state, run_id, "failed", "Aucune section Plex Movies/Anime trouvee.", 0, 0, 0)
            _status(config, "error", "Inspection impossible — aucune section Plex",
                    error_detail="Aucune section Plex Movies/Anime n'a été trouvée.\n"
                                 "Vérifier PLEX_URL, PLEX_TOKEN et PLEX_REPAIR_SECTIONS.")
            return {"ok": False, "notes": "aucune section"}
        all_items = []
        for sec in sections:
            for it in plex.section_items(sec["key"]):
                all_items.append((sec["title"], it))
        if max_items:
            all_items = all_items[:max_items]
        total = len(all_items)
        _status(config, "working", "Comparaison au catalogue — 0/" + str(total))
        matched = []
        unmatched = 0
        for idx, (lib, it) in enumerate(all_items, 1):
            decls = match_declinaisons(state, it.get("title"), it.get("originalTitle"), it.get("year"))
            file_l = ""
            try:
                file_l = ((it.get("Media") or [{}])[0].get("Part") or [{}])[0].get("file") or ""
            except Exception:
                file_l = ""
            if decls or str(file_l).lower().endswith(".avi"):
                matched.append((lib, it, decls))
            else:
                unmatched += 1
            if idx % 50 == 0 or idx == total:
                _status(config, "working", "Comparaison au catalogue — " + str(idx) + "/" + str(total), idx / max(1, total))
        details: dict[str, dict | None] = {}
        if matched:
            with ThreadPoolExecutor(max_workers=max_workers) as pool:
                futs = {pool.submit(get_cached_details, state, plex, str(it.get("ratingKey")), it.get("updatedAt")): str(it.get("ratingKey")) for _, it, _ in matched}
                done = 0
                for fut in as_completed(futs):
                    rk = futs[fut]
                    try:
                        details[rk] = fut.result()
                    except Exception:
                        details[rk] = None
                    done += 1
                    if done % 25 == 0 or done == len(futs):
                        _status(config, "working", "Métadonnées Plex — " + str(done) + "/" + str(len(futs)), done / max(1, len(futs)))
        lines = []
        skipped = 0
        for lib, it, decls in matched:
            detail = details.get(str(it.get("ratingKey")))
            if not detail:
                skipped += 1
                continue
            summary = summarize_item(detail, lib)
            local = resolve_local_path(summary.get("file_path") or "", lib, config)
            decls2 = match_declinaisons(state, summary.get("title") or it.get("title"),
                                        summary.get("original_title") or it.get("originalTitle"),
                                        summary.get("year") or it.get("year")) or decls
            line = evaluate_film(summary, local, decls2)
            if line:
                lines.append(line)
        save_repair_lines(state, lines)
        lines_count = len(lines)
        notes = "Non trouves au panel : " + str(unmatched) + " ; métadonnées Plex indisponibles : " + str(skipped)
        finish_repair_run(state, run_id, "success", notes, total, len(matched), lines_count)
        _status(config, "idle")
        log.info("inspection Plex : terminée — %s films Plex, %s trouvés au panel, %s lignes (%s)",
                 total, len(matched), lines_count, notes)
        return {"ok": True, "total": total, "matched": len(matched), "lines": lines_count, "notes": notes}
    except Exception as exc:
        log.warning("inspection Plex : échec (%s : %s)", type(exc).__name__,
                    redact(str(exc), config.secret_values())[:300])
        finish_repair_run(state, run_id, "failed", "Inspection impossible (" + type(exc).__name__ + ").", 0, 0, lines_count)
        _status(config, "error", "Inspection en échec",
                error_detail="Inspection Plex impossible (" + type(exc).__name__ + " : " +
                             redact(str(exc), config.secret_values())[:300] + ").\n"
                             "Vérifier l'accès à Plex, aux fichiers locaux et les logs du conteneur.")
        return {"ok": False, "notes": type(exc).__name__}