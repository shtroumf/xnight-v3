# xnight-v3

Dashboard local (réseau maison uniquement) et chaîne nocturne qui **enrichit la bibliothèque Plex** avec de bons films en français issus d'un panel IPTV, et qui **répare à la demande** les films déjà présents.

## État

| Champ | Valeur |
| --- | --- |
| État | actif |
| Phase | 5.1 — étapes 0 à 5 livrées (socle, plan du dimanche, nuit, reprise Plex, souhaits/forçage/IP) + UI « console d'opérations » avec retour temps réel |
| Prochaine étape | Recette complète sur l'Unraid (premier dimanche réel) puis roadmap différée (sous-titres externes, TV en direct partagée, `.avi`) |
| Mise à jour | 2026-12-31 |

## Ce que fait le projet

Un conteneur Docker unique sur l'Unraid, **Python** partout, interface **HTML + JavaScript** sans compilation, **SQLite** pour l'état. Aucune ligne de commande pour l'utilisateur. Secrets et chemins viennent de variables du template **Dynamix**.

### Schéma fonctionnel

```
DIMANCHE 22:00 → 00:55 (auto, rythme aléatoire)        CHAQUE NUIT À 01:00 (auto)
  Catalogue panel (label = indicateur)                   pour le film du jour :
  TMDB (note, votes, tendance, Animation)                 0. plan prêt ? sinon la nuit attend
  Plex (déjà présent ? titre+année via API)               1. déjà dans Plex ? → rien
  Présélection (FHD > 720p bon film, note, récence,       2. examiner la déclinaison sous verrou
    français déclaré, équilibre 2 anim / 5 films)         3. télécharger un seul flux
  Pré-examen des 7 + 2–3 suppléantes :                    4. écouter la langue (extraits)
    mesure réelle, 3 extraits × 30 s, écoute CPU          5. synchroniser, fusionner 1 MKV
    règle C (concluants = français), VF obligatoire       6. revérifier le MKV → publier
  Plan figé + fiches → remplacement par suppléante      échec → delme/echecs/ + explication
                                                                sans bouton, rien publié

TOI (à la souris)                                      REPRISE PLEX (à ta demande)
  souhaits (recherche TMDB)                              « Inspecter » : métadonnées Plex
  catalogue (snapshot du dimanche) → lien VLC              vs catalogue panel déclaré
    clic droit → Forcer (confirmation, langue              → améliorables + 2 cas signalés
    déclarée = vérifiée, même chaîne)                      → greffer / assembler / renommer+réétiqueter
  page principale : schéma vivant, activité, plan,         → mesure réelle du flux choisi, revérification
    nuits passées, souhaits, bandeau IP                    ancien fichier → delme/remplaces/
```

### Schéma de l'architecture technologique

```
Navigateur (PC/tablette, réseau local) ──HTTP──► Unraid  http://<IP Unraid>:8080 (sans SSL, sans mot de passe)
┌──────────────────────────── Conteneur Docker « xnight-v3 » ────────────────────────────┐
│  Processus 1 : serveur web Python (FastAPI/uvicorn, `python -m app`)                    │
│  Processus 2 : chef d'orchestre (même code Python, étapes 2/3/5)                        │
│  Briques : catalogue · plan · pré-examen · téléchargement · écoute (faster-whisper CPU)│
│            synchro/fusion (ffmpeg, mkvmerge) · vérification · publication · inspection │
│  PASSERELLE PANEL : file d'attente + UN SEUL VERROU (une connexion à la fois)          │
│  SQLite <STATE_DIR>/state.db  +  <STATE_DIR>/logs  +  WORK_DIR (temporaires)            │
│  Montages : /data, /work, /delme, /media/movies, /media/anime (variables Dynamix)       │
└──────┬─────────────┬───────────────┬────────────────┬──────────────────┬────────────────┘
       ▼             ▼               ▼                ▼                  ▼
  Panel IPTV      API TMDB       API Plex        Service IP publique   (déplacements de fichiers
  (flux, compte)  (métadonnées)  http://IP:32400  (IPv4 publique)       faits par le conteneur)
```

