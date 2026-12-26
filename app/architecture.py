"""Registre des modules affichés dans le schéma vivant du dashboard.

Chaque module a un identifiant stable utilisé par les briques pour écrire
son état dans SQLite. Le dashboard s'illumine à partir de cet état.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ModuleSpec:
    id: str
    label: str
    group: str
    sort_order: int


MODULES: tuple[ModuleSpec, ...] = (
    # Plan du dimanche
    ModuleSpec("orchestrateur", "Chef d'orchestre", "Pilotage", 10),
    ModuleSpec("passerelle_panel", "Passerelle panel (1 connexion)", "Pilotage", 20),
    ModuleSpec("veille_ip", "Veille IP publique", "Pilotage", 30),
    ModuleSpec("catalogue", "Catalogue panel", "Plan du dimanche", 40),
    ModuleSpec("tmdb", "TMDB", "Plan du dimanche", 50),
    ModuleSpec("plex_search", "Recherche Plex", "Plan du dimanche", 60),
    ModuleSpec("planificateur", "Planificateur", "Plan du dimanche", 70),
    ModuleSpec("pre_examen", "Pré-examen (qualité, pistes)", "Plan du dimanche", 80),
    ModuleSpec("ecoute_langue", "Écoute de la langue", "Plan du dimanche", 90),
    # Chaîne de nuit
    ModuleSpec("telechargement", "Téléchargement", "Chaîne de nuit", 100),
    ModuleSpec("synchro_fusion", "Synchronisation & fusion MKV", "Chaîne de nuit", 110),
    ModuleSpec("verification", "Vérification finale", "Chaîne de nuit", 120),
    ModuleSpec("publication", "Publication Plex", "Chaîne de nuit", 130),
    # Reprise Plex
    ModuleSpec("inspection_plex", "Inspection Plex", "Reprise Plex", 140),
    ModuleSpec("reparation", "Greffe / assemblage", "Reprise Plex", 150),
    ModuleSpec("renommage", "Renommage / réétiquetage", "Reprise Plex", 160),
)

MODULE_IDS = tuple(m.id for m in MODULES)
GROUPS = tuple(dict.fromkeys(m.group for m in MODULES))

VALID_STATUSES = ("idle", "working", "waiting", "error")
