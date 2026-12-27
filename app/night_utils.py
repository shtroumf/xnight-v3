"""Outils de la nuit : noms de fichiers propres, publication atomique, echecs dans delme/."""
from __future__ import annotations

import os
import re
import shutil
import uuid
from datetime import datetime
from pathlib import Path

_INVALID_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]+')


def safe_filename(name: str, max_len: int = 180) -> str:
    s = _INVALID_RE.sub(" - ", name or "")
    s = re.sub(r"\s+", " ", s).strip(" .-")
    if len(s) > max_len:
        s = s[:max_len].rstrip(" .-")
    return s or "film"


def publish_filename(original_title: str | None, title: str | None, year: int | None) -> str:
    base = (original_title or title or "film").strip()
    if year:
        base = base + " (" + str(year) + ")"
    return safe_filename(base) + ".mkv"


def publish_atomic(src: str | Path, dest_dir: str | Path, filename: str) -> Path:
    src = Path(src)
    dest_dir = Path(dest_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / filename
    if dest.exists():
        raise RuntimeError("un fichier du meme nom existe deja dans le dossier Plex")
    try:
        os.replace(src, dest)
        return dest
    except OSError:
        tmp = dest_dir / (".xnight-tmp-" + uuid.uuid4().hex)
        try:
            shutil.copy2(src, tmp)
            os.replace(tmp, dest)
            src.unlink()
            return dest
        except Exception:
            try:
                if tmp.exists():
                    tmp.unlink()
            except Exception:
                pass
            raise


def move_failed_artifacts(delme_root: str | Path, entry: dict, night_date: str, step: str,
                          reason: str, paths: list[str | Path]) -> Path:
    root = Path(delme_root) / "echecs"
    label = safe_filename((entry.get("title") or "film") + " (" + str(entry.get("year") or "?") + ")")
    base = label + " — " + night_date
    event_dir = root / base
    if event_dir.exists():
        event_dir = root / (base + " — " + datetime.now().strftime("%H%M%S"))
    event_dir.mkdir(parents=True, exist_ok=True)
    for p in paths:
        if not p:
            continue
        path = Path(p)
        if path.exists():
            try:
                shutil.move(str(path), str(event_dir / path.name))
            except Exception:
                pass
    lines = [
        "xnight-v3 — échec de la nuit du " + night_date,
        "Film : " + str(entry.get("title") or "?") + " (" + str(entry.get("year") or "?") + ")",
        "Étape : " + step,
        "Raison : " + reason,
        "",
        "Rien n'a été publié dans Plex.",
        "Le fichier raté (s'il y en a un) est conservé dans ce dossier.",
        "La nuit suivante suit le plan normalement.",
        "Si tu veux un autre essai, tu peux forcer un autre flux depuis le catalogue du panel.",
    ]
    try:
        (event_dir / "explication.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    except Exception:
        pass
    return event_dir