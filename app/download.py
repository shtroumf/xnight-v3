"""Telechargement d'un flux panel avec reprise (HTTP Range) et suivi de progression."""
from __future__ import annotations

import time
from pathlib import Path

import httpx

USER_AGENT = "VLC/3.0.20 LibVLC/3.0.20"


class DownloadError(RuntimeError):
    pass


def fmt_bytes(n: float | None) -> str:
    if n is None:
        return "?"
    n = float(n)
    for unit in ("o", "Ko", "Mo", "Go", "To"):
        if abs(n) < 1024 or unit == "To":
            if unit == "o":
                return f"{n:.0f} {unit}"
            if unit == "Ko":
                return f"{n:.1f} {unit}"
            return f"{n:.2f} {unit}"
        n /= 1024.0
    return f"{n:.2f} To"


def download_stream(url: str, dest_dir, stream_id, ext: str = "mp4",
                    progress=None, timeout=(30.0, 180.0), chunk_size: int = 1024 * 1024) -> dict:
    """Telecharge vers <dest_dir>/<stream_id>.source.<ext>, reprend un .part existant."""
    dest_dir = Path(dest_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)
    ext = ext or "mp4"
    final = dest_dir / f"{stream_id}.source.{ext}"
    part = dest_dir / f"{stream_id}.source.{ext}.part"
    if final.exists() and final.stat().st_size > 0:
        size = final.stat().st_size
        return {"path": str(final), "size": size, "resumed_bytes": size, "total_bytes": size,
                "elapsed_s": 0.0, "already_complete": True}
    existing = part.stat().st_size if part.exists() else 0
    headers = {"User-Agent": USER_AGENT}
    if existing > 0:
        headers["Range"] = f"bytes={existing}-"
    t0 = time.monotonic()
    last_report = 0.0
    downloaded = existing
    total = None
    try:
        with httpx.Client(follow_redirects=True, timeout=timeout) as client:
            with client.stream("GET", url, headers=headers) as resp:
                if resp.status_code == 416 and existing > 0:
                    # fichier deja complet cote serveur
                    part.replace(final)
                    size = final.stat().st_size
                    return {"path": str(final), "size": size, "resumed_bytes": existing,
                            "total_bytes": size, "elapsed_s": round(time.monotonic() - t0, 2)}
                if resp.status_code not in (200, 206):
                    raise DownloadError("reponse HTTP " + str(resp.status_code))
                if existing > 0 and resp.status_code == 206:
                    mode = "ab"
                else:
                    mode = "wb"
                    downloaded = 0
                clen = resp.headers.get("content-length")
                try:
                    clen_i = int(clen) if clen else None
                except ValueError:
                    clen_i = None
                total = (clen_i + (downloaded if mode == "ab" and clen_i is not None else 0)) if clen_i is not None else None
                with open(part, mode) as fh:
                    for chunk in resp.iter_bytes(chunk_size):
                        if not chunk:
                            continue
                        fh.write(chunk)
                        downloaded += len(chunk)
                        now = time.monotonic()
                        if progress is not None and (now - last_report >= 1.0):
                            elapsed = max(1e-6, now - t0)
                            speed = max(0.0, (downloaded - existing) / elapsed)
                            progress(downloaded, total, speed)
                            last_report = now
        if total is not None and part.stat().st_size < total:
            raise DownloadError("telechargement incomplet")
        part.replace(final)
        size = final.stat().st_size
        if progress is not None:
            progress(size, size, 0.0)
        return {"path": str(final), "size": size, "resumed_bytes": existing,
                "total_bytes": total or size, "elapsed_s": round(time.monotonic() - t0, 2)}
    except DownloadError:
        raise
    except Exception as exc:
        raise DownloadError("coupure pendant le telechargement (" + type(exc).__name__ + ")") from exc