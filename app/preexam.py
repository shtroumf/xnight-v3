"""Pre-examen d'un candidat (dimanche) : qualite reelle, pistes, 3 extraits, ecoute."""
from __future__ import annotations

import shutil
import time
from pathlib import Path

from .catalog_store import FilmCandidate
from .media import (choose_positions, evaluate_language, extract_audio, find_ffmpeg,
                    probe_stream, to_wav_16k, transcribe_wav)


def _fail(reason: str, **extra) -> dict:
    out = {"ok": False, "reason": reason}
    out.update(extra)
    return out


def run_preexam(client, candidate: FilmCandidate, config, work_dir, gateway, pacer,
                deadline: float | None = None) -> dict:
    stream = candidate.best
    url = client.stream_url(stream.stream_id, stream.ext)
    label = candidate.parsed_title + " (" + str(candidate.year) + ")"
    tmp_dir = Path(work_dir) / "preexam" / (str(candidate.year) + "_" + str(stream.stream_id))
    tmp_dir.mkdir(parents=True, exist_ok=True)
    ffmpeg = find_ffmpeg()

    def guarded(fn):
        if deadline is not None and time.time() >= deadline:
            from .gateway import TimeBudgetExceeded
            raise TimeBudgetExceeded("fenetre terminee")
        pacer.before_open()
        with gateway.lock(label):
            return fn()

    try:
        try:
            probe = guarded(lambda: probe_stream(ffmpeg, url))
        except Exception as exc:
            from .gateway import TimeBudgetExceeded
            if isinstance(exc, TimeBudgetExceeded):
                raise
            return _fail("flux injoignable", phase="probe")
        video = probe.get("video") or {}
        w, h = video.get("width"), video.get("height")
        if not w or not h:
            return _fail("aucune piste video mesuree", phase="probe")
        if h < 720:
            return _fail("resolution mesuree inferieure a 720p (" + str(w) + "x" + str(h) + ")", phase="probe")
        if not probe.get("audio"):
            return _fail("aucune piste audio", phase="probe")
        duration = probe.get("duration_s")
        positions = choose_positions(duration, count=5)
        if not positions:
            return _fail("duree du flux exploitable inconnue", phase="probe")
        extracts: list[dict] = []
        verdict = None
        idx = 0
        while idx < len(positions):
            pos = positions[idx]
            idx += 1
            aac = tmp_dir / ("pos_" + str(pos) + ".aac")
            wav = tmp_dir / ("pos_" + str(pos) + ".wav")
            try:
                ex = guarded(lambda: extract_audio(ffmpeg, url, pos, 30, aac))
            except Exception as exc:
                from .gateway import TimeBudgetExceeded
                if isinstance(exc, TimeBudgetExceeded):
                    raise
                return _fail("extraction impossible a " + str(pos) + "s", phase="extract")
            if ex.get("exit_code") != 0 or not aac.exists() or aac.stat().st_size == 0:
                extracts.append({"position_s": pos, "has_speech": False, "error": "extraction"})
            else:
                to_wav_16k(ffmpeg, aac, wav)
                tr = transcribe_wav(ffmpeg, wav, config.whisper_model, config.whisper_cpu_threads)
                tr["position_s"] = pos
                tr["elapsed_extract_s"] = ex.get("elapsed_s")
                extracts.append(tr)
            verdict, reason = evaluate_language(extracts)
            if verdict == "fail":
                return _fail(reason or "langue non prouvee", phase="ecoute",
                             extracts=extracts, measured=_measured(probe))
            if verdict == "pass":
                break
            if idx >= 3 and verdict == "need_more":
                # on continue avec les positions supplementaires deja prevues
                continue
        if verdict != "pass":
            return _fail("langue non prouvee (extraits insuffisants)", phase="ecoute",
                         extracts=extracts, measured=_measured(probe))
        return {"ok": True, "reason": None, "stream_id": stream.stream_id,
                "stream_name": stream.name, "declared_quality": candidate.quality_label,
                "measured": _measured(probe), "extracts": extracts, "language_verdict": "fr_prouve"}
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def _measured(probe: dict) -> dict:
    v = probe.get("video") or {}
    return {
        "format": probe.get("format"),
        "duration_s": probe.get("duration_s"),
        "bitrate_kbps": probe.get("bitrate_kbps"),
        "width": v.get("width"), "height": v.get("height"),
        "audio_tracks": len(probe.get("audio") or []),
        "subtitle_tracks": len(probe.get("subtitles") or []),
        "audio_languages": [a.get("language") for a in probe.get("audio") or []],
        "subtitle_languages": [s.get("language") for s in probe.get("subtitles") or []],
    }
