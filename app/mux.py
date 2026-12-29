"""Fusion MKV propre, verification des pistes et de la synchronisation (<= 20 ms)."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

from .media import choose_positions, evaluate_language, extract_audio_local, to_wav_16k, transcribe_wav

MAX_RESIDUAL_MS = 20.0
LANG_MAP = {"fr": "fra", "fre": "fra", "en": "eng", "ja": "jpn", "jpn": "jpn", "es": "spa",
            "de": "deu", "ger": "deu", "it": "ita", "pt": "por", "ko": "kor", "zh": "zho",
            "ar": "ara", "ru": "rus", "nl": "nld", "sv": "swe", "pl": "pol", "tr": "tur"}


class MuxError(RuntimeError):
    pass


def find_tool(name: str) -> str | None:
    exe = os.environ.get("XNIGHT_" + name.upper())
    if exe and Path(exe).exists():
        return exe
    return shutil.which(name)


def find_ffmpeg() -> str:
    ff = find_tool("ffmpeg")
    if ff:
        return ff
    import imageio_ffmpeg
    return imageio_ffmpeg.get_ffmpeg_exe()


def probe_media(path: str | Path, ffprobe: str | None = None) -> dict:
    ffprobe = ffprobe or find_tool("ffprobe")
    if not ffprobe:
        raise MuxError("ffprobe introuvable")
    proc = subprocess.run(
        [ffprobe, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)],
        capture_output=True, text=True, timeout=120, encoding="utf-8", errors="replace",
    )
    if proc.returncode != 0:
        raise MuxError("ffprobe a echoue (" + str(proc.returncode) + ")")
    try:
        return json.loads(proc.stdout)
    except Exception as exc:
        raise MuxError("sortie ffprobe illisible") from exc


def normalize_lang(value: str | None) -> str | None:
    if not value:
        return None
    v = str(value).strip().lower()
    return LANG_MAP.get(v, v[:3] if len(v) >= 3 else v)


def _start(st: dict) -> float:
    try:
        return float(st.get("start_time") or 0.0)
    except (TypeError, ValueError):
        return 0.0


def classify_streams(probe: dict) -> dict:
    streams = probe.get("streams") or []
    video = [s for s in streams if s.get("codec_type") == "video"]
    audio = [s for s in streams if s.get("codec_type") == "audio"]
    subs = [s for s in streams if s.get("codec_type") == "subtitle"]
    return {"video": video, "audio": sorted(audio, key=lambda s: int(s.get("index", 0))),
            "subtitles": sorted(subs, key=lambda s: int(s.get("index", 0)))}


def select_tracks(probe: dict, original_language: str | None) -> dict:
    groups = classify_streams(probe)
    if not groups["video"]:
        raise MuxError("aucune piste video dans le fichier source")
    if not groups["audio"]:
        raise MuxError("aucune piste audio dans le fichier source")
    video = groups["video"][0]
    audio = groups["audio"]
    fr_audio = audio[0]
    vo_audio = None
    orig = normalize_lang(original_language)
    if orig and orig != "fra":
        for a in audio[1:]:
            if normalize_lang((a.get("tags") or {}).get("language")) != "fra":
                vo_audio = a
                break
    subs_fr = [s for s in groups["subtitles"] if normalize_lang((s.get("tags") or {}).get("language")) == "fra"]
    subs_en = [s for s in groups["subtitles"] if normalize_lang((s.get("tags") or {}).get("language")) == "eng"]
    return {"video": video, "audio_fr": fr_audio, "audio_vo": vo_audio,
            "subs_fr": subs_fr[:1], "subs_en": subs_en[:1],
            "audio_all": audio, "subtitles_all": groups["subtitles"]}


def merge_tracks(src: str | Path, dst: str | Path, selection: dict, title: str,
                 original_language: str | None = None, sync_shifts_ms: dict | None = None) -> None:
    dst = Path(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists():
        dst.unlink()
    vid = int(selection["video"]["index"])
    fr = int(selection["audio_fr"]["index"])
    vo = selection.get("audio_vo")
    vo_id = int(vo["index"]) if vo else None
    sub_ids = [int(s["index"]) for s in (selection.get("subs_fr") or []) + (selection.get("subs_en") or [])]
    audio_ids = [fr] + ([vo_id] if vo_id is not None else [])
    orig = normalize_lang(original_language) or "und"
    mkvmerge = find_tool("mkvmerge")
    if mkvmerge:
        cmd = [mkvmerge, "-o", str(dst), "--title", title,
               "--video-tracks", str(vid), "--audio-tracks", ",".join(str(x) for x in audio_ids)]
        if sub_ids:
            cmd += ["--subtitle-tracks", ",".join(str(x) for x in sub_ids)]
        else:
            cmd += ["--no-subtitles"]
        cmd += ["--language", f"{fr}:fra", "--default-track-flag", f"{fr}:yes", "--track-name", f"{fr}:Français"]
        if vo_id is not None:
            cmd += ["--language", f"{vo_id}:{orig}", "--default-track-flag", f"{vo_id}:no", "--track-name", f"{vo_id}:Version originale"]
        for s in (selection.get("subs_fr") or []):
            cmd += ["--language", f"{s['index']}:fra", "--default-track-flag", f"{s['index']}:no"]
        for s in (selection.get("subs_en") or []):
            cmd += ["--language", f"{s['index']}:eng", "--default-track-flag", f"{s['index']}:no"]
        for tid, shift in (sync_shifts_ms or {}).items():
            ms = int(round(float(shift)))
            if ms != 0:
                cmd += ["--sync", f"{int(tid)}:{ms}"]
        order = [f"0:{vid}"] + [f"0:{x}" for x in audio_ids] + [f"0:{x}" for x in sub_ids]
        cmd += ["--track-order", ",".join(order), str(src)]
    else:
        ffmpeg = find_ffmpeg()
        audio_all = selection.get("audio_all") or []
        sub_all = selection.get("subtitles_all") or []
        cmd = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-i", str(src), "-map", "0:v:0", "-map", f"0:a:{audio_all.index(selection['audio_fr'])}"]
        if vo is not None:
            cmd += ["-map", f"0:a:{audio_all.index(vo)}"]
        for s in (selection.get("subs_fr") or []) + (selection.get("subs_en") or []):
            cmd += ["-map", f"0:s:{sub_all.index(s)}"]
        cmd += ["-c", "copy", "-metadata", f"title={title}",
                "-metadata:s:a:0", "language=fra", "-metadata:s:a:0", "title=Français", "-disposition:a:0", "default"]
        if vo is not None:
            cmd += ["-metadata:s:a:1", "language=" + orig, "-metadata:s:a:1", "title=Version originale", "-disposition:a:1", "0"]
        si = 0
        for s in (selection.get("subs_fr") or []):
            cmd += [f"-metadata:s:s:{si}", "language=fra", f"-disposition:s:{si}", "0"]
            si += 1
        for s in (selection.get("subs_en") or []):
            cmd += [f"-metadata:s:s:{si}", "language=eng", f"-disposition:s:{si}", "0"]
            si += 1
        cmd += [str(dst)]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=1800, encoding="utf-8", errors="replace")
    if proc.returncode != 0 or not dst.exists():
        raise MuxError("fusion impossible (outil " + ("mkvmerge" if mkvmerge else "ffmpeg") + ", code " + str(proc.returncode) + ")")


def output_residuals(probe: dict) -> dict:
    groups = classify_streams(probe)
    if not groups["video"]:
        return {"max_residual_ms": None, "residual_ms": {}}
    vstart = _start(groups["video"][0])
    res = {}
    for st in groups["audio"] + groups["subtitles"]:
        res[str(st.get("index"))] = round((_start(st) - vstart) * 1000.0, 3)
    max_abs = max((abs(v) for v in res.values()), default=0.0)
    return {"max_residual_ms": max_abs, "residual_ms": res}


def compute_sync_shifts_from_output(out_probe: dict, selection: dict) -> dict:
    """Decalage (ms) a appliquer a chaque piste source (id mkvmerge) pour annuler le residuel."""
    groups = classify_streams(out_probe)
    if not groups["video"]:
        return {}
    vstart = _start(groups["video"][0])
    out_tracks = groups["audio"] + groups["subtitles"]
    src_ids = [int(selection["audio_fr"]["index"])]
    if selection.get("audio_vo"):
        src_ids.append(int(selection["audio_vo"]["index"]))
    src_ids += [int(s["index"]) for s in (selection.get("subs_fr") or []) + (selection.get("subs_en") or [])]
    shifts = {}
    for tid, st in zip(src_ids, out_tracks):
        residual = (_start(st) - vstart) * 1000.0
        if abs(residual) >= 0.001:
            shifts[tid] = round(-residual, 3)
    return shifts


def graft_remux(output: str | Path, entries: list[dict], title: str,
                input_offsets: dict[int, float] | None = None,
                duration_limit_s: float | None = None) -> None:
    """Assemble des pistes venant de plusieurs fichiers (copie sans reencodage)."""
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    if output.exists():
        output.unlink()
    ffmpeg = find_ffmpeg()
    cmd = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error"]
    for idx_in, e in enumerate(entries):
        off = float(e.get("offset_s") or 0.0) + float((input_offsets or {}).get(idx_in) or 0.0)
        if abs(off) > 1e-6:
            cmd += ["-itsoffset", f"{off:.4f}"]
        cmd += ["-i", str(e["path"])]
    # index des entrees inchange : chaque entree = un fichier -i dans le meme ordre
    # (plusieurs entrees peuvent partager le meme chemin mais restent des entrees distinctes)
    for i, e in enumerate(entries):
        cmd += ["-map", f"{i}:{e['type']}:{e.get('type_index', 0)}"]
    cmd += ["-c", "copy"]
    a_count = s_count = 0
    for i, e in enumerate(entries):
        if e["type"] == "a":
            cmd += [f"-metadata:s:a:{a_count}", "language=" + str(e.get("language") or "und"),
                    f"-metadata:s:a:{a_count}", "title=" + str(e.get("title") or e.get("language") or "Audio"),
                    f"-disposition:a:{a_count}", "default" if e.get("default") else "0"]
            a_count += 1
        elif e["type"] == "s":
            cmd += [f"-metadata:s:s:{s_count}", "language=" + str(e.get("language") or "und"),
                    f"-disposition:s:{s_count}", "0"]
            s_count += 1
    cmd += ["-metadata", f"title={title}"]
    if duration_limit_s and float(duration_limit_s) > 0:
        cmd += ["-t", f"{float(duration_limit_s):.3f}"]
    cmd += [str(output)]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=1800, encoding="utf-8", errors="replace")
    if proc.returncode != 0 or not output.exists():
        raise MuxError("assemblage impossible (ffmpeg, code " + str(proc.returncode) + ")")


def graft_remux_synced(output: str | Path, entries: list[dict], title: str,
                       expected_residuals_ms: dict | None = None,
                       max_passes: int = 2, duration_limit_s: float | None = None) -> dict:
    """Assemble puis corrige les decalages d'entree (residus attendus, 2 passes au plus)."""
    adjustments: dict[int, float] = {}
    probe: dict = {}
    for attempt in range(max(1, max_passes)):
        graft_remux(output, entries, title, input_offsets=adjustments,
                    duration_limit_s=duration_limit_s)
        probe = probe_media(output)
        groups = classify_streams(probe)
        if not groups["video"]:
            return probe
        vstart = _start(groups["video"][0])
        audio_entries = [(i, e) for i, e in enumerate(entries) if e["type"] == "a"]
        sub_entries = [(i, e) for i, e in enumerate(entries) if e["type"] == "s"]
        changed = False
        if attempt + 1 < max_passes:
            for kind, pairs, streams in (("a", audio_entries, groups["audio"]),
                                         ("s", sub_entries, groups["subtitles"])):
                for pos, ((idx, _e), st) in enumerate(zip(pairs, streams)):
                    exp_ms = float((expected_residuals_ms or {}).get(kind + ":" + str(pos), 0.0))
                    act_ms = (_start(st) - vstart) * 1000.0
                    diff_ms = exp_ms - act_ms
                    if abs(diff_ms) > 1.0:
                        adjustments[idx] = adjustments.get(idx, 0.0) + diff_ms / 1000.0
                        changed = True
        if not changed:
            break
    return probe


