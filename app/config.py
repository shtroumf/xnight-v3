"""Configuration de xnight-v3.

Toutes les valeurs viennent de variables d'environnement (template Dynamix).
Aucun secret n'est jamais affiché : les champs sensibles sont exclus de repr()
et de public_settings().
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Mapping

_ENV = os.environ.get


def _path(env: Mapping[str, str], key: str, default: str) -> Path:
    return Path(env.get(key) or default)


def _float(env: Mapping[str, str], key: str, default: float) -> float:
    raw = env.get(key)
    if raw is None or raw == "":
        return default
    try:
        return float(raw)
    except ValueError:
        return default


def _int(env: Mapping[str, str], key: str, default: int) -> int:
    raw = env.get(key)
    if raw is None or raw == "":
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def _hhmm(env: Mapping[str, str], key: str, default: str) -> str:
    raw = (env.get(key) or default).strip()
    if re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", raw):
        return raw
    return default


@dataclass(frozen=True)
class Config:
    # Chemins
    state_dir: Path
    work_dir: Path
    delme_dir: Path
    plex_movies_dir: Path
    plex_anime_dir: Path

    # Réglages non secrets
    min_free_gb: float = 20.0
    sunday_start: str = "22:00"
    sunday_end: str = "00:55"
    night_time: str = "01:00"
    night_end: str = "07:00"
    random_delay_min: int = 2
    random_delay_max: int = 15
    web_port: int = 8080
    plex_url: str = ""
    plex_sections: tuple[str, ...] = ("Movies", "Anime")
    tz: str = "UTC"
    panel_account_url: str = "https://help.iptvv.ca/fr/account/"
    panel_base_url: str = "http://35920314.97qaz.com"
    public_ip_url: str = "https://api.ipify.org"
    ip_check_time: str = "12:00"
    whisper_model: str = "small"
    whisper_cpu_threads: int = 8

    # Secrets (jamais sérialisés, jamais loggés)
    tmdb_api_key: str = field(default="", repr=False)
    plex_token: str = field(default="", repr=False)
    panel_account_user: str = field(default="", repr=False)
    panel_account_pass: str = field(default="", repr=False)
    panel_stream_user: str = field(default="", repr=False)
    panel_stream_pass: str = field(default="", repr=False)

    @classmethod
    def from_env(
        cls,
        env: Mapping[str, str] | None = None,
        base_dir: Path | None = None,
    ) -> "Config":
        env = os.environ if env is None else env
        base = Path(base_dir) if base_dir is not None else Path.cwd() / "var"
        return cls(
            state_dir=_path(env, "STATE_DIR", str(base / "state")),
            work_dir=_path(env, "WORK_DIR", str(base / "work")),
            delme_dir=_path(env, "DELME_DIR", str(base / "delme")),
            plex_movies_dir=_path(
                env, "PLEX_MOVIES_DIR", str(base / "media" / "Movies")
            ),
            plex_anime_dir=_path(
                env, "PLEX_ANIME_DIR", str(base / "media" / "Anime")
            ),
            min_free_gb=_float(env, "MIN_FREE_GB", 20.0),
            sunday_start=_hhmm(env, "SUNDAY_START", "22:00"),
            sunday_end=_hhmm(env, "SUNDAY_END", "00:55"),
            night_time=_hhmm(env, "NIGHT_TIME", "01:00"),
            night_end=_hhmm(env, "NIGHT_END", "07:00"),
            random_delay_min=_int(env, "RANDOM_DELAY_MIN", 2),
            random_delay_max=_int(env, "RANDOM_DELAY_MAX", 15),
            web_port=_int(env, "WEB_PORT", 8080),
            plex_url=(env.get("PLEX_URL") or "").rstrip("/"),
            plex_sections=tuple(
                s.strip() for s in (env.get("PLEX_REPAIR_SECTIONS") or "Movies,Anime").split(",") if s.strip()
            ),
            tz=(env.get("TZ") or "UTC").strip() or "UTC",
            panel_account_url=(
                env.get("PANEL_ACCOUNT_URL") or "https://help.iptvv.ca/fr/account/"
            ),
            panel_base_url=(
                env.get("PANEL_BASE_URL") or "http://35920314.97qaz.com"
            ).rstrip("/"),
            public_ip_url=(env.get("PUBLIC_IP_URL") or "https://api.ipify.org"),
            ip_check_time=_hhmm(env, "IP_CHECK_TIME", "12:00"),
            whisper_model=(env.get("WHISPER_MODEL") or "small"),
            whisper_cpu_threads=_int(env, "WHISPER_CPU_THREADS", 8),
            tmdb_api_key=env.get("TMDB_API_KEY", "") or "",
            plex_token=env.get("PLEX_TOKEN", "") or "",
            panel_account_user=env.get("PANEL_ACCOUNT_USER", "") or "",
            panel_account_pass=env.get("PANEL_ACCOUNT_PASS", "") or "",
            panel_stream_user=env.get("PANEL_STREAM_USER", "") or "",
            panel_stream_pass=env.get("PANEL_STREAM_PASS", "") or "",
        )

    def secret_values(self) -> tuple[str, ...]:
        return tuple(
            v
            for v in (
                self.tmdb_api_key,
                self.plex_token,
                self.panel_account_user,
                self.panel_account_pass,
                self.panel_stream_user,
                self.panel_stream_pass,
            )
            if v
        )

    def public_settings(self) -> dict:
        """Vue non secrète pour l'interface (jamais de secret)."""
        return {
            "min_free_gb": self.min_free_gb,
            "sunday_start": self.sunday_start,
            "sunday_end": self.sunday_end,
            "night_time": self.night_time,
            "random_delay_min": self.random_delay_min,
            "random_delay_max": self.random_delay_max,
            "web_port": self.web_port,
            "plex_url_configured": bool(self.plex_url),
            "tz": self.tz,
            "panel_account_url_configured": bool(self.panel_account_url),
        }


# --- Masquage des secrets dans les textes destinés aux logs / erreurs ---

_SECRET_QUERY_RE = re.compile(
    r"(?i)\b(token|access_token|password|passwd|pass|api_key|apikey|key|username|user)=([^&\s\"'<>]+)"
)
_CREDENTIALS_URL_RE = re.compile(r"(https?://)([^/@\s]+)@")
_URL_RE = re.compile(r"https?://[^\s\"'<>]+")


def redact(text: str, secrets: tuple[str, ...] | list[str] = ()) -> str:
    """Masque secrets connus, identifiants dans les URL et paramètres sensibles."""
    if text is None:
        return ""
    out = str(text)
    for secret in sorted({s for s in secrets if s and len(s) >= 3}, key=len, reverse=True):
        out = out.replace(secret, "***")
    out = _CREDENTIALS_URL_RE.sub(r"\1***@", out)
    out = _SECRET_QUERY_RE.sub(r"\1=***", out)
    return out


def mask_url(url: str) -> str:
    """Affichage sûr d'une URL : hôte conservé, chemin et requête masqués."""
    return _URL_RE.sub("<URL masquée>", url or "")


def mask_all_urls(text: str) -> str:
    """Remplace toute URL par un marqueur (pour les sorties de test/rapports)."""
    return _URL_RE.sub("<URL masquée>", text or "")
