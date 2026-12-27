"""Projection du catalogue pour l'onglet Catalogue (une ligne par film, facon xnight-v2)."""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime, timezone

from .catalog_parse import normalize_title
from .config import Config
from .db import connect
from .plex_library import PlexLibraryClient

_VIDE = "-"
_LANG_DISPLAY = {"vf": "FR", "vostfr": "VOSTFR", "fr": "FR", "en": "EN", "de": "DE", "es": "ES",
                 "it": "IT", "nl": "NL", "pt": "PT", "ar": "AR", "ru": "RU", "pl": "PL", "tr": "TR",
                 "ja": "JA", "ko": "KO", "zh": "ZH", "sv": "SV", "da": "DA", "no": "NO", "fi": "FI"}

_CACHE: dict = {"key": None, "lines": None}


def _quality(row) -> str:
    return str(row["quality_hint"] or _VIDE).upper()


def _lang(row) -> str:
    h = str(row["language_hint"] or "unknown").lower()
    return _LANG_DISPLAY.get(h, h.upper() if h else _VIDE)


def _build_lines(state_dir) -> list[dict]:
    with connect(state_dir) as conn:
        meta_rows = conn.execute("SELECT key, value FROM catalog_meta").fetchall()
        meta = {r["key"]: r["value"] for r in meta_rows}
        rows = conn.execute(
            "SELECT stream_id, name, parsed_title, parsed_year, norm_title, quality_hint, "
            "quality_rank, language_hint, ext, category_name FROM catalog_streams "
            "WHERE parsed_year IS NOT NULL AND norm_title IS NOT NULL AND norm_title != ''"
        ).fetchall()
    refreshed = meta.get("refreshed_at") or ""
    key = refreshed + "|" + str(len(rows))
    if _CACHE["key"] == key and _CACHE["lines"] is not None:
        return _CACHE["lines"]
    groups: dict[tuple[str, int], list] = defaultdict(list)
    for r in rows:
        groups[(r["norm_title"], int(r["parsed_year"]))].append(r)
    lines = []
    for (norm, year), group in groups.items():
        titles = Counter((r["parsed_title"] or r["name"] or "").strip() for r in group)
        title = min(titles.items(), key=lambda kv: (-kv[1], kv[0]))[0] or norm
        qualites = sorted({_quality(r) for r in group})
        langues = sorted({_lang(r) for r in group})
        decls = sorted({
            _quality(r) + "|" + _lang(r) + "|" + str(r["stream_id"]) + "|" + str(r["ext"] or "mp4")
            for r in group
        })
        lines.append({"k": norm + "|" + str(year), "t": title, "y": year,
                      "q": qualites, "l": langues, "d": decls})
    lines.sort(key=lambda l: (normalize_title(l["t"]), l["y"] or 0, l["k"]))
    _CACHE["key"] = key
    _CACHE["lines"] = lines
    return lines


def _plex_presence(config: Config) -> dict[str, str]:
    """Retourne {(norm_title, year): library} pour les films presents dans Plex (Movies/Anime)."""
    presence: dict[str, str] = {}
    try:
        plex = PlexLibraryClient(config.plex_url, config.plex_token)
        for sec in plex.movie_sections(tuple(config.plex_sections)):
            for it in plex.section_items(sec["key"]):
                year = it.get("year")
                if not year:
                    continue
                try:
                    y = int(year)
                except (TypeError, ValueError):
                    continue
                for title in (it.get("title"), it.get("originalTitle")):
                    nt = normalize_title(title or "")
                    if nt:
                        presence[nt + "|" + str(y)] = sec["title"]
            # tolerant a l'annee ±1 : on marque aussi les cles voisines
    except Exception:
        pass
    return presence


def build_catalogue_payload(config: Config) -> dict:
    state = config.state_dir
    lines = _build_lines(state)
    if not lines:
        with connect(state) as conn:
            meta = {r["key"]: r["value"] for r in conn.execute("SELECT key, value FROM catalog_meta").fetchall()}
        return {"catalogue": {"fetched_at": meta.get("refreshed_at") or "", "entrees": 0, "lignes": 0,
                              "perime": False, "present": False},
                "bibliotheque": {"items": 0}, "lignes": []}
    presence_exact = _plex_presence(config)
    presence_tolerant: dict[str, str] = {}
    for k, lib in presence_exact.items():
        presence_tolerant[k] = lib
        nt, _, ys = k.rpartition("|")
        try:
            y = int(ys)
        except ValueError:
            continue
        for dy in (-1, 1):
            presence_tolerant.setdefault(nt + "|" + str(y + dy), lib)
    out_lines = []
    present_count = 0
    for line in lines:
        d = dict(line)
        lib = presence_tolerant.get(line["k"])
        if lib:
            d["c"] = lib
            present_count += 1
        out_lines.append(d)
    with connect(state) as conn:
        meta = {r["key"]: r["value"] for r in conn.execute("SELECT key, value FROM catalog_meta").fetchall()}
        entries = conn.execute("SELECT COUNT(*) AS n FROM catalog_streams").fetchone()["n"]
    refreshed = meta.get("refreshed_at") or ""
    perime = False
    if refreshed:
        try:
            dt = datetime.fromisoformat(refreshed)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            perime = (datetime.now(timezone.utc) - dt).days > 7
        except ValueError:
            perime = False
    return {
        "catalogue": {"fetched_at": refreshed, "entrees": entries, "lignes": len(out_lines),
                      "perime": perime, "present": bool(out_lines)},
        "bibliotheque": {"items": present_count},
        "lignes": out_lines,
    }