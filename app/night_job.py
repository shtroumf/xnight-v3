"""Nuit 01:00 : verification Plex, examen, telechargement, fusion MKV, verification, publication.

Chaque etape est marquee dans night_runs.work_json ; en cas de panne, l'appel suivant
reprend a la premiere etape non terminee (fichier .part reprenable par HTTP Range).
Sur echec : rien n'est publie, les artefacts vont dans delme/echecs/ + explication.txt.
"""
from __future__ import annotations

import logging
import shutil
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from .catalog_query import get_streams_by_id
from .config import Config
from .db import set_module_status, utc_now
from .download import DownloadError, download_stream, fmt_bytes
from .gateway import PanelGateway
from . import mux as mux_mod
from .mux import (MAX_RESIDUAL_MS, MuxError, compute_sync_shifts_from_output, merge_tracks,
                  output_residuals, probe_media, select_tracks, verify_language_file,
                  verify_output_structure)
from .night_store import create_night_run, get_night_run, update_night_run
from .night_utils import (choose_release_title, move_failed_artifacts, publish_atomic,
                          publish_filename)
from .panel_client import PanelClient
from .plex import PlexClient
from .tmdb import TmdbClient

log = logging.getLogger(__name__)

NIGHT_MODULES = ("plex_search", "pre_examen", "telechargement", "synchro_fusion",
                 "verification", "publication", "passerelle_panel", "orchestrateur")


class NightFailure(RuntimeError):
    def __init__(self, reason: str, step: str, module: str | None = None) -> None:
        super().__init__(reason)
        self.reason = reason
        self.step = step
        self.module = module


def _status(state_dir, module: str, status: str, activity: str | None = None, progress: float | None = None,
            error_detail: str | None = None) -> None:
    try:
        set_module_status(state_dir, module, status, activity, progress, error_detail=error_detail)
    except Exception:
        pass


def _reset_modules(state_dir) -> None:
    for m in NIGHT_MODULES:
        _status(state_dir, m, "idle")


def _finish_failure(config: Config, entry: dict, night_date: str, work: dict, failure: NightFailure) -> dict:
    state = config.state_dir
    log.warning("nuit %s — %s — échec à l'étape %s : %s", night_date,
                str(entry.get("title") or "?"), failure.step, failure.reason)
    sid = str(entry.get("stream_id"))
    ext = work.get("ext") or "mp4"
    dl_dir = Path(config.work_dir) / "downloads"
    paths = [work.get("source_path"), dl_dir / f"{sid}.source.{ext}.part", work.get("merged_path")]
    event_dir = move_failed_artifacts(config.delme_dir, entry, night_date, failure.step,
                                      failure.reason, paths)
    work["failed_step"] = failure.step
    work["failure_reason"] = failure.reason
    _reset_modules(state)
    module = failure.module if failure.module in NIGHT_MODULES else "orchestrateur"
    detail = (
        "Film : " + str(entry.get("title") or "?") + " (" + str(entry.get("year") or "?") + ")\n"
        "Étape : " + str(failure.step) + "\n"
        "Raison : " + str(failure.reason) + "\n"
        "Dossier : " + str(event_dir) + "\n"
        "Rien n'a été publié dans Plex ; les artefacts et explication.txt sont dans ce dossier."
    )
    _status(state, module, "error", "Échec — " + failure.reason, error_detail=detail)
    update_night_run(state, night_date, status="failed", step=failure.step,
                     reason=failure.reason, delme_path=str(event_dir), work=work)
    return get_night_run(state, night_date)


def _succeeded(config: Config, entry: dict, night_date: str, work: dict) -> dict:
    state = config.state_dir
    dest = work.get("published_path") or "?"
    reason = "Publié dans Plex : " + str(dest)
    _reset_modules(state)
    update_night_run(state, night_date, status="success", step="termine",
                     reason=reason, published_path=str(dest), work=work)
    for key in ("source_path", "merged_path"):
        p = work.get(key)
        if p:
            try:
                Path(p).unlink(missing_ok=True)
            except Exception:
                pass
    return get_night_run(state, night_date)