def verify_output_loose(path: str | Path) -> dict:
    probe = probe_media(path)
    groups = classify_streams(probe)
    if not groups["video"] or not groups["audio"]:
        return {"ok": False, "reason": "piste video ou audio manquante apres reassemblage"}
    res = output_residuals(probe)
    max_res = res.get("max_residual_ms")
    if max_res is not None and max_res > MAX_RESIDUAL_MS:
        return {"ok": False, "reason": "desynchronisation residuelle " + str(max_res) + " ms (limite 20 ms)",
                "residual_ms": res.get("residual_ms")}
    return {"ok": True, "reason": None, "residual_ms": res.get("residual_ms"), "max_residual_ms": max_res,
            "audio_tracks": len(groups["audio"]), "subtitle_tracks": len(groups["subtitles"]),
            "audio_languages": [normalize_lang((a.get("tags") or {}).get("language")) for a in groups["audio"]]}


def verify_output_structure(path: str | Path, expected_residuals_ms: dict | None = None) -> dict:
    probe = probe_media(path)
    groups = classify_streams(probe)
    if not groups["video"]:
        return {"ok": False, "reason": "aucune piste video dans le MKV fusionne"}
    video = groups["video"][0]
    h = video.get("height")
    if not h or int(h) < 720:
        return {"ok": False, "reason": "resolution mesuree inferieure a 720p dans le MKV fusionne"}
    if not groups["audio"]:
        return {"ok": False, "reason": "aucune piste audio dans le MKV fusionne"}
    first = groups["audio"][0]
    lang = normalize_lang((first.get("tags") or {}).get("language"))
    if lang != "fra":
        return {"ok": False, "reason": "premiere piste audio non etiquetee francaise"}
    disp = first.get("disposition") or {}
    if not int(disp.get("default") or 0):
        return {"ok": False, "reason": "premiere piste audio non definie par defaut"}
    vstart = _start(video)
    residuals = {}
    a_pos = s_pos = 0
    for st in groups["audio"] + groups["subtitles"]:
        is_audio = st.get("codec_type") == "audio"
        short_key = ("a:" if is_audio else "s:") + str(a_pos if is_audio else s_pos)
        if is_audio:
            a_pos += 1
        else:
            s_pos += 1
        key = st.get("codec_type", "?") + ":" + str(st.get("index"))
        actual = (_start(st) - vstart) * 1000.0
        expected = float((expected_residuals_ms or {}).get(short_key, 0.0))
        residuals[key] = round(actual - expected, 3)
    max_res = max((abs(v) for v in residuals.values()), default=0.0)
    if max_res > MAX_RESIDUAL_MS:
        return {"ok": False, "reason": "desynchronisation residuelle " + str(round(max_res, 1)) + " ms (limite 20 ms)",
                "residual_ms": residuals, "max_residual_ms": max_res}
    return {"ok": True, "reason": None, "residual_ms": residuals, "max_residual_ms": max_res,
            "width": video.get("width"), "height": h,
            "duration_s": float((probe.get("format") or {}).get("duration") or 0.0),
            "audio_tracks": len(groups["audio"]), "subtitle_tracks": len(groups["subtitles"]),
            "audio_languages": [normalize_lang((a.get("tags") or {}).get("language")) for a in groups["audio"]],
            "subtitle_languages": [normalize_lang((s.get("tags") or {}).get("language")) for s in groups["subtitles"]]}


