"""Actions de reprise Plex : greffes, assemblage, reetiquetage (remplacement garde)."""
from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import uuid
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from . import mux as mux_mod
from .config import Config
from .db import set_module_status, utc_now
from .download import DownloadError, download_stream, fmt_bytes
from .gateway import PanelGateway
from .media import (estimate_audio_delay, estimate_delay_from_signals, extract_pcm16_wav,
                    find_ffmpeg, read_wav_mono)
from .mux import (MAX_RESIDUAL_MS, MuxError, classify_streams, detect_language_file, graft_remux,
                  graft_remux_synced, normalize_lang, output_residuals, probe_media,
                  verify_language_file, verify_output_loose, verify_output_structure)
from .night_utils import publish_filename, safe_filename
from .panel_client import PanelClient
from .repair_store import get_repair_line, update_repair_line_result

log = logging.getLogger(__name__)


class RepairError(RuntimeError):
    pass


log = logging.getLogger(__name__)


def _status(config: Config, status: str, activity: str | None = None, progress: float | None = None,
            error_detail: str | None = None) -> None:
    for module in ("reparation", "passerelle_panel"):
        if status == "error" and module == "passerelle_panel":
            continue
        try:
            set_module_status(config.state_dir, module, status, activity, progress, error_detail=error_detail)
        except Exception:
            pass


def _new_tmp_dir(config: Config, rating_key: str) -> Path:
    d = Path(config.work_dir) / "repair" / str(rating_key)
    d.mkdir(parents=True, exist_ok=True)
    return d


def _find_cached_source(config: Config, sid: str, ext: str) -> Path | None:
    """Flux panel deja telecharge lors d'un echec precedent (delme/echecs), a reutiliser."""
    root = Path(config.delme_dir) / "echecs"
    if not root.exists():
        return None
    name = str(sid) + ".source." + str(ext or "mp4")
    candidates = []
    try:
        for p in root.rglob(name):
            try:
                if p.is_file() and p.stat().st_size > 1024 * 1024:
                    candidates.append(p)
            except OSError:
                continue
    except OSError:
        return None
    if not candidates:
        return None
    return max(candidates, key=lambda p: p.stat().st_mtime)


def _download_candidate(config: Config, cand: dict, label: str, progress=None, ctx=None) -> dict:
    base = Path(config.work_dir) / "repair" / "downloads"
    base.mkdir(parents=True, exist_ok=True)
    sid = str(cand["stream_id"]); ext = cand.get("ext") or "mp4"
    cached = _find_cached_source(config, sid, ext)
    if cached is not None:
        try:
            size = cached.stat().st_size
            if progress:
                progress(size, size, 0.0)
        except OSError:
            pass
        return {"path": str(cached), "stream_id": sid, "cand": cand, "reused": True}
    client = PanelClient(config.panel_base_url, config.panel_stream_user, config.panel_stream_pass)
    url = client.stream_url(sid, ext)
    gateway = PanelGateway(config.state_dir)

    def cb(done, total, speed):
        if progress:
            progress(done, total, speed)

    try:
        with gateway.lock("réparation — " + label):
            res = download_stream(url, base, sid, ext, progress=cb)
    except DownloadError as exc:
        raise RepairError("téléchargement du flux panel impossible : " + str(exc))
    if ctx is not None:
        ctx.setdefault("paths", []).append(res["path"])
    return {"path": res["path"], "stream_id": sid, "cand": cand, "reused": False}


def _audio_lang(stream: dict) -> str | None:
    return normalize_lang((stream.get("tags") or {}).get("language"))


def _entries_from_probe(path: str, probe: dict, skip_fr_audio: bool = False) -> list[dict]:
    groups = classify_streams(probe)
    entries = []
    if groups["video"]:
        entries.append({"path": path, "type": "v", "type_index": 0})
    fr_done = False
    for idx, st in enumerate(groups["audio"]):
        lang = _audio_lang(st)
        if skip_fr_audio and lang == "fra":
            continue
        entries.append({"path": path, "type": "a", "type_index": idx,
                        "language": lang or "und", "title": "Français" if lang == "fra" else "Audio " + str(idx + 1),
                        "default": False})
    for idx, st in enumerate(groups["subtitles"]):
        lang = _audio_lang(st)
        entries.append({"path": path, "type": "s", "type_index": idx, "language": lang or "und"})
    return entries


def _norm_entries(entries: list[dict], preferred_lang: str = "fra") -> list[dict]:
    """Place les pistes audio preferees en premier et une seule par defaut."""
    others = [e for e in entries if e["type"] != "a"]
    audios = [e for e in entries if e["type"] == "a"]
    for e in audios:
        e["default"] = False
    pref = [e for e in audios if e.get("language") == preferred_lang]
    rest = [e for e in audios if e.get("language") != preferred_lang]
    ordered = pref + rest
    if ordered:
        ordered[0]["default"] = True
    return [e for e in others if e["type"] == "v"] + ordered + [e for e in others if e["type"] == "s"]


def _compute_expected_residuals(entries: list[dict]) -> dict[str, float]:
    video = next((e for e in entries if e["type"] == "v"), None)
    if video is None:
        return {}
    vstart = float(video.get("offset_s") or 0.0) + float(video.get("_start") or 0.0)
    expected: dict[str, float] = {}
    a_pos = s_pos = 0
    for e in entries:
        start = float(e.get("offset_s") or 0.0) + float(e.get("_start") or 0.0)
        if e["type"] == "a":
            expected["a:" + str(a_pos)] = round((start - vstart) * 1000.0, 3)
            a_pos += 1
        elif e["type"] == "s":
            expected["s:" + str(s_pos)] = round((start - vstart) * 1000.0, 3)
            s_pos += 1
    return expected


