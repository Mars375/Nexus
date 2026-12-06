# Conversations, lot 1 — PR 7 : créer une tâche depuis un message (migration `0011_task_origin_message`) — plan d'implémentation

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal :** depuis un message du fil d'une conversation, Loïc crée une tâche par la création existante, sans que rien du message ne soit recopié d'office (C12). La tâche garde une référence stable vers le message (`origin_message_ref`, posée une fois, jamais modifiable) et une clé de navigation (`origin_message_id`, `ON DELETE SET NULL`). Le panneau de la tâche affiche « Née de » avec un lien vers le message, ou la référence seule quand le message a quitté l'index. Les sauvegardes mettent `origin_message_id` à `NULL` explicitement.

**Architecture :** une migration (`0011`), deux colonnes du modèle `Task`, un module pur de références (`conversations/refs.py`, partagé par la lecture et la création), le service de création (`conversations/to_task.py`, qui appelle `tasks.service.create_task` sans le faire grossir), deux routes ajoutées au routeur des conversations (donc derrière `human_only` et `no-store`), `TaskOut` enrichi, `backup.py` qui retire le lien. Côté web : un bouton par message dans le fil, un dialogue `CreateTaskFromMessage`, une route de hash `#/conversations/nx-msg-<n>` qui résout le message, et une ligne « Née de » dans le panneau de la tâche.

**Tech Stack :** Python 3.13, SQLAlchemy 2.1.1, Alembic, FastAPI 0.141.1, pytest (`uv run --directory server pytest`) ; React + TypeScript, TanStack Query, vitest, Playwright.

**Spec :** `docs/superpowers/specs/2026-11-25-conversations-lot1-design.md` (§4.2, §6.6, §7.3, §8, §9, §10, §11, §13, §14, §16), ADR-025 dans `DECISIONS.md` (D10, D11, D12), plan de la PR 6 (`docs/superpowers/plans/2026-12-05-conversations-lot1-pr6.md`, P6, P7). Il n'y a **pas de `CONTEXT.md`** à la racine (constaté de nouveau le 2026-12-06), et `docs/adr/` n'est pas suivi : ADR-025 vit dans `DECISIONS.md`.

Légende :
- **[vérifié ici]** : lu dans le code de `master` (`adceff5`) ou dans la dépendance installée, le 2026-12-06.
- **[à vérifier]** : à prouver par l'implémenteur, en général par le test qui le porte.
- **Décisions T1 à T16 (§2)** : choisies par l'agent sous la délégation totale de Loïc du 2026-11-25 (ADR-024), avec l'option la plus restreinte et la plus réversible. Le fil principal les relit avant `implementer`.

---

## 0. Préalables