def verify_language_file(path: str | Path, probe: dict, config, tmp_dir: Path) -> dict:
    ffmpeg = find_ffmpeg()
    duration = float((probe.get("format") or {}).get("duration") or 0.0)
    positions = choose_positions(duration, count=5)
    tmp_dir = Path(tmp_dir)
    tmp_dir.mkdir(parents=True, exist_ok=True)
    extracts: list[dict] = []
    verdict = "need_more"
    reason = None
    try:
        for pos in positions:
            aac = tmp_dir / ("final_" + str(pos) + ".aac")
            wav = tmp_dir / ("final_" + str(pos) + ".wav")
            ex = extract_audio_local(ffmpeg, path, 0, pos, 30, aac)
            if ex.get("exit_code") != 0 or not aac.exists() or aac.stat().st_size == 0:
                extracts.append({"position_s": pos, "has_speech": False, "error": "extraction"})
            else:
                to_wav_16k(ffmpeg, aac, wav)
                tr = transcribe_wav(ffmpeg, wav, config.whisper_model, config.whisper_cpu_threads)
                tr["position_s"] = pos
                extracts.append(tr)
            verdict, reason = evaluate_language(extracts)
            if verdict in ("pass", "fail"):
                break
        return {"ok": verdict == "pass", "reason": None if verdict == "pass" else (reason or "langue non prouvee"),
                "extracts": extracts}
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def detect_language_file(path: str | Path, probe: dict, config, tmp_dir: Path,
                         audio_index: int = 0) -> str | None:
    """Detecte la langue dominante d'une piste audio (code ISO 639-2, ex. eng) ou None."""
    ffmpeg = find_ffmpeg()
    duration = float((probe.get("format") or {}).get("duration") or 0.0)
    positions = choose_positions(duration, count=3)
    tmp_dir = Path(tmp_dir)
    tmp_dir.mkdir(parents=True, exist_ok=True)
    try:
        for pos in positions:
            aac = tmp_dir / ("det_" + str(pos) + ".aac")
            wav = tmp_dir / ("det_" + str(pos) + ".wav")
            ex = extract_audio_local(ffmpeg, path, audio_index, pos, 30, aac)
            if ex.get("exit_code") != 0 or not aac.exists() or aac.stat().st_size == 0:
                continue
            to_wav_16k(ffmpeg, aac, wav)
            tr = transcribe_wav(ffmpeg, wav, config.whisper_model, config.whisper_cpu_threads)
            if tr.get("has_speech") and (tr.get("language_probability") or 0) >= 0.60:
                lang = normalize_lang(tr.get("language"))
                if lang:
                    return lang
        return None
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)