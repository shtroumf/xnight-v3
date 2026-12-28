"""Registre des modules affichés dans le schéma vivant du dashboard.

Chaque module a un identifiant stable utilisé par les briques pour écrire
son état dans SQLite. Le dashboard s'illumine à partir de cet état et
affiche au survol une infobulle décrivant l'étape, des exemples, le
chemin qui y mène et, en cas d'échec, le détail de l'erreur.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ModuleSpec:
    id: str
    label: str
    group: str
    sort_order: int
    description: str
    examples: tuple[str, ...]
    how: str
    error_hint: str


MODULES: tuple[ModuleSpec, ...] = (
    # Plan du dimanche
    ModuleSpec(
        "orchestrateur",
        "Chef d'orchestre",
        "Pilotage",
        10,
        "Surveille l'horloge et choisit le travail à lancer : plan du dimanche, nuit quotidienne, "
        "reprise d'une nuit interrompue, veille IP. C'est le point d'entrée automatique du système.",
        (
            "Dimanche 22:00 → lance le plan de la semaine (catalogue → TMDB → sélection → pré-examen).",
            "Chaque nuit à 01:00 → lance la nuit du film prévu aujourd'hui.",
            "Après un redémarrage → reprend une nuit restée « en cours ».",
            "12:00 → déclenche la vérification de l'IP publique.",
        ),
        "Démarré avec le serveur (processus de fond `python -m app`). Il boucle toutes les 20 s et compare "
        "l'heure locale (TZ) aux fenêtres SUNDAY_START/SUNDAY_END et NIGHT_TIME ; chaque travail n'est "
        "lancé qu'une fois (plan par semaine, nuit par date).",
        "Vérifier les logs du conteneur, le fuseau TZ et les fenêtres horaires ; si une nuit est bloquée "
        "en « en cours », le chef d'orchestre la reprend au tick suivant.",
    ),
    ModuleSpec(
        "passerelle_panel",
        "Passerelle panel (1 connexion)",
        "Pilotage",
        20,
        "Sérialise tous les accès au panel IPTV derrière un verrou unique (mémoire + fichier) pour ne "
        "jamais ouvrir deux connexions à la fois.",
        (
            "Téléchargement du catalogue Xtream le dimanche.",
            "Sonde et téléchargement d'un flux pendant le pré-examen ou la nuit.",
            "Téléchargement d'une déclinaison pour un geste de reprise Plex.",
        ),
        "Appelée par les modules qui parlent au panel (catalogue, pré-examen, téléchargement, réparation, "
        "forçage) : le verrou est pris juste avant l'appel réseau et libéré dans `finally`. L'activité "
        "indique l'opération qui tient la ligne.",
        "Si le module reste « travaille », un autre travail tient le verrou ou un fichier `panel.lock` est "
        "resté bloqué après un crash ; vérifier les processus et ne supprimer le verrou que si aucun "
        "travail ne tourne.",
    ),
    ModuleSpec(
        "veille_ip",
        "Veille IP publique",
        "Pilotage",
        30,
        "Relève l'adresse IPv4 publique et la compare à la dernière connue ; en cas de changement, crée "
        "une alerte informative dans l'historique.",
        (
            "Vérification quotidienne à IP_CHECK_TIME (12:00 par défaut).",
            "Vérification juste avant le plan du dimanche, une nuit ou un forçage.",
            "Changement 82.x.x.x → 90.x.x.x → bandeau « J'ai vu » dans le dashboard.",
        ),
        "Déclenchée par le chef d'orchestre une fois par jour (meta `ip_daily_date`) et avant chaque "
        "travail panel ; elle interroge l'URL publique configurée (api.ipify.org) puis met à jour "
        "`meta.public_ip` et `ip_events`.",
        "En cas d'échec réseau, la vérification est simplement abandonnée et les travaux continuent : "
        "contrôler l'accès Internet sortant et l'URL de vérification.",
    ),
    ModuleSpec(
        "catalogue",
        "Catalogue panel",
        "Plan du dimanche",
        40,
        "Télécharge tout le catalogue Xtream du panel (catégories + flux VOD) et le remplace atomiquement "
        "dans SQLite, avec détection des films français, titres, années et qualités.",
        (
            "Snapshot du dimanche : ~208 catégories et ~129 000 flux enregistrés en une transaction.",
            "Mise à jour manuelle via le bouton « Forcer la mise à jour » de l'onglet Catalogue.",
            "Un flux « FR ★ Film (2024) [FHD] » devient une déclinaison française classée FHD.",
        ),
        "Lancé automatiquement par le chef d'orchestre le dimanche dans la fenêtre 22:00–00:55 (sous "
        "verrou passerelle), ou manuellement par POST /api/catalogue/refresh si aucun autre travail ne tourne.",
        "Vérifier l'accès au panel (identifiants Xtream, réseau), le verrou panel et l'espace disque de "
        "STATE_DIR ; en cas d'échec le snapshot précédent reste en base.",
    ),
    ModuleSpec(
        "tmdb",
        "TMDB",
        "Plan du dimanche",
        50,
        "Interroge l'API TMDB pour chaque film français candidat afin d'obtenir note, nombre de votes, "
        "popularité, date de sortie, langue d'origine et statut animation, avec cache SQLite.",
        (
            "Correspondance « Coyote vs Acme » (2024) → fiche TMDB, note 7,1, 312 votes.",
            "Un titre inconnu ou ambigu est écarté ou marqué sans correspondance fiable.",
            "Les fiches déjà en cache ne sont pas redemandées au dimanche suivant.",
        ),
        "Appelé par le planificateur juste après l'enregistrement du catalogue, sur la liste des films "
        "français déclarés ; la progression s'affiche film par film et les résultats sont mis en cache "
        "dans `tmdb_cache`.",
        "Clé TMDB absente/refusée ou API injoignable : vérifier TMDB_API_KEY et la connectivité ; le cache "
        "permet de continuer avec les fiches déjà connues.",
    ),
    ModuleSpec(
        "plex_search",
        "Recherche Plex",
        "Plan du dimanche",
        60,
        "Vérifie si un film est déjà présent dans la bibliothèque Plex (sections Movies/Anime) par "
        "recherche titre français, titre original et année.",
        (
            "« Film A (2024) » déjà dans Plex → écarté du plan ou nuit conclue « déjà dans Plex ».",
            "Absent ou en cas de doute → considéré comme absent et poursuite normale.",
            "Utilisé aussi pour les souhaits avant de les examiner.",
        ),
        "Appelée par le planificateur pendant la sélection des candidats et par la chaîne de nuit à "
        "l'étape `plex_check` (juste après 01:00), avant tout téléchargement.",
        "Si Plex ne répond pas pendant la nuit, l'échec est explicite dans le module ; vérifier PLEX_URL, "
        "PLEX_TOKEN et l'accès réseau au serveur Plex.",
    ),
    ModuleSpec(
        "planificateur",
        "Planificateur",
        "Plan du dimanche",
        70,
        "Sélectionne les films de la semaine : applique les règles de qualité, note, votes, popularité, "
        "récence, l'équilibre 2 animations + 5 films, intègre les souhaits prioritaires et déclenche le "
        "pré-examen des candidats jusqu'à obtenir 7 films + 3 suppléantes.",
        (
            "Candidat FHD noté ≥ 7,0 avec ≥ 200 votes retenu ; un 720p moins bon passe en remplissage.",
            "Souhait ajouté par l'utilisateur → examiné en priorité, sans seuil de note.",
            "Un film refusé au pré-examen est noté dans les raisons puis le candidat suivant est essayé.",
        ),
        "Lancé par le chef d'orchestre le dimanche après le catalogue et TMDB ; il parcourt les candidats "
        "classés, appelle Plex et le pré-examen sous budget de temps, puis enregistre le plan figé "
        "(`plan_runs`, `plan_entries`, `plan_rejects`).",
        "Si le plan est vide ou partiel, consulter les notes du plan (raisons des rejets) ; vérifier le "
        "temps restant dans la fenêtre du dimanche, les réglages de note/équilibre et la disponibilité "
        "des flux.",
    ),
    ModuleSpec(
        "pre_examen",
        "Pré-examen (qualité, pistes)",
        "Plan du dimanche",
        80,
        "Ouvre réellement un flux candidat sous verrou panel pour mesurer sa qualité (résolution ≥ 720p, "
        "débit, pistes audio/sous-titres) avec ffmpeg/ffprobe, puis prépare les extraits audio pour "
        "l'écoute de la langue.",
        (
            "Flux déclaré FHD mais mesuré 720p → jugé sur la mesure réelle.",
            "Flux sans piste audio ou < 720p → rejet immédiat.",
            "Extraits de 30 s à 5 min, 45 min et 1 h 15 pour l'écoute VF.",
        ),
        "Appelé par le planificateur pour chaque candidat retenu (et chaque souhait), ou par la chaîne de "
        "nuit à l'étape `probe` juste avant le téléchargement. Le verrou panel et le rythme aléatoire "
        "(Pacer) s'appliquent.",
        "Flux injoignable, qualité mesurée insuffisante ou absence d'audio : vérifier l'accès panel et la "
        "déclinaison choisie ; relancer un forçage depuis le catalogue si un autre flux est préférable.",
    ),
    ModuleSpec(
        "ecoute_langue",
        "Écoute de la langue",
        "Plan du dimanche",
        90,
        "Extrait de courts échantillons audio du flux et les transcrit localement (faster-whisper CPU) "
        "pour prouver que la langue parlée est bien le français selon la règle C.",
        (
            "3 extraits concluants en français → VF prouvée.",
            "Un extrait concluant en anglais → flux rejeté (« langue non française »).",
            "Moins de 2 extraits concluants → langue non prouvée, flux rejeté.",
        ),
        "Déclenchée par le pré-examen pendant le plan du dimanche (et aussi pour la vérification finale du "
        "MKV en nuit) : les extraits sont produits par ffmpeg puis transcrits avec le modèle WHISPER_MODEL.",
        "Vérifier que faster-whisper et son modèle sont disponibles dans le conteneur, le nombre de threads "
        "CPU et la qualité audio du flux ; les raisons détaillées figurent dans les rejets/notes.",
    ),
    # Chaîne de nuit
    ModuleSpec(
        "telechargement",
        "Téléchargement",
        "Chaîne de nuit",
        100,
        "Télécharge un seul flux vidéo vers WORK_DIR/downloads avec reprise HTTP Range (fichier .part) "
        "et affiche taille, débit et progression.",
        (
            "« Coyote vs Acme » : 1,07 Gio téléchargés à 12 Mb/s dans `downloads/100.source.mp4`.",
            "Coupure réseau → la reprise repart de l'octet déjà écrit au prochain essai.",
            "Flux introuvable ou HTTP 403 → échec explicite avant toute fusion.",
        ),
        "Lancé par la chaîne de nuit à l'étape `download` (après le pré-examen du flux) ou par un forçage "
        "depuis le catalogue ; le téléchargement se fait sous verrou passerelle.",
        "Vérifier l'espace libre dans WORK_DIR, la connexion au panel et le débit ; les fichiers partiels "
        "sont reprenables et les échecs sont déplacés dans delme/echecs/.",
    ),
    ModuleSpec(
        "synchro_fusion",
        "Synchronisation & fusion MKV",
        "Chaîne de nuit",
        110,
        "Analyse le fichier téléchargé, choisit les pistes (vidéo, audio français, VO éventuelle, "
        "sous-titres FR/EN) et produit un MKV unique avec mkvmerge (repli ffmpeg), en corrigeant la "
        "synchronisation par une deuxième passe jusqu'à ≤ 20 ms d'écart.",
        (
            "Piste audio française marquée par défaut + VO originale conservée.",
            "Écart mesuré 23 ms → seconde passe --sync → résidu 0 ms.",
            "Sous-titres FR/EN repris seulement s'ils sont étiquetés dans le flux panel.",
        ),
        "Appelé par la chaîne de nuit à l'étape `merge`, juste après le téléchargement et l'analyse des "
        "pistes ; le MKV intermédiaire est écrit dans WORK_DIR/merged.",
        "Vérifier la présence de mkvtoolnix (mkvmerge) et ffmpeg/ffprobe, le codec du flux et les pistes "
        "détectées ; en cas d'échec, rien n'est publié et les fichiers vont dans delme/echecs/.",
    ),
    ModuleSpec(
        "verification",
        "Vérification finale",
        "Chaîne de nuit",
        120,
        "Contrôle le MKV fusionné avant publication : structure (résolution ≥ 720p, piste française par "
        "défaut, synchronisation ≤ 20 ms) et écoute des extraits pour confirmer que le français est bien "
        "la langue du fichier final.",
        (
            "Structure OK + 2 extraits français concluants → vérification réussie.",
            "Piste française absente ou décalage > 20 ms → échec et déplacement dans delme/echecs/.",
            "Un forçage déclaré français par l'utilisateur saute seulement le verdict d'écoute, pas la structure.",
        ),
        "Appelée par la chaîne de nuit à l'étape `verify`, immédiatement après la fusion et avant la "
        "publication ; le résultat est conservé dans `work_json.verify`.",
        "Lire la raison exacte affichée dans l'infobulle et `explication.txt` dans le dossier delme ; "
        "vérifier les pistes/sous-titres du flux source ou utiliser le pré-examen pour choisir une autre "
        "déclinaison.",
    ),
    ModuleSpec(
        "publication",
        "Publication Plex",
        "Chaîne de nuit",
        130,
        "Publie le MKV vérifié dans la bibliothèque Plex (Movies/ ou Anime/), à plat, sous le nom "
        "« Titre original (année).mkv », sans jamais écraser un fichier existant.",
        (
            "« Original Test (2024).mkv » déplacé atomiquement dans Movies/.",
            "Fichier cible déjà présent → échec explicite, aucune perte.",
            "Film d'animation rangé dans Anime/ ; film tourné en vrai dans Movies/.",
        ),
        "Dernière étape de la chaîne de nuit (`publish`), appelée après la vérification finale ; la "
        "destination vient du champ `destination` de l'entrée du plan (TMDB).",
        "Vérifier les droits d'écriture et l'espace sur les montages /media/movies et /media/anime ; un "
        "échec laisse le MKV fusionné dans delme/echecs/ sans rien publier.",
    ),
    # Reprise Plex
    ModuleSpec(
        "inspection_plex",
        "Inspection Plex",
        "Reprise Plex",
        140,
        "Lit les sections Plex Movies et Anime, met les métadonnées en cache et compare chaque film au "
        "catalogue panel déclaré pour repérer les cas améliorables (image, audio, langue, sous-titres) "
        "ou seulement signalés (VO absente, sous-titres sans voix).",
        (
            "Film 1080p alors que le panel déclare du 4K → « améliorable » avec geste d'image.",
            "Film sans piste française alors que le panel en déclare une → geste « greffer audio FR ».",
            "25 films inspectés → 10 lignes : 8 améliorables, 2 signalés.",
        ),
        "Déclenchée uniquement à la demande par le bouton « Inspecter » de l'onglet Reprise Plex "
        "(POST /api/repair/inspect), après présence du catalogue du dimanche ; progression dans le module "
        "pendant l'analyse.",
        "Catalogue vide/périmé → forcer la mise à jour du catalogue ; sinon vérifier PLEX_URL/PLEX_TOKEN, "
        "les sections configurées et l'accès aux fichiers locaux.",
    ),
    ModuleSpec(
        "reparation",
        "Greffe / assemblage",
        "Reprise Plex",
        150,
        "Applique un geste de reprise sur un film Plex : greffer une piste audio française, améliorer "
        "audio/vidéo, ajouter des sous-titres ou la VO, assembler, ou réétiqueter. Le fichier original est "
        "sauvegardé dans delme/remplaces/ avant remplacement.",
        (
            "Greffe audio française téléchargée sous verrou panel puis vérifiée par écoute.",
            "Assemblage vidéo panel + audio FR + sous-titres, synchronisation corrigée ≤ 20 ms.",
            "Réétiquetage : écoute chaque piste et corrige la langue déclarée dans le MKV.",
        ),
        "Lancée depuis une ligne de l'inspection Plex (bouton de geste) via POST /api/repair/action ; le "
        "module reste allumé pendant le téléchargement panel, l'assemblage ffmpeg, la revérification et le "
        "remplacement.",
        "Consulter le détail de l'erreur ci-dessus et le dossier delme/echecs/ (explication.txt) ; "
        "l'original est resté intact, corriger puis relancer le geste depuis la ligne du film.",
    ),
    ModuleSpec(
        "renommage",
        "Renommage / réétiquetage",
        "Reprise Plex",
        160,
        "Prépare puis applique le renommage des fichiers Plex au format cible « Titre original (année).mkv » "
        "à plat dans Movies/ ou Anime/, avec aperçu avant validation et refuse d'écraser une destination "
        "occupée.",
        (
            "« Film.FR.2024.1080p.mkv » → « Original Film (2024).mkv » (aperçu puis validation).",
            "Titre original non latin → titre anglais international TMDB retenu.",
            "Film pilote renommé puis scan Plex vérifié avant de traiter le reste.",
        ),
        "Bouton « Préparer les renommages » (POST /api/repair/renames/prepare) : lit Plex, interroge TMDB "
        "pour le titre original, remplit `rename_proposals` ; l'application se fait film par film ou "
        "« Tout appliquer » (POST /api/repair/renames/apply).",
        "Fichier d'origine introuvable, destination déjà occupée ou erreur de déplacement : vérifier les "
        "chemins/partages Plex et les droits d'écriture ; l'aperçu indique le nom cible exact avant "
        "validation.",
    ),
)

MODULE_IDS = tuple(m.id for m in MODULES)
MODULE_BY_ID = {m.id: m for m in MODULES}
GROUPS = tuple(dict.fromkeys(m.group for m in MODULES))

VALID_STATUSES = ("idle", "working", "waiting", "error")
