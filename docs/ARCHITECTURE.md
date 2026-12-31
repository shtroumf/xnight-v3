# Architecture technique — xnight-v3

## Vue d'ensemble

```
Navigateur (réseau local)  ── HTTP :8080 ──►  Serveur FastAPI (app/web.py)
                                                   │  GET /  /static  /api/state  /healthz
                                                   │  polling 3 s visible+focus / 12 s sans focus / pause
                                                   ▼
                                         SQLite <STATE_DIR>/state.db
                                                   ▲
                                                   │ (écrit avant/après chaque étape)
                                         Chef d'orchestre / briques (étapes 2–5)
                                                   │
                                        Passerelle panel (verrou unique)
                                                   │
                         ┌──────────────┬──────────┴────────┬─────────────────┐
                         ▼              ▼                   ▼                 ▼
                    Panel IPTV      API TMDB           API Plex        ipify (IPv4)
```

## Composants

| Composant | Rôle | Fichier |
| --- | --- | --- |
| `Config` | Lecture des variables d'environnement, valeurs par défaut, secrets exclus de `repr()`/`public_settings()` | `app/config.py` |
| `redact` / `mask_url` | Masquage des secrets, identifiants d'URL et paramètres sensibles | `app/config.py` |
| `architecture.MODULES` | Registre des 16 modules du schéma vivant (identifiant, libellé, groupe, ordre, description, exemples, chemin d'arrivée, piste de correction) | `app/architecture.py` |
| `db` | Schéma SQLite, état des modules, méta, événements IP ; `WAL`, écritures tout ou rien | `app/db.py` |
| `web.create_app` | Serveur FastAPI : `/`, `/static/*`, `/api/state`, `/healthz` | `app/web.py` |
| `app/__main__.py` | Démarrage du conteneur (`python -m app`) ; crée les dossiers, configure les logs masqués, lance uvicorn | `app/__main__.py` |
| `orchestrator` | Squelette du chef d'orchestre (étapes 2/3/5) | `app/orchestrator.py` |
| `logging_setup` / `logs_view` | Logs détaillés dans `STATE_DIR/logs/xnight.log` (rotation 5 × 5 Mo, secrets masqués) + stdout ; lecture des dernières lignes, plus récentes en premier | `app/logging_setup.py`, `app/logs_view.py` |
| `static/` | Interface HTML/CSS/JS sans compilation ; onglets Acquisition, Reprise Plex, Catalogue, Logs ; schéma vivant, polling | `static/index.html`, `static/app.js`, `static/style.css` |
| `panel_client` | Client Xtream Codes : compte (connexions actives), catégories, flux, URL privée | `app/panel_client.py` |
| `catalog_parse` / `catalog_store` / `catalog_query` | Analyse des noms, snapshot SQLite transactionnel, films FR candidats groupés avec déclinaisons | `app/catalog_*.py` |
| `tmdb` / `plex` | Recherche TMDB (cache, 8 fils, correspondance titre+année) et présence Plex (titre+année) | `app/tmdb.py`, `app/plex.py` |
| `planning` / `plan_store` | Seuils, classement, équilibre 2/5, 3 suppléantes ; persistance du plan et remplacement | `app/planning.py`, `app/plan_store.py` |
| `media` / `preexam` | Sonde ffmpeg, extraction 30 s, transcription faster-whisper, règle C | `app/media.py`, `app/preexam.py` |
| `gateway` | Verrou unique panel (thread + fichier) et rythme aléatoire budgété | `app/gateway.py` |
| `plan_job` / `orchestrator` | Travail du dimanche (catalogue → TMDB → Plex → pré-examen → plan) et déclenchement automatique | `app/plan_job.py`, `app/orchestrator.py` |
| `scripts/measure_panel.py` | Test mesuré d'un flux panel (étape 1), sorties masquées | `scripts/measure_panel.py` |
| `unraid/xnight-v3.xml` | Template Dynamix : port, chemins, réglages, secrets masqués et vides | `unraid/xnight-v3.xml` |

## Hôtes, ports, processus

| Élément | Valeur |
| --- | --- |
| Hôte d'exécution | Unraid « tower » — `192.168.0.2` (mesuré le 2026-12-26) |
| Conteneur | Docker `xnight-v3`, image publique `ghcr.io/shtroumf/xnight-v3:latest`, réseau `bridge`, non privilégié |
| Processus | `python -m app` (uvicorn/FastAPI) ; le chef d'orchestre sera un thread/processus du même conteneur (étapes 2–5) |
| Port | conteneur `8080/tcp` → hôte `8080` : `http://192.168.0.2:8080`, HTTP, **pas de SSL**, pas de mot de passe, réseau local uniquement |
| API Docker Unraid | `http://192.168.0.2:2375` (utilisée par `scripts/unraid_deploy.py` ; exec refusé par le proxy : 403) |
| Journal applicatif | `STATE_DIR/logs/xnight.log` (hôte `/mnt/cache/Dockers/appdata/xnight-v3/logs/xnight.log`, rotation 5 × 5 Mo, secrets masqués) ; lu par `GET /api/logs?lines=500` (200 à 2000 lignes, plus récentes en haut) |
| Template Dynamix | clé USB `/boot/config/plugins/dockerMan/templates-user/my-xnight-v3.xml` (installé) |
| Volume état | `STATE_DIR` (conteneur `/data`) ← `/mnt/cache/Dockers/appdata/xnight-v3` |
| Volume travail | `WORK_DIR` (conteneur `/work`) ← dossier distinct configuré par l'utilisateur |
| `delme/` | `/delme` ← `/mnt/user/DATA/xnight-work/delme` |
| Plex | `/media/movies` ← `/mnt/user/DATA/Videos/Movies` ; `/media/anime` ← `/mnt/user/DATA/Videos/Anime` |
| Dépendances système | `ffmpeg`, `ffprobe`, `mkvmerge` (paquets Debian `ffmpeg`, `mkvtoolnix`) |
| Dépendances Python | `fastapi`, `uvicorn[standard]`, `faster-whisper`, `httpx` |
| Modèles d'écoute | `HF_HOME=/data/models` (volume état), téléchargés au premier usage |

## Base d'état (`STATE_DIR/state.db`)

| Table | Contenu |
| --- | --- |
| `meta` | `schema_version` et métadonnées simples |
| `modules` | État vivant des 16 modules : `status` ∈ `idle`, `working`, `waiting`, `error`, `activity`, `progress` (0–1), `error_detail` (raison, étape, dossier delme d'un échec ; effacé au retour à `idle`), `started_at` (début de l'activité courante, conservé tant que le module reste actif, effacé à `idle` — schéma v8), `updated_at` (UTC) |
| `ip_events` | Changements d'IPv4 publique : `old_ip`, `new_ip`, `detected_at`, `acknowledged_at` |

Endpoints logs : `GET /api/logs?lines=500` (lignes des plus récentes aux plus anciennes, remasquées par `config.redact`). Onglet Logs : polling toutes les 3 s quand l'onglet est actif et visible (`refresh()`), sélecteur 200/500/1000/2000 lignes, bouton « Rafraîchir », coloration `WARNING`/`ERROR`/`CRITICAL`.

Tables de l'étape 2 (schéma v2) : `catalog_meta`, `catalog_categories`, `catalog_streams` (129 184 lignes mesures), `tmdb_cache`, `plan_runs`, `plan_entries` (plan + suppléantes, fiche JSON `pre_exam`, migrée avec `original_language` en v3), `plan_rejects`. Étape 3 (schéma v3) : `night_runs` (une ligne par date : statut `in_progress`/`success`/`failed`/`already_present`/`empty`, étape, raison, chemins publié/delme, `work_json` pour la reprise). Étape 4 (schéma v4) : `plex_item_cache` (métadonnées détaillées Plex par ratingKey + updatedAt), `repair_runs`, `repair_lines` (une ligne par film améliorable ou signalé, cases/signaux/panel_match JSON, résultat du geste), `rename_proposals` (aperçu ancien → nouveau, statut). Étape 5 (schéma v5) : `wishes` (souhaits TMDB, statut actif/planifié/déjà dans Plex/annulé, raison datée) ; les forçages réutilisent `night_runs` avec une clé `force-…` ; `ip_events` (déjà en v1) + `meta.public_ip` / `ip_daily_date`. Endpoints : `GET /api/wishes/search`, `POST /api/wishes`, `POST /api/wishes/cancel`, `GET /api/catalog/search`, `GET /api/panel/status`, `POST /api/force`, `POST /api/ip/ack`. Ordonnanceur : vérification IP quotidienne à `IP_CHECK_TIME` et avant plan/nuit. Schéma v6 : colonne `modules.error_detail` (migration `ALTER TABLE` automatique). Schéma v7 : table `repair_queue` (file d'attente FIFO des gestes de reprise, statuts `pending`/`running`/`success`/`failed`, `delme_path`) ; worker `app/repair_queue.py` lancé dans `__main__.py`, endpoints `POST /api/repair/queue/add`, `POST /api/repair/queue/remove`, `GET /api/repair/queue`. Schéma v8 : colonne `modules.started_at` (migration `ALTER TABLE` automatique). `/api/state` expose aussi `acquisition.active_run` (dernière nuit/forçage `in_progress` : titre, année, étape, étapes terminées, début, mode forcé) et `events` (10 dernières lignes du journal, secrets remasqués) pour le centre de contrôle temps réel du dashboard.

