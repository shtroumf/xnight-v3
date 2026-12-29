"""Renommage de la bibliotheque Plex au format Titre original (annee).mkv (apercu puis validation)."""
from __future__ import annotations

import logging
import os
import shutil
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from .config import Config, redact
from .db import set_module_status
from .night_utils import (choose_release_title, is_latin_text, publish_filename,
                          safe_filename)
from .plex_library import PlexLibraryClient, get_cached_details, resolve_local_path, summarize_item
from .repair_store import (get_rename_proposals, replace_rename_proposals, update_rename_proposal)
from .tmdb import TmdbClient

log = logging.getLogger(__name__)


def _status(config: Config, status: str, activity: str | None = None, progress: float | None = None,
            error_detail: str | None = None) -> None:
    try:
        set_module_status(config.state_dir, "renommage", status, activity, progress,
                          error_detail=error_detail)
    except Exception:
        pass


def is_latin(text: str) -> bool:
    return is_latin_text(text)


def choose_original_title(original_title: str | None, english_title: str | None, fallback: str | None,
                          original_language: str | None = None,
                          french_title: str | None = None) -> str:
    return choose_release_title(original_title, original_language, english_title,
                                french_title if french_title is not None else fallback, fallback)


def _section_root(config: Config, library: str) -> Path:
    return Path(config.plex_anime_dir) if library == "Anime" else Path(config.plex_movies_dir)


def build_rename_proposals(config: Config, max_workers: int = 6) -> dict:
    state = config.state_dir
    log.info("renommage : préparation des propositions — début")
    _status(config, "working", "Préparation des renommages — lecture de Plex")
    try:
        plex = PlexLibraryClient(config.plex_url, config.plex_token)
        tmdb = TmdbClient(config.tmdb_api_key, state)
        sections = plex.movie_sections(tuple(config.plex_sections))
        entries = []
        for sec in sections:
            for it in plex.section_items(sec["key"]):
                entries.append((sec["title"], it))
        total = len(entries)
        details: dict[str, dict | None] = {}
        if entries:
            with ThreadPoolExecutor(max_workers=max_workers) as pool:
                futs = {pool.submit(get_cached_details, state, plex, str(it.get("ratingKey")), it.get("updatedAt")): str(it.get("ratingKey")) for _, it in entries}
                done = 0
                for fut in as_completed(futs):
                    rk = futs[fut]
                    try:
                        details[rk] = fut.result()
                    except Exception:
                        details[rk] = None
                    done += 1
                    if done % 25 == 0 or done == total:
                        _status(config, "working", "Métadonnées Plex — " + str(done) + "/" + str(total), done / max(1, total))
        proposals = []
        skipped = 0
        for idx, (lib, it) in enumerate(entries, 1):
            detail = details.get(str(it.get("ratingKey")))
            if not detail:
                skipped += 1
                continue
            summary = summarize_item(detail, lib)
            old_path = resolve_local_path(summary.get("file_path") or "", lib, config)
            tmdb_id = summary.get("tmdb_id")
            english_title = None
            original_language = None
            orig_title = summary.get("original_title")
            french_title = summary.get("title")
            if tmdb_id:
                en = tmdb.movie_details(int(tmdb_id), "en-US")
                if en:
                    orig_title = en.get("original_title") or orig_title
                    english_title = en.get("title")
                    original_language = en.get("original_language")
                fr = tmdb.movie_details(int(tmdb_id), "fr-FR")
                if fr and fr.get("title"):
                    french_title = fr.get("title")
            chosen = choose_release_title(orig_title, original_language, english_title,
                                          french_title, summary.get("title"))
            if not chosen or not is_latin(chosen):
                skipped += 1
                continue
            fname = publish_filename(chosen, summary.get("title"), summary.get("year"))
            target = _section_root(config, lib) / fname
            if old_path.parent == target.parent and old_path.name == fname:
                continue
            if not old_path.exists():
                skipped += 1
                continue
            proposals.append({
                "rating_key": str(summary["rating_key"]), "library": lib,
                "old_path": str(old_path), "new_path": str(target),
                "old_name": old_path.name, "new_name": fname,
                "original_title": chosen, "year": summary.get("year"), "tmdb_id": tmdb_id,
            })
            if idx % 25 == 0:
                _status(config, "working", "Renommages proposés — " + str(idx) + "/" + str(total), idx / max(1, total))
        replace_rename_proposals(state, proposals)
        _status(config, "idle")
        log.info("renommage : %s proposition(s) calculée(s) sur %s films Plex (%s ignoré(s))",
                 len(proposals), total, skipped)
        return {"ok": True, "proposals": len(proposals), "total": total, "skipped": skipped}
    except Exception as exc:
        log.warning("renommage : préparation en échec (%s)", type(exc).__name__)
        detail = ("Préparation des renommages impossible (" + type(exc).__name__ +
                  (": " + redact(str(exc), config.secret_values())[:300] if str(exc) else "") + ").\n"
                  "Vérifier l'accès à Plex, la clé TMDB et les chemins des bibliothèques.")
        _status(config, "error", "Préparation des renommages en échec — " + type(exc).__name__,
                error_detail=detail)
        return {"ok": False, "error": type(exc).__name__}


