"""Mise a jour manuelle du catalogue du panel (bouton dans l'onglet Catalogue)."""
from __future__ import annotations

import logging

from .catalog_store import save_catalog_snapshot
from .config import Config, redact
from .db import set_module_status
from .gateway import PanelGateway
from .panel_client import PanelClient

log = logging.getLogger(__name__)


def _status(config: Config, status: str, activity: str | None = None, progress: float | None = None,
            error_detail: str | None = None) -> None:
    try:
        set_module_status(config.state_dir, "catalogue", status, activity, progress,
                          error_detail=error_detail)
    except Exception:
        pass


def refresh_catalogue(config: Config, client: PanelClient | None = None) -> dict:
    """Rejoue le snapshot catalogue (memes verrous qu'un acces panel normal)."""
    state = config.state_dir
    client = client or PanelClient(config.panel_base_url, config.panel_stream_user, config.panel_stream_pass)
    gateway = PanelGateway(state)
    _status(config, "working", "Mise à jour manuelle du catalogue — attente du verrou panel")
    try:
        with gateway.lock("mise à jour manuelle du catalogue"):
            _status(config, "working", "Téléchargement du catalogue panel…")
            categories = client.vod_categories()
            streams = client.vod_streams()
        _status(config, "working", "Enregistrement du catalogue…")
        stats = save_catalog_snapshot(state, categories, streams)
        _status(config, "idle")
        log.info("catalogue mis a jour manuellement : %s flux, %s categories", stats["streams"], stats["categories"])
        return {"ok": True, "categories": stats["categories"], "streams": stats["streams"]}
    except Exception as exc:
        detail = ("Mise à jour du catalogue impossible (" + type(exc).__name__ +
                  (": " + redact(str(exc), config.secret_values())[:300] if str(exc) else "") + ").\n"
                  "Vérifier l'accès au panel, le verrou panel et l'espace disque de STATE_DIR ; "
                  "le snapshot précédent reste en base.")
        _status(config, "error", "Mise à jour du catalogue en échec — " + type(exc).__name__,
                error_detail=detail)
        log.warning("mise a jour manuelle du catalogue impossible (%s)", type(exc).__name__)
        return {"ok": False, "error": "Mise à jour du catalogue impossible (" + type(exc).__name__ + ")"}