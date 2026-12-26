"""Chef d'orchestre — squelette (étape 0).

Les tâches planifiées (plan du dimanche 22:00–00:55, nuit 01:00, veille IP)
seront branchées ici aux étapes 2, 3 et 5. Aucun travail de fond n'est lancé
pour le moment : le socle démarre, initialise la base et sert le dashboard.
"""
from __future__ import annotations

from .config import Config


class Orchestrator:
    def __init__(self, config: Config) -> None:
        self.config = config
