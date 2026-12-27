"""Client du panel IPTV (Xtream Codes) : compte, catalogue, URL de flux.

Securite : l'URL de flux et les parametres contiennent les identifiants prives ;
ils ne sont jamais logges ni inclus dans les exceptions (redact()).
"""
from __future__ import annotations

import logging
import time
from typing import Any

import httpx

from .config import redact

log = logging.getLogger(__name__)

USER_AGENT = "VLC/3.0.20 LibVLC/3.0.20"


class PanelError(RuntimeError):
    pass


class PanelClient:
    """Acces Xtream Codes. Toutes les methodes sont a appeler sous verrou panel."""

    def __init__(self, base_url: str, username: str, password: str,
                 timeout: float = 30.0, retries: int = 3) -> None:
        self.base_url = (base_url or "").rstrip("/")
        self._username = username or ""
        self._password = password or ""
        self.timeout = timeout
        self.retries = retries
        self._secrets = tuple(s for s in (self._username, self._password) if s)

    def _clean(self, text: str) -> str:
        return redact(text, self._secrets)

    def _api(self, params: dict[str, Any] | None = None, timeout: float | None = None) -> Any:
        q = {"username": self._username, "password": self._password}
        if params:
            q.update(params)
        last_exc: Exception | None = None
        for attempt in range(1, self.retries + 1):
            try:
                r = httpx.get(
                    f"{self.base_url}/player_api.php",
                    params=q,
                    headers={"User-Agent": USER_AGENT},
                    timeout=timeout or self.timeout,
                )
                if r.status_code != 200:
                    raise PanelError(f"panel HTTP {r.status_code}")
                return r.json()
            except Exception as exc:  # reseau instable / reset
                last_exc = exc
                if attempt < self.retries:
                    time.sleep(min(5, attempt))
        raise PanelError(f"panel injoignable: {type(last_exc).__name__}")

    def account_status(self) -> dict[str, Any]:
        """Etat du compte : connexions actives, max, statut. Champs sensibles retires."""
        data = self._api()
        ui = (data or {}).get("user_info", {}) if isinstance(data, dict) else {}
        return {
            "auth": ui.get("auth"),
            "status": ui.get("status"),
            "active_cons": ui.get("active_cons"),
            "max_connections": ui.get("max_connections"),
            "exp_date": ui.get("exp_date"),
            "is_trial": ui.get("is_trial"),
        }

    def vod_categories(self, timeout: float = 60.0) -> list[dict[str, Any]]:
        data = self._api({"action": "get_vod_categories"}, timeout=timeout)
        return data if isinstance(data, list) else []

    def vod_streams(self, timeout: float = 240.0) -> list[dict[str, Any]]:
        data = self._api({"action": "get_vod_streams"}, timeout=timeout)
        return data if isinstance(data, list) else []

    def stream_url(self, stream_id: Any, ext: str = "mp4") -> str:
        """URL privee du flux. Ne jamais afficher, logger ni stocker en clair."""
        return (
            f"{self.base_url}/movie/{self._username}/{self._password}/"
            f"{stream_id}.{ext or 'mp4'}"
        )
