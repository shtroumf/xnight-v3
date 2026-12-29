"""Fusion de doublons Plex (collisions de renommage) : meilleure video + pistes audio/sous-titres combines."""
from __future__ import annotations

import logging
import os
import re
import shutil
import subprocess
import uuid
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from .config import Config
from .db import set_module_status, utc_now
from .media import estimate_audio_delay, find_ffmpeg
from .mux import (classify_streams, graft_remux_synced, normalize_lang, output_residuals,
                  probe_media)
from .night_utils import safe_filename
from .plex_library import video_class
from .repair_store import get_rename_proposals, update_rename_proposal

_VIDEO_COVER_CODECS = {"mjpeg", "png", "bmp", "gif", "webp"}
_MKV_SUB_CODECS = {"subrip", "srt", "ass", "ssa", "hdmv_pgs_subtitle", "dvd_subtitle",
                   "dvb_subtitle"}
_CODEC_RANK = {"truehd": 6, "dts": 5, "flac": 5, "eac3": 4, "ac3": 3, "aac": 2, "mp3": 1, "opus": 2}
_LANG_LABELS = {"fra": "Français", "eng": "English", "spa": "Español", "deu": "Deutsch",
                "ita": "Italiano", "por": "Português", "jpn": "日本語", "kor": "한국어",
                "zho": "中文", "ara": "العربية", "rus": "Русский", "swe": "Svenska",
                "nld": "Nederlands", "pol": "Polski", "tur": "Türkçe"}


class DuplicateError(RuntimeError):
    pass


log = logging.getLogger(__name__)


def _status(config: Config, status: str, activity: str | None = None, progress: float | None = None) -> None:
    try:
        set_module_status(config.state_dir, "renommage", status, activity, progress)
    except Exception:
        pass


def _is_3d(path: str | Path) -> bool:
    return "3d" in Path(path).stem.lower()


def is_collision_proposal(prop: dict) -> bool:
    return str(prop.get("status") or "") == "failed" and "existe déjà" in str(prop.get("message") or "")


def _main_video_index(probe: dict) -> int | None:
    videos = classify_streams(probe)["video"]
    best_idx = None
    best_key = None
    for idx, stream in enumerate(videos):
        codec = str(stream.get("codec_name") or "").lower()
        disp = stream.get("disposition") or {}
        if int(disp.get("attached_pic") or 0) or codec in _VIDEO_COVER_CODECS:
            continue
        w = int(stream.get("width") or 0)
        h = int(stream.get("height") or 0)
        key = (w * h, float(stream.get("bit_rate") or 0))
        if best_key is None or key > best_key:
            best_key = key
            best_idx = idx
    if best_idx is None and videos:
        best_idx = 0
    return best_idx


def _fps(stream: dict) -> float | None:
    raw = str(stream.get("avg_frame_rate") or stream.get("r_frame_rate") or "").strip()
    if not raw:
        return None
    if "/" in raw:
        try:
            num, den = raw.split("/", 1)
            n, d = float(num), float(den)
            if n > 0 and d > 0:
                return n / d
        except (TypeError, ValueError, ZeroDivisionError):
            return None
        return None
    try:
        val = float(raw)
        return val if val > 0 else None
    except (TypeError, ValueError):
        return None


def _stream_start(stream: dict, probe: dict) -> float:
    try:
        start = float(stream.get("start_time") or 0.0)
    except (TypeError, ValueError):
        start = 0.0
    try:
        base = float((probe.get("format") or {}).get("start_time") or 0.0)
    except (TypeError, ValueError):
        base = 0.0
    return start - base


