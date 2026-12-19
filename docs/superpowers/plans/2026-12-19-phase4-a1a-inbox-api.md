# Phase 4, lot A — PR A1a : `GET /api/inbox` (section `asks`) — plan d'implémentation

**But :** livrer la lecture serveur de l'Inbox (VIEWS §4) : les questions et validations d'agents qui attendent Loïc, sur lesquelles il peut agir, dans une route réservée aux humains, découpée en sections qui portent chacune leur provenance et leur état. Cette PR est **serveur seulement** (`server/`), plus la documentation. Rien sous `web/` : la vue arrive en A1b.

**Spec :** `docs/superpowers/specs/2026-12-19-phase4-inbox-planning-design.md` §3 (règles 1, 2, 4), §4.1, §9, §11 (ligne A1a), §12 (I2, I3, I6, I18) ; ADR-028, ADR-019 (D4, D7, D9), ADR-020, ADR-025 D11 dans `DECISIONS.md`. `CONTEXT.md` est absent à la racine (vérifié le 2026-12-19). Formes lues dans le code, pas de mémoire : `server/src/nexus/now.py` (`_asks`, `snapshot`), `approvals/service.py` (`effective_status`, `options_of`, `consequence_of`), `approvals/api.py`, `events/service.py` (création d'une approbation, masquage à l'ingestion), `permissions.py`, `conversations/api.py` et `chats/http.py` (motif `human_only` + `no-store`), `db.py` (`AwareDateTime`), `tests/test_now.py`, `tests/test_provenance_contract.py`, `tests/test_chats_access.py`, `tests/test_conversations_api_access.py`, `web/src/api.ts` (`NowAsk`).

