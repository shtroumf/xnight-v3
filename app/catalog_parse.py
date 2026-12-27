"""Analyse des noms de flux du panel (titre, annee, qualite et langue declarees)."""
from __future__ import annotations

import re
import unicodedata
from typing import Any

PREFIX_RE = re.compile(r"^\s*(?P<lang>[A-Z]{2,4})\s*[\u2605\u272a]\s*")
TAG_RE = re.compile(r"\[([^\]]+)\]")
YEAR_TAIL_RE = re.compile(r"^(?P<title>.*?)\s*-\s*(?P<year>(?:19|20)\d{2})\s*$")
FRENCH_CAT_RE = re.compile(r"^(FR|CA)\b", re.IGNORECASE)

_BAD_TAGS = {
    "CAM", "CAMRIP", "HDCAM", "TS", "HDTS", "TELESYNC", "TC", "TELECINE",
    "DVDSCR", "SCREENER", "SCR",
}
_TAG_QUALITY = (
    ("4K", "4K", 2160, 0),
    ("UHD", "4K", 2160, 0),
    ("FHD", "FHD", 1080, 0),
    ("HD", "HD", 720, 1),
    ("SD", "SD", 480, 2),
)


def normalize_title(text: str) -> str:
    s = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode()
    s = s.lower().replace("&", " and ")
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def is_french_category(name: str) -> bool:
    return bool(FRENCH_CAT_RE.match(name or ""))


def parse_stream_name(name: str, category_name: str = "") -> dict[str, Any] | None:
    """Extrait titre, annee, qualite declaree, langue declaree et tags d'un nom panel."""
    raw = (name or "").strip()
    tags = [t.strip().upper() for t in TAG_RE.findall(raw)]
    base = re.sub(r"\s*\[[^\]]+\]\s*", " ", raw).strip()
    base = re.sub(r"\s+", " ", base)
    m_prefix = PREFIX_RE.match(base)
    prefix_lang = m_prefix.group("lang").upper() if m_prefix else None
    if m_prefix:
        base = base[m_prefix.end():].strip()
    m_year = YEAR_TAIL_RE.match(base)
    if not m_year:
        return None
    title = m_year.group("title").strip(" -")
    year = int(m_year.group("year"))
    if not title:
        return None

    quality_label = None
    quality_value = None
    quality_rank = 1  # inconnue = classe HD (plancher le plus bas accepte)
    for tag, label, value, rank in _TAG_QUALITY:
        if tag in tags:
            if quality_value is None or rank < quality_rank or (rank == quality_rank and value > quality_value):
                quality_label, quality_value, quality_rank = label, value, rank
    if quality_value is None:
        quality_rank = 1

    cat_french = is_french_category(category_name)
    name_french = prefix_lang in ("FR", "CA")
    if "VOSTFR" in tags or "VOSTFR" in (category_name or "").upper():
        language_hint = "vostfr"
    elif prefix_lang and prefix_lang not in ("FR", "CA"):
        language_hint = prefix_lang.lower()
    elif cat_french or name_french:
        language_hint = "vf"
    else:
        language_hint = "unknown"

    is_cam_ts = 1 if any(t in _BAD_TAGS for t in tags) else 0
    return {
        "parsed_title": title,
        "parsed_year": year,
        "norm_title": normalize_title(title),
        "quality_label": quality_label,
        "quality_value": quality_value,
        "quality_rank": quality_rank,
        "language_hint": language_hint,
        "tags": tags,
        "is_cam_ts": is_cam_ts,
        "prefix_lang": prefix_lang,
        "is_french_category": cat_french,
    }
