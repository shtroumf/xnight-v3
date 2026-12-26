# Étape 1 — Test mesuré du flux panel (2026-12-26)

Buteur : *Coyote vs Acme*, lien fourni par le propriétaire comme exemple de flux déclaré français. L'URL et son jeton ne sont pas reproduits ici (identifiants privés). Rapport brut : [test-report.json](test-report.json).

## Protocole exécuté

`scripts/measure_panel.py` avec `XNIGHT_TEST_STREAM_URL` dans l'environnement :

1. sonde HTTP `Range` de 1 024 octets à trois offsets (0, 500 000 000, ~45 % de la taille) ;
2. `ffmpeg -i` pour lister format, durée, débit et pistes ;
3. extraction de trois extraits audio de 30 s par copie directe (`-c:a copy`, sans réencodage) à 5 min, 45 min et 1 h 15 ;
4. conversion WAV 16 kHz mono et écoute locale avec **faster-whisper `small`**, `int8`, CPU, 8 threads, `vad_filter=True`.

Matériel d'essai : PC local DELL-Salon (12 CPU logiques Intel) sous Windows, Python 3.12 (uv), ffmpeg 9.0.2 (binaire `imageio-ffmpeg`, sans ffprobe). **Ce n'est pas le Ryzen 7 3800X de l'Unraid** : les temps de transcription sont indicatifs et devront être remesurés dans le conteneur.

## Résultats mesurés

### Avance dans le flux — possible

| Offset | Statut | `Content-Range` | Lus | Durée |
| --- | --- | --- | --- | --- |
| 0 | 206 | `bytes 0-1023/1153355936` | 1 024 o | 0,49 s |
| 500 000 000 | 206 | `bytes 500000000-500001023/1153355936` | 1 024 o | 0,55 s |
| 519 010 171 | 206 | `bytes 519010171-519011194/1153355936` | 1 024 o | 0,41 s |

- Taille totale annoncée : **1 153 355 936 octets** (~1,07 Gio).
- Le serveur d'origine répond d'abord `302 Found` vers un serveur de streaming avec un jeton éphémère ; ffmpeg suit automatiquement la redirection. `Accept-Ranges` est exposé.

### Pistes réellement présentes (ffmpeg)

| Élément | Mesuré |
| --- | --- |
| Conteneur réel | **MPEG-TS** (malgré l'URL `.mp4` et le `Content-Type: video/mp4`) |
| Durée | 01:43:06.17 |
| Débit total | 1 491 kb/s |
| Vidéo | H.264 High, **1720×720**, 24 i/s (yuv420p, progressif) |
| Audio | **une seule piste** : AAC LC, 44,1 kHz, **stéréo**, 173 kb/s — **aucune étiquette de langue** |
| Sous-titres | **aucun** |
| D’autres pistes | flux de données `timed_id3` (métadonnées), pas une piste utile |

Conséquences : un flux « déclaré FR » peut être **720p, stéréo, sans étiquette de langue, sans sous-titres ni VO**. L'extraction des pistes et l'écoute sont donc indispensables ; le conteneur réel doit toujours être sondé (ne pas se fier à l'extension).

### Extraction de 3 extraits de 30 s (copie audio)

| Position | Code | Taille produite | Durée mesurée |
| --- | --- | --- | --- |
| 5 min (300 s) | 0 | 732 017 o | 23,89 s |
| 45 min (2700 s) | 0 | 734 581 o | 26,43 s |
| 1 h 15 (4500 s) | 0 | 734 956 o | 27,24 s |

- Chaque extrait ≈ **734 Ko** (contre 1,15 Go pour le film entier).
- L'avance fonctionne depuis ffmpeg ; aucun téléchargement complet n'est nécessaire. Les durées varient avec le réseau (7,5–9 s par extrait lors d'un essai antérieur, 24–27 s lors de ce passage) : le temps d'ouverture d'un flux est donc variable.

### Écoute locale (faster-whisper `small`, int8, CPU, 8 threads)

| Extrait | Audio | Transcription | Langue | Confiance | Parole ? |
| --- | --- | --- | --- | --- | --- |
| 5 min | 30,0 s | 1,96 s | `en` | 0,3693 | non (VAD vide) |
| 45 min | 30,0 s | 5,28 s | **`fr`** | **0,9818** | oui — « Les riches deviennent encore plus riches. […] Le dossier avec mes dessins animés. » |
| 1 h 15 | 30,0 s | 2,49 s | `en` | 0,3693 | non (VAD vide) |

- Chargement du modèle (déjà en cache) : 1,69 s.
- Deux extraits sur trois ne contiennent pas de dialogue exploitable (musique/ambiance) ; la langue `en` à 0,37 de confiance n'est **pas** concluante.
- **Application de la règle C** : un seul extrait concluant (le 45 min) ; les deux autres ne prouvent rien → il faudrait tester 2 endroits de plus avant de déclarer la VF prouvée. Le test confirme que la règle « moins de 2 concluants → 2 endroits de plus » est nécessaire.
- Vitesse CPU locale : 2,0–5,3 s pour 30 s d'audio (modèle `small`, 8 threads) — **à remesurer sur le Ryzen 7 3800X** dans le conteneur.

## Ce qui reste à confirmer

- Temps de transcription et confiance sur le **Ryzen 7 3800X** dans le conteneur Docker (pas de GPU).
- Présence de sous-titres et de VO sur d'autres déclinaisons du catalogue (ce flux n'en a pas).
- Accès et contenu du panneau de contrôle `https://help.iptvv.ca/fr/account/` (non testé ici : pas d'identifiants dans cette session de test).
- Comportement de Plex sur l'historique après renommage (film pilote).
- Construction de l'image Docker sur l'Unraid (ffmpeg, mkvtoolnix, template Dynamix).
