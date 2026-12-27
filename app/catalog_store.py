"""Sauvegarde et lecture du catalogue panel dans SQLite."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .catalog_parse import is_french_category, parse_stream_name
from .db import connect, utc_now


@dataclass
class Declinaison:
    stream_id: str
    name: str
    category_name: str
    ext: str
    quality_label: str | None
    quality_value: int | None
    quality_rank: int
    language_hint: str


@dataclass
class FilmCandidate:
    norm_title: str
    parsed_title: str
    year: int
    declinaisons: list[Declinaison] = field(default_factory=list)

    @property
    def best(self) -> Declinaison:
        return self.declinaisons[0]

    @property
    def quality_label(self) -> str:
        return self.best.quality_label or "inconnue"

    @property
    def quality_rank(self) -> int:
        return self.best.quality_rank


def _safe_float(value: Any) -> float | None:
    try:
        return float(value) if value not in (None, "") else None
    except (TypeError, ValueError):
        return None


def _safe_int(value: Any) -> int | None:
    try:
        return int(value) if value not in (None, "") else None
    except (TypeError, ValueError):
        return None


def save_catalog_snapshot(state_dir, categories: list[dict], streams: list[dict],
                          refreshed_at: str | None = None) -> dict[str, int]:
    # Remplace le snapshot catalogue en une transaction (tout ou rien).
    import json
    refreshed_at = refreshed_at or utc_now()
    cat_map: dict[str, str] = {}
    cat_rows = []
    for c in categories:
        cid = str(c.get("category_id"))
        name = str(c.get("category_name") or "")
        cat_map[cid] = name
        cat_rows.append((cid, name, 1 if is_french_category(name) else 0))

    stream_rows = []
    skipped = 0
    for s in streams:
        sid = str(s.get("stream_id"))
        cid = str(s.get("category_id"))
        cat_name = cat_map.get(cid, "")
        name = str(s.get("name") or "")
        info = parse_stream_name(name, cat_name)
        if info is None:
            skipped += 1
            info = {
                "parsed_title": None, "parsed_year": None, "norm_title": None,
                "quality_label": None, "quality_rank": None, "language_hint": "unknown",
                "tags": [], "is_cam_ts": 0,
                "is_french_category": is_french_category(cat_name), "prefix_lang": None,
            }
        is_french = 1 if (info["is_french_category"] or info.get("prefix_lang") in ("FR", "CA")) else 0
        stream_rows.append((
            sid, name, cid, cat_name, is_french,
            info["parsed_title"], info["parsed_year"], info["norm_title"],
            info["quality_label"], info["quality_rank"], info["language_hint"],
            json.dumps(info.get("tags", []), ensure_ascii=False),
            str(s.get("container_extension") or "mp4"),
            _safe_float(s.get("rating")), _safe_int(s.get("added")),
            str(s.get("stream_type") or "movie"), int(info.get("is_cam_ts") or 0),
        ))

    conn = connect(state_dir)
    try:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("DELETE FROM catalog_streams")
        conn.execute("DELETE FROM catalog_categories")
        ph = ",".join("?" * 3)
        conn.executemany("INSERT INTO catalog_categories VALUES(" + ",".join("?" * 3) + ")", cat_rows)
        cols = "stream_id,name,category_id,category_name,is_french,parsed_title,parsed_year,norm_title,quality_hint,quality_rank,language_hint,tags,ext,rating,added,stream_type,is_cam_ts"
        conn.executemany("INSERT OR IGNORE INTO catalog_streams(" + cols + ") VALUES(" + ",".join("?" * 17) + ")", stream_rows)
        meta = {
            "refreshed_at": refreshed_at,
            "categories_count": str(len(cat_rows)),
            "streams_count": str(len(stream_rows)),
            "unparsed_count": str(skipped),
        }
        for k, v in meta.items():
            conn.execute("INSERT INTO catalog_meta(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (k, v))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return {"categories": len(cat_rows), "streams": len(stream_rows), "unparsed": skipped}