def _fmt_dur(seconds: float) -> str:
    total = int(round(float(seconds or 0.0)))
    h, m = divmod(total // 60, 60)
    s = total % 60
    return f"{h}:{m:02d}:{s:02d}"


def _verify_and_install(config: Config, line: dict, tmp: Path, entries: list[dict],
                        label: str) -> dict:
    entries = _norm_entries(entries, "fra")
    expected = _compute_expected_residuals(entries)
    out = tmp / (str(line["rating_key"]) + "_new.mkv")
    _status(config, "working", "Assemblage — " + label)
    graft_remux_synced(out, entries, _item_title(line), expected_residuals_ms=expected)
    _status(config, "working", "Vérification — " + label)
    chk = verify_output_structure(out, expected_residuals_ms=expected)
    if not chk.get("ok"):
        raise RepairError(str(chk.get("reason") or "verification du MKV impossible"))
    lang_out = verify_language_file(out, probe_media(out), config, tmp / "lang_out")
    if not lang_out.get("ok"):
        raise RepairError("langue francaise non confirmee apres assemblage : " + str(lang_out.get("reason")))
    backup = _replace_existing(config, line, out)
    return {"backup": str(backup), "sync": chk.get("residual_ms"), "expected": expected,
            "entries": entries}


def _replace_existing(config: Config, line: dict, new_path: str | Path) -> Path:
    original = Path(line["local_path"])
    if not original.exists():
        raise RepairError("fichier original introuvable : " + str(original))
    label = safe_filename(str(line.get("plex_title") or "film") + " (" + str(line.get("year") or "?") + ")")
    day = datetime.now(ZoneInfo(config.tz)).strftime("%Y-%m-%d")
    root = Path(config.delme_dir) / "remplaces"
    event = root / (label + " — " + day)
    if event.exists():
        event = root / (label + " — " + day + " — " + datetime.now().strftime("%H%M%S"))
    event.mkdir(parents=True, exist_ok=True)
    backup = event / original.name
    try:
        shutil.move(str(original), str(backup))
    except Exception as exc:
        raise RepairError("sauvegarde de l'original impossible : " + type(exc).__name__)
    try:
        try:
            os.replace(str(new_path), str(original))
        except OSError:
            tmp = original.parent / (".xnight-tmp-" + uuid.uuid4().hex)
            shutil.copy2(str(new_path), str(tmp))
            os.replace(str(tmp), str(original))
            try:
                Path(new_path).unlink(missing_ok=True)
            except Exception:
                pass
    except Exception as exc:
        try:
            if original.exists():
                original.unlink()
            shutil.move(str(backup), str(original))
        except Exception:
            pass
        raise RepairError("mise en place impossible, original restaure (" + type(exc).__name__ + ")")
    return backup


def _cleanup_failed(config: Config, line: dict, gesture: str, reason: str, paths: list) -> Path:
    label = safe_filename(str(line.get("plex_title") or "film") + " (" + str(line.get("year") or "?") + ")")
    day = datetime.now(ZoneInfo(config.tz)).strftime("%Y-%m-%d")
    root = Path(config.delme_dir) / "echecs"
    event = root / (label + " — reparation " + gesture + " — " + day)
    if event.exists():
        event = root / (label + " — reparation " + gesture + " — " + day + " — " + datetime.now().strftime("%H%M%S"))
    event.mkdir(parents=True, exist_ok=True)
    for p in paths:
        if p and Path(p).exists():
            try:
                shutil.move(str(p), str(event / Path(p).name))
            except Exception:
                pass
    try:
        (event / "explication.txt").write_text(
            "xnight-v3 — réparation Plex\nFilm : " + str(label) + "\nGeste : " + gesture +
            "\nRaison : " + reason + "\n\nLe fichier d'origine dans Plex n'a pas été modifié.\n",
            encoding="utf-8")
    except Exception:
        pass
    return event


def _case_candidate(line: dict, gesture: str) -> dict:
    for c in (line.get("cases") or []) + (line.get("signals") or []):
        if c.get("gesture") == gesture and c.get("candidate"):
            return dict(c["candidate"])
    raise RepairError("aucun flux panel adapte a ce geste")


def _item_title(line: dict) -> str:
    return str(line.get("plex_title") or "film") + " (" + str(line.get("year") or "?") + ")"


def _stream_norm_start(probe: dict, kind: str, type_index: int) -> float:
    """Position temporelle normalisee d'une piste dans son fichier source (ffmpeg)."""
    groups = classify_streams(probe)
    streams = groups["video"] if kind == "v" else groups["audio"] if kind == "a" else groups["subtitles"]
    if not (0 <= type_index < len(streams)):
        return 0.0
    try:
        st = float(streams[type_index].get("start_time") or 0.0)
    except (TypeError, ValueError):
        st = 0.0
    try:
        base = float((probe.get("format") or {}).get("start_time") or 0.0)
    except (TypeError, ValueError):
        base = 0.0
    return st - base


def _video_fps(probe: dict) -> float | None:
    groups = classify_streams(probe)
    if not groups["video"]:
        return None
    v = groups["video"][0]
    for key in ("avg_frame_rate", "r_frame_rate"):
        raw = str(v.get(key) or "").strip()
        if not raw:
            continue
        if "/" in raw:
            try:
                num, den = raw.split("/", 1)
                n, d = float(num), float(den)
                if n > 0 and d > 0:
                    return n / d
            except (TypeError, ValueError, ZeroDivisionError):
                pass
        else:
            try:
                x = float(raw)
                if x > 0:
                    return x
            except (TypeError, ValueError):
                pass
    return None


def _resample_french_audio(config: Config, line: dict, tmp: Path, local: Path, ex_probe: dict,
                           fr_entry: dict, panel_path: str, panel_probe: dict, dur_p: float,
                           ctx: dict) -> dict | None:
    """Reutilise l'audio francais d'origine en le reechantillonnant a la cadence du panel."""
    fps_l = _video_fps(ex_probe)
    fps_p = _video_fps(panel_probe)
    if not fps_l or not fps_p:
        return None
    q = fps_p / fps_l
    if not (0.85 <= q <= 1.18) or abs(1.0 - q) < 0.015:
        return None
    dur_l = float((ex_probe.get("format") or {}).get("duration") or 0.0)
    fr_idx = int(fr_entry.get("type_index") or 0)
    groups = classify_streams(ex_probe)
    audio_streams = groups["audio"]
    sr = 48000
    if 0 <= fr_idx < len(audio_streams):
        try:
            sr = int(audio_streams[fr_idx].get("sample_rate") or 48000)
        except (TypeError, ValueError):
            sr = 48000
    ffmpeg = find_ffmpeg()
    win = 60.0
    sync_dir = tmp / "resample_sync"
    sync_dir.mkdir(parents=True, exist_ok=True)
    results = []
    try:
        for i, frac in enumerate((0.12, 0.37, 0.62, 0.85)):
            pos_p = max(0.0, min(dur_p - win, dur_p * frac))
            pos_l = pos_p * q
            if dur_l > 0 and pos_l + win * q + 0.5 > dur_l:
                continue
            ref_wav = sync_dir / ("ref_" + str(i) + ".wav")
            oth_wav = sync_dir / ("oth_" + str(i) + ".wav")
            if not extract_pcm16_wav(ffmpeg, panel_path, 0, pos_p, win, ref_wav):
                continue
            af = "atempo=" + f"{q:.6f}"
            if not extract_pcm16_wav(ffmpeg, str(local), fr_idx, pos_l, win, oth_wav, af=af):
                continue
            res = estimate_delay_from_signals(read_wav_mono(ref_wav), read_wav_mono(oth_wav),
                                              max_delay_s=5.0)
            results.append(res)
    finally:
        shutil.rmtree(sync_dir, ignore_errors=True)
    good = [r for r in results if r.get("ok") and r.get("confidence", 0.0) >= 0.20]
    if len(good) < 2:
        return None
    delays = sorted(float(r["delay_s"]) for r in good)
    spread = round(max(delays) - min(delays), 4)
    if spread > 0.15:
        return None
    delay_s = round(delays[len(delays) // 2], 4)
    confs = sorted(float(r["confidence"]) for r in good)
    out_audio = tmp / ("french_resampled_" + str(line["rating_key"]) + ".mka")
    filters = [f"asetrate={int(round(sr * q))}", "aresample=48000"]
    if delay_s >= 0:
        filters.append(f"atrim=start={delay_s:.4f},asetpts=PTS-STARTPTS")
    else:
        filters.append(f"adelay={int(round(-delay_s * 1000))}:all=1")
    filters += ["apad", f"atrim=duration={dur_p:.3f}", "asetpts=PTS-STARTPTS"]
    cmd = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-i", str(local),
           "-vn", "-map", f"0:a:{fr_idx}", "-af", ",".join(filters),
           "-c:a", "aac", "-b:a", "160k", "-ac", "2", "-ar", "48000", str(out_audio)]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=1800,
                              encoding="utf-8", errors="replace")
    except Exception:
        return None
    if proc.returncode != 0 or not out_audio.exists() or out_audio.stat().st_size < 1000:
        return None
    if ctx is not None:
        ctx.setdefault("paths", []).append(str(out_audio))
    return {"path": str(out_audio), "q": round(q, 6), "delay_s": delay_s,
            "confidence": round(confs[len(confs) // 2], 4), "spread_s": spread,
            "fps_local": round(fps_l, 3), "fps_panel": round(fps_p, 3)}


def _vo_language(config: Config, line: dict, panel_path: str, probe: dict, tmp: Path) -> str:
    """Langue de la piste audio du flux panel (ecoute, puis TMDB en secours)."""
    try:
        detected = detect_language_file(panel_path, probe, config, tmp / "lang_vo")
    except Exception:
        detected = None
    if detected:
        return detected
    tmdb_id = line.get("tmdb_id")
    if tmdb_id and config.tmdb_api_key:
        try:
            from .tmdb import TmdbClient
            details = TmdbClient(config.tmdb_api_key, config.state_dir).movie_details(int(tmdb_id))
            if details and details.get("original_language"):
                return normalize_lang(details["original_language"]) or "und"
        except Exception:
            pass
    return "und"


def _graft_synced(out, entries: list[dict], title: str):
    """Assemblage + correction d'offset par entree (<= 20 ms), deux passes au plus."""
    offsets: dict[int, float] = {}
    res = {}
    for attempt in range(2):
        graft_remux(out, entries, title, input_offsets=offsets or None)
        probe = probe_media(out)
        res = output_residuals(probe)
        max_res = res.get("max_residual_ms")
        if max_res is None or max_res <= MAX_RESIDUAL_MS:
            return probe, res
        if attempt == 0:
            groups = classify_streams(probe)
            if not groups["video"]:
                break
            vstart = float(groups["video"][0].get("start_time") or 0)
            audio_entries = [(i, e) for i, e in enumerate(entries) if e["type"] == "a"]
            sub_entries = [(i, e) for i, e in enumerate(entries) if e["type"] == "s"]
            new_offsets = {}
            for (idx, _), st in zip(audio_entries, groups["audio"]):
                r = float(st.get("start_time") or 0) - vstart
                if abs(r) >= 0.001:
                    new_offsets[idx] = -r
            for (idx, _), st in zip(sub_entries, groups["subtitles"]):
                r = float(st.get("start_time") or 0) - vstart
                if abs(r) >= 0.001:
                    new_offsets[idx] = -r
            if not new_offsets:
                break
            offsets = new_offsets
        else:
            break
    return probe_media(out), res


def _do_audio(config: Config, line: dict, gesture: str, ctx: dict) -> dict:
    rating_key = str(line["rating_key"])
    tmp = _new_tmp_dir(config, rating_key)
    cand = _case_candidate(line, gesture)
    label = _item_title(line)
    _status(config, "working", "Téléchargement — " + label)
    dl = _download_candidate(config, cand, label, progress=lambda d, t, s: _status(config, "working", "Téléchargement — " + label + " : " + fmt_bytes(d) + (" / " + fmt_bytes(t) if t else ""), (d / t) if t else None), ctx=ctx)
    probe = probe_media(dl["path"])
    groups = classify_streams(probe)
    if not groups["audio"]:
        raise RepairError("le flux panel ne contient aucune piste audio")
    _status(config, "working", "Écoute — " + label)
    lang = verify_language_file(dl["path"], probe, config, tmp / "lang_panel")
    if not lang.get("ok"):
        raise RepairError("langue francaise non prouvee sur le flux panel : " + str(lang.get("reason")))
    local = Path(line["local_path"])
    if not local.exists():
        raise RepairError("fichier Plex introuvable localement")
    ex_probe = probe_media(local)
    entries = _entries_from_probe(str(local), ex_probe, skip_fr_audio=(gesture == "improve_audio"))
    entries.append({"path": dl["path"], "type": "a", "type_index": 0, "language": "fra", "title": "Français", "default": False})
    entries = _norm_entries(entries, "fra")
    out = tmp / (rating_key + "_new.mkv")
    _status(config, "working", "Assemblage — " + label)
    _graft_synced(out, entries, _item_title(line))
    _status(config, "working", "Vérification — " + label)
    chk = verify_output_structure(out)
    if not chk.get("ok"):
        raise RepairError(str(chk.get("reason") or "verification du MKV impossible"))
    lang_out = verify_language_file(out, probe_media(out), config, tmp / "lang_out")
    if not lang_out.get("ok"):
        raise RepairError("langue francaise non confirmee apres assemblage : " + str(lang_out.get("reason")))
    backup = _replace_existing(config, line, out)
    return {"message": "Piste audio française greffée et vérifiée.", "backup": str(backup), "sync": chk.get("residual_ms")}


def _do_improve_video(config: Config, line: dict, gesture: str, ctx: dict) -> dict:
    rating_key = str(line["rating_key"])
    tmp = _new_tmp_dir(config, rating_key)
    cand = _case_candidate(line, gesture)
    label = _item_title(line)
    local = Path(line["local_path"])
    if not local.exists():
        raise RepairError("fichier Plex introuvable localement")
    ex_probe = probe_media(local)
    existing = _entries_from_probe(str(local), ex_probe)
    ex_without_video = [e for e in existing if e["type"] != "v"]
    fr_entry = next((e for e in ex_without_video
                     if e["type"] == "a" and e.get("language") == "fra"), None)
    if fr_entry is None:
        raise RepairError("aucune piste francaise existante a conserver : ajoute d'abord la piste francaise")
    _status(config, "working", "Téléchargement — " + label)
    dl = _download_candidate(config, cand, label, progress=lambda d, t, s: _status(config, "working", "Téléchargement — " + label + " : " + fmt_bytes(d), (d / t) if t else None), ctx=ctx)
    probe = probe_media(dl["path"])
    groups = classify_streams(probe)
    if not groups["video"]:
        raise RepairError("le flux panel ne contient aucune piste video")
    v = groups["video"][0]
    w, h = int(v.get("width") or 0), int(v.get("height") or 0)
    try:
        bitrate = int(float((probe.get("format") or {}).get("bit_rate") or 0) / 1000)
    except (TypeError, ValueError):
        bitrate = 0
    from .plex_library import video_class
    cur_class = video_class(line.get("width"), line.get("height"))
    new_class = video_class(w, h)
    cur_bitrate = int(line.get("bitrate_kbps") or 0)
    if new_class <= cur_class:
        raise RepairError("image panel non superieure apres mesure (" + str(w) + "x" + str(h) + " contre " + str(cur_class) + "p actuel)")
    if cur_bitrate and bitrate < cur_bitrate:
        raise RepairError("debit mesure du panel inferieur a ton fichier (" + str(bitrate) + " kb/s contre " + str(cur_bitrate) + " kb/s)")

    dur_p = float((probe.get("format") or {}).get("duration") or 0.0)
    dur_l = float((ex_probe.get("format") or {}).get("duration") or 0.0)
    cadence_mismatch = dur_p > 1 and dur_l > 1 and abs(dur_p - dur_l) / dur_p > 0.02

    if cadence_mismatch:
        # Audio d'origine a une autre cadence/duree (ex. PAL 25 i/s vs 23,976) : on tente
        # d'abord de reutiliser TON audio francais en le reechantillonnant a la cadence du panel.
        resampled = _resample_french_audio(config, line, tmp, local, ex_probe, fr_entry,
                                           dl["path"], probe, dur_p, ctx)
        if resampled is not None:
            entries_r: list[dict] = [{"path": dl["path"], "type": "v", "type_index": 0,
                                      "_start": _stream_norm_start(probe, "v", 0)}]
            vo_lang_r = None
            if groups["audio"]:
                vo_lang_r = _vo_language(config, line, dl["path"], probe, tmp)
                if vo_lang_r != "fra":
                    entries_r.append({"path": dl["path"], "type": "a", "type_index": 0,
                                      "language": vo_lang_r, "title": "Version originale",
                                      "default": False, "_start": _stream_norm_start(probe, "a", 0)})
                else:
                    vo_lang_r = None
            entries_r.append({"path": resampled["path"], "type": "a", "type_index": 0,
                              "language": "fra", "title": "Français", "default": True,
                              "_start": 0.0})
            res_r = _verify_and_install(config, line, tmp, entries_r, label)
            msg_r = ("Image amelioree (" + str(w) + "x" + str(h) + ", " + str(bitrate) + " kb/s), "
                     "ton audio français d'origine reechantillonne (" +
                     str(resampled["fps_local"]) + " -> " + str(resampled["fps_panel"]) +
                     " i/s, recalage " + str(int(round(resampled["delay_s"] * 1000))) +
                     " ms, fin completee par silence)")
            if vo_lang_r:
                msg_r += ", piste " + vo_lang_r + " ajoutee"
            msg_r += " et verifiee."
            return {"message": msg_r, "backup": res_r["backup"], "sync": res_r["sync"],
                    "vo_language": vo_lang_r, "french_source": "resampled",
                    "resample": resampled}
        # Sinon (reechantillonnage impossible), on prend la piste francaise du panel si elle existe.
        bf = (line.get("panel_match") or {}).get("best_fr")
        if not bf:
            raise RepairError("audio francais d'origine desynchronise (duree " + _fmt_dur(dur_l) +
                               " contre " + _fmt_dur(dur_p) + " : cadence differente) et aucun flux francais au panel")
        _status(config, "working", "Téléchargement — " + label + " (piste française du panel)")
        fr_dl = _download_candidate(config, bf, label + " — piste française",
                                    progress=lambda d, t, s: _status(config, "working", "Téléchargement — " + label + " (piste française) : " + fmt_bytes(d), (d / t) if t else None), ctx=ctx)
        fr_probe = probe_media(fr_dl["path"])
        fr_groups = classify_streams(fr_probe)
        if not fr_groups["audio"]:
            raise RepairError("le flux francais du panel ne contient aucune piste audio")
        _status(config, "working", "Écoute — " + label)
        lang = verify_language_file(fr_dl["path"], fr_probe, config, tmp / "lang_panel_fr")
        if not lang.get("ok"):
            raise RepairError("langue francaise non prouvee sur le flux francais du panel : " + str(lang.get("reason")))
        panel_delay_s = 0.0
        if groups["audio"]:
            fr_dur = float((fr_probe.get("format") or {}).get("duration") or 0.0)
            durs = [d for d in (dur_p, fr_dur) if d > 0]
            sync_info = estimate_audio_delay(dl["path"], 0, fr_dl["path"], 0, tmp / "sync",
                                             duration_s=min(durs) if durs else 0.0)
            if (sync_info.get("ok") and sync_info.get("confidence", 0.0) >= 0.20
                    and sync_info.get("delay_s", 0.0) >= 0.05):
                panel_delay_s = round(float(sync_info["delay_s"]), 3)
        entries: list[dict] = [{"path": dl["path"], "type": "v", "type_index": 0,
                                "_start": _stream_norm_start(probe, "v", 0)}]
        vo_lang = None
        if groups["audio"]:
            vo_lang = _vo_language(config, line, dl["path"], probe, tmp)
            if vo_lang != "fra":
                vo = {"path": dl["path"], "type": "a", "type_index": 0, "language": vo_lang,
                      "title": "Version originale", "default": False,
                      "_start": _stream_norm_start(probe, "a", 0)}
                if panel_delay_s:
                    vo["offset_s"] = panel_delay_s
                entries.append(vo)
            else:
                vo_lang = None
        if panel_delay_s:
            entries[0]["offset_s"] = panel_delay_s
        entries.append({"path": fr_dl["path"], "type": "a", "type_index": 0, "language": "fra",
                        "title": "Français", "default": True,
                        "_start": _stream_norm_start(fr_probe, "a", 0)})
        for idx, st in enumerate(fr_groups["subtitles"]):
            sl = normalize_lang((st.get("tags") or {}).get("language"))
            if sl in ("fra", "eng"):
                entries.append({"path": fr_dl["path"], "type": "s", "type_index": idx,
                                "language": sl, "_start": _stream_norm_start(fr_probe, "s", idx)})
        res = _verify_and_install(config, line, tmp, entries, label)
        msg = ("Image amelioree (" + str(w) + "x" + str(h) + ", " + str(bitrate) + " kb/s), "
               "piste française du panel utilisee a la place de ton audio d'origine " +
               "(cadence differente : " + _fmt_dur(dur_l) + " contre " + _fmt_dur(dur_p) + ")")
        if vo_lang:
            msg += ", piste " + vo_lang + " ajoutee"
        if panel_delay_s:
            msg += ", audio francais resynchronise (" + str(int(round(panel_delay_s * 1000))) + " ms)"
        msg += " et verifiee."
        return {"message": msg, "backup": res["backup"], "sync": res["sync"],
                "vo_language": vo_lang, "sync_delay_ms": round(panel_delay_s * 1000),
                "french_source": "panel"}

    panel_delay_s = 0.0
    if groups["audio"]:
        durations = [d for d in (dur_p, dur_l) if d > 0]
        sync_info = estimate_audio_delay(
            dl["path"], 0, str(local), int(fr_entry["type_index"]), tmp / "sync",
            duration_s=min(durations) if durations else 0.0)
        # delay_s > 0 : l'audio francais existant est en retard sur la video du panel.
        # On retarde la video (et sa VO) du panel d'autant pour que l'audio francais reste aligne.
        if (sync_info.get("ok") and sync_info.get("confidence", 0.0) >= 0.20
                and sync_info.get("delay_s", 0.0) >= 0.05):
            panel_delay_s = round(float(sync_info["delay_s"]), 3)

    entries = [{"path": dl["path"], "type": "v", "type_index": 0,
                "_start": _stream_norm_start(probe, "v", 0)}]
    vo_lang = None
    if groups["audio"]:
        vo_lang = _vo_language(config, line, dl["path"], probe, tmp)
        if vo_lang != "fra":
            vo = {"path": dl["path"], "type": "a", "type_index": 0, "language": vo_lang,
                  "title": "Version originale", "default": False,
                  "_start": _stream_norm_start(probe, "a", 0)}
            if panel_delay_s:
                vo["offset_s"] = panel_delay_s
            entries.append(vo)
        else:
            vo_lang = None
    if panel_delay_s:
        entries[0]["offset_s"] = panel_delay_s
    for e in ex_without_video:
        e = dict(e)
        e["_start"] = _stream_norm_start(ex_probe, e["type"], int(e.get("type_index") or 0))
        entries.append(e)
    res = _verify_and_install(config, line, tmp, entries, label)
    msg = "Image amelioree (" + str(w) + "x" + str(h) + ", " + str(bitrate) + " kb/s)"
    if vo_lang:
        msg += ", piste " + vo_lang + " ajoutee"
    if panel_delay_s:
        msg += ", audio francais resynchronise (" + str(int(round(panel_delay_s * 1000))) + " ms)"
    msg += " et verifiee."
    return {"message": msg, "backup": res["backup"], "sync": res["sync"],
            "vo_language": vo_lang, "sync_delay_ms": round(panel_delay_s * 1000)}


def _do_subtitles(config: Config, line: dict, gesture: str, ctx: dict) -> dict:
    rating_key = str(line["rating_key"]); tmp = _new_tmp_dir(config, rating_key)
    cand = _case_candidate(line, gesture); label = _item_title(line)
    _status(config, "working", "Téléchargement — " + label)
    dl = _download_candidate(config, cand, label, progress=lambda d, t, s: _status(config, "working", "Téléchargement — " + label + " : " + fmt_bytes(d), (d / t) if t else None), ctx=ctx)
    probe = probe_media(dl["path"]); groups = classify_streams(probe)
    picked = []
    for idx, st in enumerate(groups["subtitles"]):
        lang = normalize_lang((st.get("tags") or {}).get("language"))
        if lang in ("fra", "eng"):
            picked.append({"path": dl["path"], "type": "s", "type_index": idx, "language": lang})
    if not picked:
        raise RepairError("aucun sous-titre francais ou anglais dans ce flux panel")
    local = Path(line["local_path"])
    if not local.exists():
        raise RepairError("fichier Plex introuvable localement")
    entries = _entries_from_probe(str(local), probe_media(local)) + picked
    out = tmp / (rating_key + "_new.mkv")
    _status(config, "working", "Assemblage — " + label)
    _graft_synced(out, entries, _item_title(line))
    chk = verify_output_loose(out)
    if not chk.get("ok"):
        raise RepairError(str(chk.get("reason") or "verification du MKV impossible"))
    backup = _replace_existing(config, line, out)
    return {"message": "Sous-titres greffes (" + ", ".join(p["language"] for p in picked) + ").", "backup": str(backup)}


def _do_vo(config: Config, line: dict, gesture: str, ctx: dict) -> dict:
    rating_key = str(line["rating_key"]); tmp = _new_tmp_dir(config, rating_key)
    cand = _case_candidate(line, gesture); label = _item_title(line)
    _status(config, "working", "Téléchargement — " + label)
    dl = _download_candidate(config, cand, label, progress=lambda d, t, s: _status(config, "working", "Téléchargement — " + label + " : " + fmt_bytes(d), (d / t) if t else None), ctx=ctx)
    probe = probe_media(dl["path"]); groups = classify_streams(probe)
    if not groups["audio"]:
        raise RepairError("le flux panel ne contient aucune piste audio")
    local = Path(line["local_path"])
    if not local.exists():
        raise RepairError("fichier Plex introuvable localement")
    lang = normalize_lang(cand.get("language_hint")) or "und"
    entries = _entries_from_probe(str(local), probe_media(local))
    entries.append({"path": dl["path"], "type": "a", "type_index": 0, "language": lang, "title": "Version originale", "default": False})
    entries = _norm_entries(entries, "fra")
    out = tmp / (rating_key + "_new.mkv")
    _status(config, "working", "Assemblage — " + label)
    _graft_synced(out, entries, _item_title(line))
    chk = verify_output_loose(out)
    if not chk.get("ok"):
        raise RepairError(str(chk.get("reason") or "verification du MKV impossible"))
    backup = _replace_existing(config, line, out)
    return {"message": "Version originale ajoutee (" + lang + ").", "backup": str(backup)}


def _do_relabel(config: Config, line: dict, gesture: str, ctx: dict) -> dict:
    from .media import extract_audio_local, find_ffmpeg, to_wav_16k, transcribe_wav
    rating_key = str(line["rating_key"]); tmp = _new_tmp_dir(config, rating_key)
    local = Path(line["local_path"])
    if not local.exists():
        raise RepairError("fichier Plex introuvable localement")
    ffmpeg = find_ffmpeg()
    probe = probe_media(local); groups = classify_streams(probe)
    if not groups["audio"]:
        raise RepairError("aucune piste audio a reetiqueter")
    try:
        duration = float((probe.get("format") or {}).get("duration") or 0.0)
    except (TypeError, ValueError):
        duration = 0.0
    pos = max(0, int(duration * 0.45))
    entries = _entries_from_probe(str(local), probe)
    changed = 0
    for idx, st in enumerate(groups["audio"]):
        current = _audio_lang(st)
        aac = tmp / ("check_" + str(idx) + ".aac"); wav = tmp / ("check_" + str(idx) + ".wav")
        ex = extract_audio_local(ffmpeg, str(local), idx, pos, 30, aac)
        if ex.get("exit_code") != 0 or not aac.exists() or aac.stat().st_size == 0:
            continue
        to_wav_16k(ffmpeg, aac, wav)
        tr = transcribe_wav(ffmpeg, wav, config.whisper_model, config.whisper_cpu_threads)
        if not tr.get("has_speech") or (tr.get("language_probability") or 0) < 0.6:
            continue
        detected = normalize_lang(tr.get("language"))
        if detected and detected != current:
            changed += 1
            for e in entries:
                if e["type"] == "a" and e.get("type_index") == idx:
                    e["language"] = detected
                    e["title"] = "Français" if detected == "fra" else "Audio " + str(idx + 1)
    if not changed:
        raise RepairError("aucune etiquette de langue modifiee (deja correcte ou langue non concluante)")
    out = tmp / (rating_key + "_new.mkv")
    _status(config, "working", "Réétiquetage — " + _item_title(line))
    _graft_synced(out, entries, _item_title(line))
    chk = verify_output_loose(out)
    if not chk.get("ok"):
        raise RepairError(str(chk.get("reason") or "verification du MKV impossible"))
    backup = _replace_existing(config, line, out)
    return {"message": "Etiquettes de langue corrigees (" + str(changed) + " piste(s)).", "backup": str(backup)}


def _do_assemble(config: Config, line: dict, gesture: str, ctx: dict) -> dict:
    rating_key = str(line["rating_key"]); tmp = _new_tmp_dir(config, rating_key)
    pm = line.get("panel_match") or {}
    bv, bf, bs = pm.get("best_video"), pm.get("best_fr"), pm.get("best_sub")
    if not bf:
        raise RepairError("aucun flux francais declare pour ce film")
    label = _item_title(line)
    downloads: dict[str, dict] = {}

    def get_dl(cand):
        if cand and str(cand["stream_id"]) not in downloads:
            _status(config, "working", "Téléchargement — " + label)
            downloads[str(cand["stream_id"])] = _download_candidate(
                config, cand, label,
                progress=lambda d, t, s: _status(config, "working", "Téléchargement — " + label + " : " + fmt_bytes(d), (d / t) if t else None),
                ctx=ctx)
        return downloads.get(str(cand["stream_id"])) if cand else None

    fr_dl = get_dl(bf)
    fr_probe = probe_media(fr_dl["path"])
    fr_groups = classify_streams(fr_probe)
    if not fr_groups["audio"]:
        raise RepairError("le flux francais ne contient aucune piste audio")
    _status(config, "working", "Écoute — " + label)
    lang = verify_language_file(fr_dl["path"], fr_probe, config, tmp / "lang_panel")
    if not lang.get("ok"):
        raise RepairError("langue francaise non prouvee sur le flux panel : " + str(lang.get("reason")))
    video_dl = get_dl(bv) or fr_dl
    vprobe = probe_media(video_dl["path"])
    vgroups = classify_streams(vprobe)
    if not vgroups["video"]:
        raise RepairError("aucune piste video dans le flux choisi")
    same_stream = (video_dl["path"] == fr_dl["path"] and bv is not None
                   and str(bv.get("stream_id")) == str(bf.get("stream_id")))
    panel_delay_s = 0.0
    if not same_stream and vgroups["audio"]:
        durations = [float((pr.get("format") or {}).get("duration") or 0.0) for pr in (vprobe, fr_probe)]
        durations = [d for d in durations if d > 0]
        sync_info = estimate_audio_delay(video_dl["path"], 0, fr_dl["path"], 0, tmp / "sync",
                                         duration_s=min(durations) if durations else 0.0)
        if (sync_info.get("ok") and sync_info.get("confidence", 0.0) >= 0.20
                and sync_info.get("delay_s", 0.0) >= 0.05):
            panel_delay_s = round(float(sync_info["delay_s"]), 3)

    entries: list[dict] = [{"path": video_dl["path"], "type": "v", "type_index": 0,
                            "_start": _stream_norm_start(vprobe, "v", 0)}]
    vo_lang = None
    if not same_stream and vgroups["audio"]:
        vo_lang = _vo_language(config, line, video_dl["path"], vprobe, tmp)
        if vo_lang != "fra":
            vo = {"path": video_dl["path"], "type": "a", "type_index": 0, "language": vo_lang,
                  "title": "Version originale", "default": False,
                  "_start": _stream_norm_start(vprobe, "a", 0)}
            if panel_delay_s:
                vo["offset_s"] = panel_delay_s
            entries.append(vo)
        else:
            vo_lang = None
    if panel_delay_s:
        entries[0]["offset_s"] = panel_delay_s
    entries.append({"path": fr_dl["path"], "type": "a", "type_index": 0, "language": "fra",
                    "title": "Français", "default": True,
                    "_start": _stream_norm_start(fr_probe, "a", 0)})
    if bs:
        sub_dl = get_dl(bs)
        if sub_dl and not (sub_dl["path"] == fr_dl["path"] and str(bs["stream_id"]) == str(bf["stream_id"])):
            sub_probe = probe_media(sub_dl["path"])
        else:
            sub_probe = fr_probe
        for idx, st in enumerate(classify_streams(sub_probe)["subtitles"]):
            sl = normalize_lang((st.get("tags") or {}).get("language"))
            if sl in ("fra", "eng"):
                entries.append({"path": sub_dl["path"] if sub_dl else fr_dl["path"],
                                "type": "s", "type_index": idx, "language": sl,
                                "_start": _stream_norm_start(sub_probe, "s", idx)})
    res = _verify_and_install(config, line, tmp, entries, label)
    msg = "Morceaux assembles et verifies."
    if vo_lang:
        msg += " Version originale (" + vo_lang + ") ajoutee."
    if panel_delay_s:
        msg += " Audio francais resynchronise (" + str(int(round(panel_delay_s * 1000))) + " ms)."
    return {"message": msg, "backup": res["backup"], "sync": res["sync"],
            "vo_language": vo_lang, "sync_delay_ms": round(panel_delay_s * 1000)}


ACTIONS = {
    "add_fr_audio": _do_audio, "improve_audio": _do_audio, "improve_video": _do_improve_video,
    "add_fr_subs": _do_subtitles, "add_vo": _do_vo, "relabel": _do_relabel, "assemble": _do_assemble,
}


def apply_repair_action(config: Config, rating_key: str, gesture: str) -> dict:
    state = config.state_dir
    line = get_repair_line(state, rating_key)
    if not line:
        return {"ok": False, "message": "ligne d'inspection introuvable"}
    fn = ACTIONS.get(gesture)
    if fn is None:
        return {"ok": False, "message": "geste inconnu"}
    ctx = {"paths": []}
    tmp = Path(config.work_dir) / "repair" / str(rating_key)
    update_repair_line_result(state, rating_key, "running", "En cours…")
    _status(config, "working", "Réparation — " + _item_title(line))
    log.info("réparation : %s — geste %s — début", _item_title(line), gesture)
    try:
        res = fn(config, line, gesture, ctx)
        message = str(res.get("message") or "Réparation effectuée.")
        _status(config, "idle")
        update_repair_line_result(state, rating_key, "success", message, res)
        log.info("réparation : %s — geste %s — réussie : %s", _item_title(line), gesture, message)
        for p in ctx["paths"]:
            try:
                Path(p).unlink(missing_ok=True)
            except Exception:
                pass
        shutil.rmtree(tmp, ignore_errors=True)
        return {"ok": True, "message": message, "result": res}
    except Exception as exc:
        reason = str(exc) if isinstance(exc, (RepairError, MuxError)) else "erreur interne (" + type(exc).__name__ + ")"
        paths = list(ctx["paths"])
        if tmp.exists():
            paths += [str(p) for p in tmp.glob("*") if p.is_file()]
        event = _cleanup_failed(config, line, gesture, reason, paths)
        update_repair_line_result(state, rating_key, "failed", reason, {"delme_path": str(event)})
        detail = (
            "Film : " + _item_title(line) + "\n"
            "Geste : " + str(gesture) + "\n"
            "Raison : " + reason + "\n"
            "Dossier : " + str(event) + "\n"
            "L'original est resté intact ; corriger puis relancer le geste depuis la ligne du film."
        )
        _status(config, "error", "Réparation en échec — " + _item_title(line) + " : " + reason +
                " (détail dans l'onglet Reprise Plex)", error_detail=detail)
        log.warning("réparation : %s — geste %s — échec : %s (dossier %s)",
                    _item_title(line), gesture, reason, event)
        return {"ok": False, "message": reason, "delme_path": str(event)}