# Audit UI/UX et refonte « console d'opérations » — xnight-v3

Date : 2026-12-31. Méthode : skill **UI/UX Pro Max** (recherche design system, guidelines UX ciblées : progress indicators, loading indicators, live status, accessibility, reduced motion, focus visible). Design system persisté : [`design-system/xnight-v3/MASTER.md`](../design-system/xnight-v3/MASTER.md).

## 1. Diagnostic de l'interface précédente

### Ce qui fonctionnait déjà
- État réel stocké en SQLite (`modules`), schéma vivant par groupe, infobulles détaillées avec description, exemples, chemin et piste de correction.
- Onglets Acquisition / Reprise Plex / Catalogue / Logs, file de réparations, plan du dimanche, historique des nuits, logs.
- Polling conditionné à l'onglet visible (pas de requêtes en arrière-plan inutiles).

### Problèmes constatés
1. **Le feedback temps réel était noyé.** Le bandeau global et les tuiles disaient bien ce qui travaillait, mais rien ne montrait le **pipeline complet** d'une nuit, le **temps écoulé** d'un module, ni le **flux d'événements** sans changer d'onglet. Sur un téléchargement long, l'utilisateur voyait un texte et une barre sans contexte d'étape.
2. **Aucune notion de fraîcheur.** Si le serveur ne répondait plus, seule une puce « Serveur injoignable » apparaissait ; l'état affiché pouvait sembler encore « en direct ».
3. **Polling coupé dès que la fenêtre perdait le focus.** Sur un second écran (très courant pour surveiller une nuit), l'interface se figeait alors que l'onglet restait visible.
4. **Re-rendus complets toutes les 3 s.** Le DOM du plan, des souhaits, de la file et des renommages était reconstruit à chaque cycle : un `<select>` de suppléante pouvait se réinitialiser, un focus clavier ou une case cochée pouvait être perdu.
5. **Accessibilité incomplète.** Pas de `:focus-visible` généralisé, pas de navigation clavier entre onglets, glyphes emoji-like (`✓`, `✗`, `⏳`, `⚠`, `▸`) utilisés comme icônes, pas de lien d'évitement, tables sans `aria-sort`, pas de respect global de `prefers-reduced-motion`.
6. **Charge visuelle et hiérarchie.** Beaucoup de pavés d'explication toujours affichés, titres et textes proches en taille, pas de tokens de design (couleurs et espacements répétés par écran), palette peu contrastée sur certaines surfaces.
7. **Feedback d'action discret.** Certaines actions (inspection, file, renommage, copie de lien, forçage) n'avaient qu'un message local facile à manquer ; pas de région de notifications commune.

## 2. Refonte réalisée

### Design system (UI/UX Pro Max)
- Palette et tokens sémantiques persistés dans `design-system/xnight-v3/MASTER.md` : fond `#0F172A`, carte `#1B2336`, bordure `#475569`, texte `#F8FAFC`, texte secondaire `#94A3B8`, accent `#22C55E`, statuts ambre/bleu/rouge/vert.
- Typographie : pile `Plus Jakarta Sans` (repli `Segoe UI`/système, aucune dépendance réseau), monospace pour logs, heures et chiffres.
- Espacement dense de type tableau de bord, rayons et ombres cohérents, libellés courts.
- **Icônes vectorielles uniquement** : sprite SVG unique en tête de page, plus aucun glyphe emoji dans l'interface.
- Responsive 375 px → 1440 px : onglets défilants, grilles repliées, barres d'outils empilées, cibles tactiles ≥ 44 px sur pointeur grossier.
- `prefers-reduced-motion`: animations et transitions neutralisées ; états statiques lisibles.

### « Ce qui se passe maintenant » — le cœur du feedback temps réel
La page Acquisition commence par un bandeau de contrôle branché sur l'état réel :
- **Module principal** choisi par priorité métier (téléchargement > réparation > fusion > vérification > publication > inspection > renommage > pré-examen…), avec activité exacte, **barre de progression** (`role="progressbar"`, `aria-valuenow`), **temps écoulé qui défile chaque seconde** (`modules.started_at`, nouveau schéma SQLite v8) et contexte (« autre module actif », file de réparations).
- **Pipeline d'étapes** pour la nuit ou le forçage en cours : Plex → préparation → examen → téléchargement → analyse → fusion → vérification → publication, avec étapes terminées / en cours / à venir (`acquisition.active_run`).
- **Autres modules actifs** listés en lignes compactes, sans répéter le module principal.
- **Journal en direct** : 10 dernières lignes du journal applicatif (`state.events`, secrets remasqués), nouvel événement visible sous 3 s, bouton vers l'onglet Logs complet.
- **Fraîcheur honnête** : puce « En direct — maj HH:MM:SS » ; si le serveur ne répond plus ou si les données dépassent ~10 s, elle passe en « Données figées » / erreur avec dernière heure connue ; l'horodatage principal le signale aussi.
- **Contrôle du rafraîchissement** : bouton **Pause/Reprendre** (`aria-pressed`), polling 3 s onglet visible + fenêtre active, **12 s sans focus** (surveillance second écran), arrêt onglet masqué, reprise immédiate au focus.
- **Toasts** accessibles (`region role=status`) pour confirmer inspection lancée, ajout à la file, copie de lien, forçage, souhait, renommage, fusion, et erreurs d'action.
- **États d'action** : boutons désactivés avec `aria-busy`, messages d'erreur avec `role=alert`, retours en ligne conservés.

### Robustesse et accessibilité
- Schéma vivant mis à jour **en place** (pas de reconstruction toutes les 3 s) : le focus clavier et l'infobulle restent stables ; l'infobulle indique aussi « Actif depuis ».
- Caches de rendu pour plan, souhaits, nuits, forçages, file, flux journal et renommages : plus de perte de sélection ni de focus pendant le polling.
- Onglets ARIA avec navigation clavier (flèches, Début/Fin, `tabindex` roving).
- Lien d'évitement, focus visible global, labels associés, `aria-sort` sur le tri du catalogue, `role=log` sur les logs, textes d'état complets (couleur jamais seule).
- Nouveaux attributs exposés par l'API d'état : `modules[].started_at`, `acquisition.active_run`, `events` (lignes masquées).

## 3. Vérification
- Suite complète : **89 tests passent** (dont syntaxe JS esprima et deux tests sur `started_at`, `events` et `active_run`).
- Vérification navigateur locale : rendu au repos, rendu en cours (module Téléchargement + pipeline 3/8), rendu en erreur, absence d'erreur JavaScript (hors favicon, corrigé par une icône SVG embarquée).

## 4. Pistes suivantes
- Progression chiffrée dédiée pour fusion/vérification (aujourd'hui le pipeline donne l'étape, la barre ne s'affiche que si le module fournit `progress`).
- Flux SSE/WebSocket pour une latence < 1 s si le besoin se confirme (le polling 3 s suffit sur le réseau local).
- Filtre par niveau et recherche dans l'onglet Logs.
- Progression par film dans les lots de renommage/fusion.
