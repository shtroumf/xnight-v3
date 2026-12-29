"""Lecture du journal applicatif pour l'onglet Logs du dashboard."""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path


def log_file_path(state_dir) -> Path:
    return Path(state_dir) / "logs" / "xnight.log"


def tail_log(path: str | Path, max_lines: int = 500, max_bytes: int | None = None) -> dict:
    """Retourne les dernieres lignes, les plus recentes en premier."""
    path = Path(path)
    limit = max(1, int(max_lines))
    info = {"path": str(path), "exists": path.exists(), "size": 0, "mtime": None,
            "lines": [], "returned": 0}
    if not path.exists():
        return info
    try:
        st = path.stat()
        size = int(st.st_size)
        mtime = datetime.fromtimestamp(st.st_mtime, timezone.utc).isoformat(timespec="seconds")
    except OSError:
        return info
    budget = int(max_bytes or max(1024 * 1024, min(8 * 1024 * 1024, limit * 1200)))
    read_size = min(size, budget)
    try:
        with open(path, "rb") as fh:
            if size > read_size:
                fh.seek(size - read_size)
            data = fh.read(read_size)
    except OSError:
        return info
    text = data.decode("utf-8", errors="replace")
    lines = text.splitlines()
    if size > read_size and lines:
        lines = lines[1:]
    lines = [ln for ln in lines if ln.strip()]
    selected = lines[-limit:]
    selected.reverse()
    info.update({
        "size": size,
        "mtime": mtime,
        "lines": selected,
        "returned": len(selected),
        "total_read": len(lines),
    })
    return info