def _inspect_file(path: str | Path) -> dict:
    path = Path(path)
    if not path.exists():
        raise DuplicateError("fichier introuvable : " + str(path))
    probe = probe_media(path)
    groups = classify_streams(probe)
    vid_idx = _main_video_index(probe)
    if vid_idx is None:
        raise DuplicateError("aucune piste vidéo dans " + path.name)
    video = groups["video"][vid_idx]
    fmt = probe.get("format") or {}
    try:
        duration = float(fmt.get("duration") or 0.0)
    except (TypeError, ValueError):
        duration = 0.0
    try:
        fmt_bitrate = int(float(fmt.get("bit_rate") or 0))
    except (TypeError, ValueError):
        fmt_bitrate = 0
    audio = []
    for idx, st in enumerate(groups["audio"]):
        tags = st.get("tags") or {}
        lang = normalize_lang(tags.get("language")) or "und"
        audio.append({
            "index": idx, "language": lang, "channels": int(st.get("channels") or 0),
            "bitrate": int(st.get("bit_rate") or 0),
            "codec": str(st.get("codec_name") or "").lower(),
            "title": str(tags.get("title") or ""),
            "default": int((st.get("disposition") or {}).get("default") or 0),
            "start": _stream_start(st, probe),
        })
    subtitles = []
    for idx, st in enumerate(groups["subtitles"]):
        tags = st.get("tags") or {}
        lang = normalize_lang(tags.get("language")) or "und"
        codec = str(st.get("codec_name") or "").lower()
        subtitles.append({
            "index": idx, "language": lang, "codec": codec,
            "title": str(tags.get("title") or ""),
            "forced": int((st.get("disposition") or {}).get("forced") or 0),
            "start": _stream_start(st, probe),
        })
    return {
        "path": str(path), "probe": probe, "duration": duration, "format_bitrate": fmt_bitrate,
        "video_index": vid_idx, "video": video,
        "width": int(video.get("width") or 0), "height": int(video.get("height") or 0),
        "video_bitrate": int(video.get("bit_rate") or 0) or fmt_bitrate,
        "video_codec": str(video.get("codec_name") or ""),
        "fps": _fps(video), "video_start": _stream_start(video, probe),
        "audio": audio, "subtitles": subtitles,
    }


def _video_rank(info: dict) -> tuple:
    return (video_class(info["width"], info["height"]), info["video_bitrate"],
            info["width"] * info["height"])


def _best_audio(info: dict, language: str) -> dict | None:
    tracks = [a for a in info["audio"] if a["language"] == language]
    if not tracks:
        return None
    return max(tracks, key=lambda a: (a["channels"], a["bitrate"], _CODEC_RANK.get(a["codec"], 0),
                                       a["default"]))


def _common_audio_pairs(info_a: dict, info_b: dict) -> list[tuple[dict, dict]]:
    langs_a = {a["language"] for a in info_a["audio"] if a["language"] != "und"}
    langs_b = {a["language"] for a in info_b["audio"] if a["language"] != "und"}
    common = langs_a & langs_b
    if not common:
        return []
    priority = {"fra": 0, "eng": 1}
    pairs = []
    for lang in sorted(common, key=lambda code: (priority.get(code, 5), code)):
        tracks_a = sorted([a for a in info_a["audio"] if a["language"] == lang],
                          key=lambda a: (a["channels"], a["bitrate"]), reverse=True)
        tracks_b = sorted([a for a in info_b["audio"] if a["language"] == lang],
                          key=lambda a: (a["channels"], a["bitrate"]), reverse=True)
        for ta in tracks_a:
            for tb in tracks_b:
                pairs.append((ta, tb))
                if len(pairs) >= 12:
                    return pairs
    return pairs


def _frame_signature(ffmpeg: str, path: str, at_s: float) -> list | None:
    try:
        proc = subprocess.run(
            [ffmpeg, "-hide_banner", "-loglevel", "error", "-ss", f"{max(0.0, at_s):.2f}",
             "-i", str(path), "-frames:v", "1", "-vf", "scale=32:18,format=gray",
             "-f", "rawvideo", "-"],
            capture_output=True, timeout=60,
        )
    except Exception:
        return None
    if proc.returncode != 0 or len(proc.stdout) < 32 * 18:
        return None
    return list(proc.stdout[:32 * 18])


def _corr_samples(a: list[int], b: list[int]) -> float:
    import numpy as np
    x = np.asarray(a, dtype="float64"); y = np.asarray(b, dtype="float64")
    x = x - x.mean(); y = y - y.mean()
    den = float(np.sqrt((x * x).sum() * (y * y).sum()))
    return float((x * y).sum() / den) if den > 0 else 0.0