- [ ] Les PR 1 à 6 sont fusionnées sur `master` (`adceff5`, PR 6 = #227). Branche `feat/204-conversations-task-from-message` partie de `master` à jour (le §11 du cadrage disait `feat/<n>-tache-depuis-message` : le nom réel est gardé).
- [ ] Le corps de la PR porte `Closes #204` : c'est la dernière PR du lot.
- [ ] La PR touche une migration et un invariant de provenance : ce plan tient lieu de passe `architect` (AGENTS.md, « Model routing ») ; le fil principal relit T1 à T16 avant de lancer `implementer`.

## 1. Constats sur le code (2026-12-06) **[vérifié ici]**

1. `tasks/service.py` fait **397 lignes** ; `create_task(session, data, actor)` fait `Task(**data, …)` après `secrets.redact_fields(data)` et écrit une ligne d'historique `created` avec **chaque clé non vide** de `data`. Seul appelant : `POST /api/tasks` (`TaskCreate`, `extra="forbid"`). Les effets d'événements n'appellent que `update_task`.
2. `TaskCreate` et `TaskUpdate` héritent d'`InputModel` (`extra="forbid"`) : un champ `origin_message_ref` ou `origin_message_id` envoyé par `POST` ou `PATCH /api/tasks` est un **422** avant le service ; `not_updatable` (409) ne se voit qu'en appel direct de `update_task`.
3. `TaskOut` est construit par `to_out` à partir des attributs de `Task` (`hasattr(Task, f)`) : un champ ajouté au modèle et à `TaskOut` passe sans code de plus ; un champ calculé (`origin_message`) se passe à la main.
4. `Task.follows_id` (migration `0006`) est le modèle à suivre : `add_column(…, inline_references=True)`, `ForeignKey` du modèle **sans** `ondelete` (SQLAlchemy ne relit pas l'`ON DELETE` d'une référence de colonne ; `compare_metadata` signalerait une paire `remove_fk`/`add_fk`), index `ix_tasks_follows_id`, descente qui supprime l'index avant la colonne. `test_task_follows_migration.py` vérifie la clé par `PRAGMA foreign_key_list`.
5. Toutes les connexions de `nexus.db` ont `foreign_keys=ON` (`db.make_engine`) ; la copie de sauvegarde aussi (`backup._strip_conversations`). La purge (`retention.py`) supprime par `DELETE` SQL : la clé `ON DELETE SET NULL` agira seule, la suppression d'une conversation (`ON DELETE CASCADE` vers ses messages) aussi.
6. Les transactions suivent le mode hérité de `sqlite3` (aucun `BEGIN` explicite dans `db.py`) : une lecture ne tient aucun instantané, et la checklist §3 le rappelle. Un message purgé entre la lecture et l'`INSERT` de la tâche donne une `IntegrityError` (`FOREIGN KEY constraint failed`) au `flush`, pas un `SQLITE_BUSY_SNAPSHOT`.
7. Identifiants à la source, tels que l'ingestion les garantit :
   - Claude : clé de conversation = nom du fichier (`paths._CLAUDE_FILE`, UUID minuscule) ; id de message = `uuid` (`parse_claude._UUID`, UUID minuscule) ;
   - Codex : id de session = `session_meta.payload.id` (`parse_codex._UUID`) ; id de message = `str(ordinal)`, avec **`0 <= ordinal <= 2^63 - 1`** (`parse_codex`, l. 117) : `0` est admis ;
   - Hermes : id de session `[a-z0-9][a-z0-9_-]{0,127}` et non signalé par `redact` (`parse_hermes.valid_session_id`, P7) ; id de message = `str(messages.id)`, `AUTOINCREMENT`, donc au moins 1.
8. `api._external_ref` construit `claude-session:<id>` sans contrôle. Les tests d'API sèment des sessions `s1` et des messages `m0` (`conversations_api_support.seed`) : **aucune règle stricte ne les admet**. L'e2e, lui, écrit de vrais UUID (`conversations-fixture.ts`, `crypto.randomUUID()`).
9. **FastAPI 0.141.1 décode le JSON du corps avant de résoudre les dépendances** (`fastapi/routing.py`, l. 451 avant l. 481) : un corps JSON mal formé donne 422 `json_invalid` avant le 403 `human_only` (et avant le 401). Le gestionnaire d'`app.py` ne renvoie jamais la valeur reçue. Un corps JSON bien formé mais invalide passe, lui, après les dépendances : 403 d'abord.
10. Le marcheur d'accès (`test_conversations_api_access.py`) énumère les routes `/api/conversation…` de l'OpenAPI, envoie `json={}` et ne remplace que `{conv_ref}` ; il exige au moins 5 routes. Le marcheur de provenance (`test_provenance_contract.py`) visite chaque `GET /api/…` et exige une valeur pour chaque paramètre de chemin dans le dict de `seed()`.
11. Le brief d'un run est saisi au dispatch (`runs/service.py`) : `Task.origin` n'entre dans **aucun** brief automatique ; les agents lisent la tâche par l'API (ADR-023 D4).
12. Côté web : `TaskPane` n'affiche pas `origin` aujourd'hui ; `TaskPane.test.tsx` fait 548 lignes ; `useRefresh` et `tasksKey` de `tasks/queries.ts` ne sont pas exportés (à vérifier pour `tasksKey`) ; sept fichiers de test écrivent un `Task` littéral complet (`Board`, `CreateTaskDialog`, `MoveDialog`, `TaskCard`, `TaskPane`, `WorkView`, `logic`) ; `ConversationThread` ne rend rien quand l'application est verrouillée (`enabled = false`) ni quand le fil est `gone`.
13. `test_conversations_migration.py`, l. 126, affirme `head == "0010"`.

## 2. Décisions de la PR 7 (corrections et précisions du cadrage)

Toutes **choisies par l'agent sous la délégation totale de Loïc du 2026-11-25** (ADR-024). Elles sont reprises au §16 du cadrage et dans un addendum d'ADR-025 D12 (tâche 12).

- **T1 — Une règle par source, et une seule fonction pour la construire.** `conversations/refs.py` est pur et sert à la fois à `GET` (l'`external_ref` d'un message, O13 de la PR 4) et à `POST` (la référence posée sur la tâche). Formats et expressions (motif **complet**, `fullmatch`) :

  | Source | Format | Expression |
  |---|---|---|
  | `claude-code` | `claude-session:<uuid de session>/<uuid du message>` | `claude-session:(?P<session>U)/(?P<message>U)` |
  | `codex` | `codex-session:<uuid de session>/<ordinal>` | `codex-session:(?P<session>U)/(?P<message>0\|[1-9][0-9]{0,18})` |
  | `hermes` | `hermes-session:<id de session>/<messages.id>` | `hermes-session:(?P<session>[a-z0-9][a-z0-9_-]{0,127})/(?P<message>[1-9][0-9]{0,18})` |

  avec `U = [0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}`. La règle Hermes est celle du plan de la PR 6 (P7). La règle Codex admet `0`, contrairement à Hermes (§1, point 7). Longueur maximale : 88 (Claude), 88 (Codex), 163 (Hermes).
  - `message_ref(source, session_id, message_id) -> str | None` construit la chaîne, puis rend `None` si elle ne suit pas la règle de sa source **ou** si `secrets.redact(ref)[1]` n'est pas vide (même règle que P7). Une référence rendue ne change donc jamais au masquage : `origin` et `origin_message_ref` ne peuvent pas diverger.
  - `session_ref(source, session_id)` reprend `api._external_ref` tel quel (aucun changement de comportement pour les conversations).
- **T2 — Pas de CHECK en base sur `origin_message_ref`.** Colonne `String(200)`, nulle. Un CHECK SQLite ne sait pas exprimer l'expression, et le changer plus tard exigerait de reconstruire `tasks` (le mode batch supprime les lignes liées en cascade, `0006`). La règle vit dans `refs.py`, au seul chemin d'écriture (`to_task`), et la colonne n'est dans aucun modèle d'entrée.
- **T3 — `origin` reçoit la même référence à la création** (cadrage §9, pour l'affichage existant). `origin` reste modifiable par `PATCH` ; la provenance ne se lit que dans `origin_message_ref`.
- **T4 — Corps de la requête : quatre champs exactement.** `title` et `objective` (obligatoires, mêmes types que `TaskCreate` : `Title`, `Text`), `next_action` (facultatif, `str | None`) et `priority` (`low`, `normal`, `high`, `critical`, `normal` par défaut). Tout autre champ (dont `status`, `lead_agent`, `origin`, `origin_message_ref`) → 422. La tâche naît **en `backlog`**, sans agent : Loïc l'avance et l'attribue depuis le tableau. Raison : le moins de champs possible sur un écran qui montre un message privé.
- **T5 — Les deux colonnes passent par `data`.** `to_task` appelle `service.create_task(session, data | {"origin": ref, "origin_message_ref": ref, "origin_message_id": id}, actor)` : une seule écriture, aucun `UPDATE` ni saut de `version` après le `flush`, et `service.py` ne grossit pas. Conséquence acceptée : la ligne d'historique `created`, lisible par les agents, porte `origin`, `origin_message_ref` et `origin_message_id` ; elle ne porte aucun texte du message. `redact_fields` passe sur la référence sans la changer (T1).
- **T6 — Erreurs.**

  | Cas | Statut | Corps (`detail`) |
  |---|---|---|
  | sans jeton | 401 | `auth_required` (existant) |
  | agent, corps JSON bien formé (même `{}` ou invalide) | 403 | `human_only` (dépendance du routeur, avant toute lecture) |
  | corps JSON mal formé (tout acteur) | 422 | `json_invalid` (FastAPI, §1 point 9 ; aucune lecture, rien de recopié) |
  | champ inconnu, `title` ou `objective` absent ou blanc, `priority` hors liste | 422 | erreurs françaises existantes |
  | poignée hors `nx-msg-[0-9]{1,12}`, message absent ou purgé, source sans réglage (O3), message purgé entre la lecture et l'écriture | 404 | `{"code": "not_found", "message": "message introuvable"}` (un seul corps, rien de recopié) |
  | référence refusée par T1 | 409 | `{"code": "message_ref_invalid", "message": "ce message n'a pas de référence stable : tâche non créée"}` |
  | `title` ou `objective` réduit à un secret masqué | 409 | `title_required`, `objective_required` (existants, `rules.check_identity`) |
  | index occupé | 503 | `index_busy`, `Retry-After: 1` (`index_errors`) |
  | autre erreur de base | 500 | `index_error` (`index_errors`, journal à mots fixes) |

- **T7 — Pas d'idempotence côté serveur** (cadrage §9) : deux envois donnent deux tâches, comme deux créations au tableau. Garde côté interface : bouton désactivé et champs figés pendant l'envoi, une seule requête par soumission, **aucune relance automatique** de la mutation. Une réponse perdue (délai, réseau) ne relance rien : le dialogue garde le brouillon et dit « la tâche a peut-être été créée : vérifie le tableau avant de renvoyer ». Écartés : un en-tête `Idempotency-Key` (une table ou un cache de plus pour un seul utilisateur local) et une contrainte d'unicité (le cadrage veut plusieurs tâches possibles par message).
- **T8 — Message purgé pendant la création.** Lecture du message puis `INSERT` dans la même requête ; si la purge passe entre les deux, la clé étrangère lève une `IntegrityError` au `flush` (§1 point 6). La route l'attrape **avant** `index_errors` (qui en ferait un 500), annule la transaction et rend le même 404 que pour un message absent. Toute autre `IntegrityError` est relancée telle quelle (`tasks.api.commit` garde sa traduction `main_operation_taken`, sans objet ici : la tâche naît en `backlog`).
- **T9 — Une route de lecture de plus, pour « Née de » : `GET /api/conversations/messages/{nx-msg-n}`.** Le lien du panneau de la tâche a besoin de la poignée de la conversation et d'un curseur `m1` ; `TaskOut` est servi aux agents, qui ne doivent rien apprendre des poignées d'index (C10). La route est derrière `human_only` et rend `MessagePlaceOut` : `message` (`nx-msg-n`), `conversation` (`nx-conv-m`), `thread_cursor` (`(at, id - 1)`, comme la recherche, valable en `after` seulement), `external_ref` (T1, ou `null`), `source`, `measured_at` (ceux de la conversation). **Aucun corps de message.** Mêmes 404 que T6. C'est une extension du tableau du §8 du cadrage.
- **T10 — `TaskOut` gagne `origin_message_ref` et `origin_message`** (`nx-msg-<n>` ou `null`), pour tous les acteurs : la référence est déjà dans `origin`, et la poignée seule ne donne rien à un agent (toute route de conversation lui rend 403). Aucune jointure par tâche : `TaskOut` ne porte pas la poignée de la conversation.
- **T11 — Après une purge, aucune reliaison.** `origin_message_id` passe à `NULL` et y reste, même si la session est relue et le message ingéré de nouveau sous une autre poignée. « Née de » montre alors la référence seule. Relier par la référence demanderait une recherche par `(source, session, message)` : reporté (limite connue, suivie en issue).
- **T12 — `MessageOut.external_ref: str | None`** (O13 de la PR 4), calculé par `refs.message_ref` ; `null` quand T1 refuse. Pas sur `SearchHitOut` : un résultat mène au fil, où le bouton vit.
- **T13 — Le bouton vit sur chaque message du fil**, pas dans les résultats de recherche. Il est désactivé, avec la raison en `title` et en texte d'aide, quand `external_ref` est `null`.
- **T14 — Le dialogue ne pré-remplit rien** (C12) : titre, objectif et prochaine action vides, priorité `normal`. Il montre le message à côté du formulaire (auteur, date, `external_ref`, corps en texte brut, défilant, `Highlighted marks={false}`) et dit : « Rien du message n'est recopié : les agents lisent les tâches. Recopie toi-même ce que tu veux partager. » Un brouillon par message, gardé tant que le fil reste ouvert ; il disparaît, avec le dialogue et le corps affiché, au verrouillage (`enabled = false`) et quand le fil part (`gone`).
- **T15 — Sauvegarde : `UPDATE tasks SET origin_message_id = NULL` explicite, avant les `DELETE`,** seulement si `PRAGMA table_info(tasks)` montre la colonne (copie d'une base à `0010`, faite avant la migration). Avec `foreign_keys=ON`, le `DELETE` le ferait déjà ; l'`UPDATE` explicite rend le retrait indépendant de ce réglage (§7.3).
- **T16 — Lien « Née de » par une route de hash** `#/conversations/nx-msg-<n>` : un vrai lien (clavier, nouvel onglet), résolu par la vue Conversations par T9, puis remplacé (`location.replace`, sans entrée d'historique de plus) par `#/conversations/<nx-conv>?depuis=<thread_cursor>&msg=<nx-msg>` ; le fil s'ouvre sur le message surligné (mécanique de la PR 5). Un 404 montre « Message introuvable » avec les causes possibles (`goneText`).

## 3. Fichiers

| Fichier | Action | Lignes prévues |
|---|---|---|
| `server/src/nexus/migrations/versions/0011_task_origin_message.py` | nouveau (§4) | ~45 |
| `server/src/nexus/models.py` | `Task.origin_message_id`, `Task.origin_message_ref` | 275 → ~283 |
| `server/src/nexus/conversations/refs.py` | nouveau : règles, `session_ref`, `message_ref`, `is_message_ref` (pur) | ~75 |
| `server/src/nexus/conversations/to_task.py` | nouveau : `MessageTaskIn`, `MessageGone`, `create_from_message` | ~90 |
| `server/src/nexus/conversations/queries.py` | `parse_message_ref`, `locate_message` | 159 → ~185 |
| `server/src/nexus/conversations/api.py` | `MessageOut.external_ref`, `MessagePlaceOut`, deux routes, `_external_ref` → `refs.session_ref` | 288 → ~355 |
| `server/src/nexus/tasks/api.py` | `TaskOut.origin_message_ref`, `TaskOut.origin_message`, `to_out` | 338 → ~343 |
| `server/src/nexus/backup.py` | `UPDATE` de T15 | 148 → ~165 |
| `server/src/nexus/tasks/service.py` | **inchangé** (397) | — |
| `server/tests/test_task_origin_message_migration.py` | nouveau | ~180 |
| `server/tests/test_conversations_refs.py` | nouveau | ~140 |
| `server/tests/test_conversations_to_task.py` | nouveau : contrat de la route POST | ~420 |
| `server/tests/test_conversations_message_place.py` | nouveau : route GET de T9, `external_ref` des messages | ~160 |
| `server/tests/test_conversations_to_task_purge.py` | nouveau : purge, absence, source désactivée, base Hermes remplacée, cascade | ~220 |
| `server/tests/test_task_origin_fields.py` | nouveau : `POST`/`PATCH /api/tasks` refusent les champs, `TaskOut` | ~110 |
| `server/tests/test_conversations_backup.py` | T15 et copie à `0010` | 255 → ~320 |
| `server/tests/conversations_api_support.py` | `seed(…, ids=…)`, `uuid_of(n)` | 91 → ~100 |
| `server/tests/test_conversations_api_access.py` | `fill` remplace aussi `{msg_ref}`, `ROUTES` + la route GET, au moins 7 routes | ~140 → ~150 |
| `server/tests/test_provenance_contract.py` | `seed()` rend `msg_ref` | +4 |
| `server/tests/test_conversations_migration.py` | l. 126 : `"0010"` → `"0011"` (changé par construction) | ± 0 |
| `web/src/api.ts` | `Task.origin_message_ref`, `Task.origin_message` | 360 → ~364 |
| `web/src/conversations/conversationsApi.ts` | `Message.external_ref`, `MessagePlace`, `MessageTaskDraft`, `locate`, `createTask` | 123 → ~150 |
| `web/src/conversations/queries.ts` | `useMessagePlace`, `useCreateTaskFromMessage` | 76 → ~115 |
| `web/src/conversations/CreateTaskFromMessage.tsx` | nouveau : dialogue (T14) | ~170 |
| `web/src/conversations/MessageItem.tsx` | bouton « Créer une tâche » (T13) | 46 → ~65 |
| `web/src/conversations/ConversationThread.tsx` | cible du dialogue, brouillons par message | 178 → ~195 |
| `web/src/conversations/route.ts` | `message` dans `ConversationsRoute`, `messageHash` | 38 → ~52 |
| `web/src/conversations/MessageLocator.tsx` | nouveau : résolution de T16 | ~65 |
| `web/src/conversations/ConversationsView.tsx` | rend `MessageLocator` quand la route nomme un message | 181 → ~190 |
| `web/src/conversations/testSupport.ts` | `external_ref` des messages construits | +2 |
| `web/src/tasks/TaskPaneOrigin.tsx` | nouveau : ligne « Née de » | ~45 |
| `web/src/tasks/TaskPane.tsx` | rend `OriginLine` | 117 → ~119 |
| `web/src/tasks/queries.ts` | exporte `useRefresh` | ± 0 |
| `web/src/conversations/CreateTaskFromMessage.test.tsx` | nouveau | ~260 |
| `web/src/conversations/MessageLocator.test.tsx` | nouveau | ~100 |
| `web/src/tasks/TaskPaneOrigin.test.tsx` | nouveau (`TaskPane.test.tsx` est à 548 lignes) | ~90 |
| `web/src/conversations/ConversationThread.test.tsx` | bouton par message, dialogue retiré au verrouillage et au `gone` | 326 → ~380 |
| `web/src/conversations/route.test.ts` | route d'un message | 49 → ~70 |
| sept tests web au `Task` littéral | `origin_message_ref: null, origin_message: null` | +1 chacun |
| `web/e2e/conversations-task.spec.ts` | nouveau : du message à la tâche et retour | ~120 |
| Docs | DATA-MODEL §2.4 et §2.8, SECURITY §3, VIEWS §3, cadrage §4.2, §8, §9, §10, §13, §16, addendum d'ADR-025 D12 | — |

Aucun fichier ne dépasse 400 lignes (600 pour un test) ; aucun fichier de `file-size-baseline.json` n'est touché (seul `demo_agent.py` y figure).

## 4. Migration `0011_task_origin_message` (exacte)

```python
"""tâche née d'un message : colonnes tasks.origin_message_id et tasks.origin_message_ref (ADR-025 D12, PR 7)

Revision ID: 0011
Revises: 0010
Create Date: 2026-12-06
"""

import sqlalchemy as sa
from alembic import op

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Native ALTER TABLE ... ADD COLUMN, deliberately not batch mode (same method as 0006): batch
    # copies `tasks` and drops the old table, which with foreign keys on deletes the rows of
    # task_dependencies, task_comments and task_history (ON DELETE CASCADE). `inline_references`
    # is required for a foreign key on an added SQLite column. Every existing row gets NULL: no
    # past task came from an indexed message. The model declares the key without `ondelete`
    # (see models.Task.follows_id).
    op.add_column(
        "tasks",
        sa.Column(
            "origin_message_id",
            sa.Integer(),
            sa.ForeignKey("conversation_messages.id", ondelete="SET NULL"),
        ),
        inline_references=True,
    )
    op.create_index("ix_tasks_origin_message_id", "tasks", ["origin_message_id"])
    # The stable reference (`claude-session:<s>/<m>`…), set once by conversations.to_task and
    # checked there against a per-source pattern; no CHECK: SQLite cannot express it and changing
    # one later would need a table rebuild.
    op.add_column("tasks", sa.Column("origin_message_ref", sa.String(200)))


def downgrade() -> None:
    # The index before its column: SQLite refuses to drop an indexed column. The links are lost;
    # `origin` keeps the same reference (set at creation), tasks and their history are untouched.
    op.drop_column("tasks", "origin_message_ref")
    op.drop_index("ix_tasks_origin_message_id", table_name="tasks")
    op.drop_column("tasks", "origin_message_id")
```

Modèle (`nexus/models.py`, après `follows_id`) :

```python
    # Task born from an indexed message (ADR-025 D12). ON DELETE SET NULL is set in the database
    # by migration 0011 (inline REFERENCES), not declared here, as for follows_id.
    origin_message_id: Mapped[int | None] = mapped_column(
        ForeignKey("conversation_messages.id"), index=True
    )
    # Stable reference, set once by conversations.to_task; never in UPDATABLE (spec §4.2).
    origin_message_ref: Mapped[str | None] = mapped_column(String(200))
```

`ForeignKey` par nom de table : `nexus/models.py` importe déjà `nexus.conversations.models` pour que `Base.metadata` les voie **[à vérifier : l'ordre d'import, sinon `NoReferencedTableError` à la première requête]**.

## 5. Contrat de l'API

### 5.1 `POST /api/conversations/messages/{msg_ref}/tasks`

Déclarée sur le routeur des conversations (`Authenticated`, `human_actor`, `no_store`). Le paramètre `actor: Annotated[str, Depends(human_actor)]` reprend l'acteur (FastAPI met la dépendance en cache).

Requête (`to_task.MessageTaskIn`, `InputModel`) :

```json
{"title": "Relancer le correctif", "objective": "Le correctif est fusionné", "next_action": null, "priority": "normal"}
```

Réponse : **201**, `TaskOut` (`source = "nexus.db"`, `measured_at`), avec `status = "backlog"`, `origin = origin_message_ref = "<référence>"`, `origin_message = "nx-msg-<n>"`, `created_by = "loic"`, et `Cache-Control: no-store`.

Déroulé (`api.py`) :

```python
@router.post("/conversations/messages/{msg_ref}/tasks", status_code=201)
def create_task_from_message(msg_ref: str, body: to_task.MessageTaskIn, request: Request,
                             session: SessionDep, actor: HumanDep) -> TaskOut:
    message_id = queries.parse_message_ref(msg_ref)
    if message_id is None:
        raise HTTPException(404, _MESSAGE_NOT_FOUND)
    with index_errors("to_task"):
        try:
            task = to_task.create_from_message(session, message_id, body, actor,
                                               visible=_visible(request))
            tasks_api.commit(session)
        except to_task.MessageGone:
            raise HTTPException(404, _MESSAGE_NOT_FOUND) from None
        except IntegrityError as exc:
            session.rollback()
            if "FOREIGN KEY" not in str(exc.orig):
                raise
            raise HTTPException(404, _MESSAGE_NOT_FOUND) from None  # purged meanwhile (T8)
        return tasks_api.to_out(session, task)
```

`to_task.create_from_message` :
1. `queries.locate_message(session, message_id, visible)` → `(message, conversation)` ou `None` (`MessageGone`). La requête joint la conversation et filtre `Conversation.source IN visible` (O3) ; `visible` vide → `None` sans requête.
2. `ref = refs.message_ref(conversation.source, conversation.external_id, message.external_id)` ; `None` → `RuleViolation("message_ref_invalid", …)` (409).
3. `service.create_task(session, body.model_dump() | {"origin": ref, "origin_message_ref": ref, "origin_message_id": message.id}, actor)`.

Rien du corps, du titre de la conversation ni de son dossier n'entre dans `data`.

### 5.2 `GET /api/conversations/messages/{msg_ref}` (T9)

Déclarée **avant** `/conversations/{conv_ref}` et `/conversations/{conv_ref}/messages` (comme `search`) : `/api/conversations/messages/messages` correspond aux deux gabarits ; les deux donnent le même 404, mais l'ordre reste déterministe.

```json
{"message": "nx-msg-12", "conversation": "nx-conv-3",
 "thread_cursor": "m1.2026-12-05T09:00:00+00:00.11",
 "external_ref": "claude-session:…/…", "source": "claude-code",
 "measured_at": "2026-12-05T09:01:00+00:00"}
```

Erreurs : 401, 403 `human_only`, 404 `not_found` « message introuvable » (poignée mal formée, absente, purgée, source cachée), 503/500 par `index_errors`.

### 5.3 Champs ajoutés

- `MessageOut.external_ref: str | None` (T12).
- `TaskOut.origin_message_ref: str | None`, `TaskOut.origin_message: str | None` (T10).
- `queries.parse_message_ref(raw) -> int | None` : `nx-msg-(?P<id>[0-9]{1,12})` en `fullmatch`, chiffres ASCII.

## 6. Sauvegarde (`backup.py`, T15)

Dans `_strip_conversations`, après les `PRAGMA` et le relevé des tables :

```python
columns = {row[1] for row in conn.execute("PRAGMA table_info(tasks)")}
if "origin_message_id" in columns:  # absent from a copy made before 0011 (spec §7.3)
    conn.execute("UPDATE tasks SET origin_message_id = NULL WHERE origin_message_id IS NOT NULL")
```

placé **avant** la boucle des `DELETE`, et avant le retour anticipé « plus ancienne que `0010` » (une base sans les tables n'a pas la colonne : sans effet). `origin_message_ref` et `origin` restent. Le commentaire de tête de `_STRIP_STATEMENTS` le dit.

## 7. Interface web

- **Bouton** (`MessageItem`) : `Button variant="ghost"` « Créer une tâche » à droite de l'en-tête, `aria-label="Créer une tâche depuis ce message (<auteur>, <date>)"`. Désactivé si `message.external_ref === null`, avec `title` et texte d'aide « Message sans référence stable : aucune tâche possible ». Le prop `onCreateTask` est facultatif : sans lui, pas de bouton.
- **Dialogue** (`CreateTaskFromMessage`, monté par `ConversationThread` dans sa branche principale seulement, donc retiré au verrouillage et au `gone`) :
  - titre « Tâche depuis un message » ; à gauche (une colonne sous 800 px), le message : auteur, date, `external_ref` en `font-data`, corps en `whitespace-pre-wrap` dans une zone de 12 rem au plus qui défile ;
  - l'avertissement de T14 ;
  - champs : Titre (`maxLength=200`, `autoFocus`), Objectif, Prochaine action (facultatif), Priorité ; vides au départ, priorité `normal` ;
  - « Créer la tâche » activé quand titre et objectif ne sont pas blancs ; pendant l'envoi : champs en lecture seule, bouton désactivé, `role="status"` « Envoi en cours… », et `submit` ignoré si une requête est en cours ;
  - succès : toast « Tâche créée : <titre> » avec l'action « Ouvrir » (`#/travail/nx-task-<n>`), brouillon de ce message effacé, dialogue fermé, requêtes des tâches invalidées (`useRefresh` exporté) ;
  - 404 : message dans le dialogue « Ce message n'est plus dans l'index (purgé, ou source désactivée) : la tâche n'a pas été créée. », brouillon gardé ;
  - 409, 422 : le message du serveur, brouillon gardé ;
  - pas de réponse (délai, réseau) : T7, brouillon gardé.
- **Hook** `useCreateTaskFromMessage()` (`conversations/queries.ts`) : `useMutation` sans `retry`, `networkMode: 'always'`.
- **« Née de »** (`TaskPaneOrigin.tsx`, rendu par `TaskPane` sous `FollowsLine`) : seulement si `task.origin_message_ref` ; lien `<a href="#/conversations/nx-msg-<n>">Née de <ref></a>` si `origin_message`, sinon le texte « Née de <ref> — message parti de l'index ».
- **Résolution** (`MessageLocator.tsx`) : `useMessagePlace(msg, enabled)` (mêmes `retry` que les autres requêtes de conversations, clé sous `conversationsKey`, donc retirée au verrouillage) ; succès → `window.location.replace(conversationHash(conversation, { after: thread_cursor, msg }))` ; 404 → « Message introuvable » + `goneText(retentionDays)` + lien vers la liste ; autre erreur → `explain(error)` et « Réessayer ».

## 8. Cas limites (tests d'abord)

Migration :
1. Base `0010` peuplée (une tâche, une conversation, un message) → `0011` : lignes intactes, deux colonnes nulles, `VARCHAR(200)` nullable, index `ix_tasks_origin_message_id` présent.
2. `PRAGMA foreign_key_list(tasks)` : la ligne de `origin_message_id` vise `conversation_messages`, `on_delete = SET NULL` ; un id inexistant est refusé (`IntegrityError`, `foreign_keys=ON`).
3. Supprimer le message met `origin_message_id` à `NULL` et garde `origin_message_ref` ; supprimer la **conversation** (cascade vers ses messages) aussi.
4. `schema_diff` vide à `head`, et dans les cinq tests de migration existants et celui de `0010` (aucun changement attendu : ils montent déjà à `head`).
5. Descente vers `0010` : colonnes et index partis, `origin` gardé, tables des conversations intactes, `PRAGMA foreign_key_check` vide ; remontée sans perte.
6. Une base vide migre jusqu'à `head`.

Références (pures) :
7. Pour chaque source : la forme réelle passe ; majuscules, UUID tronqué, séparateur `#`, préfixe d'une autre source, espace, `/` en trop, id vide refusés. Codex : `0` admis, `01` refusé ; Hermes : `0` et `01` refusés.
8. `redact` laisse intactes 1 000 références Claude et 1 000 Codex tirées par un `random.Random` à graine fixe, et `hermes-session:20261105_143022_a1b2c3/48213` (valeurs inventées).
9. Une session Hermes signalée par `redact` (`"ghp_" + "a" * 36`, construit à l'exécution) → `message_ref` rend `None`.

Création (route POST) :
10. Loïc crée depuis un message Claude, Codex (ordinal 0) et Hermes (réglage `conv_hermes_db` posé) : 201, `backlog`, `origin == origin_message_ref ==` la référence, `origin_message == "nx-msg-<n>"`, `no-store`.
11. Aucun texte du message ni de la conversation n'est copié : un marqueur unique semé dans le corps, le titre et le dossier n'apparaît ni dans `GET /api/tasks/<ref>` ni dans son historique.
12. Champ inconnu (`status`, `lead_agent`, `origin`, `origin_message_ref`, `origin_message_id`) → 422 ; `title` ou `objective` absent ou blanc → 422 ; réduit à un secret → 409 `title_required` / `objective_required` ; secret dans le titre → masqué, ligne `secret_redacted`.
13. Poignée `nx-msg-x`, `nx-msg-` + 13 chiffres, `nx-msg-²`, `nx-msg-999999`, message purgé, source sans réglage (`without_roots`) → 404, même corps, la poignée jamais recopiée.
14. Messages semés `s1`/`m0` (forme non réelle) → 409 `message_ref_invalid`, aucune tâche écrite.
15. Deux envois identiques → deux tâches (T7) ; les deux pointent le même message.
16. Course de T8 : `locate_message` remplacé par une enveloppe qui supprime le message par une autre connexion avant de rendre → 404, aucune tâche, aucune ligne d'historique.
17. `IntegrityError` autre (injectée) → pas un 404 (`index_error`, 500).
18. Base occupée (`OperationalError` « database is locked » injectée au `commit`) → 503 `index_busy`, `Retry-After: 1`.
19. Agent (chaque agent de `actors.AGENTS`) avec `{}`, avec un corps invalide et avec une poignée inexistante → 403 `human_only`, `locate_message` jamais appelé ; corps JSON mal formé → 422 `json_invalid`, aucune lecture (§1 point 9, test qui fixe ce comportement).
20. Sans jeton → 401 ; jeton révoqué → 401.
21. Aucun événement WebSocket propre aux conversations : `live.changes_since` ne montre que la ligne d'historique de la tâche (référence et type), jamais un texte.

Lecture (route GET, T9, T12) :
22. Loïc lit la place d'un message : poignées, `thread_cursor` qui, passé en `after` à `/conversations/<c>/messages`, ouvre la page sur ce message ; aucun champ `body`.
23. 404 identiques au cas 13 ; agent → 403 avant lecture ; `/api/conversations/messages/messages` → 404.
24. `MessageOut.external_ref` : la référence pour des ids réels, `null` pour `s1`/`m0`.
25. Marcheur de provenance : la route GET a `source` et `measured_at` ; marcheur d'accès : `{msg_ref}` rempli, au moins 7 routes, toutes à 403 pour chaque agent.

Champs de la tâche :
26. `PATCH /api/tasks/<ref>` avec `origin_message_ref` ou `origin_message_id` → 422 ; `service.update_task` direct avec `origin_message_ref` → `RuleViolation("not_updatable")` ; `PATCH` d'`origin` change `origin`, pas `origin_message_ref`.
27. `POST /api/tasks` avec `origin_message_ref` → 422.
28. Un agent lit la tâche : `origin_message_ref` et `origin_message` présents, aucune poignée `nx-conv`.

Purge et sauvegarde :
29. Rétention par l'âge, absence de 24 h et source désactivée : `origin_message_id` à `NULL`, `origin_message_ref` gardé, `GET /api/tasks/<ref>` rend `origin_message: null`. Idem après une base Hermes remplacée (`retention.drop_source`, P11).
30. Message purgé puis relu (nouvelle poignée) : la tâche garde `origin_message: null` (T11).
31. Sauvegarde : la copie a `origin_message_id` nul et la référence intacte. L'`UPDATE` est émis **avant** le premier `DELETE` (instructions tracées par `set_trace_callback` sur la connexion de `_open_copy`).
32. Sauvegarde d'une copie à `0010` (sans la colonne) : réussit, sans `UPDATE` ; copie à `0009` : test existant inchangé.

Web :
33. Le dialogue montre le corps en texte (un `<b>` reste du texte), champs vides, priorité `normal` ; bouton désactivé tant que titre ou objectif est blanc.
34. Envoi : seuls `title`, `objective`, `next_action` (`null` si vide) et `priority` partent vers `/api/conversations/messages/nx-msg-7/tasks` ; deux `Enter` rapides → une seule requête ; champs figés pendant l'envoi.
35. Succès : toast avec « Ouvrir », dialogue fermé, brouillon effacé, tâches rechargées ; 404, 409 et réseau : brouillon gardé et message affiché (T7).
36. Brouillons par message : ouvrir le message A, saisir, fermer, ouvrir B (vide), revenir à A (brouillon gardé).
37. Verrouillage pendant que le dialogue est ouvert : dialogue et corps retirés du DOM ; fil `gone` : idem.
38. `external_ref` `null` : bouton désactivé avec la raison.
39. Route : `#/conversations/nx-msg-12` → `message = 'nx-msg-12'`, `conversation = null` ; formes mal faites ignorées.
40. `MessageLocator` : succès → `location.replace` vers le fil ancré ; 404 → « Message introuvable » ; verrouillé → aucune requête.
41. « Née de » : lien quand `origin_message` est posé, référence seule sinon, rien quand `origin_message_ref` est nul.
42. e2e (`conversations-task.spec.ts`) : ouvrir une session de la fixture, « Créer une tâche » sur un message, vérifier le formulaire vide et le message affiché, saisir titre et objectif au clavier, créer ; ouvrir la tâche par le toast ; « Née de » montre la référence ; le lien ramène au fil, message surligné (`aria-current`). Puis la purge simulée (`page.route` sur la route GET → 404, comme O15) : « Message introuvable ».

## 9. Tâches dans l'ordre (TDD : le test d'abord, rouge, puis le code)

Chaque tâche finit par ses tests verts et un commit ; le hook n'exécute que les tests liés.

### Tâche 1 — Migration et modèle
- [ ] `tests/test_task_origin_message_migration.py` : cas 1 à 6, dans le style de `test_run_model_migration.py` et de `test_task_follows_migration.py`.
- [ ] `test_conversations_migration.py`, l. 126 : `"0011"`.
- [ ] Code : `0011_task_origin_message.py` et `models.py` (§4). Lancer les sept tests de migration.

### Tâche 2 — Références
- [ ] `tests/test_conversations_refs.py` : cas 7 à 9.
- [ ] Code : `conversations/refs.py` ; `api._external_ref` remplacé par `refs.session_ref` (tests d'API existants inchangés).

### Tâche 3 — Champs de la tâche
- [ ] `tests/test_task_origin_fields.py` : cas 26 à 28 (le cas 28 avec une tâche écrite par SQL brut tant que la route n'existe pas).
- [ ] Code : `TaskOut` et `to_out` dans `tasks/api.py`.

### Tâche 4 — Lecture : `external_ref` et place d'un message
- [ ] `conversations_api_support.seed(…, ids=…)` et `uuid_of(n)` (UUID minuscules inventés, construits à l'exécution).
- [ ] `tests/test_conversations_message_place.py` : cas 22 à 24 ; marcheurs mis à jour (cas 25).
- [ ] Code : `queries.parse_message_ref`, `queries.locate_message`, `MessageOut.external_ref`, `MessagePlaceOut`, route GET.

### Tâche 5 — Création
- [ ] `tests/test_conversations_to_task.py` : cas 10 à 21.
- [ ] Code : `conversations/to_task.py`, route POST (§5.1).

### Tâche 6 — Purge
- [ ] `tests/test_conversations_to_task_purge.py` : cas 29 et 30 (par `tick` et `retention` comme les tests de la PR 6).
- [ ] Code : rien attendu (la clé suffit) ; si un cas échoue, s'arrêter et le dire.

### Tâche 7 — Sauvegarde
- [ ] `tests/test_conversations_backup.py` : cas 31 et 32.
- [ ] Code : `backup.py` (§6).

### Tâche 8 — Types et API web
- [ ] `api.ts` (`Task`), `conversationsApi.ts`, les sept littéraux de test, `testSupport.ts` ; `pnpm --dir web exec tsc -b` vert.

### Tâche 9 — Dialogue et bouton
- [ ] `CreateTaskFromMessage.test.tsx` (cas 33 à 36, 38) et `ConversationThread.test.tsx` (bouton, cas 37).
- [ ] Code : `queries.ts` (hook), `CreateTaskFromMessage.tsx`, `MessageItem.tsx`, `ConversationThread.tsx`, export de `useRefresh`.

### Tâche 10 — « Née de » et résolution
- [ ] `route.test.ts` (cas 39), `MessageLocator.test.tsx` (cas 40), `TaskPaneOrigin.test.tsx` (cas 41).
- [ ] Code : `route.ts`, `MessageLocator.tsx`, `ConversationsView.tsx`, `TaskPaneOrigin.tsx`, `TaskPane.tsx`.

### Tâche 11 — e2e
- [ ] `web/e2e/conversations-task.spec.ts` (cas 42), sur la fixture de la PR 5. Captures des vues touchées (dialogue, « Née de »).

### Tâche 12 — Docs
- [ ] `docs/DATA-MODEL.md` §2.4 : `origin_message_ref` (référence stable, posée une fois, jamais modifiable) et `origin_message` (`origin_message_id`, `SET NULL`) ; §2.8 : `external_ref` d'un message et ses trois formats.
- [ ] `docs/SECURITY.md` §3 : création de tâche depuis un message réservée aux humains ; la tâche, elle, est lisible par tous.
- [ ] `docs/VIEWS.md` §3 : bouton, dialogue sans pré-remplissage, « Née de ».
- [ ] Cadrage : §4.2 (règles de T1, Codex `0`, pas de CHECK) ; §8 (route GET de T9, `external_ref` des messages, 422 du JSON mal formé avant le 403) ; §9 (T4 à T8, T11) ; §10 (`MessageLocator`, `TaskPaneOrigin`) ; §13 (objectif absent ou blanc = 422 de Pydantic, `objective_required` = 409 pour un objectif réduit à un secret) ; §16, entrée « Plan de la PR 7 (2026-12-06) » avec T1 à T16.
- [ ] `DECISIONS.md` : addendum d'ADR-025 D12 (2026-12-06), « choisi par l'agent sous la délégation totale de Loïc du 2026-11-25 », qui résume T1, T4, T7, T9, T11 et T15.

### Tâche 13 — Vérifications finales
- [ ] `pnpm test`, `pnpm lint`, `pnpm --dir web build`, `pnpm check:size`, Playwright.
- [ ] Le corps de la PR suit la checklist : §1 (rien de recopié du message, aucune valeur reçue renvoyée, référence stable au masquage), §2 (`extra="forbid"`, poignée stricte), §3 (course de T8, pas d'idempotence voulue), §4 (provenance posée une fois, absente de `UPDATABLE` sur tous les chemins), §5 (`source`/`measured_at` sur la route GET ; `origin` distinct de `origin_message_ref`), §6 (brouillon gardé, états de chargement et d'erreur du dialogue et du résolveur).

## 10. Écartés (une ligne chacun)

- Recopier le corps ou le titre dans `objective` ou `context` : contraire à C12 (les agents lisent les tâches).
- Mettre `origin_message_ref` dans `TaskCreate` ou `UPDATABLE` : la provenance deviendrait réécrivable par tout acteur.
- Un CHECK SQLite sur la référence : il ne sait pas exprimer la règle, et le changer exigerait de reconstruire `tasks` (T2).
- Poser les colonnes après le `flush` : un `UPDATE` et un saut de `version` de plus pour la même ligne (T5).
- Faire grossir `tasks/service.py` (397 lignes) : la logique vit dans `conversations/to_task.py`.
- `Idempotency-Key` ou contrainte d'unicité : contraire au §9 du cadrage, et sans besoin pour un seul utilisateur local (T7).
- Mettre la poignée de la conversation dans `TaskOut` : une jointure par tâche, et une poignée d'index servie aux agents (T9, T10).
- Relier une tâche à un message relu après purge : recherche par référence à concevoir à part (T11).
- Mettre le bouton dans les résultats de recherche : le fil montre le message entier, la recherche un extrait (T13).
- Lire la poignée de la conversation dans le hash « Née de » au lieu d'une route GET : la tâche ne la connaît pas.

## 11. Corrections du cadrage relevées dans le code

- **§8, « 403 avant toute validation »** : faux pour un corps JSON mal formé sur la route POST (FastAPI 0.141.1 décode le corps avant les dépendances) : 422 `json_invalid`, sans lecture ni écho. Un corps JSON bien formé, même invalide, donne bien 403.
- **§13, « objectif absent ou vide → `objective_required` »** : absent ou blanc donne le 422 de Pydantic (`Text`, `min_length=1` après `strip`) ; `objective_required` (409) ne vient que d'un objectif réduit à un secret masqué.
- **§4.2, règle Codex** : un `ordinal` vaut 0 ou plus (`parse_codex`) ; la règle Hermes (`[1-9]…`) ne se recopie pas.
- **§8, tableau des routes** : il manque la route GET qui permet le lien « Née de » sans servir de poignée aux agents (T9).
- **§9, « Le panneau de la tâche affiche « Née de » »** : le panneau n'affiche aujourd'hui ni `origin` ni provenance ; c'est une section neuve.
- **§11, nom de branche** : `feat/204-conversations-task-from-message`, pas `feat/<n>-tache-depuis-message`.
- **Tests existants** : `test_conversations_migration.py` fige la tête à `"0010"` ; les sessions semées par `conversations_api_support.seed` (`s1`, `m0`) n'ont pas une forme réelle et donnent `external_ref: null`.

## 12. Écarts d'exécution

- **`human_owner`** : `create_task` exige la colonne (`NOT NULL`) et le plan ne la nommait pas ; `to_task` la pose à l'acteur (l'humain qui crée, comme le défaut de `TaskCreate`).
- **Longueur Codex** : la plus longue référence Codex fait 70 caractères, pas 88 (§2, T1) ; le test le fixe.
- **Historique** : la ligne `created` porte `origin_message_ref` sous la forme `[null, <référence>]`, comme tout champ de l'historique.
- **Commits** : les tâches 2 à 5 partagent un commit (`conversations/api.py` porte les trois) ; 6 et 7 aussi.
- **Cas 31** : l'ordre `UPDATE` avant `DELETE` est vérifié par la connexion enregistreuse déjà utilisée par le fichier (`Recording`), pas par `set_trace_callback`.
- **Interface** : libellé « Prochaine action (facultatif) » au lieu d'un texte d'aide (le libellé seul nomme le champ) ; brouillons dans `messageDrafts.ts` (règle Fast Refresh d'oxlint) ; `Dialog` gagne une option `wide` pour les deux colonnes ; cas 33 à 38 testés à travers `ConversationThread` monté, puisque les brouillons y vivent.
- **Cas 40** : `MessageLocator` est testé sur le vrai `location.replace` de jsdom (hash final, `history.length` inchangé), sans le remplacer.
- **Place d'un message** : `useMessagePlace` n'a pas `staleTime: Infinity` et prend `gcTime: 0` : l'e2e a montré qu'une place gardée en cache survivait à la purge du message (le lien menait encore au fil).
- **Playwright** : `web/playwright.config.ts` gagne le projet `conversations-task` (dépend de `work`), absent du tableau du §3.
- **README** : aucune liste de routes ni de migrations n'y figure ; rien à changer.
- **Relecture CodeRabbit (head a142ce0)** : l'envoi, son verrou par message, ses erreurs et l'effacement du brouillon vivent dans `useMessageDrafts` (tenu par le fil), plus dans le dialogue, qui se démonte quand le fil se rouvre ; les rappels sont ceux du hook de mutation, que TanStack appelle même après ce démontage. Une réponse 5xx ajoute « la tâche a peut-être été créée » au message du serveur.
