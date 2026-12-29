# Décisions produit et techniques validées — xnight-v3

Date de synthèse : 2026-12-26. Source : échanges de cadrage (mode PLAN) avec le propriétaire.

## Interface et exploitation

- **Un seul dashboard, deux onglets** : « Acquisition » et « Reprise Plex ». Tout à la souris ; aucune ligne de commande pour l'utilisateur.
- Réseau local seulement, HTTP sans SSL, sans mot de passe (liens catalogue privés). Port conteneur `8080`.
- Page principale d'acquisition en **lecture seule**, toujours à jour : **schéma vivant** de l'architecture (un module s'illumine quand il travaille réellement), activité en cours, prochains jours du plan avec fiches, dernières nuits et raisons, souhaits, bandeau de changement d'IP publique.
- **Polling 3 s**, arrêté quand l'onglet n'est pas visible ou n'a pas le focus ; reprise immédiate au retour.
- **Journal détaillé + onglet Logs** : fichier `STATE_DIR/logs/xnight.log` (rotation 5 × 5 Mo, secrets masqués, aussi copié sur stdout), onglet dédié affichant les derniers événements **plus récents en haut, plus vieux en bas**, mis à jour toutes les 3 s quand l'onglet est actif et visible, avec choix du nombre de lignes (200 à 2000).
- **Python partout** (pages, orchestration, vidéo, écoute) ; **HTML + JavaScript** sans outil de compilation. **SQLite** + `WORK_DIR` séparé.
- Un conteneur Docker sur Unraid, template Dynamix. **Secrets et chemins en variables du template** (pas de Bitwarden, pas de secret dans le fichier template). Secrets : `TMDB_API_KEY` (clé v3), `PLEX_TOKEN`, `PANEL_ACCOUNT_USER/PASS` (panneau iptvv.ca), `PANEL_STREAM_USER/PASS` (flux vidéo, différents du compte panneau).
- Volumes : `STATE_DIR` = `/mnt/cache/Dockers/appdata/xnight-v3` (SQLite + logs + modèles) ; `WORK_DIR` séparé (à choisir par l'utilisateur) ; `DELME_DIR` = `/mnt/user/DATA/xnight-work/delme` ; Plex : `/mnt/user/DATA/Videos/Movies`, `/mnt/user/DATA/Videos/Anime`. `MIN_FREE_GB` configurable par l'utilisateur.
- **Trust but verify** : le libellé du panel est un indicateur ; la mesure réelle décide.
- **Une seule connexion au panel à la fois**, via passerelle à verrou unique.
- **Aucun secret** dans le code, les pages, les logs, les tests, le README ni le template Dynamix.

## Plan du dimanche (acquisition)

- Fenêtre **dimanche 22:00 → 00:55**, rythme **aléatoire** (délais entre ouvertures, défaut 2–15 min, budgétés pour finir avant 00:55) ; le plan est figé à 00:55. Si le plan n'est pas prêt à 01:00, **la nuit attend le plan**.
- Snapshots catalogue rafraîchis **le dimanche uniquement** ; la page catalogue sert ce snapshot (recherche) toute la semaine.
- Présence dans Plex vérifiée via l'API Plex par **titre (français et original) + année**, identifiants externes en confirmation ; doute = absent puis revérifié la nuit ; déjà présent = non planifié.
- Critères dans l'ordre : (1) qualité (libellé présélectionne, mesure décide) : plancher **HD 720p mesuré**, **aucun plancher de débit**, SD et CAM/TS exclus, **FHD d'abord, 720p en remplissage** ; (2) note et popularité : **Souple** = note TMDB ≥ 7,0 et ≥ 200 votes ; popularité = votes, tendance TMDB en départage ; (3) récence ; (4) français déclaré ; (5) équilibre.
- **Équilibre** : cible **2 animations + 5 films**, tolérance 1–3, complément avec l'autre catégorie si manque. Animation = tout film `Animation` TMDB → `Anime/` ; films tournés en vrai → `Movies/`. `Anime/` = films seulement (`TV Series/` hors périmètre).
- **Pré-examen** des 7 titres **et des 2–3 suppléantes**, le dimanche : résolution/débit/pistes mesurés, **3 extraits de 30 s** (5 min, 45 min, 1 h 15), écoute locale CPU. **Règle C** : tous les extraits concluants doivent être en français ; moins de 2 concluants → 2 endroits de plus. **VF obligatoire** pour tous (films et animations). Sous-titres : seulement ceux présents dans le flux panel (externe = roadmap).
- **Fiche** par titre lisible en 2 min ; remplacement manuel par une suppléante avant la nuit du titre.
- **Nuit vide assumée** et mentionnée avec sa raison.
- **Souhait** : recherche TMDB ; prioritaire au prochain dimanche ; dispense de la note et de l'équilibre, pas des règles dures (720p mesuré, VF, sync) ; reste actif chaque dimanche avec raison datée jusqu'à annulation (« Annuler le souhait ») ; excédent reporté dans l'ordre d'arrivée.

## Chaîne de nuit (01:00)

- Film du jour : si déjà dans Plex → rien ; examen de la déclinaison sous verrou ; téléchargement d'un seul flux (espace libre `MIN_FREE_GB` vérifié avant, sinon échec propre).
- Fusion MKV **sans réencodage** : piste 1 audio français (défaut), piste 2 VO, puis sous-titres français/anglais si présents (non activés par défaut) ; une seule piste audio pour un film français.
- Synchronisation : calcul au **millième (1 ms)**, mesure début/milieu/fin ; **réussite si écart résiduel ≤ 20 ms**.
- Revérification dans le fichier fusionné (pistes, langue, sync) → déplacement atomique vers `Movies/` ou `Anime/`, **à plat**, nom **`Titre (année).mkv`** : titre original si la langue originale est l'anglais ou le français ; sinon titre anglais TMDB (`en-US`), ou titre français (`fr-FR`) s'il n'y a pas de titre anglais. Même règle pour le renommage de l'existant. **Plex scanne à son rythme** (pas d'appel de scan).
- Échec : rien publié ; fichier + `explication.txt` dans `delme/echecs/Titre (Année) — AAAA-MM-JJ/` ; explication en français simple sur la page principale seulement, **sans bouton** ; seul recours = *Forcer* depuis le catalogue ; pas de reprise automatique silencieuse. `delme/` jamais nettoyé ; `WORK_DIR` nettoyé après succès.
- **Forcer le téléchargement** : clic droit sur un flux du catalogue ; **confirmation** avant démarrage (risque TV/ligne) ; démarre aussitôt sous verrou ; la déclaration française de l'utilisateur **remplace le verdict de langue** ; le reste de la chaîne tourne ; mention « français déclaré par l'utilisateur le [date] ».

## Reprise Plex (onglet séparé)

- Bouton **« Inspecter »** à la demande seulement, rien en fond. Caractéristiques des fichiers lues dans les **métadonnées Plex** (pas ffprobe).
- Améliorable : image supérieure (**résolution plus haute ET débit ≥ actuel**) ; plus de canaux audio dans la même langue ; absence de piste française alors que le panel en a ; ni sous-titres FR ni EN alors que le panel en a. Signalés seulement : VO absente ; sous-titres FR sans voix FR.
- Deux temps : « Inspecter » compare aux libellés déclarés du catalogue ; au clic d'un geste, le flux panel choisi est mesuré réellement sous verrou.
- Gestes : **greffer** l'élément gagnant ; **assembler des morceaux épars** (pistes de déclinaisons différentes combinées en un MKV propre) ; **renommer / réétiqueter** : renommage au format `Titre (année)` (même règle de titre : original si anglais/français, sinon anglais, sinon français) sur geste dédié avec **aperçu avant validation**, sélection de films (page, tous les proposés filtrés, ou cases individuelles conservées entre pages/filtres) et **renommage en lot** ; **film pilote** conseillé ; réétiquetage des langues internes **avec écoute de confirmation**.
- `delme/remplaces/` avant remplacement ; original restauré si échec ; revérification après correction. `.avi` listés « non traités ». Pas de dialogue de confirmation pour les réparations (le verrou s'applique).
- **Doublons (collisions de renommage)** : si la destination existe déjà, proposer une **fusion** plutôt qu'un écrasement — identité vérifiée (audio/images/cadence), vidéo la meilleure (un fichier 3D est écarté pour du 2D), meilleure piste audio par langue des deux fichiers si synchronisable, sous-titres conservés (fichier choisi + FR/EN manquants), remux MKV vérifié, deux originaux sauvegardés dans `delme/remplaces/`. Fusion individuelle ou en lot, refus explicite si le contenu n'est pas confirmé identique.
- **File d'attente des gestes** : chaque clic sur un geste l'ajoute à une file FIFO persistée (SQLite `repair_queue`), traitée un geste à la fois par un worker unique ; un doublon actif (même film, même geste) est refusé. La file est visible dans l'onglet **Acquisition** (en cours, en attente numérotée avec retrait possible, historique récent) pour juger de la charge et retirer un geste en attente (un geste en cours n'est pas annulable).

## Alerte IP publique

- Vérification de l'**IPv4 publique** avant chaque travail panel + une fois par jour à 12:00.
- Bandeau informatif sur la page principale (ancienne → nouvelle IP, date/heure) avec bouton **« J'ai vu »** qui enregistre la nouvelle référence ; historique conservé ; les travaux continuent ; pas de notification Unraid.

## Roadmap différée

- Téléchargement de sous-titres externes.
- Outil forçant l'usage de la ligne du panel pour la TV en direct au même endroit que xnight (utilisation unique 24 h/24).
- Conversion des vieux `.avi`.

## Choix par défaut (proposés, non contredits)

- Si la déclinaison prévue échoue la nuit : **aucun repli automatique** vers une autre déclinaison ; échec expliqué.
- Détection CAM/TS affinée après le test mesuré sur les libellés et indices mesurés.
- Souhaits : sélection parmi les résultats TMDB (titre, année, note, votes).
