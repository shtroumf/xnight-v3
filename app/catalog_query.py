"""Requetes sur le snapshot catalogue : films francais declares et declinaisons."""
from __future__ import annotations

from .catalog_store import Declinaison, FilmCandidate
from .db import connect


def get_catalog_meta(state_dir) -> dict:
    with connect(state_dir) as conn:
        rows = conn.execute("SELECT key, value FROM catalog_meta").fetchall()
    return {r["key"]: r["value"] for r in rows}


def get_french_film_candidates(state_dir) -> list[FilmCandidate]:
    sql = (
        "SELECT stream_id, name, category_name, ext, quality_hint AS quality_label, quality_rank, "
        "language_hint, parsed_title, parsed_year, norm_title "
        "FROM catalog_streams WHERE is_french = 1 AND language_hint = 'vf' "
        "AND is_cam_ts = 0 AND parsed_year IS NOT NULL AND norm_title IS NOT NULL "
        "AND quality_rank <= 1"
    )
    with connect(state_dir) as conn:
        rows = conn.execute(sql).fetchall()
    grouped: dict[tuple[str, int], FilmCandidate] = {}
    for r in rows:
        key = (r["norm_title"], int(r["parsed_year"]))
        cand = grouped.get(key)
        if cand is None:
            cand = FilmCandidate(key[0], r["parsed_title"] or "", key[1])
            grouped[key] = cand
        cand.declinaisons.append(Declinaison(
            stream_id=str(r["stream_id"]),
            name=r["name"] or "",
            category_name=r["category_name"] or "",
            ext=r["ext"] or "mp4",
            quality_label=r["quality_label"],
            quality_value=None,
            quality_rank=int(r["quality_rank"]) if r["quality_rank"] is not None else 1,
            language_hint=r["language_hint"] or "vf",
        ))
    for cand in grouped.values():
        cand.declinaisons.sort(key=lambda d: (d.quality_rank, d.stream_id))
    return list(grouped.values())


def get_streams_by_id(state_dir, stream_ids: list[str]) -> dict[str, dict]:
    if not stream_ids:
        return {}
    ph = ",".join("?" * len(stream_ids))
    with connect(state_dir) as conn:
        rows = conn.execute(
            "SELECT * FROM catalog_streams WHERE stream_id IN (" + ph + ")", stream_ids
        ).fetchall()
    return {str(r["stream_id"]): dict(r) for r in rows}