**Branche :** `feat/260-inbox-api`, depuis `master` 9cdbedb. Corps de PR `Refs #260` (l'issue couvre toute la phase). Étape `architect` exigée par I18 : ce plan.

**Règles :** tests d'abord (vus rouges), 400 lignes par fichier source et 600 par fichier de test (`pnpm check:size`), texte d'API en français, identifiants, commentaires et docstrings en anglais, aucune migration, aucune écriture dans `nexus.db` sur le chemin de lecture, aucune valeur reçue recopiée.

## 1. Décisions (choix de l'agent sous ADR-024, à reporter dans le corps de la PR)

- **A1 — Forme de la réponse : sections au premier niveau.** `GET /api/inbox` rend un objet dont **chaque clé de premier niveau est une section** (`{"asks": {...}}` en A1a ; `calendar`, puis `mail`, s'ajouteront à côté). Aucun champ `source` au premier niveau ni enveloppe `sections` : le marcheur de `test_provenance_contract.py` (`entities()`) descend alors dans chaque section et y exige `source` et `measured_at` avec fuseau, sans rien changer au test. *Écartées : une enveloppe `{"sections": {...}}` (sans `source`, elle fait échouer le marcheur) ; une liste de sections (le client devrait chercher la sienne par nom ; l'ordre d'affichage est l'affaire de la vue).*
- **A2 — Contrat commun d'une section.** Chaque section porte `source`, `measured_at`, `state` (`ok`, `disabled`, `unavailable`, `unknown`), `code` (`null` si `ok`, sinon un code fixe), `items`, `total` (nombre d'éléments avant la coupe), `truncated`. `measured_at` est présent dans **tous** les états, `unknown` compris (l'instant de la tentative). Les champs propres à une section s'ajoutent à côté : `asks` porte `expired`, `expired_total`, `expired_truncated`. Une section **absente** de la réponse veut dire « pas offerte par ce serveur » (lot pas encore livré) ; `disabled` veut dire « offerte mais pas réglée ». Ajouter une section ou un champ est additif : le client lit les clés qu'il connaît et ignore les autres. Aucun changement cassant pour B et C.
- **A3 — Élément = `NowAsk` à l'identique.** Un élément de `items` ou d'`expired` a exactement les clés d'un élément `asks` de `/api/now` : `event`, `agent`, `kind`, `subject`, `task`, `at`, `received_at`, `body`, `options`, `consequence`, `approval` (`ref`, `status`, `expires_at`, `decided_by`, `decided_at`). Le dictionnaire est construit par **une seule fonction** partagée avec `now.py` (§3), pour que `AskCard` reçoive en A1b la même forme sans changement. `approval` n'est jamais `null` dans l'Inbox (les demandes sans approbation sont exclues) ; `approval.status` vaut `pending` dans `items`, `expired` dans `expired` ; `decided_by` et `decided_at` y sont toujours `null`. Les éléments ne répètent pas `source` et `measured_at` : ils prennent ceux de leur section (une section = une lecture), comme les éléments de `/api/now` prennent ceux de l'instantané. **Jamais rendus** : `payload` brut, `needs`, `version`, `request_event_id`, `actor_event_id`, `redacted`.
- **A4 — Qui figure dans `items`.** Événement `question` ou `needs_human` ; approbation présente, stockée `pending` et **effective** au sens de `approvals.service.effective_status(approval, measured)` (non expirée à `measured_at`, échéance comprise : ADR-019 D4) ; l'acteur authentifié figure dans `needs` ; l'auteur de la demande n'est pas cet acteur. Le destinataire est **l'acteur du jeton** (forcément un humain, contrôlé avant : A7), pas la constante `"loic"` : identique aujourd'hui (`HUMANS = {"loic"}`), juste si un second humain arrive. Les deux derniers filtres sont défensifs : `events.service` ne crée une approbation que si `needs ∩ HUMANS − {auteur}` est non vide ; ils se testent sur des lignes forgées.
- **A5 — `expired`.** Mêmes filtres, statut effectif `expired`, échéance dans les 7 derniers jours (`expires_at >= measured − 7 j`, bornes comprises, calcul en UTC), comme Maintenant (ADR-019 D7, `now.WINDOW`). Lecture seule (« à redemander par l'agent », ADR-019 D9). Pas de règle nouvelle : la fenêtre est celle de `now._asks`.
- **A6 — Ordre et coupe (repris du §4.1 du cadrage, pas réinventés).** `items` : échéance la plus proche d'abord, sans échéance en dernier, puis `received_at` le plus ancien, puis `approval.id` croissant. `expired` : échéance la plus récente d'abord, puis `approval.id` décroissant. Tri **en Python sur des instants** (checklist §7 : jamais sur du texte), après les filtres `needs` et auteur et le partage `pending`/`expired`, qui se font en Python ; donc **aucun `LIMIT` SQL**. Paramètre `limit` (entier, 1 à 200, 200 par défaut) appliqué à `items` et à `expired` séparément ; `total`/`expired_total` comptent avant la coupe, `truncated`/`expired_truncated` disent qu'elle a eu lieu. `limit` sert au compteur de la navigation (A1b peut lire `?limit=1` et `total`) et rend testable le refus `human_only` avant un 422. *Écartés : ordre par ancienneté seule (le cadrage a tranché pour l'échéance d'abord) ; tri SQL sur `expires_at` (comparaison de texte ; marcherait sur l'ISO UTC normalisé d'`AwareDateTime`, mais la checklist l'interdit et le tri Python est simple) ; pagination par curseur (200 demandes en attente dépassent déjà l'usage ; `truncated` le dit).*
- **A7 — Accès.** Nouvelle fonction `permissions.check_inbox(actor)` (`Forbidden("human_only", "inbox : réservée aux humains (demandes adressées à Loïc, puis mails et agenda)")`), appelée par une dépendance du routeur, comme `check_conversations` et `check_chats`. Ordre des refus : 401 (sans jeton valide) → 403 `actor_mismatch` (en-tête `X-Nexus-Actor` différent) → 403 `human_only` → 422 (`limit` invalide) → lecture. `Cache-Control: no-store` par une dépendance du routeur, sur chaque réponse réussie (une erreur construit sa propre réponse, à mots fixes). **À dire dans la PR et dans SECURITY §3 :** en lot A, ce refus n'est pas une barrière de confidentialité pour les demandes, puisque les agents les lisent toujours par `GET /api/approvals` et `GET /api/now` ; il existe pour que la règle de la route ne change jamais quand mails et agenda arriveront (I2).
- **A8 — Une section en échec n'arrête pas les autres (I3).** Un registre ordonné `SECTIONS: tuple[Section, ...]` (nom + lecteur), relu par `run_sections` **à chaque appel** (jamais capturé en argument par défaut : les tests le remplacent) ; chaque lecteur reçoit un contexte (`session`, `actor`, `measured`, `limit`) et rend sa section. Le coureur attrape **seulement** `SQLAlchemyError` (checklist §9 : suppression étroite) : section `unknown`, `code` = `conversations.passes.db_code(exc)` (`db_busy` ou `db_error`), `items: []`, une ligne de journal à mots fixes (`inbox : section %s illisible (%s, %s)` : nom de section, code, `sqlite_errorname` ou nom de type ; ni SQL, ni paramètre, ni message d'exception), puis `session.rollback()` et un nouveau `BEGIN` pour les sections suivantes. Toute autre exception est un bogue et reste un 500. Les lots B et C ajouteront les erreurs attendues de leurs lecteurs (processus, fichier) au coureur ou les traduiront eux-mêmes en `unavailable`/`unknown`. La réponse reste 200 quand une section est `unknown`.
- **A9 — Un seul instant.** Une fonction `inbox.sections.snapshot(session, actor, limit) -> dict`, appelée par la route et directement par les tests (comme `now.snapshot`), ouvre la lecture par `session.connection().exec_driver_sql("BEGIN")` (pysqlite n'ouvre aucune transaction avant un `SELECT`), lit `measured = now()` une fois, puis fait tourner les sections. Le `BEGIN` est différé : l'instantané de SQLite est fixé au **premier `SELECT`** de la transaction, pas au `BEGIN` (d'où le test 15). Toutes les sections de `nexus.db` lisent dans cette transaction ; `measured` sert au partage `pending`/`expired`, à la fenêtre de 7 jours et au `measured_at` de la section. Aucune écriture : la session se ferme sur un rollback implicite (`get_session`). L'horloge est injectée en remplaçant **`nexus.inbox.sections.now`** (le seul endroit qui la lit).
- **A10 — État vide.** 200, `state: "ok"`, `items: []`, `expired: []`, `total: 0`, `truncated: false`. Distinct de `unknown` (lecture ratée) et, plus tard, de `disabled` (VIEWS §9 : « aucune donnée » ≠ « tout va bien » ≠ `unknown`). La vue A1b dit « Rien n'attend de réponse » seulement sur `ok` et `total == 0`.

**Ce qui touche la sécurité ou la concurrence (à signaler au relecteur) :** A4 (destinataire = acteur du jeton), A7 (nouveau refus `human_only`, ordre des refus, `no-store`), A8 (suppression d'exception, rollback puis nouveau `BEGIN` sur la session de la requête), A9 (`BEGIN` explicite sur une session déjà utilisée par l'authentification : même motif que `/api/now`, éprouvé ; lecture seule, donc aucun chemin de conflit d'écriture et la règle « legacy transaction mode » de la checklist §3 ne s'applique pas).

## 2. Forme rendue (exemple inventé)

```json
{
  "asks": {
    "source": "nexus.db",
    "measured_at": "2026-12-19T10:00:00+01:00",
    "state": "ok",
    "code": null,
    "items": [
      {"event": "nx-evt-12", "agent": "mnema", "kind": "needs_human", "subject": "Publier l'épisode ?",
       "task": "nx-task-4", "at": "…", "received_at": "…", "body": null, "options": ["oui", "non"],
       "consequence": "Publie l'épisode",
       "approval": {"ref": "nx-appr-7", "status": "pending", "expires_at": "…",
                    "decided_by": null, "decided_at": null}}
    ],
    "total": 1, "truncated": false,
    "expired": [], "expired_total": 0, "expired_truncated": false
  }
}
```

Section `unknown` : mêmes clés, `state: "unknown"`, `code: "db_busy"`, listes vides, totaux à 0.

## 3. Réutilisation, sans dupliquer la règle d'échéance

- **`effective_status`** (`approvals/service.py`) reste la seule règle `pending`/`expired`. L'Inbox ne l'écrit pas en SQL : la requête ne filtre que sur ce qui est stocké (`Approval.status == "pending"`, `Event.kind IN ASK_KINDS`) et sur la fenêtre grossière de Maintenant (`expires_at IS NULL OR expires_at >= cutoff`, préfiltre déjà employé par `now._asks`, qui évite de relire les vieilles expirées) ; le partage se fait en Python avec `effective_status(approval, measured)`, et la borne des 7 jours est revérifiée sur des instants.
- **Constructeur d'élément partagé** : nouveau `approvals/items.py`, `ask_item(event, approval, answer, status) -> dict`, extrait **tel quel** du corps de la boucle de `now._asks`. `now.py` l'appelle à la place de son dictionnaire en ligne ; il garde son propre appel à `effective_status` et ses noms (`nexus.now.now`, `nexus.now.effective_status`, `WINDOW`), que `test_now.py` remplace (lignes 155 à 475). `test_now.py` doit passer **sans changement** : c'est la preuve que l'extraction ne change rien. `ASK_KINDS` vient de `events.rules` (le doublon de `now.py` disparaît).
- **`service.list_approvals` n'est pas réutilisé** : il lit sa propre horloge, trie du plus récent au plus ancien, coupe avant le filtre `needs` et ne connaît pas le destinataire.
- **Fenêtre de 7 jours** : pas d'import de `nexus.now` par l'Inbox (un module de routeur n'est pas une bibliothèque) : `approvals/items.py` porte `RECENT_WINDOW = timedelta(days=7)` et `now.py` fait `WINDOW = RECENT_WINDOW` (même nom, même valeur, une seule définition).
- Masquage : tout ce qui est rendu (`subject`, `body`, `options`, `consequence`) a été masqué à l'ingestion (`events.service.publish`, `secrets.redact_fields` sur `subject`, `body`, `payload`). L'Inbox ne remasque rien et ne rend rien d'autre (A3) ; un test le prouve avec un faux secret semé.

## 4. Fichiers (seuils de 400 et 600 lignes)

Nouveaux : `server/src/nexus/inbox/__init__.py` ; `inbox/api.py` (~70 : routeur, dépendances `human_inbox_actor` et `no_store`, paramètre `limit`, appel de `sections.snapshot`) ; `inbox/sections.py` (~80 : `SectionContext`, `Section`, `SECTIONS`, `snapshot`, `run_sections`, `unknown_section`, constantes d'état) ; `inbox/asks.py` (~90 : `read_asks`, requête unique avec la demande, l'approbation et l'événement de réponse, filtres, tri, coupe) ; `approvals/items.py` (~35). Le cadrage §14 nommait `queries.py` : `asks.py` dit mieux ce qu'il lit, et `calendar`/`mail` vivront sous `google/` et `mail/`.

Modifiés : `permissions.py` (109 → ~122, `check_inbox`) ; `now.py` (201 → ~185, appel de `ask_item`) ; `app.py` (305 → ~307, `include_router` avec un commentaire « humains seulement », après `now_view.router`).

Tests : `server/tests/inbox_support.py` (aides : `ask_loic`, `set_expiry`, `set_received`, `forge_approval`, `inbox(client, **params)`, `freeze(monkeypatch, instant)` qui remplace `nexus.inbox.sections.now`) ; `test_inbox_access.py`, `test_inbox_asks.py`, `test_inbox_sections.py` ; une ligne dans `test_provenance_contract.py` (`"/api/inbox" in routes` dans `test_the_walker_sees_every_router`). Aucun fichier existant ne passe un seuil ; aucun n'est dans `file-size-baseline.json`.

Docs : SECURITY §3 (la liste « Lire (tous les `GET /api/…` sauf health, la documentation OpenAPI et les conversations) » gagne « et l'Inbox » ; une ligne de matrice « Lire l'Inbox (`GET /api/inbox`, ADR-028 I2) : ✓ ✗ ✗, 403 `human_only` avant toute validation (422) et toute lecture » ; une puce sous la matrice qui dit que ce refus ne cache pas les demandes, lisibles par `/api/approvals` et `/api/now`, et qu'il tient la règle pour mails et agenda) ; VIEWS §4 (un paragraphe « API » : route, sections, `no-store`, ordre, coupe). Pas de ROADMAP en A1a (la ligne de la phase bouge quand la vue sert, en A1b).

## 5. Tests à écrire d'abord (vus rouges avant le code)

Horloge figée par `freeze` ; demandes créées par `POST /api/events` (sujets distincts : l'anti-bruit refuse deux contenus identiques) ou, pour 201 demandes, par `events.service.publish` dans une session de test avec un `commit` **après chaque appel** (`publish` refuse une session qui porte des écritures en attente) ; échéances et réceptions posées en base comme `test_now.set_expiry` et `set_received`. Faux secrets construits à l'exécution (`"ghp_" + "A" * 36`).

**`test_inbox_access.py`**

1. Chaque agent de `actors.AGENTS`, sur chaque route `/api/inbox…` déclarée dans `app.openapi()` (une route ajoutée plus tard comprise, comme `agents_not_refused` des chats) : 403 `human_only`.
2. Agent avec `?limit=0`, `?limit=201`, `?limit=abc`, `?limit=true` : 403 `human_only`, pas 422 ; le même appel par `loic` : 422, sans recopier la valeur (une valeur secrète semée dans `limit` absente du corps).
3. Un agent n'atteint aucune lecture : `nexus.inbox.api.snapshot` et `nexus.inbox.sections.SECTIONS` remplacés par des lecteurs qui lèvent, l'agent reçoit 403.
4. Sans jeton : 401 ; `X-Nexus-Actor: helios` avec le jeton de `loic` : 403 `actor_mismatch`.
5. 200 porte `Cache-Control: no-store` ; 200 avec une section `unknown` aussi.

**`test_inbox_asks.py`**

6. Échéance égale à `measured_at` : dans `expired` avec `status: "expired"` ; une microseconde après `measured_at` : dans `items` avec `status: "pending"`. Les deux avec `measured` donné dans un autre fuseau que l'échéance (UTC contre Paris).
7. Expirée il y a exactement 7 jours : présente dans `expired` ; il y a 7 jours et une seconde : absente.
8. Demande à `helios` seul (`needs: ["helios"]`) : absente (aucune approbation) ; approbation forgée sur un événement dont `needs` ne contient pas `loic` : absente (filtre Python) ; demande de `loic` à `loic` : absente ; approbation forgée sur une demande écrite par `loic` : absente ; demande sans approbation (avant 0004, ligne supprimée) : absente ; `needs: ["loic", "helios"]` : présente.
9. Demande tranchée (`answered`, `approved`, `rejected`) avant la lecture : absente d'`items` et d'`expired`.
10. Ordre : échéance la plus proche d'abord, sans échéance en dernier, puis `received_at` le plus ancien, puis `approval.id` ; échéances égales : ordre stable par `received_at` puis id ; deux échéances à l'heure repliée d'Europe/Paris (`2026-10-25T02:15:00+01:00` après `02:30:00+02:00`) et une avec microsecondes contre la seconde ronde voisine : ordre des instants, pas du texte. `expired` : la plus récente d'abord.
11. 201 demandes en attente : 200 éléments, `total: 201`, `truncated: true`, la dernière par l'ordre absente ; 200 demandes : `truncated: false`. `?limit=1` : un élément, `total` juste, `truncated: true`. Même chose pour `expired` (`expired_total`, `expired_truncated`).
12. Forme d'un élément : ses clés sont **exactement** celles d'un élément `asks` de `/api/now` pour la même demande, et les valeurs égales (lecture des deux routes à la même horloge figée) ; ni `needs`, ni `payload`, ni `version`.
13. Faux secret semé dans `subject`, `body`, une option et `consequence` d'une demande : absent du corps de la réponse en clair, `[REDACTED]` présent.

**`test_inbox_sections.py`**

14. Base vide : 200, `asks.state == "ok"`, listes vides, `total: 0`, `code: null`, `source: "nexus.db"`, `measured_at` égal à l'horloge figée, avec fuseau.
15. Instantané : `SECTIONS` remplacé par `(premier lecteur qui fait un SELECT sur la session puis publie une nouvelle demande et tranche une demande en attente, chacune dans une autre session validée, asks réel)`, `sections.snapshot(session, "loic", 200)` appelé directement (motif de `test_the_snapshot_reads_one_state_even_if_someone_commits_midway`, dont le commit arrive après `select(Task)`) : `asks` ne voit ni la nouvelle ni la décision (la tranchée y est encore `pending`) ; la lecture suivante voit les deux changements. Sans le SELECT du premier lecteur, le test serait faux sur du code juste (l'instantané se fixe au premier SELECT).
16. Tranchée entre la liste et le geste : la référence lue dans l'Inbox, répondue ailleurs par `loic` avec le texte « A », puis `POST /api/approvals/{ref}/answer` avec le texte « B » : 409 `approval_already_decided` (route existante, aucun code neuf) ; le même texte « A » renvoyé : 200 (relecture idempotente de `_replay`) ; relue, l'Inbox ne la montre plus.
17. Section en échec : `SECTIONS` remplacé par `(asks qui lève sqlalchemy.exc.OperationalError("SELECT 1", {}, sqlite3.OperationalError("database is locked")), faux lecteur sain)` : 200, `asks.state == "unknown"`, `code == "db_busy"` (`passes._transient` cherche `locked` ou `busy` dans le texte de `orig`), `measured_at` présent, le faux lecteur `ok` avec ses données ; une ligne de journal `inbox : section asks illisible (db_busy, …)` sans SQL ni texte de l'exception (`caplog`). Même cas avec `orig` = `sqlite3.DatabaseError("file is not a database")` : `db_error`. Une `ValueError` levée par un lecteur n'est pas attrapée : avec le client des tests (`raise_server_exceptions` par défaut), `pytest.raises(ValueError)` (suppression étroite).
18. Lecture seule : après un `GET /api/inbox`, nombre d'événements, `version` et `status` de chaque approbation inchangés, et `live.current_cursor(session)` identique avant et après (le WebSocket ne rend que des changements lus en base par `changes_since` : sans écriture, rien ne peut partir).
19. Coût : nombre de requêtes SQL constant (même nombre avec 3 et 30 demandes en attente ; motif `_statements` de `test_now.py`) ; les vieilles expirées (échéance à −20 jours) ne sont pas lues (`effective_status` de `nexus.inbox.asks` enveloppé, jamais appelé pour elles, comme `test_old_expired_approvals_are_not_even_read`).
20. Provenance : `test_provenance_contract.py` parcourt `/api/inbox` sans changement de `seed()` (route sans paramètre de chemin) ; `"/api/inbox"` ajouté à `test_the_walker_sees_every_router`.

**Non-régression :** `test_now.py` passe sans aucune modification après l'extraction d'`ask_item` (§3).

## 6. Étapes (une par commit ou presque)

1. Tests 1 à 20 écrits, vus rouges (`uv run --directory server pytest tests/test_inbox_access.py tests/test_inbox_asks.py tests/test_inbox_sections.py` : `--directory` se place dans `server/` avant pytest, et PowerShell ne développe pas un glob pour une commande native).
2. `approvals/items.py` et `now.py` qui l'appelle ; `test_now.py` vert sans changement.
3. `permissions.check_inbox` ; `inbox/sections.py` ; `inbox/asks.py` ; `inbox/api.py` ; `app.py`.
4. Tests verts ; mutation de contrôle (checklist §9) : inverser la borne d'échéance (`<` au lieu de `<=` dans un `effective_status` remplacé) et retirer le filtre `needs` font chacun échouer au moins un test, puis on revient.
5. Docs SECURITY §3, VIEWS §4.

## 7. Vérifications avant de rendre la main

`pnpm test`, `pnpm lint`, `pnpm check:size` ; `git diff --name-only master...HEAD -- server/src/nexus/migrations` vide (aucune migration) ; relecture de `git diff` (aucun jeton, aucun `print`, aucun fichier d'essai) ; passage par le hook husky, sans `--no-verify`. `pnpm --dir web build` et la suite Playwright aussi : AGENTS.md les exige quand la PR touche du code, et `now.py`, lu par l'e2e de Maintenant, change (§3).

## 8. Risques et points non vérifiés

- **Lecture non bornée des demandes en attente** : la requête lit toutes les approbations `pending` d'âge quelconque (moins les expirées depuis plus de 7 jours) avant la coupe à 200, comme `/api/now` le fait déjà toutes les 60 s. Un agent qui publierait des milliers de demandes sans échéance alourdirait les deux routes. Accepté pour A1a (aucun cas réel) ; à reprendre par une issue si le test 19 ou l'usage montre un coût.
- **Rollback puis nouveau `BEGIN` après une erreur de section** : les sections de `nexus.db` lues après une section en échec ne voient plus le même instant que celles d'avant. En A1a il n'y a qu'une section de `nexus.db` ; la règle est posée pour le tri des mails (C1b).
- **`human_only` ne cache rien en lot A** (A7) : à dire tel quel dans SECURITY, pour que personne n'y lise une confidentialité qui n'existe pas.
- **Non vérifié** : le temps du test 11 (201 `publish` validés un par un) ; s'il dépasse quelques secondes, insérer les lignes `events` et `approvals` directement.
- **Vérifié** : une `question` adressée à `helios` seul est acceptée (`events/rules.py` n'exige un humain que pour `needs_human`) et ne crée pas d'approbation (`events/service.py`, `needs ∩ HUMANS − {auteur}`).