def apply_rename(config: Config, rating_key: str) -> dict:
    state = config.state_dir
    prop = next((p for p in get_rename_proposals(state) if str(p["rating_key"]) == str(rating_key)), None)
    if not prop:
        return {"ok": False, "message": "proposition introuvable"}
    if prop["status"] == "applied":
        return {"ok": True, "message": "déjà renommé"}
    old = Path(prop["old_path"]); new = Path(prop["new_path"])
    if not old.exists():
        update_rename_proposal(state, rating_key, "failed", "fichier d'origine introuvable")
        return {"ok": False, "message": "fichier d'origine introuvable"}
    if new.exists():
        update_rename_proposal(state, rating_key, "failed", "un fichier du même nom existe déjà à la destination")
        return {"ok": False, "message": "destination déjà occupée"}
    try:
        new.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.replace(str(old), str(new))
        except OSError:
            shutil.move(str(old), str(new))
        update_rename_proposal(state, rating_key, "applied", "renommé", new_path=str(new), old_path=str(old))
        log.info("renommage : %s -> %s", old.name, new.name)
        return {"ok": True, "message": "renommé : " + new.name}
    except Exception as exc:
        update_rename_proposal(state, rating_key, "failed", "échec du déplacement (" + type(exc).__name__ + ")")
        log.warning("renommage : échec %s -> %s (%s)", old.name, new.name, type(exc).__name__)
        return {"ok": False, "message": "échec du déplacement"}


def apply_renames(config: Config, rating_keys: list[str]) -> dict:
    keys = []
    for key in rating_keys or []:
        k = str(key)
        if k and k not in keys:
            keys.append(k)
    ok = 0
    failed = 0
    total = len(keys)
    log.info("renommage : lot de %s film(s) — début", total)
    _status(config, "working", "Application des renommages…", 0.0 if total else None)
    try:
        for idx, key in enumerate(keys, 1):
            _status(config, "working", "Renommage " + str(idx) + "/" + str(total),
                    idx / max(1, total))
            res = apply_rename(config, key)
            if res.get("ok"):
                ok += 1
            else:
                failed += 1
    finally:
        _status(config, "idle")
    log.info("renommage : lot terminé — %s renommé(s), %s échec(s)", ok, failed)
    return {"ok": True, "applied": ok, "failed": failed}


def apply_all_renames(config: Config) -> dict:
    proposals = [p for p in get_rename_proposals(config.state_dir) if p["status"] == "proposed"]
    return apply_renames(config, [str(p["rating_key"]) for p in proposals])