| Élément | Valeur |
| --- | --- |
| Hôte | Unraid « tower » — `192.168.0.2` (mesuré le 2026-12-26) |
| Conteneur | `xnight-v3`, image publique `ghcr.io/shtroumf/xnight-v3:latest`, créé via l'API Docker de l'Unraid |
| Processus | `python -m app` (serveur web FastAPI + chef d'orchestre aux étapes 2/3/5) |
| Port en écoute | conteneur `8080` → `http://192.168.0.2:8080`, réseau local seulement, pas de SSL, pas de mot de passe |
| Technos | Python 3.12, FastAPI/uvicorn, SQLite, ffmpeg/ffprobe, mkvmerge (mkvtoolnix), faster-whisper (CPU, pas de GPU) |
| Dossier d'état | `STATE_DIR` = `/mnt/cache/Dockers/appdata/xnight-v3` → `/data` (SQLite, logs, modèles) |
| Travail | `WORK_DIR` (séparé, configuré par toi dans Dynamix) → `/work` |
| `delme/` | `/mnt/user/DATA/xnight-work/delme` → `/delme` (`remplaces/`, `echecs/`) |
| Plex | `/mnt/user/DATA/Videos/Movies` → `/media/movies` ; `/mnt/user/DATA/Videos/Anime` → `/media/anime` (fichiers **à plat**) |
| Réglages | `MIN_FREE_GB`, `SUNDAY_START=22:00`, `SUNDAY_END=00:55`, `NIGHT_TIME=01:00`, `RANDOM_DELAY_MIN=2`, `RANDOM_DELAY_MAX=15`, `WEB_PORT=8080`, `PLEX_URL`, `TZ` |

Schéma technique détaillé et flux de données : [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Décisions produit retenues

Toutes les décisions (critères du plan, chaîne de nuit, reprise Plex, sécurité) sont dans [docs/DECISIONS.md](docs/DECISIONS.md). En résumé :

- **Trust but verify** : le libellé du panel présélectionne, la mesure décide.
- **Une seule connexion au panel à la fois**, garantie par la passerelle à verrou unique.
- **VF obligatoire** pour tous les films, animation comprise ; sous-titres seulement s'ils sont dans le flux panel (externe = roadmap).
- **Aucun plancher de débit** : la résolution mesurée compte (plancher HD 720p, SD et CAM/TS exclus) ; FHD d'abord, 720p en remplissage pour un bon film (note ≥ 7,0 et ≥ 200 votes).
- **Équilibre** : cible 2 animations + 5 films, tolérance 1–3 ; animation (Disney, Pixar, Ghibli, anime japonais) → `Anime/`, films tournés en vrai → `Movies/`.
- **Nommage** : `Titre (année).mkv` à plat ; titre original si la langue originale est l'anglais ou le français, sinon titre anglais TMDB (ou titre français s'il n'y a pas de titre anglais). Existant renommé sur aperçu, avec film pilote.
- **Aucun film effacé** : échecs et remplacements dans `delme/`, jamais nettoyé automatiquement.
- **Échec = explication claire** sur la page principale, sans bouton ; seul recours : *Forcer* un flux du catalogue (avec confirmation TV).
- **Aucun secret** dans le code, les pages, les logs, les tests, le README ni le template Dynamix ; tout par variables d'environnement, masquées dans les logs.

## Variables du template Dynamix

Voir [unraid/xnight-v3.xml](unraid/xnight-v3.xml). **Aucune valeur secrète n'est dans ce fichier** : les champs secrets sont vides et masqués (`Mask="true"`).

| Variable | Type | Rôle |
| --- | --- | --- |
| `/data` (`STATE_DIR`) | Path | `state.db`, `logs/`, modèles d'écoute |
| `/work` (`WORK_DIR`) | Path | fichiers temporaires (séparé de `/data`) |
| `/delme` (`DELME_DIR`) | Path | `remplaces/`, `echecs/` |
| `/media/movies`, `/media/anime` | Path | bibliothèques Plex (écriture) |
| `MIN_FREE_GB` | Variable | espace libre minimal avant téléchargement |
| `SUNDAY_START`, `SUNDAY_END`, `NIGHT_TIME` | Variable | fenêtres 22:00 → 00:55 et nuit 01:00 |
| `RANDOM_DELAY_MIN`, `RANDOM_DELAY_MAX` | Variable | délais aléatoires entre ouvertures de flux |
| `WEB_PORT`, `PLEX_URL`, `TZ` | Variable | port interne, adresse Plex, fuseau horaire |
| `TMDB_API_KEY`, `PLEX_TOKEN` | Variable (masquée) | accès TMDB v3, recherche Plex |
| `PANEL_ACCOUNT_USER`, `PANEL_ACCOUNT_PASS` | Variable (masquée) | panneau de contrôle iptvv.ca |
| `PANEL_STREAM_USER`, `PANEL_STREAM_PASS` | Variable (masquée) | ouverture des flux vidéo |

## État d'avancement

| Étape | Contenu | Statut |
| --- | --- | --- |
| 0 | Socle : dépôt GitHub, schéma SQLite, dashboard deux onglets, schéma vivant, polling temps réel (3 s onglet visible et fenêtre active, ralenti 12 s sans focus, suspendu onglet masqué, bouton Pause/Reprendre), Dockerfile + template Dynamix | **fait et déployé** sur l'Unraid (`http://192.168.0.2:8080`, `/healthz` 200, dashboard vérifié ; outillage conteneur vérifié : ffmpeg 7.1.6, mkvmerge v92.0, faster-whisper 1.2.1) |
| 1 | Test mesuré d'un flux réel | **fait sur le flux fourni** (voir [docs/TEST-MESURE-STEP1.md](docs/TEST-MESURE-STEP1.md)) ; écoute mesurée sur le PC local, **à reconfirmer sur le Ryzen 7 3800X** dans le conteneur |
| 2 | Catalogue, TMDB, plan du dimanche complet | **fait** : Xtream réel mesuré (208 catégories, 129 184 flux, 10 150 films FR candidats), TMDB avec cache, présence Plex, sélection équilibrée 2 anim / 5 films, pré-examen réel (qualité, 5 extraits max, règle C), plan + 3 suppléantes en base, affichage des fiches et remplacement par suppléante dans le dashboard, planificateur automatique dimanche 22:00 → 00:55 |
| 3 | Chaîne de nuit complète | **fait** : nuit à 01:00 (fenêtre 01:00–07:00), vérification Plex, examen réel, téléchargement reprenable par HTTP Range, fusion MKV (mkvmerge, correction de synchro ≤ 20 ms, repli ffmpeg), vérification finale (structure + écoute règle C), publication atomique à plat `Titre (année).mkv` (titre original si anglais/français, sinon anglais TMDB, sinon français), échecs dans `delme/echecs/` + `explication.txt`, reprise après panne, historique des nuits dans le dashboard |
| 4 | Onglet Reprise Plex complet | **fait** : « Inspecter » à la demande (sections Plex Movies + Anime, métadonnées Plex en cache SQLite, comparaison au catalogue panel déclaré), cas améliorables + cas signalés, gestes de greffe audio/vidéo/sous-titres/VO, assemblage, réétiquetage avec écoute, renommage `Titre (année).mkv` (même règle de titre) avec aperçu avant validation, sauvegarde de l'original dans `delme/remplaces/`, échecs dans `delme/echecs/` |
| 5 | Souhaits, catalogue/Forcer, alerte IP, finitions | **fait** : souhaits TMDB (prioritaires au dimanche suivant, retry tant qu'actifs, raisons datées, annulation), catalogue du dimanche avec recherche + clic droit « Copier le lien (VLC) » / « Forcer le téléchargement » (confirmation avec `active_cons`/`max_connections`, langue déclarée par l'utilisateur, même chaîne de vérification, même reprise), veille IPv4 publique + bandeau « J'ai vu » + historique, identité visuelle |
| Roadmap | Sous-titres externes ; point unique TV en direct + xnight ; conversion `.avi` | différé |

## Résultats du test mesuré (étape 1, 2026-12-26)

Flux testé : *Coyote vs Acme*, lien déclaré français. Rapport complet : [docs/test-report.json](docs/test-report.json), synthèse : [docs/TEST-MESURE-STEP1.md](docs/TEST-MESURE-STEP1.md).

- **Avance dans le flux : possible.** Requêtes `Range` → HTTP 206 à 0, 500 Mo et ~519 Mo ; taille totale 1 153 355 936 octets (~1,07 Gio) ; chaque sonde de 1 024 octets en 0,4–0,55 s.
- **Flux réel** : conteneur **MPEG-TS** (malgré l'extension `.mp4` et le `Content-Type: video/mp4`), durée 01:43:06, débit total **1 491 kb/s**, vidéo H.264 **1720×720** 24 i/s, **une seule piste audio** AAC stéréo 173 kb/s (44,1 kHz), **aucune étiquette de langue**, **aucune piste de sous-titres**, pas de VO. → exemple parfait de « libellé FR » qui ne garantit ni FHD, ni 5.1, ni sous-titres.
- **Extraction de 3 × 30 s** (5 min, 45 min, 1 h 15) sans tout télécharger : OK, ~734 Ko par extrait, 23,9–27,2 s par extrait lors de ce passage réseau (7,5–9 s lors d'un essai précédent : variable).
- **Écoute locale** (faster-whisper `small`, int8, CPU du PC DELL-Salon, 8 threads) : extrait 45 min → **français, confiance 0,9818** ; extraits 5 min et 1 h 15 → aucun dialogue exploitable (musique/ambiance ; VAD vide). Avec la **règle C**, il faudrait tester 2 endroits de plus : le test valide le besoin de la règle. Durée de transcription : 2,0–5,3 s pour 30 s d'audio (PC local, **pas** le 3800X).
- **Conséquence** : le panel fournit au moins un flux français qui avance et dont la langue est prouvable ; l'absence de sous-titres et de VO sur ce flux confirme que ces éléments devront être cherchés dans d'autres déclinaisons (assemblage) ou rester signalés.

## Étape 2 — catalogue, TMDB et plan du dimanche (fait le 2026-12-27)

- **Catalogue Xtream** (`app/panel_client.py`, `app/catalog_parse.py`, `app/catalog_store.py`) : `get_vod_categories` + `get_vod_streams` ; snapshot SQLite remplacé en une transaction. Mesure réelle : 208 catégories, 129 184 flux (44,7 Mo de JSON), 2 646 noms non exploitables, 10 150 films FR candidats (VF déclarée, non SD, non CAM/TS). Les catégories `FR` et `CA` sont reconnues ; `VOSTFR` et tags `CAM/TS` écartés.
- **TMDB** (`app/tmdb.py`) : recherche `fr-FR` avec cache SQLite `tmdb_cache`, correspondance titre normalisé (similarité ≥ 0,90) + année ±1, 8 fils, limite ~22 requêtes/s ; premier dimanche ≈ quelques minutes pour 10 150 titres, ensuite seuls les nouveaux titres sont interrogés. Seuils SOUPLE : `vote_average ≥ 7,0` et `vote_count ≥ 200`.
- **Plex** (`app/plex.py`) : recherche via l'API Plex par titre français et titre original, année ±1, type film ; en cas de doute = absent.
- **Sélection** (`app/planning.py`) : FHD/4K d'abord, puis note, votes, popularité (tendance), récence ; équilibre cible 2 animations + 5 films, tolérance 1–3 (plafond 3 animations en plan), 3 suppléantes.
- **Pré-examen** (`app/preexam.py`, `app/media.py`) : sonde ffmpeg réelle (résolution mesurée, débit, pistes), plancher 720p mesuré, aucun plancher de débit, extras audio de 30 s aux positions 5 min / 45 min / 1 h 15 (+ 2 lieux de plus si la règle C le demande), transcription locale faster-whisper `small` int8 8 threads ; **règle C** : tous les extraits concluants (parole + confiance ≥ 0,60) doivent être en français, minimum 2 concluants.
- **Passerelle panel** (`app/gateway.py`) : verrou unique (thread + fichier) et **rythme aléatoire** entre ouvertures (2–15 min, budgeté pour finir avant 00:55 ; prévu pour ~42 ouvertures = 10 films × 4).
- **Planificateur** (`app/orchestrator.py`, `app/plan_job.py`) : démarre seul le dimanche entre `SUNDAY_START` (22:00) et `SUNDAY_END` (00:55), une fois par semaine (semaine du lundi suivant) ; si la fenêtre se termine, le plan est figé avec ce qui est accepté (`partial`/`empty`, nuits vides assumées).
- **Dashboard** : fiches du plan (note, votes, date, flux, pré-examen mesuré, langue vérifiée, dossier Anime/Movies), suppléantes, remplacement par suppléante avant la nuit du film (`POST /api/plan/replace`, refusé si la nuit a commencé).
- Variables optionnelles non secrètes : `PANEL_BASE_URL` (défaut mesuré `http://35920314.97qaz.com`), `WHISPER_MODEL` (`small`), `WHISPER_CPU_THREADS` (`8`).

## Étape 3 — chaîne de nuit (fait le 2026-12-27)

- **Déclenchement** (`app/orchestrator.py`) : à partir de `NIGHT_TIME` (01:00) et jusqu'à `NIGHT_END` (07:00, interne), une fois par date. Reprend d'abord toute nuit laissée `in_progress` par une panne. Si le plan de la semaine n'existe pas encore, l'outil reste « en attente du plan » ; une nuit sans film au plan est enregistrée `empty`.
- **Étapes** (`app/night_job.py`) : `plex_check` (déjà dans Plex → rien) → `prepare` (déclinaison au catalogue, espace libre `MIN_FREE_GB`) → `probe` (résolution réelle ≥ 720p, audio) → `download` → `analyze` → `merge` → `verify` → `publish`. Chaque étape terminée est notée dans `night_runs.work_json`.
- **Téléchargement reprenable** (`app/download.py`) : `WORK_DIR/downloads/<stream>.source.<ext>.part`, reprise par en-tête `Range` (206), débit et progression dans le module « Téléchargement » du schéma vivant.
- **Fusion et synchronisation** (`app/mux.py`) : mkvmerge en priorité (repli ffmpeg), piste 1 audio français par défaut, VO si présente (langue d'origine TMDB), sous-titres français puis anglais s'ils sont étiquetés dans le flux ; une 2e passe `--sync` corrige un écart de départ résiduel (mesuré par ffprobe sur début de piste) ; **réussite si écart résiduel ≤ 20 ms**.
- **Vérification finale** : structure du MKV (≥ 720p, piste française par défaut, écart ≤ 20 ms) et **écoute du fichier fusionné** (extraits 30 s, règle C, seuil 0,60) ; un forçage pourra remplacer ce verdict à l'étape 5.
- **Publication atomique** : vers `Movies/` ou `Anime/`, à plat, `Titre (année).mkv` — règle commune `choose_release_title` : titre original si la langue originale est l'anglais ou le français ; sinon titre anglais TMDB (`en-US`), ou titre français TMDB (`fr-FR`) s'il n'y a pas de titre anglais ; jamais d'écrasement ; `os.replace` avec repli copie temporaire + renommage dans le dossier cible. Plex scanne à son rythme.
- **Échec** : rien n'est publié ; source partielle/entière et MKV fusionné déplacés dans `DELME_DIR/echecs/Titre (Année) — AAAA-MM-JJ/` avec `explication.txt` en français simple ; `night_runs.status = failed` ; pas de nouvelle tentative automatique le même jour ; module fautif affiché en rouge jusqu'à la nuit suivante.
- **Reprise** : si le processus s'arrête en cours de nuit, le relancement reprend à la première étape non marquée ; un crash entre le déplacement final et l'écriture en base est détecté (fichier cible présent, source fusionnée absente) et conclu en succès sans doublon.
- **Dashboard** : bloc « Dernières nuits et raisons » (publié / échec / déjà dans Plex / nuit vide, raison, dossier `delme`).
- **Validé sur l'image réelle** : fusion MKV synthétique multi-pistes testée dans le conteneur avec mkvmerge v92 (pass 1 : résidu 23 ms → passe `--sync` → résidu 0,0 ms) ; 41 tests unitaires/intégration.

## Étape 4 — onglet Reprise Plex (fait le 2026-12-27)

- **Légende des boutons** : en haut de l'onglet Reprise Plex, un panneau repliable (`<details>`, fermé par défaut) explique chaque bouton possible (badges améliorable / signalé / non traité, `Inspecter`, les 7 gestes, renommage) : quand il apparaît, ce qu'il fait réellement, quand l'utiliser, et le filet de sécurité `delme/remplaces/` / `delme/echecs/`.
- **Tri, filtres et pagination de l'inspection** : la liste complète (toutes les lignes, plus de limite à 200) est interrogée côté serveur via `GET /api/repair/lines` (filtres, tri, `offset`/`limit`) ; `/api/state` ne transporte plus que le résumé léger (`lines_stamp` pour rafraîchir la page courante quand l'inspection ou un résultat change). Barre d'outils : filtres par nom (titre original inclus), statut, raison, résolution (4K/FHD/HD/SD/inconnue), bibliothèque (Movies/Anime), résultat, année min/max, pistes audio min, canaux audio max min, sous-titres min, bouton « Réinitialiser » ; tri par statut, titre, année, bibliothèque, raison, résolution, débit, nombre de pistes audio, canaux max, sous-titres ou résultat, avec bouton croissant/décroissant ; pagination 25/50/100/200 lignes par page avec compteur.
- **Inspection à ta demande** (`app/repair_inspect.py`, `app/plex_library.py`) : lit les sections Plex **Movies** et **Anime** (liste rapide, puis métadonnées détaillées par film avec cache SQLite `plex_item_cache`), les compare au catalogue panel déclaré (titres normalisés Plex + original, année ±1). Rien ne tourne en fond : le bouton `Inspecter` lance une tâche unique avec progression dans le module « Inspection Plex ».
- **Cas améliorables** : image supérieure déclarée (4K/FHD contre résolution actuelle) ; canaux audio français potentiellement supérieurs (si tu as du stéréo français et que le panel déclare un flux FR — mesuré au geste) ; absence de piste française alors que le panel en déclare une ; absence de sous-titres FR/EN alors que le panel en déclare. **Cas signalés seulement** : version originale absente ; sous-titres FR sans voix FR.
- **Gestes** (`app/repair_actions.py`) : `add_fr_audio` (greffer la piste française, vérifiée par écoute règle C), `improve_audio` (remplacer la piste française par celle du panel, mesurée), `improve_video` (image panel mesurée > ta résolution **et** débit ≥ ton débit ; conserve tes pistes audio/sous-titres, ajoute la piste originale du panel avec sa langue détectée par écoute et resynchronise ton audio français par corrélation d'enveloppe avec l'audio du panel — 3 fenêtres, décalage appliqué à la vidéo/vo du panel, résidu ≤ 20 ms), `add_fr_subs` (sous-titres FR/EN du flux panel), `add_vo` (version originale), `assemble` (meilleure vidéo + audio français vérifié + sous-titres du panel), `relabel` (écoute de chaque piste audio du fichier et correction des étiquettes de langue). Chaque geste **télécharge sous verrou panel**, assemble avec ffmpeg sans réencodage, corrige les offsets de départ par une 2e passe (`-itsoffset`, résidu mesuré ≤ 20 ms), revérifie le MKV produit, puis remplace le fichier uniquement si tout est conforme.
- **File d'attente des réparations** (`app/repair_queue.py`, table `repair_queue` du schéma v7) : un clic sur un bouton de geste dans Reprise Plex ne lance plus l'action directement, il l'ajoute à une file FIFO persistée. Un worker dédié (`RepairQueueWorker`, démarré dans `__main__.py`, partage le verrou `job_lock` des tâches web) traite les actions **une par une dans l'ordre d'ajout** ; au redémarrage, une action restée `running` est remise `pending`. La file est affichée sur l'écran **Acquisition** (carte « File d'attente des réparations ») : action en cours, file numérotée avec bouton **Retirer** (les actions `pending` seulement ; une action `running` n'est pas annulable) et historique des 15 dernières terminées (✓/✗ + message). Endpoints : `POST /api/repair/queue/add` (doublon actif refusé 409), `POST /api/repair/queue/remove`, `GET /api/repair/queue` ; `POST /api/repair/action` enfile aussi pour compatibilité. `state.repair.queue` expose le tout au dashboard.
- **Fusion des doublons** (`app/repair_duplicates.py`) : quand un renommage échoue parce que la destination existe déjà (même film en plusieurs versions : 3D, HDR, 4K, ancien titre, etc.), la ligne est marquée « doublon » et propose **Fusionner les doublons** (individuel ou en lot via les cases à cocher). Analyse avant fusion : identité du contenu confirmée par corrélation audio (décalage constant, résidu ≤ 20 ms) ou comparaison d'images, ou cadence PAL/NTSC reconnue ; un contenu non confirmé est refusé (aucun fichier touché). Choix de la vidéo : meilleure résolution/débit, un fichier `3D` est écarté au profit du 2D. Pistes audio : meilleure piste par langue parmi les deux fichiers (import de l'autre fichier seulement si la synchronisation est fiable et la durée compatible), sous-titres du fichier choisi + FR/EN manquants de l'autre, le tout remuxé en MKV sans réencodage (`graft_remux_synced`) et vérifié (pistes, défaut, résidus ≤ 20 ms). Les deux originaux sont déplacés dans `delme/remplaces/<film> — fusion doublons — AAAA-MM-JJ/`, échec → `delme/echecs/` + `explication.txt` ; les propositions liées sont marquées `applied` (message « doublons fusionnés »). Endpoints : `POST /api/repair/renames/merge-duplicates` (`rating_keys` ou `apply_all`), `POST /api/repair/renames/duplicates/preview`.
- **Aucun film effacé** : l'original est déplacé dans `delme/remplaces/Titre (Année) — AAAA-MM-JJ/` avant la mise en place ; en cas d'échec, il reste intact et les fichiers temporaires/panel vont dans `delme/echecs/Titre (Année) — reparation <geste> — AAAA-MM-JJ/` avec `explication.txt`. Résultat de chaque geste affiché sur la ligne (succès/échec + raison + dossier `delme` en cas d'échec) ; en cas d'échec, le module « Greffe / assemblage » affiche aussi le film, la raison et renvoie vers l'onglet Reprise Plex.
- **Écoute des pistes** : les extraits de 30 s sont transcodés en AAC avant transcription (Whisper), donc les pistes AC3/DTS/MP3 ne provoquent plus d'échec d'extraction silencieux (cause du « 0/2 » sur une piste française AC3/MP3).
- **Cadence différente (PAL 25 i/s vs film 23,976)** : si l'audio français d'origine n'a pas la même durée/cadence que la vidéo du panel (> 2 %), `improve_video` réutilise **ton audio français** en le rééchantillonnant (`asetrate` au ratio des cadences, ex. 25 → 23,976, avec recalage mesuré par corrélation sur 4 fenêtres et fin complétée par silence) puis le réencode en AAC ; la vidéo et la VO du panel restent en copie sans réencodage. Ce chemin est préféré ; s'il est impossible (cadences non exploitables ou corrélation incohérente), repli sur la piste française vérifiée du panel (`best_fr`). `assemble` ajoute aussi la VO du flux vidéo. Un flux panel déjà téléchargé dans `delme/echecs/` est réutilisé au nouvel essai.
- **Renommage** (`app/repair_rename.py`) : bouton « Préparer les renommages » → aperçu `ancien → Titre (année).mkv` (TMDB ID récupéré dans Plex via `includeGuids`, règle commune : original si anglais/français, sinon titre anglais TMDB, sinon titre français). Liste complète chargée à la demande via `GET /api/repair/renames` (filtrée par nom/statut, paginée), cases à cocher par film avec sélection conservée entre pages/filtres, « Tout cocher sur la page », « Tout sélectionner » (tous les proposés filtrés), « Vider la sélection » et « Renommer la sélection » en lot via `POST /api/repair/renames/apply {rating_keys}` (ou `rating_key` pour un seul film) ; validation film par film ou par lot. Fichier cible à plat dans `Movies/` ou `Anime/` ; refuse d'écraser une destination occupée. **Conseil : fais d'abord un film pilote et vérifie son historique dans Plex après son scan** (À CONFIRMER selon ta version de Plex).
- **Variables optionnelles** : `PLEX_REPAIR_SECTIONS` (défaut `Movies,Anime`) ; `.avi` reste hors périmètre (« non traité » : tout MKV/MP4/AVI présent dans les sections est inspecté, mais les gestes ne convertissent pas les vieux `.avi` ; à confirmer selon les fichiers rencontrés).
- **Validé sur l'image réelle** : assemblage ffmpeg multi-entrées + correction d'offset testé dans le conteneur (2 entrées audio, résidu 0,0 ms, pistes `fra` + `eng`, vérification structure OK) ; inspection réelle testée sur 25 films Plex (17 trouvés au panel, 10 lignes : 8 améliorables, 2 signalés) ; **52 tests passent**.

## Étape 5 — souhaits, forçage, alerte IP (fait le 2026-12-27)

- **Souhaits** (`app/wishes.py`, `app/plan_job.py`) : recherche TMDB depuis le dashboard ; chaque résultat est un **lien HTML vers la fiche TMDB du film** (`themoviedb.org/movie/<id>`, nouvel onglet) et le **survol** affiche un panneau avec l'affiche (`image.tmdb.org`, taille w200) et une brève description (`overview`). Bouton « Demander » ; un souhait est prioritaire au prochain plan du dimanche, **dispensé de la note ≥ 7,0 et de l'équilibre** mais soumis aux règles dures (qualité mesurée ≥ 720p, VF prouvée par écoute, synchronisation ≤ 20 ms). S'il est déjà dans Plex → statut « déjà dans Plex » ; s'il n'y a pas de version FR déclarée ou si le pré-examen échoue, il reste **actif** avec la raison datée (« Pré-examen du 27/12 : … ») et il est retenté chaque dimanche jusqu'au bouton « Annuler le souhait ». Un souhait retenu est marqué planifié avec sa date.
- **Onglet Catalogue** (`GET /api/catalogue`, `app/catalogue_view.py`) — présentation reprise de xnight-v2 : **une ligne par film** (titre le plus fréquent, année), colonnes **Titre · Année · Qualités · Langues · Déclinaisons · Bibliothèque**, filtres par colonne, tri par clic sur les en-têtes, pagination (50/100/200/500 lignes, mémorisée), compteur, ligne « inventorié » si le film est présent dans Plex (rapprochement titre + année depuis les sections Movies/Anime). Chaque déclinaison `qualité langue #id` est un **lien direct** vers le flux (préfixe construit côté serveur, comme v2) ; **clic droit** → « Copier le lien (VLC) » (avec repli `execCommand`) ou « Forcer le téléchargement » (confirmation avec état de la ligne, langue déclarée, même chaîne). Bandeau si catalogue vide ou périmé (> 7 jours). La page ne parle jamais au panel d'elle-même ; le bouton **« Forcer la mise à jour »** relance explicitement le snapshot (mêmes appels Xtream, sous verrou panel unique, refusé si un travail tourne, progression dans le schéma vivant, puis rechargement du tableau).
- **Forcer** (`app/force_job.py`) : demande l'état de la ligne (`GET /api/panel/status` → `active_cons` / `max_connections`) et l'affiche dans la confirmation ; après validation, lance aussitôt la **même chaîne qu'une nuit** avec `force_language=True` (ta déclaration remplace le verdict d'écoute, tout le reste tourne : examen, téléchargement, fusion, vérification structure/synchro, publication `Titre (année).mkv` (même règle de nommage) dans Movies/ ou Anime/ selon TMDB, échec → `delme/echecs/`). Les forçages sont des nuits techniques `force-…` (reprise après panne, historique « Derniers forçages »).
- **Alerte IP** (`app/ip_watch.py`, `app/orchestrator.py`) : vérification de l'IPv4 publique (`api.ipify.org`) une fois par jour à `IP_CHECK_TIME` (défaut 12:00) et avant chaque travail panel (plan du dimanche, nuit, forçage) ; en cas de changement : bandeau sur la page principale (ancienne → nouvelle IP, heure), bouton **« J'ai vu »** qui acquitte et prend la nouvelle IP comme référence, historique conservé dans `ip_events`. Alerte informative, les travaux continuent ; pas de notification Unraid.
- **Feedback temps réel & UI « console d'opérations »** (refonte UI v16, voir [docs/UI-AUDIT.md](docs/UI-AUDIT.md) et le design system persisté `design-system/xnight-v3/MASTER.md`) : le bandeau global sous les onglets reste (« Prêt — aucun travail en cours » / « En cours : module — activité (progression) » / « Échec signalé : … » / file de réparations) et la page principale ouvre sur **« Ce qui se passe maintenant »** : module réellement actif, activité exacte, barre de progression, temps écoulé qui défile à la seconde (`modules.started_at`, schéma v8), **pipeline d'étapes** de la nuit ou du forçage en cours (`acquisition.active_run` : Plex, préparation, examen, téléchargement, analyse, fusion, vérification, publication), autres modules actifs, et **journal en direct** (`events`, 10 dernières lignes masquées de `xnight.log`). L'indicateur « En direct » passe à « Données figées » si le serveur ne répond plus (fraîcheur affichée), bouton **Pause/Reprendre**, polling 3 s visible + focus, 12 s sans focus, arrêté onglet masqué. Journal applicatif complet dans l'onglet Logs (200–2000 lignes, plus récent en haut, rafraîchi toutes les 3 s). Ligne d'état dédiée dans « Renommage de la bibliothèque » expliquant pourquoi les boutons sont désactivés (travail en cours, module, progression) ou que la section est prête. Au démarrage, les modules restés `working`/`waiting` d'un processus précédent sont remis à `idle` (`reset_transient_modules`). Le verrou des tâches est toujours libéré dans un `finally`, même si une erreur survient avant le lancement effectif.
- **Journal détaillé et onglet Logs** (`app/logging_setup.py`, `app/logs_view.py`) : les logs sont écrits dans `STATE_DIR/logs/xnight.log` (rotation 5 × 5 Mo, secrets masqués par `RedactFilter`) en plus de la sortie conteneur. L'onglet **Logs** du dashboard lit `GET /api/logs?lines=...` (200/500/1000/2000 dernières lignes, max 2000) : les événements les plus récents sont en haut, les plus vieux en bas, coloration par niveau, conservation du défilement, mise à jour automatique toutes les 3 s quand l'onglet est actif et visible. Événements journalisés : démarrage, tâches web (début/fin/durée), inspection Plex, gestes de réparation (début/résultat/échec), file d'attente, renommage (préparation, lot, chaque film, échecs), fusion de doublons (analyse, résultat, échec), nuit (chaque étape, publication, échec), plan du dimanche, forçage, souhaits. `/api/logs` remasque les secrets une seconde fois côté lecture.
- **Schéma vivant** : chaque étape du « Schéma de l'architecture — en direct » affiche au survol (ou au focus clavier) une infobulle avec sa description et des exemples concrets, le chemin qui y mène (déclencheur et étapes précédentes), l'activité en cours et, en cas d'échec, le détail persistant de l'erreur (film, étape, raison, dossier `delme`) et une piste de correction ; le détail est enregistré en base (`modules.error_detail`, schéma v6) par la nuit, la réparation, l'inspection, le catalogue et le renommage. Le chef d'orchestre est aussi décrit (fenêtres horaires, reprise d'une nuit interrompue).
- **Tests** : 89 tests (dont syntaxe JS par esprima, `modules.started_at`, `events` et `active_run` de l'état temps réel) ; première réelle inspection Plex, test mesuré du flux, fusion/greffe testées dans le conteneur.

## Déploiement sur l'Unraid (fait le 2026-12-26)

- Image construite par GitHub Actions (`.github/workflows/docker-publish.yml`) et publiée en public sur `ghcr.io/shtroumf/xnight-v3:latest`.
- Template Dynamix installé sur la clé : `/boot/config/plugins/dockerMan/templates-user/my-xnight-v3.xml`.
- Conteneur `xnight-v3` créé et démarré par `scripts/unraid_deploy.py` (API Docker de l'Unraid `http://192.168.0.2:2375`) : port hôte `8080`, volume d'état `/mnt/cache/Dockers/appdata/xnight-v3 → /data`, `/mnt/user/DATA/xnight-work → /work` (dossier créé), `/mnt/user/DATA/xnight-work/delme → /delme` (montage configuré dans Dynamix, conforme au template), `Movies`/`Anime` montés.
- **Secrets et `PLEX_URL` sont vides** dans le conteneur créé par l'API (aucun secret dans le dépôt ni dans le script). Ils se saisissent dans **Unraid → Docker → xnight-v3 → Edit** (template `xnight-v3`), puis **Apply**.

Commandes d'exploitation (sans secret) :

```powershell
.\.venv\Scripts\python.exe scripts\unraid_deploy.py status
.\.venv\Scripts\python.exe scripts\unraid_deploy.py logs --tail 50
.\.venv\Scripts\python.exe scripts\unraid_deploy.py pull
.\.venv\Scripts\python.exe scripts\unraid_deploy.py restart
.\.venv\Scripts\python.exe scripts\unraid_deploy.py health
```

## Lancer en développement (local)

```powershell
uv venv --python 3.12 .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m app          # http://127.0.0.1:8080
```

Sans variables d'environnement, l'application utilise `./var/state`, `./var/work`, etc. (ignorés par git). Le test mesuré se lance avec l'URL dans une variable d'environnement, jamais dans un fichier du dépôt :

```powershell
$env:XNIGHT_TEST_STREAM_URL = "<url du flux>"
.\.venv\Scripts\python.exe scripts\measure_panel.py --output docs\test-report.json
```

### Skills UI/UX Pro Max (OpenCode)

Le projet embarque les skills UI/UX Pro Max dans `.opencode/skills/` (orchestrateur `ui-ux-pro-max` + 6 sous-skills : `banner-design`, `brand`, `design`, `design-system`, `slides`, `ui-styling`), chargés par OpenCode pour les travaux d'interface. Pour les réinstaller / mettre à jour depuis le dépôt amont (aucune dépendance Node.js, Python standard uniquement) :

```powershell
.\.venv\Scripts\python.exe scripts\update_ui_ux_pro_max.py
```

Le script ne remplace que ces 7 dossiers et laisse les autres skills de `.opencode/skills/` intacts.

## Documentation

- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) — architecture technique, flux, base d'état, sécurité, reprise.
- [docs/UI-AUDIT.md](docs/UI-AUDIT.md) — audit UI/UX (UI/UX Pro Max), refonte « console d'opérations » et retour temps réel.
- `design-system/xnight-v3/MASTER.md` — design system persisté (tokens, style, typographie, règles) généré par UI/UX Pro Max.
- [docs/DECISIONS.md](docs/DECISIONS.md) — toutes les décisions produit validées, avec leurs chiffres.
- [docs/TEST-MESURE-STEP1.md](docs/TEST-MESURE-STEP1.md) — test mesuré du flux panel et conséquences.
- [docs/test-report.json](docs/test-report.json) — rapport brut du test mesuré (URL masquée).