def run_night_job(config: Config, night_date: str, entry: dict | None = None,
                  week_start: str | None = None, force_language: bool = False,
                  client: PanelClient | None = None, plex: PlexClient | None = None) -> dict:
    state = config.state_dir
    run = get_night_run(state, night_date)
    if run is not None and run["status"] != "in_progress":
        return run
    if run is None:
        if entry is None:
            raise ValueError("entry requis pour une nouvelle nuit")
        create_night_run(state, night_date, entry, week_start, status="in_progress", step="debut")
        run = get_night_run(state, night_date)
        work = {"entry": entry, "force_language": bool(force_language), "steps": {}}
        update_night_run(state, night_date, work=work)
    else:
        work = run.get("work") or {}
        entry = entry or work.get("entry") or {
            "title": run.get("title"), "original_title": run.get("original_title"),
            "year": run.get("year"), "stream_id": run.get("stream_id"), "destination": "movies"}
        work.setdefault("entry", entry)
        work.setdefault("steps", {})
        force_language = force_language or bool(work.get("force_language"))
    work["force_language"] = bool(force_language)
    Path(config.work_dir).mkdir(parents=True, exist_ok=True)
    steps = work["steps"]
    title = str(entry.get("title") or "?") + " (" + str(entry.get("year") or "?") + ")"
    year = entry.get("year")
    sid = str(entry.get("stream_id"))
    state_dir = state
    _reset_modules(state_dir)
    client = client or PanelClient(config.panel_base_url, config.panel_stream_user, config.panel_stream_pass)
    plex = plex or PlexClient(config.plex_url, config.plex_token)
    gateway = PanelGateway(state_dir)

    def mark(step: str) -> None:
        steps[step] = utc_now()
        work["step"] = step
        update_night_run(state_dir, night_date, step=step, work=work)
        log.info("nuit %s — %s : étape %s terminée", night_date, title, step)

    english_title = entry.get("english_title")
    if (str(entry.get("original_language") or "").strip().lower() not in ("en", "fr")
            and not english_title and entry.get("tmdb_id") and config.tmdb_api_key):
        try:
            details = TmdbClient(config.tmdb_api_key, state_dir).movie_details(int(entry["tmdb_id"]), "en-US")
            if details:
                english_title = details.get("title")
        except Exception:
            english_title = None
    release_title = choose_release_title(
        entry.get("original_title") or entry.get("title"), entry.get("original_language"),
        english_title, entry.get("title"), entry.get("title"))
    dest_dir = Path(config.plex_anime_dir if entry.get("destination") == "anime" else config.plex_movies_dir)
    dest_file = dest_dir / publish_filename(release_title, entry.get("title"), entry.get("year"))
    if steps.get("merge") and not Path(work.get("merged_path") or "").exists() and dest_file.exists() and not steps.get("publish"):
        work["published_path"] = str(dest_file)
        steps["publish"] = utc_now()
        return _succeeded(config, entry, night_date, work)

    try:
        _status(state_dir, "orchestrateur", "working", "Nuit — " + title)
        if "plex_check" not in steps:
            _status(state_dir, "plex_search", "working", "Vérification Plex — " + title)
            try:
                present = plex.find_movie(entry.get("title"), entry.get("year"), entry.get("original_title"))
            except Exception:
                raise NightFailure("Plex injoignable pour la verification de presence", "plex_check", "plex_search")
            _status(state_dir, "plex_search", "idle")
            if present:
                _reset_modules(state_dir)
                update_night_run(state_dir, night_date, status="already_present", step="plex_check",
                                 reason="Déjà dans Plex (" + str(present.get("library") or "?") + ")", work=work)
                return get_night_run(state_dir, night_date)
            mark("plex_check")
        if "prepare" not in steps:
            rows = get_streams_by_id(state_dir, [sid])
            if sid not in rows:
                raise NightFailure("declinaison absente du dernier catalogue du panel", "prepare", "telechargement")
            work["ext"] = rows[sid].get("ext") or "mp4"
            work["stream_name"] = rows[sid].get("name") or entry.get("stream_name")
            free = shutil.disk_usage(config.work_dir).free
            need = float(config.min_free_gb) * 1024 ** 3
            if free < need:
                raise NightFailure("espace libre insuffisant dans WORK_DIR (" + fmt_bytes(free) + " libres, minimum " + str(config.min_free_gb) + " Go)", "prepare", "telechargement")
            mark("prepare")
        ext = work.get("ext") or "mp4"
        if "probe" not in steps:
            _status(state_dir, "pre_examen", "working", "Examen du flux — " + title)
            url_probe = client.stream_url(sid, ext)
            try:
                from .media import probe_stream, find_ffmpeg
                with gateway.lock("examen flux nuit"):
                    probe = probe_stream(find_ffmpeg(), url_probe)
            except Exception:
                raise NightFailure("examen du flux impossible (flux injoignable)", "probe", "pre_examen")
            video = probe.get("video") or {}
            h = video.get("height")
            if not h or int(h) < 720:
                raise NightFailure("qualite mesuree insuffisante (" + str(h or "?") + "p)", "probe", "pre_examen")
            if not probe.get("audio"):
                raise NightFailure("aucune piste audio dans le flux", "probe", "pre_examen")
            work["source_probe"] = {"width": video.get("width"), "height": h,
                                    "bitrate_kbps": probe.get("bitrate_kbps"),
                                    "audio_tracks": len(probe.get("audio") or []),
                                    "subtitle_tracks": len(probe.get("subtitles") or [])}
            mark("probe")
            _status(state_dir, "pre_examen", "idle")
        if "download" not in steps:
            _status(state_dir, "telechargement", "working", "Téléchargement — " + title)
            url_dl = client.stream_url(sid, ext)
            downloads = Path(config.work_dir) / "downloads"

            def on_progress(done: int, total: int | None, speed: float) -> None:
                pct = (done / total) if total else None
                txt = "Téléchargement — " + title + " : " + fmt_bytes(done)
                if total:
                    txt += " / " + fmt_bytes(total)
                if speed:
                    txt += " · " + f"{speed * 8 / 1_000_000:.1f}" + " Mb/s"
                _status(state_dir, "telechargement", "working", txt, pct)

            try:
                with gateway.lock("telechargement nuit"):
                    res = download_stream(url_dl, downloads, sid, ext, progress=on_progress)
            except DownloadError as exc:
                raise NightFailure(str(exc), "download", "telechargement")
            work["source_path"] = res["path"]
            work["source_size"] = res["size"]
            work["download_resumed_bytes"] = res.get("resumed_bytes", 0)
            mark("download")
            _status(state_dir, "telechargement", "idle")
        try:
            if "analyze" not in steps:
                local_probe = probe_media(work["source_path"])
                sel = select_tracks(local_probe, entry.get("original_language"))
                work["tracks"] = {"video": sel["video"]["index"], "audio_fr": sel["audio_fr"]["index"],
                                  "audio_vo": sel["audio_vo"]["index"] if sel.get("audio_vo") else None,
                                  "subs": [s["index"] for s in (sel.get("subs_fr") or []) + (sel.get("subs_en") or [])]}
                mark("analyze")
            merged_dir = Path(config.work_dir) / "merged"
            merged = Path(work.get("merged_path") or (merged_dir / (sid + ".mkv")))
            if "merge" not in steps or not merged.exists():
                _status(state_dir, "synchro_fusion", "working", "Fusion MKV — " + title)
                local_probe = probe_media(work["source_path"])
                sel = select_tracks(local_probe, entry.get("original_language"))
                shifts = None
                for attempt in range(2):
                    kwargs = {"sync_shifts_ms": shifts} if shifts else {}
                    merge_tracks(work["source_path"], merged, sel,
                                 title=str(release_title) + " (" + str(year) + ")",
                                 original_language=entry.get("original_language"), **kwargs)
                    res = output_residuals(probe_media(merged))
                    max_res = res.get("max_residual_ms")
                    work["sync_pass"] = {"attempt": attempt + 1, "residual_ms": res.get("residual_ms"),
                                         "max_residual_ms": max_res}
                    if max_res is None or max_res <= MAX_RESIDUAL_MS:
                        break
                    if attempt == 0 and mux_mod.find_tool("mkvmerge"):
                        shifts = compute_sync_shifts_from_output(probe_media(merged), sel)
                        if not shifts:
                            break
                    else:
                        break
                work["merged_path"] = str(merged)
                mark("merge")
                _status(state_dir, "synchro_fusion", "idle")
            if "verify" not in steps:
                _status(state_dir, "verification", "working", "Vérification finale — " + title)
                structure = verify_output_structure(merged)
                if not structure.get("ok"):
                    raise NightFailure(str(structure.get("reason") or "verification structure echouee"), "verify", "verification")
                if force_language:
                    language = {"ok": True, "reason": None, "overridden": True}
                else:
                    out_probe = probe_media(merged)
                    language = verify_language_file(merged, out_probe, config, Path(config.work_dir) / "night_tmp" / sid)
                    if not language.get("ok"):
                        raise NightFailure("langue non prouvee dans le MKV fusionne : " + str(language.get("reason")), "verify", "verification")
                work["verify"] = {"structure": structure, "language": language}
                mark("verify")
                _status(state_dir, "verification", "idle")
        except MuxError as exc:
            raise NightFailure(str(exc), "merge" if "merge" not in steps else "verify", "synchro_fusion")
        if "publish" not in steps:
            _status(state_dir, "publication", "working", "Publication — " + title)
            fname = publish_filename(release_title, entry.get("title"), entry.get("year"))
            log.info("nuit %s — publication de %s vers %s/%s", night_date, title, dest_dir, fname)
            try:
                dest = publish_atomic(merged, dest_dir, fname)
            except Exception as exc:
                raise NightFailure("publication impossible : " + str(exc), "publish", "publication")
            work["published_path"] = str(dest)
            mark("publish")
            _status(state_dir, "publication", "idle")
        return _succeeded(config, entry, night_date, work)
    except NightFailure as failure:
        return _finish_failure(config, entry, night_date, work, failure)
    except Exception as exc:
        failure = NightFailure("erreur interne (" + type(exc).__name__ + ")", str(work.get("step") or "inconnu"), None)
        return _finish_failure(config, entry, night_date, work, failure)