### Reprise Plex (étape 4)

- `app/plex_library.py` : sections Movies/Anime, liste `/library/sections/{key}/all`, détail `/library/metadata/{id}?includeStreams=1&includeGuids=1` (cache SQLite), résolution des chemins Plex `/mnt/unraid/Videos/<section>/...` vers `/media/movies` ou `/media/anime`.
- `app/repair_inspect.py` : matching catalogue par titre normalisé/année ±1, évaluation des cas et signaux, sauvegarde des lignes.
- `app/repair_actions.py` : gestes exécutés en tâche de fond unique (verrou applicatif), sous verrou panel ; assemblage ffmpeg multi-entrées sans réencodage, 2e passe `-itsoffset` si résidu > 20 ms, vérification (structure + écoute pour l'audio français), remplacement avec sauvegarde `delme/remplaces/`.
- `app/repair_rename.py` : propositions de renommage via TMDB (règle commune `night_utils.choose_release_title` : titre original si langue anglaise/française, sinon titre anglais TMDB, sinon titre français), application film par film ou par lot sélectionné (`rating_keys` via `apply_renames`), jamais d'écrasement.
- `app/repair_duplicates.py` : fusion des collisions de renommage (doublons) — analyse d'identité (corrélation audio / images / cadence), choix de la meilleure vidéo (3D écarté), combinaison des meilleures pistes audio par langue et des sous-titres, remux MKV synchronisé vérifié, sauvegarde des deux originaux dans `delme/remplaces/` ; endpoints `POST /api/repair/renames/merge-duplicates` et `POST /api/repair/renames/duplicates/preview`.
- Endpoints : `POST /api/repair/inspect`, `POST /api/repair/action`, `POST /api/repair/renames/prepare`, `POST /api/repair/renames/apply`, `GET /api/repair/renames`.

### Chaîne de nuit (étape 3)

`app/orchestrator.py` (thread daemon, tick 20 s) : fenêtre dimanche → plan ; sinon reprise d'une nuit `in_progress` ; sinon à partir de `NIGHT_TIME` et jusqu'à `NIGHT_END` (07:00), pour la date du jour, entrée du plan ou nuit vide. `app/night_job.py` : verrou panel autour de la sonde et du téléchargement (un seul flux), étapes idempotentes journalisées dans `night_runs.work_json`, `night_utils.py` (nommage, publication atomique, déplacement `delme/echecs/` + `explication.txt`), `download.py` (reprise Range, progression), `mux.py` (ffprobe/mkvmerge, sélection des pistes, correction `--sync`, vérification structure et écoute finale). En cas d'échec, rien n'est publié, `status=failed`, module fautif en `error`.

### Fonctionnement du plan du dimanche (étape 2)

1. Le chef d'orchestre (thread daemon, vérification toutes les 20 s) détecte dimanche ≥ `SUNDAY_START` ou lundi ≤ `SUNDAY_END` et l'absence de `plan_runs` pour la semaine du lundi cible.
2. Catalogue : 2 appels `player_api.php` sous verrou panel, snapshot SQLite transactionnel.
3. TMDB : recherche en parallèle (cache SQLite, ~22 req/s max) pour les 10 150 films FR candidats ; filtre note ≥ 7,0 et votes ≥ 200.
4. Classement (FHD/4K avant 720p, note, votes, popularité, récence) puis sélection itérative équilibrée (2 animations + 5 films, max 3 animations, 3 suppléantes).
5. Pour chaque candidat : présence Plex, puis pré-examen réel sous verrou + rythme aléatoire (sonde ffmpeg, résolution ≥ 720p mesurée, audio, 3 extraits de 30 s + 2 si besoin, transcription CPU, règle C avec seuil de confiance 0,60). Un échec passe au candidat suivant.
6. À `SUNDAY_END` (ou quand 7 + 3 sont acceptés) : plan figé dans `plan_entries`, run dans `plan_runs` (`ready`, `partial` ou `empty`).

Les assets `/static/*` sont servis avec `Cache-Control: no-store` et `index.html` les référence avec `?v=6` pour éviter qu'un navigateur garde une ancienne version de `app.js` ou `style.css` après une mise à jour.

### Schéma vivant

Le dashboard reçoit `/api/state` et affiche les modules groupés (`Pilotage`, `Plan du dimanche`, `Chaîne de nuit`, `Reprise Plex`). Un carré s'illumine (`.status-working`, pulsation) quand la brique correspondante a écrit `working` dans la table `modules` ; `waiting` (bleu) = en attente (ex. verrou, plan), `error` (rouge) = échec, `idle` = repos. Le navigateur ne mesure rien lui-même. Au survol (ou au focus clavier) d'une étape, une infobulle (`#module-tooltip`) décrit ce qu'elle fait avec des exemples, comment le logiciel y arrive (déclencheur et étapes précédentes), l'activité en cours, le temps actif depuis `started_at` et, en `error`, le détail persisté (`error_detail`) et une piste de correction.

Le centre de contrôle « Ce qui se passe maintenant » (haut de l'onglet Acquisition) montre le module principal réellement actif (choisi par priorité métier), son activité, sa barre de progression, le temps écoulé défilant à la seconde, le pipeline des étapes de la nuit/du forçage en cours (`acquisition.active_run`), les autres modules actifs et le journal en direct (`events`, 10 dernières lignes). Voir [UI-AUDIT.md](UI-AUDIT.md).

## Fraîcheur du dashboard

- Polling `GET /api/state` toutes les **3 s** quand l'onglet est visible (`document.visibilityState === "visible"`) et la fenêtre a le focus (`document.hasFocus()`), **ralenti à 12 s** si l'onglet reste visible mais que la fenêtre perd le focus, **arrêté** si l'onglet est masqué.
- `visibilitychange`, `focus` : reprise immédiate + rafraîchissement instantané ; `blur` : passage au rythme ralenti.
- Bouton **Pause/Reprendre** : fige ou relance le rafraîchissement manuellement.
- La puce « En direct » affiche l'heure de dernière mise à jour ; sans réponse serveur ou si les données ont plus de ~10 s, elle passe à « Données figées » ou « Serveur injoignable » avec la dernière heure connue.
- Fermer le navigateur n'arrête aucun travail : le serveur et le chef d'orchestre poursuivent ; rouvrir la page relit l'état.

## Sécurité

- Interface sans mot de passe **assumée** : réseau local uniquement ; les liens du catalogue contiennent des identifiants privés.
- Secrets uniquement en variables d'environnement Dynamix, masqués dans le template ; jamais dans SQLite, le code, les pages, les logs ou les tests.
- Logs passés dans `RedactFilter` : remplacement des secrets connus, `token=***`, `pass=***`, `user:pass@` masqué. L'URL du test mesuré et son jeton ne sont jamais écrits.
- Aucun endpoint d'écriture n'existe encore (étape 0) ; les actions arriveront aux étapes 4–5.

## Reprise après panne (principe posé dès l'étape 0)

SQLite en mode WAL et transactions : une écriture est tout ou rien. Chaque brique (étapes 2–5) devra, avant une étape, écrire dans l'état « étape commencée + chemin du fichier temporaire », puis « étape terminée + résultat ». Au démarrage, le chef d'orchestre relira les étapes non terminées et les reprendra avec le même fichier temporaire. Les fichiers temporaires vivent dans `WORK_DIR` ; la publication dans Plex se fera par renommage atomique après vérification complète.

## Variables d'environnement

| Variable | Défaut (dev) | Défaut conteneur |
| --- | --- | --- |
| `STATE_DIR` | `./var/state` | `/data` |
| `WORK_DIR` | `./var/work` | `/work` |
| `DELME_DIR` | `./var/delme` | `/delme` |
| `PLEX_MOVIES_DIR` | `./var/media/Movies` | `/media/movies` |
| `PLEX_ANIME_DIR` | `./var/media/Anime` | `/media/anime` |
| `MIN_FREE_GB` | `20` | `20` |
| `SUNDAY_START`, `SUNDAY_END` | `22:00`, `00:55` | idem |
| `NIGHT_TIME` | `01:00` | idem |
| `RANDOM_DELAY_MIN`, `RANDOM_DELAY_MAX` | `2`, `15` | idem |
| `WEB_PORT` | `8080` | `8080` |
| `PLEX_URL` | vide | à configurer |
| `TZ` | `UTC` | à configurer |
| `TMDB_API_KEY`, `PLEX_TOKEN`, `PANEL_ACCOUNT_USER/PASS`, `PANEL_STREAM_USER/PASS` | vides | saisis dans Dynamix (masqués) |

## Secrets et masquage dans le test mesuré

`scripts/measure_panel.py` lit l'URL dans `XNIGHT_TEST_STREAM_URL` et n'affiche jamais l'URL ni le jeton de redirection : toutes les sorties passent par `mask_text` / `mask_query` ; le rapport ne contient que `<URL masquée>`.