def _frames_match(path_a: str, dur_a: float, path_b: str, dur_b: float) -> bool:
    if dur_a <= 1 or dur_b <= 1:
        return False
    ffmpeg = find_ffmpeg()
    fr = (0.18, 0.34, 0.5, 0.66, 0.82)
    corrs = []
    for frac in fr:
        fa = _frame_signature(ffmpeg, path_a, dur_a * frac)
        fb = _frame_signature(ffmpeg, path_b, dur_b * frac)
        if fa is None or fb is None:
            continue
        corrs.append(_corr_samples(fa, fb))
    if len(corrs) < 3:
        return False
    good = sum(1 for c in corrs if c >= 0.85)
    if good >= max(3, len(corrs) - 1):
        return True
    # tolerance HDR/SDR ou etalonnage different : plusieurs images tres proches
    ordered = sorted(corrs)
    median = ordered[len(ordered) // 2]
    close = sum(1 for c in corrs if c >= 0.45)
    return median >= 0.60 and close >= 4


def _norm_entries(entries: list[dict], preferred_lang: str = "fra") -> list[dict]:
    others_v = [e for e in entries if e["type"] == "v"]
    subs = [e for e in entries if e["type"] == "s"]
    audios = [e for e in entries if e["type"] == "a"]
    for e in audios:
        e["default"] = False
    pref = [e for e in audios if e.get("language") == preferred_lang]
    rest = [e for e in audios if e.get("language") != preferred_lang]
    ordered = pref + rest
    if ordered:
        ordered[0]["default"] = True
    return others_v[:1] + ordered + subs


def _expected_residuals(entries: list[dict]) -> dict[str, float]:
    video = next((e for e in entries if e["type"] == "v"), None)
    if video is None:
        return {}
    vstart = float(video.get("offset_s") or 0.0) + float(video.get("_start") or 0.0)
    expected = {}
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


def analyze_duplicate_pair(source_path: str | Path, target_path: str | Path, tmp_dir: str | Path) -> dict:
    """Analyse deux fichiers doublons et construit le plan de fusion (sans modifier les fichiers)."""
    tmp = Path(tmp_dir)
    tmp.mkdir(parents=True, exist_ok=True)
    try:
        info_a = _inspect_file(source_path)  # A = source (ancien nom)
        info_b = _inspect_file(target_path)  # B = cible (nom standard)
    except Exception as exc:
        return {"mergeable": False, "reason": str(exc)}

    warnings = []
    is3d_a = _is_3d(source_path)
    is3d_b = _is_3d(target_path)
    # un fichier 3D (souvent cote a cote / haut-bas) n'est pas une meilleure video pour Plex 2D.
    if is3d_a != is3d_b:
        chosen = "target" if is3d_a else "source"
        warnings.append("fichier 3D écarté pour la vidéo (" + ("source" if is3d_a else "cible") + ")")
    else:
        if _video_rank(info_b) >= _video_rank(info_a):
            chosen = "target"
        else:
            chosen = "source"
    chosen_info = info_b if chosen == "target" else info_a
    other_info = info_a if chosen == "target" else info_b

    # --- Identite du contenu et decalage temporel ---
    method = None
    delta_s = 0.0
    sync_detail = None
    pairs = _common_audio_pairs(info_a, info_b)
    last_reason = None
    for idx_pair, (ta, tb) in enumerate(pairs):
        try:
            res = estimate_audio_delay(
                info_a["path"], ta["index"], info_b["path"], tb["index"],
                tmp / ("sync_" + str(idx_pair)), duration_s=min(info_a["duration"], info_b["duration"]),
                max_delay_s=15.0, fractions=(0.15, 0.45, 0.75),
            )
        except Exception as exc:
            res = {"ok": False, "reason": type(exc).__name__}
        sync_detail = res
        if res.get("ok") and float(res.get("confidence") or 0) >= 0.20 and float(res.get("spread_s") or 0) <= 0.15:
            method = "audio_sync"
            delta_s = float(res.get("delay_s") or 0.0)
            break
        last_reason = str(res.get("reason") or "corrélation audio insuffisante")
    if method is None and pairs:
        warnings.append("synchronisation audio non concluante (" + str(last_reason or "corrélation audio insuffisante") + ")")
    dur_a, dur_b = info_a["duration"], info_b["duration"]
    max_dur = max(dur_a, dur_b, 1.0)
    dur_diff = abs(dur_a - dur_b)
    dur_rel = dur_diff / max_dur
    fps_a, fps_b = info_a["fps"], info_b["fps"]

    cadence = False
    if method is None and fps_a and fps_b and abs(fps_a - fps_b) >= 0.02 and dur_a > 1 and dur_b > 1:
        expected_ratio = fps_b / fps_a  # dur_a / dur_b
        actual_ratio = dur_a / dur_b
        if abs(actual_ratio - expected_ratio) / expected_ratio <= 0.01:
            cadence = True
            method = "cadence"
            warnings.append("cadence différente (" + str(round(fps_a, 3)) + " i/s contre " +
                            str(round(fps_b, 3)) + " i/s) : pistes de l'autre fichier non reprises")
    if method is None and dur_rel <= 0.02:
        if _frames_match(info_a["path"], dur_a, info_b["path"], dur_b):
            method = "frames"
            warnings.append("contenu confirmé par comparaison d'images")

    if method is None:
        return {"mergeable": False,
                "reason": "contenu non confirmé identique (corrélation audio et images insuffisantes)",
                "warnings": warnings, "source": info_a, "target": info_b, "chosen": chosen}

    # Decalage global : si B est en retard de delta sur A, on decale A de +delta (ou B de -delta).
    if method == "audio_sync":
        offset_a = max(delta_s, 0.0)
        offset_b = max(-delta_s, 0.0)
    else:
        offset_a = 0.0
        offset_b = 0.0
    offsets = {"source": offset_a, "target": offset_b}

    dur_tol = max(1.5, 0.001 * max_dur)
    if method == "cadence":
        import_other = False
    elif method == "audio_sync":
        import_other = True
        if dur_diff > dur_tol:
            warnings.append("écart de durée " + str(round(dur_diff, 1)) +
                            " s : pistes de l'autre fichier alignées par corrélation, sortie limitée à la durée vidéo")
    else:
        import_other = dur_diff <= dur_tol
        if not import_other:
            warnings.append("écart de durée " + str(round(dur_diff, 1)) +
                            " s : pistes audio/sous-titres de l'autre fichier ignorées")

    def file_key_for_chosen() -> str:
        return chosen

    def file_key_other() -> str:
        return "source" if chosen == "target" else "target"

    entries: list[dict] = []
    # --- Video ---
    entries.append({
        "path": chosen_info["path"], "type": "v", "type_index": chosen_info["video_index"],
        "offset_s": offsets[file_key_for_chosen()], "_start": chosen_info["video_start"],
    })
    # --- Audio : toutes les pistes du fichier choisi + langues manquantes de l'autre ---
    audio_plan = []
    chosen_langs = set()
    for track in chosen_info["audio"]:
        lang = track["language"]
        chosen_langs.add(lang)
        title = track.get("title") or _LANG_LABELS.get(lang, "Audio " + str(track["index"] + 1))
        entries.append({
            "path": chosen_info["path"], "type": "a", "type_index": track["index"],
            "language": lang, "title": title, "default": bool(track.get("default")),
            "offset_s": offsets[file_key_for_chosen()], "_start": track["start"],
        })
        audio_plan.append({"language": lang, "origin": "chosen", "channels": track["channels"],
                           "codec": track["codec"], "bitrate": track["bitrate"]})
    if import_other:
        other_langs: list[str] = []
        for track in other_info["audio"]:
            if track["language"] not in other_langs:
                other_langs.append(track["language"])
        for lang in other_langs:
            if lang in chosen_langs:
                continue
            track = _best_audio(other_info, lang)
            if not track:
                continue
            chosen_langs.add(lang)
            title = track.get("title") or _LANG_LABELS.get(lang, "Audio " + str(track["index"] + 1))
            entries.append({
                "path": other_info["path"], "type": "a", "type_index": track["index"],
                "language": lang, "title": title, "default": False,
                "offset_s": offsets[file_key_other()], "_start": track["start"],
            })
            audio_plan.append({"language": lang, "origin": "other", "channels": track["channels"],
                               "codec": track["codec"], "bitrate": track["bitrate"]})
    # --- Sous-titres : tous ceux du fichier choisi (codecs compatibles MKV) + FR/EN manquants de l'autre ---
    sub_plan = []
    chosen_sub_langs = set()
    for s in chosen_info["subtitles"]:
        if s["codec"] not in _MKV_SUB_CODECS:
            warnings.append("sous-titre ignoré (codec " + (s["codec"] or "?") + ") : " + s["language"])
            continue
        entries.append({
            "path": chosen_info["path"], "type": "s", "type_index": s["index"],
            "language": s["language"], "title": s.get("title") or "",
            "offset_s": offsets[file_key_for_chosen()], "_start": s["start"],
            "codec": s["codec"], "forced": s["forced"],
        })
        chosen_sub_langs.add(s["language"])
        sub_plan.append({"language": s["language"], "origin": "chosen", "codec": s["codec"]})
    if import_other:
        for s in other_info["subtitles"]:
            if s["language"] not in ("fra", "eng") or s["language"] in chosen_sub_langs:
                continue
            if s["codec"] not in _MKV_SUB_CODECS:
                warnings.append("sous-titre ignoré (codec " + (s["codec"] or "?") + ") : " + s["language"])
                continue
            entries.append({
                "path": other_info["path"], "type": "s", "type_index": s["index"],
                "language": s["language"], "title": s.get("title") or "",
                "offset_s": offsets[file_key_other()], "_start": s["start"],
                "codec": s["codec"], "forced": s["forced"],
            })
            chosen_sub_langs.add(s["language"])
            sub_plan.append({"language": s["language"], "origin": "other", "codec": s["codec"]})
    if not any(e["type"] == "a" for e in entries):
        return {"mergeable": False, "reason": "aucune piste audio exploitable", "warnings": warnings,
                "source": info_a, "target": info_b, "chosen": chosen}

    entries = _norm_entries(entries, "fra")
    return {
        "mergeable": True, "reason": None, "method": method, "chosen": chosen,
        "delta_s": round(delta_s, 4) if method == "audio_sync" else 0.0,
        "offsets": offsets, "warnings": warnings,
        "video": {"file": chosen, "width": chosen_info["width"], "height": chosen_info["height"],
                  "codec": chosen_info["video_codec"], "bitrate": chosen_info["video_bitrate"],
                  "fps": chosen_info["fps"]},
        "audio": audio_plan, "subtitles": sub_plan, "import_other": import_other,
        "video_duration": chosen_info["duration"] + max(offset_a, offset_b),
        "entries": entries,
        "duration_a": dur_a, "duration_b": dur_b, "fps_a": fps_a, "fps_b": fps_b,
        "sync": {"ok": True, "delay_s": sync_detail.get("delay_s") if sync_detail else None,
                 "confidence": sync_detail.get("confidence") if sync_detail else None,
                 "spread_s": sync_detail.get("spread_s") if sync_detail else None},
    }


def verify_duplicate_output(path: str | Path, entries: list[dict], expected: dict) -> dict:
    try:
        probe = probe_media(path)
    except Exception as exc:
        return {"ok": False, "reason": "probe du MKV fusionné impossible : " + str(exc)}
    groups = classify_streams(probe)
    if not groups["video"]:
        return {"ok": False, "reason": "aucune piste vidéo dans le MKV fusionné"}
    a_entries = [e for e in entries if e["type"] == "a"]
    s_entries = [e for e in entries if e["type"] == "s"]
    if len(groups["audio"]) != len(a_entries):
        return {"ok": False, "reason": "nombre de pistes audio inattendu (" + str(len(groups["audio"])) +
                " au lieu de " + str(len(a_entries)) + ")"}
    if len(groups["subtitles"]) != len(s_entries):
        return {"ok": False, "reason": "nombre de sous-titres inattendu (" + str(len(groups["subtitles"])) +
                " au lieu de " + str(len(s_entries)) + ")"}
    if groups["audio"]:
        disp = groups["audio"][0].get("disposition") or {}
        if not int(disp.get("default") or 0):
            return {"ok": False, "reason": "première piste audio non définie par défaut"}
    res = output_residuals(probe)
    vstart = None
    try:
        vstart = float(groups["video"][0].get("start_time") or 0.0)
        base = float((probe.get("format") or {}).get("start_time") or 0.0)
        vstart -= base
    except (TypeError, ValueError):
        vstart = 0.0
    max_dev = 0.0
    a_pos = s_pos = 0
    for st in groups["audio"] + groups["subtitles"]:
        is_audio = st.get("codec_type") == "audio"
        key = ("a:" if is_audio else "s:") + str(a_pos if is_audio else s_pos)
        if is_audio:
            a_pos += 1
        else:
            s_pos += 1
        try:
            actual_ms = (_stream_start(st, probe) - vstart) * 1000.0
        except Exception:
            actual_ms = 0.0
        exp_ms = float(expected.get(key, 0.0))
        max_dev = max(max_dev, abs(actual_ms - exp_ms))
    if max_dev > 20.0:
        return {"ok": False, "reason": "désynchronisation résiduelle " + str(round(max_dev, 1)) + " ms (limite 20 ms)",
                "max_deviation_ms": max_dev}
    return {"ok": True, "reason": None, "max_deviation_ms": round(max_dev, 3),
            "audio_tracks": len(groups["audio"]), "subtitle_tracks": len(groups["subtitles"]),
            "video_width": groups["video"][0].get("width"), "video_height": groups["video"][0].get("height"),
            "residual_ms": res.get("residual_ms")}


def _backup_dir(config: Config, target: Path) -> Path:
    label = safe_filename(target.stem + " — fusion doublons")
    day = datetime.now(ZoneInfo(config.tz)).strftime("%Y-%m-%d")
    root = Path(config.delme_dir) / "remplaces"
    event = root / (label + " — " + day)
    if event.exists():
        event = root / (label + " — " + day + " — " + datetime.now().strftime("%H%M%S"))
        if event.exists():
            event = root / (label + " — " + day + " — " + uuid.uuid4().hex[:6])
    event.mkdir(parents=True, exist_ok=True)
    return event


def _install_merged(config: Config, source: Path, target: Path, out_path: Path) -> Path:
    bdir = _backup_dir(config, target)
    moved = []
    try:
        for src in (target, source):
            if src.exists():
                dest = bdir / src.name
                if dest.exists():
                    dest = bdir / (src.stem + " — " + uuid.uuid4().hex[:4] + src.suffix)
                shutil.move(str(src), str(dest))
                moved.append((dest, src))
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp_target = target.parent / (".xnight-tmp-" + uuid.uuid4().hex)
        shutil.copy2(str(out_path), str(tmp_target))
        os.replace(str(tmp_target), str(target))
        return bdir
    except Exception as exc:
        try:
            if target.exists():
                target.unlink()
        except Exception:
            pass
        for dest, orig in reversed(moved):
            try:
                if dest.exists():
                    orig.parent.mkdir(parents=True, exist_ok=True)
                    shutil.move(str(dest), str(orig))
            except Exception:
                pass
        raise DuplicateError("installation du MKV fusionné impossible : " + type(exc).__name__)


def _cleanup_failed(config: Config, target: Path, reason: str, tmp: Path) -> Path:
    label = safe_filename(target.stem + " — fusion doublons")
    day = datetime.now(ZoneInfo(config.tz)).strftime("%Y-%m-%d")
    root = Path(config.delme_dir) / "echecs"
    event = root / (label + " — " + day)
    if event.exists():
        event = root / (label + " — " + day + " — " + datetime.now().strftime("%H%M%S"))
    event.mkdir(parents=True, exist_ok=True)
    for p in tmp.glob("*") if tmp.exists() else []:
        try:
            if p.is_file():
                shutil.copy2(str(p), str(event / p.name))
        except Exception:
            pass
    try:
        (event / "explication.txt").write_text(
            "xnight-v3 — fusion de doublons\nFilm cible : " + target.name + "\nRaison : " + reason +
            "\n\nLes fichiers d'origine n'ont pas été modifiés.\n", encoding="utf-8")
    except Exception:
        pass
    return event


def _resolve_proposals(config: Config, proposal: dict, source: Path, target: Path,
                       message: str) -> None:
    state = config.state_dir
    paths = {str(source), str(target)}
    for prop in get_rename_proposals(state):
        if str(prop.get("rating_key")) == str(proposal.get("rating_key")):
            update_rename_proposal(state, prop["rating_key"], "applied", message,
                                   new_path=str(target), old_path=str(source))
        elif prop.get("status") in ("proposed", "failed") and (
                str(prop.get("old_path")) in paths or str(prop.get("new_path")) in paths):
            update_rename_proposal(state, prop["rating_key"], "applied",
                                   "doublon fusionné dans " + target.name,
                                   new_path=str(target))


def _summary_message(plan: dict, target: Path, backup: Path) -> str:
    vid = plan["video"]
    aud = ", ".join(a["language"] + ("(" + str(a["channels"]) + "ch)") for a in plan["audio"])
    msg = ("doublons fusionnés → " + target.name + " : vidéo " + str(vid["width"]) + "x" + str(vid["height"]) +
           " (" + str(vid["codec"]) + "), " + str(len(plan["audio"])) + " piste(s) audio [" + aud + "], " +
           str(len(plan["subtitles"])) + " sous-titre(s)")
    if plan["warnings"]:
        msg += " — " + " ; ".join(plan["warnings"])
    msg += " — originaux dans " + str(backup)
    return msg


def merge_duplicate_proposal(config: Config, proposal: dict) -> dict:
    state = config.state_dir
    source = Path(proposal.get("old_path") or "")
    target = Path(proposal.get("new_path") or "")
    rk = str(proposal.get("rating_key") or "")
    tmp = Path(config.work_dir) / "repair" / "duplicates" / rk
    try:
        if str(source) == str(target):
            raise DuplicateError("source et cible identiques")
        if not source.exists():
            raise DuplicateError("fichier source introuvable : " + source.name)
        if not target.exists():
            raise DuplicateError("fichier cible introuvable : " + target.name)
        _status(config, "working", "Fusion doublons — " + target.stem)
        log.info("fusion doublons : %s + %s — analyse", source.name, target.name)
        tmp.mkdir(parents=True, exist_ok=True)
        plan = analyze_duplicate_pair(source, target, tmp / "analyse")
        if not plan.get("mergeable"):
            raise DuplicateError(str(plan.get("reason") or "fusion impossible"))
        log.info("fusion doublons : %s + %s — méthode %s, vidéo %s (%sx%s), %s audio, %s sous-titres%s",
                 source.name, target.name, plan.get("method"), plan.get("chosen"),
                 (plan.get("video") or {}).get("width"), (plan.get("video") or {}).get("height"),
                 len(plan.get("audio") or []), len(plan.get("subtitles") or []),
                 (" — " + " ; ".join(plan.get("warnings") or [])) if plan.get("warnings") else "")
        entries = plan["entries"]
        expected = _expected_residuals(entries)
        out = tmp / "merged.mkv"
        _status(config, "working", "Assemblage doublons — " + target.stem)
        graft_remux_synced(out, entries, target.stem, expected_residuals_ms=expected,
                           duration_limit_s=float(plan.get("video_duration") or 0.0) or None)
        _status(config, "working", "Vérification doublons — " + target.stem)
        check = verify_duplicate_output(out, entries, expected)
        if not check.get("ok"):
            raise DuplicateError(str(check.get("reason") or "vérification du MKV fusionné impossible"))
        backup = _install_merged(config, source, target, out)
        msg = _summary_message(plan, target, backup)
        _resolve_proposals(config, proposal, source, target, msg)
        _status(config, "idle")
        log.info("fusion doublons : %s — réussie : %s", target.name, msg)
        return {"ok": True, "message": msg, "backup": str(backup), "plan": {
            "method": plan["method"], "chosen": plan["chosen"], "warnings": plan["warnings"],
            "video": plan["video"], "audio": plan["audio"], "subtitles": plan["subtitles"],
            "delta_s": plan["delta_s"], "verification": check}}
    except Exception as exc:
        reason = str(exc) if isinstance(exc, DuplicateError) else "erreur interne (" + type(exc).__name__ + ")"
        _cleanup_failed(config, target, reason, tmp)
        try:
            update_rename_proposal(state, rk, "failed",
                                   "un fichier du même nom existe déjà à la destination — fusion impossible : " + reason)
        except Exception:
            pass
        _status(config, "idle")
        log.warning("fusion doublons : %s — échec : %s", target.name, reason)
        return {"ok": False, "message": reason}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _select_duplicate_proposals(config: Config, rating_keys: list[str] | None = None,
                                apply_all: bool = False) -> list[dict]:
    wanted = {str(k) for k in (rating_keys or []) if str(k)}
    props = [p for p in get_rename_proposals(config.state_dir) if is_collision_proposal(p)]
    if not apply_all:
        props = [p for p in props if str(p.get("rating_key")) in wanted]
    return props


def preview_duplicate_merges(config: Config, rating_keys: list[str] | None = None,
                             apply_all: bool = False) -> dict:
    props = _select_duplicate_proposals(config, rating_keys, apply_all)
    results = []
    root = Path(config.work_dir) / "repair" / "duplicates_preview"
    shutil.rmtree(root, ignore_errors=True)
    try:
        for prop in props:
            source = Path(prop.get("old_path") or "")
            target = Path(prop.get("new_path") or "")
            tmp = root / str(prop.get("rating_key"))
            if not source.exists() or not target.exists():
                results.append({"rating_key": prop.get("rating_key"), "old_name": prop.get("old_name"),
                                "new_name": prop.get("new_name"), "mergeable": False,
                                "reason": "fichier source ou cible introuvable"})
                continue
            plan = analyze_duplicate_pair(source, target, tmp)
            slim = {k: plan.get(k) for k in ("mergeable", "reason", "method", "chosen", "warnings",
                                              "video", "audio", "subtitles", "delta_s", "import_other",
                                              "duration_a", "duration_b", "fps_a", "fps_b", "sync",
                                              "video_duration")}
            slim.update({"rating_key": prop.get("rating_key"), "old_name": prop.get("old_name"),
                         "new_name": prop.get("new_name"), "library": prop.get("library")})
            results.append(slim)
    finally:
        shutil.rmtree(root, ignore_errors=True)
    return {"ok": True, "count": len(results),
            "mergeable": sum(1 for r in results if r.get("mergeable")), "results": results}


def merge_duplicate_proposals(config: Config, rating_keys: list[str] | None = None,
                              apply_all: bool = False) -> dict:
    props = _select_duplicate_proposals(config, rating_keys, apply_all)
    results = []
    merged = failed = 0
    total = len(props)
    _status(config, "working", "Fusion des doublons — 0/" + str(total), 0.0 if total else None)
    try:
        for idx, prop in enumerate(props, 1):
            _status(config, "working", "Fusion doublons " + str(idx) + "/" + str(total) + " — " +
                    str(prop.get("old_name") or ""), idx / max(1, total))
            # relire l'etat : une fusion precedente peut avoir resolu cette ligne (ex. paire croisee)
            fresh = next((p for p in get_rename_proposals(config.state_dir)
                          if str(p.get("rating_key")) == str(prop.get("rating_key"))), None)
            if fresh is None or not is_collision_proposal(fresh):
                results.append({"rating_key": prop.get("rating_key"), "ok": True, "skipped": True,
                                "message": "déjà résolu"})
                continue
            res = merge_duplicate_proposal(config, fresh)
            res.update({"rating_key": prop.get("rating_key"), "old_name": prop.get("old_name"),
                        "new_name": prop.get("new_name")})
            results.append(res)
            if res.get("ok") and not res.get("skipped"):
                merged += 1
            elif not res.get("skipped"):
                failed += 1
    finally:
        _status(config, "idle")
    return {"ok": True, "merged": merged, "failed": failed, "total": total, "results": results}
