#!/usr/bin/env python3
"""Test mesuré d'un flux du panel (étape 1 de xnight-v3).

Mesure, sur UN flux fourni par la variable d'environnement XNIGHT_TEST_STREAM_URL :
  1. les réponses HTTP partielles (requêtes Range) : le serveur accepte-t-il d'avancer ?
  2. les pistes réellement présentes (ffmpeg) : résolution, débit, audio, sous-titres, langues ;
  3. l'extraction de 3 extraits de 30 s (5 min, 45 min, 1 h 15) sans tout télécharger ;
  4. l'écoute locale (faster-whisper sur CPU) : langue détectée, confiance, durée.

L'URL (qui contient des identifiants privés) n'est JAMAIS affichée ni écrite dans
le rapport : toutes les sorties sont masquées.

Usage :
  XNIGHT_TEST_STREAM_URL=... python scripts/measure_panel.py --output docs/test-report.json
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path
from typing import Any

USER_AGENT = "VLC/3.0.20 LibVLC/3.0.20"
DEFAULT_POSITIONS = (300, 2700, 4500)  # 5 min, 45 min, 1 h 15
DEFAULT_DURATION = 30

_URL_RE = re.compile(r"https?://[^\s\"'<>]+")


def mask_text(text: str) -> str:
    return _URL_RE.sub("<URL masquée>", text or "")


def mask_query(text: str) -> str:
    return re.sub(r"(?i)\b(token|password|pass|api_key|key)=([^&\s\"'<>]+)", r"\1=***", text or "")


def find_ffmpeg() -> str:
    exe = os.environ.get("XNIGHT_FFMPEG")
    if exe and Path(exe).exists():
        return exe
    system = shutil.which("ffmpeg")
    if system:
        return system
    try:
        import imageio_ffmpeg

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception as exc:  # pragma: no cover - dépend de l'environnement
        raise SystemExit(f"ffmpeg introuvable : {exc}")


def find_ffprobe() -> str | None:
    exe = os.environ.get("XNIGHT_FFPROBE")
    if exe and Path(exe).exists():
        return exe
    return shutil.which("ffprobe")


# --- 1. Requêtes HTTP partielles -------------------------------------------------

def http_range_probe(url: str, offset: int = 0, length: int = 1024, timeout: int = 30) -> dict[str, Any]:
    end = offset + length - 1
    req = urllib.request.Request(
        url,
        headers={"Range": f"bytes={offset}-{end}", "User-Agent": USER_AGENT},
    )
    t0 = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            first = resp.read(length)
            elapsed = time.perf_counter() - t0
            headers = {k.lower(): v for k, v in resp.headers.items()}
            content_range = headers.get("content-range", "")
            total = None
            m = re.search(r"/(\d+)$", content_range)
            if m:
                total = int(m.group(1))
            return {
                "offset": offset,
                "requested": length,
                "status": resp.status,
                "accept_ranges": headers.get("accept-ranges"),
                "content_type": headers.get("content-type"),
                "content_range": content_range,
                "total_bytes": total,
                "bytes_read": len(first),
                "elapsed_s": round(elapsed, 3),
                "range_supported": resp.status == 206 and len(first) == length,
            }
    except Exception as exc:  # pragma: no cover - dépend du réseau
        return {
            "offset": offset,
            "requested": length,
            "status": None,
            "error": mask_query(mask_text(str(exc))),
            "range_supported": False,
        }


# --- 2. Analyse de la sortie ffmpeg -i -------------------------------------------

_STREAM_RE = re.compile(r"^\s*Stream #(?P<idx>[^\s]+)(?:\[[^\]]+\])?:\s*(?P<rest>.+)$")
_INPUT_RE = re.compile(r"^Input #0,\s*(?P<format>[^,]+), from")
_DURATION_RE = re.compile(r"Duration:\s*(?P<duration>[0-9:.]+)")
_BITRATE_RE = re.compile(r"bitrate:\s*(?P<bitrate>\d+)\s*kb/s")


def parse_ffmpeg_info(stderr: str) -> dict[str, Any]:
    """Extrait format, durée, débit et pistes de la sortie de `ffmpeg -i`."""
    text = mask_text(stderr)
    info: dict[str, Any] = {"format": None, "duration": None, "bitrate_kbps": None, "streams": []}
    for line in text.splitlines():
        m = _INPUT_RE.match(line.strip())
        if m:
            info["format"] = m.group("format").strip()
        if info["duration"] is None:
            m = _DURATION_RE.search(line)
            if m:
                info["duration"] = m.group("duration")
        if info["bitrate_kbps"] is None:
            m = _BITRATE_RE.search(line)
            if m:
                info["bitrate_kbps"] = int(m.group("bitrate"))
        m = _STREAM_RE.match(line)
        if m:
            rest = m.group("rest").strip()
            kind = rest.split(":", 1)[0].split(" ", 1)[0].strip()
            info["streams"].append({"index": m.group("idx"), "type": kind, "raw": rest})
    return info


def ffmpeg_probe(ffmpeg: str, url: str, timeout: int = 90) -> dict[str, Any]:
    t0 = time.perf_counter()
    proc = subprocess.run(
        [ffmpeg, "-hide_banner", "-user_agent", USER_AGENT, "-i", url],
        capture_output=True,
        text=True,
        timeout=timeout,
        encoding="utf-8",
        errors="replace",
    )
    elapsed = time.perf_counter() - t0
    parsed = parse_ffmpeg_info(proc.stderr)
    parsed["probe_elapsed_s"] = round(elapsed, 2)
    parsed["redacted_stderr"] = mask_query(mask_text(proc.stderr)).strip()[:4000]
    return parsed


# --- 3. Extraction d'extraits audio ----------------------------------------------

def extract_audio(
    ffmpeg: str, url: str, position_s: int, duration_s: int, out_path: Path, timeout: int = 180
) -> dict[str, Any]:
    if out_path.exists():
        out_path.unlink()
    cmd = [
        ffmpeg, "-hide_banner", "-loglevel", "warning", "-user_agent", USER_AGENT,
        "-ss", str(position_s), "-t", str(duration_s), "-i", url,
        "-vn", "-map", "0:a:0", "-c:a", "copy", "-f", "adts", "-y", str(out_path),
    ]
    t0 = time.perf_counter()
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                              encoding="utf-8", errors="replace")
        elapsed = time.perf_counter() - t0
        return {
            "position_s": position_s,
            "duration_requested_s": duration_s,
            "exit_code": proc.returncode,
            "elapsed_s": round(elapsed, 2),
            "output_bytes": out_path.stat().st_size if out_path.exists() else 0,
            "stderr": mask_query(mask_text(proc.stderr)).strip()[:600],
        }
    except Exception as exc:  # pragma: no cover
        return {"position_s": position_s, "exit_code": None, "error": mask_query(mask_text(str(exc)))}


def to_wav_16k_mono(ffmpeg: str, src: Path, dst: Path) -> None:
    subprocess.run(
        [ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-i", str(src),
         "-ac", "1", "-ar", "16000", str(dst)],
        check=True,
    )


# --- 4. Écoute locale ------------------------------------------------------------

def transcribe_files(extracts: list[Path], model_name: str, cpu_threads: int) -> dict[str, Any]:
    try:
        import warnings
        warnings.filterwarnings("ignore")
        import numpy as np
        import wave
        from faster_whisper import WhisperModel
    except Exception as exc:
        return {"available": False, "reason": f"dépendances d'écoute absentes : {exc}"}

    t0 = time.perf_counter()
    model = WhisperModel(model_name, device="cpu", compute_type="int8", cpu_threads=cpu_threads)
    load_s = time.perf_counter() - t0
    results = []
    for wav in extracts:
        with wave.open(str(wav), "rb") as w:
            audio = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype("float32") / 32768.0
        t0 = time.perf_counter()
        segments, info = model.transcribe(audio, vad_filter=True, beam_size=5)
        segments = list(segments)
        elapsed = time.perf_counter() - t0
        text = " ".join(s.text.strip() for s in segments).strip()
        results.append({
            "file": wav.name,
            "audio_s": round(len(audio) / 16000, 2),
            "transcribe_s": round(elapsed, 2),
            "language": info.language,
            "language_probability": round(float(info.language_probability), 4),
            "has_speech": bool(text),
            "text_excerpt": mask_query(mask_text(text))[:240],
        })
    return {"available": True, "model": model_name, "cpu_threads": cpu_threads,
            "model_load_s": round(load_s, 2), "results": results}


def run_measure(url: str, positions: tuple[int, ...], duration: int, model_name: str,
                do_transcribe: bool, work_dir: Path, cpu_threads: int, report: dict) -> dict:
    ffmpeg = find_ffmpeg()
    report["ffmpeg"] = Path(ffmpeg).name
    report["ffprobe_available"] = bool(find_ffprobe())

    # 1. HTTP Range
    probes = [http_range_probe(url, 0), http_range_probe(url, 500_000_000)]
    if probes[0].get("total_bytes"):
        total = probes[0]["total_bytes"]
        near_middle = max(0, min(total - 1024, int(total * 0.45)))
        probes.append(http_range_probe(url, near_middle))
    report["http_range"] = probes

    # 2. Pistes
    report["stream"] = ffmpeg_probe(ffmpeg, url)

    # 3. Extraits
    work_dir.mkdir(parents=True, exist_ok=True)
    extracts = []
    wavs = []
    for pos in positions:
        aac = work_dir / f"extract_{pos}.aac"
        info = extract_audio(ffmpeg, url, pos, duration, aac)
        extracts.append(info)
        if info.get("exit_code") == 0 and aac.exists() and aac.stat().st_size > 0:
            wav = work_dir / f"extract_{pos}.wav"
            to_wav_16k_mono(ffmpeg, aac, wav)
            wavs.append(wav)
    report["extracts"] = extracts

    # 4. Écoute
    if do_transcribe and wavs:
        report["transcription"] = transcribe_files(wavs, model_name, cpu_threads)
    else:
        report["transcription"] = {"available": False, "reason": "désactivée ou aucun extrait valide"}
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Test mesuré d'un flux panel (xnight-v3)")
    parser.add_argument("--positions", type=int, nargs="+", default=list(DEFAULT_POSITIONS))
    parser.add_argument("--duration", type=int, default=DEFAULT_DURATION)
    parser.add_argument("--model", default="small")
    parser.add_argument("--cpu-threads", type=int, default=8)
    parser.add_argument("--no-transcribe", action="store_true")
    parser.add_argument("--work-dir", default=None)
    parser.add_argument("--output", default=None)
    args = parser.parse_args(argv)

    url = os.environ.get("XNIGHT_TEST_STREAM_URL", "").strip()
    if not url:
        print("XNIGHT_TEST_STREAM_URL est vide : fournis l'URL dans cette variable.", file=sys.stderr)
        return 2

    work_dir = Path(args.work_dir) if args.work_dir else Path(tempfile.gettempdir()) / "xnight-measure"
    report: dict[str, Any] = {
        "test": "xnight-v3 étape 1 — test mesuré d'un flux panel",
        "stream_url": "<masquée>",
        "positions_s": list(args.positions),
        "duration_s": args.duration,
    }
    run_measure(url, tuple(args.positions), args.duration, args.model,
                not args.no_transcribe, work_dir, args.cpu_threads, report)
    text = json.dumps(report, ensure_ascii=False, indent=2)
    if args.output:
        out_path = Path(args.output)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(text + "\n", encoding="utf-8")
        print(f"Rapport écrit : {args.output}", file=sys.stderr)
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
