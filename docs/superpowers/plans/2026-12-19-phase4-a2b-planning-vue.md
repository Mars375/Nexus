# Phase 4, lot A — PR A2b : la vue Planning — plan d'implémentation

**But :** afficher `GET /api/planning` (A2a) dans une vue « Planning » (`#/planning`) : ce qui est en retard, puis les échéances, relances et échéances de demandes groupées par jour de Paris. **Interface seulement** (`web/`) plus la documentation ; aucun changement serveur.

**Spec :** `docs/superpowers/specs/2026-12-19-phase4-inbox-planning-design.md` §3 (règles 8, 9), §4.2 (« Interface ») ; ADR-028 ; VIEWS §5 ; le plan A2a (`2026-12-19-phase4-a2a-planning-api.md`, P1 à P7) pour le contrat. La vue reprend la forme de l'Inbox (A1b) : `inboxApi.ts`, `queries.ts`, `vocabulary.ts`, états honnêtes.

**Branche :** `feat/260-planning-vue`, depuis `master` 4d9afe5. Corps de PR `Refs #260`.

## 1. Décisions (choix de l'agent sous ADR-024)

- **V1 — Fenêtre.** « Durée » : 7, 14 (défaut) ou 31 jours (spec §4.2). « ← » et « → » décalent `from` de la durée, à partir du `from` lu dans la réponse (le jour de Paris du serveur) ; « Aujourd'hui » revient au défaut, sans `from` envoyé. Pas de champ date libre : le cadrage ne le demande pas et un `from` invalide n'a ainsi aucun chemin. L'état de la fenêtre vit dans la vue, pas dans l'adresse.
- **V2 — Jours de Paris.** Les groupes viennent du `day` de chaque élément, jamais recalculés. « Aujourd'hui » et « Demain » se comparent au jour de Paris de `measured_at` (`Intl`, `Europe/Paris`), pas à l'horloge du navigateur ; les heures s'affichent en heure de Paris ; les dates d'un jour (`AAAA-MM-JJ`) se formatent à midi UTC. Les deux listes (`tasks.items`, `asks.items`) se fusionnent par instant (`Date.parse`), puis genre, puis numéro, l'ordre du serveur.
- **V3 — Honnêteté.** « Rien de prévu dans cette fenêtre. » seulement si les deux sections sont `ok`. Section absente, `disabled`, `unavailable`, `unknown` (`db_busy`, `db_error`, code futur) : un texte français, jamais le code ; `tasks` non `ok` : « En retard » dit qu'il est inconnu au lieu de disparaître. Coupe : « N … de plus » et « les derniers jours affichés peuvent être incomplets ». Aucune donnée : erreur ou chargement, jamais « rien ». Relecture ratée : dernière fenêtre affichée, signalée périmée.
- **V4 — Fraîcheur.** Clé `['planning', from | 'today', days]`, relue toutes les 60 s (`REFRESH_MS.planning`) ; `task_changed` et `event` invalident `['planning']` (`liveUpdates.ts`) ; `cache: 'no-store'` sur la requête et `gcTime` d'une minute (motif des conversations).
- **V5 — Accessibilité.** `h1` « Planning », un `h2` par groupe (`section` nommée par son titre) ; contrôles toujours montés (changer de fenêtre ne vole pas le focus) ; aucun déplacement de focus programmé. Les flèches ont un nom accessible sur le bouton (`aria-label`), pas sur un `span`.
- **V6 — Liens.** `nx-task-<n>` → `#/travail/nx-task-<n>`, `nx-appr-<n>` → `#/inbox` ; toute autre référence reste du texte.
- **V7 — Vocabulaire.** « Échéance », « Relance prévue » (jamais « sera relancé », ADR-012), « Réponse attendue » ; genre inconnu : « Date » ; statut de tâche par `STATUS_LABEL`, `pending` : « En attente de ta réponse », inconnu : « Statut non reconnu » ; agent par `actorName` (« Agent inconnu »), rien si l'élément n'en a pas. Le texte d'état de section est recopié de l'Inbox avec un sujet paramétré : l'Inbox garde le sien inchangé.

## 2. Tests écrits d'abord (vus rouges)

- `web/src/planning/model.test.ts` : jour de Paris d'un instant (23:30 UTC = lendemain ; heure d'été) ; ajout de jours à travers 2027-03-28 et une année ; heures de Paris, les deux 02:30 du 2027-10-31 ; groupes d'après `day` (un `day` qui contredit `at` est gardé) ; ordre en instants dans l'heure repliée ; égalité : genre puis numéro ; liens ; textes (genres, statuts, agents, titres de jour, fenêtre, états de section sans code brut). Passé sous `TZ=UTC`, `America/New_York`, `Asia/Tokyo`.
- `web/src/planning/PlanningView.test.tsx` : fenêtre vide ; défaut `?days=14` sans `from` et `cache: 'no-store'` ; chargement avec le sélecteur présent ; erreur sans « rien » ; relecture ratée signalée ; groupes Aujourd'hui/Demain/date, liens, heure, genre, statut, agent, jours vides absents ; « En retard » compté et coupé ; tâches `unknown` ; demandes `disabled`/`unavailable`/`unknown`/état futur ; section absente ; coupe ; changement de durée sans voler le focus ni montrer l'ancienne fenêtre ; ← → et Aujourd'hui ; relecture à 60 s.
- `web/src/App.planning.test.tsx` : route et place dans la navigation ; `App.inbox.test.tsx` : ordre complet des vues.
- `web/src/liveUpdates.test.ts`, `useLiveUpdates.test.tsx` : `task_changed` et `event` relisent `['planning']`, `run_changed` non ; comptes exacts mis à jour. `freshness.test.ts` : 60 s, `nexus.db`.
- `web/e2e/planning.spec.ts` (projet `planning`, après `work`) : tâches datées (échéance, relance, retard) et une demande à échéance semées par l'API ; liens, heure de Paris, « En retard » compté d'après l'API ; tâche et demande publiées pendant la lecture visibles en 5 s sans recharger ; durée au clavier sans perte de focus, → puis Aujourd'hui ; captures vide et illisible (réponses simulées).

## 3. Fichiers

Nouveaux : `web/src/planning/` (`planningApi.ts`, `queries.ts`, `model.ts`, `vocabulary.ts`, `PlanningView.tsx`, `testSupport.ts`, tests), `web/src/App.planning.test.tsx`, `web/e2e/planning.spec.ts`. Modifiés : `App.tsx`, `liveUpdates.ts`, `freshness.ts`, `playwright.config.ts`, leurs tests, `docs/VIEWS.md` §5.

## 4. Étapes

- [x] Plan écrit.
- [x] Tests écrits, vus rouges.
- [x] Code ; tests verts.
- [x] Docs VIEWS §5.
- [x] Vitest, `pnpm lint`, `pnpm typecheck`, `pnpm --dir web build`, `pnpm check:size`, Playwright (`planning`, `inbox`, `now`) ; capture regardée.

## 5. Risques et points non vérifiés

- Un `day` futur du serveur hors de la fenêtre demandée s'afficherait quand même : la vue fait confiance au découpage du serveur (règle 8).
- Pas de lien profond vers une demande précise de l'Inbox (`#/inbox` seulement) : l'Inbox n'a pas de route par demande.
- La fenêtre choisie n'est pas gardée dans l'adresse : un rechargement revient à aujourd'hui et 14 jours.
