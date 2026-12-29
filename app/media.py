"""Sondage de flux, extraction d'extraits audio et ecoute locale (CPU)."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import time
from pathlib import Path

USER_AGENT = "VLC/3.0.20 LibVLC/3.0.20"
ACTIVE_PLAYER_RE = re.compile(r"^VLC", re.IGNORECASE)

_STREAM_RE = re.compile(r"^\s*Stream #(?P<idx>[^\s]+)(?:\[[^\]]+\])?:\s*(?P<rest>.+)$")
INPUT_RE = re.compile(r"^Input #0,\s*(?P<format>[^,]+), from")
DURATION_RE = re.compile(r"Duration:\s*(?P<h>\d+):(?P<m>\d+):(?P<s>\d+(?:\.\d+)?)")
BITRATE_RE = re.compile(r"bitrate:\s*(?P<kbps>\d+)\s*kb/s")
RES_RE = re.compile(r"(?P<w>\d{2,4})x(?P<h>\d{2,4})")
LANG_RE = re.compile(r"\(([a-z]{2,3})\)\s*$")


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
    except Exception as exc:
        raise RuntimeError("ffmpeg introuvable") from exc


def parse_duration_seconds(text: str | None) -> float | None:
    m = DURATION_RE.search(text or "")
    if not m:
        return None
    return int(m.group("h")) * 3600 + int(m.group("m")) * 60 + float(m.group("s"))


def parse_probe(stderr: str) -> dict:
    info = {"format": None, "duration_s": None, "bitrate_kbps": None,
            "video": None, "audio": [], "subtitles": []}
    for line in (stderr or "").splitlines():
        m = INPUT_RE.match(line.strip())
        if m:
            info["format"] = m.group("format").strip()
        if info["duration_s"] is None:
            d = parse_duration_seconds(line)
            if d is not None:
                info["duration_s"] = d
        if info["bitrate_kbps"] is None:
            mb = BITRATE_RE.search(line)
            if mb:
                info["bitrate_kbps"] = int(mb.group("kbps"))
        ms = _STREAM_RE.match(line)
        if not ms:
            continue
        rest = ms.group("rest").strip()
        kind = rest.split(":", 1)[0].split(" ", 1)[0]
        lang_m = LANG_RE.search(rest)
        lang = lang_m.group(1) if lang_m else None
        if kind == "Video" and info["video"] is None:
            mr = RES_RE.search(rest)
            w, h = (int(mr.group("w")), int(mr.group("h"))) if mr else (None, None)
            info["video"] = {"raw": rest, "width": w, "height": h, "language": lang}
        elif kind == "Audio":
            info["audio"].append({"raw": rest, "language": lang})
        elif kind == "Subtitle":
            info["subtitles"].append({"raw": rest, "language": lang})
    return info


def probe_stream(ffmpeg: str, url: str, timeout: int = 90) -> dict:
    proc = subprocess.run(
        [ffmpeg, "-hide_banner", "-user_agent", USER_AGENT, "-i", url],
        capture_output=True, text=True, timeout=timeout, encoding="utf-8", errors="replace",
    )
    info = parse_probe(proc.stderr)
    info["probe_exit"] = proc.returncode
    return info


def extract_audio(ffmpeg: str, url: str, position_s: int, duration_s: int, out_path: Path,
                  timeout: int = 240) -> dict:
    if out_path.exists():
        out_path.unlink()
    # Transcode vers AAC/ADTS : copier un codec non-AAC (AC3, DTS...) dans ADTS echoue.
    cmd = [ffmpeg, "-hide_banner", "-loglevel", "warning", "-user_agent", USER_AGENT,
           "-ss", str(position_s), "-i", url, "-t", str(duration_s),
           "-vn", "-map", "0:a:0", "-c:a", "aac", "-b:a", "128k", "-f", "adts", "-y", str(out_path)]
    t0 = time.perf_counter()
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                          encoding="utf-8", errors="replace")
    return {"exit_code": proc.returncode, "elapsed_s": round(time.perf_counter() - t0, 2),
            "output_bytes": out_path.stat().st_size if out_path.exists() else 0}


def extract_audio_local(ffmpeg: str, path: str | Path, audio_index: int, position_s: int,
                        duration_s: int, out_path: Path, timeout: int = 240) -> dict:
    if out_path.exists():
        out_path.unlink()
    # Transcode vers AAC/ADTS : copier un codec non-AAC (AC3, DTS...) dans ADTS echoue.
    cmd = [ffmpeg, "-hide_banner", "-loglevel", "warning", "-ss", str(position_s),
           "-i", str(path), "-t", str(duration_s), "-vn", "-map", f"0:a:{audio_index}",
           "-c:a", "aac", "-b:a", "128k", "-f", "adts", "-y", str(out_path)]
    t0 = time.perf_counter()
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                          encoding="utf-8", errors="replace")
    return {"exit_code": proc.returncode, "elapsed_s": round(time.perf_counter() - t0, 2),
            "output_bytes": out_path.stat().st_size if out_path.exists() else 0}


def extract_pcm16_wav(ffmpeg: str, path: str | Path, audio_index: int, position_s: float,
                      duration_s: float, out_path: Path, timeout: int = 600,
                      af: str | None = None) -> bool:
    out_path = Path(out_path)
    if out_path.exists():
        out_path.unlink()
    cmd = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
           "-ss", f"{max(0.0, float(position_s)):.3f}", "-i", str(path)]
    if af:
        cmd += ["-af", af]
    cmd += ["-t", f"{float(duration_s):.3f}", "-vn", "-map", f"0:a:{int(audio_index)}",
            "-ac", "1", "-ar", "16000", "-f", "wav", str(out_path)]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                              encoding="utf-8", errors="replace")
    except Exception:
        return False
    return proc.returncode == 0 and out_path.exists() and out_path.stat().st_size > 44


def read_wav_mono(path: Path) -> list:
    import numpy as np
    import wave
    with wave.open(str(path), "rb") as w:
        data = w.readframes(w.getnframes())
        width = w.getsampwidth()
    if width == 2:
        return np.frombuffer(data, dtype=np.int16).astype("float32") / 32768.0
    if width == 4:
        return np.frombuffer(data, dtype=np.int32).astype("float32") / 2147483648.0
    return np.zeros(0, dtype="float32")


def _rms_envelope(samples, hop: int):
    import numpy as np
    n = len(samples) // hop
    if n <= 0:
        return np.zeros(0, dtype="float64")
    x = np.asarray(samples[:n * hop], dtype="float64").reshape(n, hop)
    return np.sqrt((x * x).mean(axis=1))


def estimate_delay_from_signals(ref, other, sample_rate: int = 16000, hop_s: float = 0.01,
                                max_delay_s: float = 15.0) -> dict:
    """Retourne delay_s > 0 si `other` est en retard sur `ref` (other(t+delay) ~= ref(t))."""
    import numpy as np
    hop = max(1, int(round(sample_rate * hop_s)))
    re = _rms_envelope(ref, hop)
    oe = _rms_envelope(other, hop)
    n = min(len(re), len(oe))
    if n < 400:
        return {"ok": False, "delay_s": 0.0, "confidence": 0.0}
    re = re[:n]
    oe = oe[:n]
    re = (re - re.mean()) / (re.std() + 1e-9)
    oe = (oe - oe.mean()) / (oe.std() + 1e-9)
    max_lag = min(int(round(max_delay_s / hop_s)), n // 2)
    scores: dict[int, float] = {}
    best_corr, best_lag = -1e9, 0
    for lag in range(-max_lag, max_lag + 1):
        if lag >= 0:
            a = re[:n - lag]
            b = oe[lag:n]
        else:
            a = re[-lag:n]
            b = oe[:n + lag]
        m = len(a)
        if m < 200:
            continue
        c = float(np.dot(a, b) / m)
        scores[lag] = c
        if c > best_corr:
            best_corr, best_lag = c, lag
    frac = 0.0
    if best_lag - 1 in scores and best_lag + 1 in scores:
        y0, y1, y2 = scores[best_lag - 1], scores[best_lag], scores[best_lag + 1]
        denom = y0 - 2 * y1 + y2
        if abs(denom) > 1e-9:
            frac = max(-0.5, min(0.5, 0.5 * (y0 - y2) / denom))
    return {"ok": True, "delay_s": round((best_lag + frac) * hop_s, 4),
            "confidence": round(best_corr, 4)}


def estimate_audio_delay(ref_path: str | Path, ref_audio_index: int, other_path: str | Path,
                         other_audio_index: int, work_dir: str | Path, duration_s: float | None = None,
                         max_delay_s: float = 15.0, window_s: float = 60.0,
                         fractions: tuple[float, ...] = (0.15, 0.45, 0.75)) -> dict:
    """Compare deux pistes audio (memes positions) et estime le retard de `other` sur `ref`."""
    ffmpeg = find_ffmpeg()
    work = Path(work_dir)
    work.mkdir(parents=True, exist_ok=True)
    dur = float(duration_s or 0.0)
    if dur <= 1.0:
        return {"ok": False, "reason": "duree inconnue", "delay_s": 0.0, "confidence": 0.0, "windows": []}
    clip = min(float(window_s), max(5.0, dur - 2.0))
    windows = []
    extracted = []
    try:
        for i, frac in enumerate(fractions):
            pos = max(0.0, min(dur - clip, dur * float(frac)))
            ref_wav = work / ("sync_ref_" + str(i) + ".wav")
            oth_wav = work / ("sync_oth_" + str(i) + ".wav")
            if not extract_pcm16_wav(ffmpeg, ref_path, ref_audio_index, pos, clip, ref_wav):
                continue
            if not extract_pcm16_wav(ffmpeg, other_path, other_audio_index, pos, clip, oth_wav):
                continue
            extracted.append((ref_wav, oth_wav))
            res = estimate_delay_from_signals(read_wav_mono(ref_wav), read_wav_mono(oth_wav),
                                              max_delay_s=max_delay_s)
            res["position_s"] = round(pos, 1)
            windows.append(res)
    finally:
        for a, b in extracted:
            for p in (a, b):
                try:
                    Path(p).unlink(missing_ok=True)
                except Exception:
                    pass
    good = [w for w in windows if w.get("ok") and w.get("confidence", 0) >= 0.20]
    min_good = 2 if len(fractions) >= 2 else 1
    if len(good) < min_good:
        return {"ok": False, "reason": "correlation insuffisante", "delay_s": 0.0,
                "confidence": 0.0, "windows": windows}
    delays = sorted(float(w["delay_s"]) for w in good)
    spread = round(max(delays) - min(delays), 4)
    if spread > 0.15:
        return {"ok": False, "reason": "decalage incoherent entre fenetres (" + str(spread) + " s)",
                "delay_s": 0.0, "confidence": 0.0, "spread_s": spread, "windows": windows}
    confs = sorted(float(w["confidence"]) for w in good)
    delay = delays[len(delays) // 2]
    return {"ok": True, "delay_s": round(delay, 4),
            "confidence": round(confs[len(confs) // 2], 4),
            "spread_s": spread, "windows": windows}


def to_wav_16k(ffmpeg: str, src: Path, dst: Path) -> None:
    subprocess.run([ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-i", str(src),
                    "-ac", "1", "-ar", "16000", str(dst)], check=True)


_MODELS: dict = {}


def _get_model(model_name: str, threads: int):
    key = (model_name, threads)
    if key not in _MODELS:
        import warnings
        warnings.filterwarnings("ignore")
        from faster_whisper import WhisperModel
        _MODELS[key] = WhisperModel(model_name, device="cpu", compute_type="int8", cpu_threads=threads)
    return _MODELS[key]


def transcribe_wav(ffmpeg: str, wav: Path, model_name: str = "small", threads: int = 8) -> dict:
    import wave
    import numpy as np
    t0 = time.perf_counter()
    model = _get_model(model_name, threads)
    with wave.open(str(wav), "rb") as w:
        audio = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype("float32") / 32768.0
    segments, info = model.transcribe(audio, vad_filter=True, beam_size=5)
    text = " ".join(s.text.strip() for s in segments).strip()
    return {
        "transcribe_s": round(time.perf_counter() - t0, 2),
        "language": info.language,
        "language_probability": round(float(info.language_probability), 4),
        "has_speech": bool(text),
        "text_excerpt": text[:160],
    }


def choose_positions(duration_s: float | None, count: int = 5, clip_s: int = 30) -> list[int]:
    dur = float(duration_s or 0)
    if dur >= 4800:
        raw = [300, 2700, 4500, 900, 3900, 1800, 5400]
    elif dur > 120:
        raw = [int(dur * f) for f in (0.10, 0.35, 0.60, 0.22, 0.78, 0.48, 0.90)]
    else:
        raw = [0, 10, 20, 30, 40, 50, 60]
    limit = max(1, int(dur - clip_s) if dur > clip_s + 5 else max(0, int(dur - 5)))
    out: list[int] = []
    for p in raw:
        p = max(0, min(p, limit))
        if all(abs(p - q) >= 20 for q in out):
            out.append(p)
        if len(out) >= count:
            break
    return out


def evaluate_language(extracts: list[dict], min_prob: float = 0.60,
                      required: int = 2, max_extracts: int = 5) -> tuple[str, str | None]:
    """Regle C : tous les extraits concluants doivent etre en francais ; >= 2 concluants."""
    conclusive = [e for e in extracts if e.get("has_speech") and (e.get("language_probability") or 0) >= min_prob]
    for e in conclusive:
        if e.get("language") != "fr":
            return "fail", "langue non francaise detectee (" + str(e.get("language")) + ")"
    fr_count = sum(1 for e in conclusive if e.get("language") == "fr")
    if fr_count >= required:
        return "pass", None
    if len(extracts) < max_extracts:
        return "need_more", None
    return "fail", "pas assez d'extraits concluants en francais (" + str(fr_count) + "/" + str(required) + ")"
