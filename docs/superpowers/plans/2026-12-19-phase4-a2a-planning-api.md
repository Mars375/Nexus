# Phase 4, lot A — PR A2a : `GET /api/planning` (sections `tasks` et `asks`) — plan d'implémentation

**But :** livrer la lecture serveur du Planning (VIEWS §5, « Qu'est-ce qui vient ? ») : échéances et relances des tâches ouvertes, échéances des demandes qui attendent Loïc, dans une fenêtre de jours de Paris, et tout ce qui est en retard. **Serveur seulement** (`server/`) plus la documentation ; la vue arrive en A2b. Aucune migration, aucun accès externe.

**Spec :** `docs/superpowers/specs/2026-12-19-phase4-inbox-planning-design.md` §3 (règles 1, 2, 8), §4.2, §12 (I2, I3, I7) ; ADR-028 ; le plan A1a (`2026-12-19-phase4-a1a-inbox-api.md`, décisions A1, A2, A7 à A10), dont ce plan reprend le contrat des sections sans le réécrire.

**Branche :** `feat/260-planning-api`, depuis `master` f0f775f. Corps de PR `Refs #260`. Pas d'`architect` (I18 ne le demande pas pour A2a).

## 1. Décisions (choix de l'agent sous ADR-024, à reporter dans le corps de la PR)

- **P1 — Fenêtre (I7).** `from` : un jour `AAAA-MM-JJ` exactement (motif strict avant `date.fromisoformat`, qui accepterait `20261219`), entre 2000-01-01 et 2999-12-31 (bornes fixes : aucun débordement de `date`, aucune lecture d'horloge à la validation) ; absent, c'est le jour de Paris de `measured`, lu **dans** l'instantané (une seule lecture d'horloge). `days` : 1 à 62, **14 par défaut** (le cadrage I7 ; la consigne de la tâche disait « +7 », le cadrage confirmé l'emporte). Bornes : `[from 00:00 Paris, from + days 00:00 Paris[`, calculées sur des **dates** puis localisées (minuit existe toujours à Paris : les changements d'heure ont lieu à 2 h et 3 h). Un jour fait donc 23 h ou 25 h. Paramètre invalide : 422 à mots fixes, sans recopier la valeur.
- **P2 — Forme : sections au premier niveau** (`tasks`, `asks`), comme l'Inbox (A1). Chaque section porte `source` (`nexus.db`), `measured_at`, `state`, `code`, `window` (`from`, `days`, `start`, `end`), `items`, `total`, `truncated` ; `tasks` porte aussi `overdue`, `overdue_total`, `overdue_truncated`. La fenêtre est répétée dans chaque section : une clé de premier niveau qui ne serait pas une section casserait le contrat de provenance (`test_provenance_contract.py`).
- **P3 — Élément fixe**, le même pour les deux sections : `kind` (`due`, `follow_up`, `ask_due`), `at` (l'instant, ISO-8601 avec fuseau), `day` (son jour de Paris, `AAAA-MM-JJ`, découpé par le serveur : règle 8), `ref` (`nx-task-<n>` ou `nx-appr-<n>`), `title` (titre de la tâche ou sujet de la demande), `status` (statut de la tâche ; `pending` pour une demande), `agent` (agent principal de la tâche, auteur de la demande). Rien d'autre : ni objectif, ni prochaine action, ni corps, ni options. Pour une demande, les champs viennent de `approvals.items.ask_item` (la forme partagée par Maintenant et l'Inbox, sujet masqué à l'ingestion) : aucune nouvelle exposition.
- **P4 — `tasks`.** Tâches ni `done` ni `dropped`, quel que soit leur statut. Une tâche donne un élément `due` pour `due_at` et un `follow_up` pour `follow_up_at` (deux éléments si elle a les deux). Un instant **avant** `measured` va dans `overdue`, sans borne basse ; un instant à `measured` ou après, dans la fenêtre, va dans `items` ; hors fenêtre, nulle part. `items` et `overdue` : ordre des instants (UTC), puis `kind`, puis numéro.
- **P5 — `asks`.** Demandes `question` ou `needs_human` avec une approbation stockée `pending`, **effective** à `measured` (`effective_status` : l'échéance égale à `measured` est expirée, ADR-019 D4), adressées au lecteur par un autre acteur (filtres de l'Inbox), dont l'échéance tombe dans la fenêtre. Une demande sans échéance ou expirée n'est pas dans le Planning (l'Inbox montre les expirées). Préfiltre SQL grossier (`expires_at` non nul, `>=` le plus tôt de la fenêtre et de `measured` moins un jour), jugement exact en Python sur des instants.
- **P6 — Coupe.** Au plus 500 éléments par liste (`LIMIT`, constante du module relue à chaque appel), `total` avant la coupe, `truncated`. Pas de paramètre `limit` : la vue n'en a pas besoin.
- **P7 — Accès, instant, échec.** `permissions.check_planning` (403 `human_only` avant toute validation et toute lecture), `no-store` par une dépendance du routeur, un `BEGIN` puis une lecture d'horloge (`nexus.planning.sections.now`), sections dans un registre `SECTIONS` relu à chaque appel. Seule `SQLAlchemyError` est attrapée : section `unknown` (`db_busy`/`db_error`), journal à mots fixes (`planning : section %s illisible (%s, %s)`), puis rollback et nouveau `BEGIN` seulement s'il reste des sections, protégé (motif A1a). Le coureur est **recopié**, pas extrait de `inbox/sections.py` : l'Inbox garde son registre, son journal et ses tests sans changement ; un module commun se fera quand une troisième vue en aura besoin.

## 2. Tests à écrire d'abord (vus rouges)

**`test_planning_access.py`** : chaque agent, chaque route `/api/planning…` : 403 `human_only` ; `days=0`, `days=63`, `days=abc`, `from=2026-13-01`, `from=20261219`, `from=2026-12-19T00:00`, `from=9999-12-31`, `from=0001-01-01`, faux secret : 403 pour un agent, 422 pour `loic`, valeur jamais recopiée ; un agent n'atteint aucune lecture ; 401 sans jeton ; `actor_mismatch` ; `no-store` sur 200, section `unknown` comprise.

**`test_planning_window.py`** : fenêtre par défaut = jour de Paris de l'horloge figée (23:30 UTC = lendemain à Paris), `days=14` ; bornes incluse/exclue ; `due_at` donné en `-05:00` normalisé ; fenêtres sur 2026-10-25, 2027-03-28 (23 h) et 2027-10-31 (25 h) : `end − start` vrai, échéance à 02:30 Paris le 2027-10-31 (les deux 02:30) dans ce jour, une seule fois chacune ; `from` futur ; `day` de chaque élément.

**`test_planning_tasks.py`** : `done`/`dropped` avec échéance passée ou dans la fenêtre : absentes ; `follow_up_at` posé par `PATCH` sur une `todo` : présent avec `status: "todo"` ; une `blocked` avec relance : présente, `status: "blocked"` ; échéance passée d'une heure : `overdue`, pas `items` ; échéance égale à `measured` : `items` ; une microseconde avant : `overdue` ; `overdue` sans borne basse (−400 jours) ; deux éléments pour une tâche aux deux dates ; ordre des instants dans l'heure repliée ; forme exacte d'un élément (clés fixes, ni objectif ni prochaine action) ; coupe à `LIMIT` (abaissée par le test) pour `items` et `overdue`.

**`test_planning_asks.py`** : échéance dans la fenêtre : présente, forme exacte ; échéance égale à `measured` : absente (expirée) ; une microseconde après : présente ; sans échéance : absente ; hors fenêtre : absente ; tranchée : absente ; adressée à `helios` seul, de `loic` à `loic`, approbation forgée hors `needs` : absentes ; faux secret dans le sujet : masqué ; ancienne expirée jamais jugée (préfiltre).

**`test_planning_sections.py`** : base vide : `ok`, listes vides, `total: 0`, `window` ; même instant pour toutes les sections (commit au milieu) ; `tasks` en échec (`db_busy`, `db_error`) : `unknown` avec sa forme, `asks` **réel** répond encore après la reprise ; reprise ratée : 200 ; pas de reprise après la dernière ; autre exception : 500 ; lecture seule (nombre d'événements, versions, curseur temps réel) ; coût constant (3 contre 30 tâches et demandes) ; le marcheur de provenance voit `/api/planning`.

## 3. Fichiers

Nouveaux : `server/src/nexus/planning/` (`__init__.py`, `api.py`, `window.py`, `items.py`, `sections.py`, `tasks.py`, `asks.py`), chacun sous 150 lignes. Tests : `server/tests/planning_support.py`, `test_planning_access.py`, `test_planning_window.py`, `test_planning_tasks.py`, `test_planning_asks.py`, `test_planning_sections.py`. Modifiés : `permissions.py` (`check_planning`), `app.py` (`include_router`), `test_provenance_contract.py` (une ligne). Docs : VIEWS §5 (paragraphe « API »), SECURITY §3 (liste « Lire … sauf », ligne de matrice, puce).

## 4. Étapes

- [x] Plan écrit.
- [x] Tests écrits, vus rouges.
- [x] `permissions.check_planning`, `planning/`, `app.py` ; tests verts.
- [x] Mutations de contrôle : `<` au lieu de `<=` pour `overdue`, fin de fenêtre incluse, filtre `done` retiré : chacune fait échouer un test.
- [x] Docs VIEWS §5, SECURITY §3.
- [x] `uv run --directory server pytest -q`, ruff, `pnpm test`, `pnpm lint`, `pnpm check:size`.

## 5. Risques et points non vérifiés

- La relance d'une tâche `blocked` est la seule que l'API rende obligatoire ; les autres sont des dates libres. Le Planning les montre toutes, avec le statut (cadrage §4.2).
- Lecture non bornée des tâches ouvertes datées et des demandes en attente datées avant la coupe, comme `/api/now` : accepté (aucun cas réel de milliers de lignes).
- Après une section en échec, la section suivante lit un autre instant de la base (plan A1a §8).
