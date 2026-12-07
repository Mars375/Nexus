# Conversations, lot 2 — PR 1 : modèle du chat natif (migration `0012_chats`) — plan d'implémentation

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal :** poser la vérité du chat natif dans `nexus.db`, sans aucune route ni aucun appel à Hermes. Livrés : deux tables (`chat_threads`, `chat_messages`), leur FTS5 `chat_fts` et ses déclencheurs, l'invariant « un seul message sortant en cours par discussion » tenu par la base, la référence stable `nx-chatmsg-<n>` dans `conversations/refs.py`, les réglages du canal (`NEXUS_CHAT_HERMES_GATEWAY`, éteint par défaut ; `NEXUS_CHAT_REPLY_MAX_MINUTES`) et la preuve que les sauvegardes **gardent** les discussions tout en restant vidées de l'index du lot 1.

**Architecture :** une migration (`0012`) qui fige sa copie des listes fermées ; un paquet `nexus/chats/` qui ne contient encore que `models.py` et `settings.py` ; un module pur `nexus/fts_tables.py` qui porte le filtre `include_object` (déplacé de `conversations/models.py`) pour les **dix** noms de tables FTS ; `nexus/models.py` enregistre les nouvelles tables sur `Base.metadata` ; `config.Settings` reçoit un seul champ `chats` ; `backup.py` ne change que de docstring. Rien n'est lu ni écrit dans les tables du chat par le serveur à la fin de cette PR.

**Tech Stack :** Python 3.13, SQLAlchemy 2.1.1, Alembic, pytest (`uv run --directory server pytest`). Aucun changement côté web.

**Spec :** `docs/superpowers/specs/2026-12-06-conversations-lot2-design.md` (§3.3 à §3.5, §4.2, §4.5, §4.8, §5.3, §6, §10 cas 10 et 11, §11 ligne PR 1, §15), ADR-027 dans `DECISIONS.md`. Il n'y a **pas de `CONTEXT.md`** à la racine (constaté de nouveau le 2026-12-07) ; ADR-025 et ADR-027 vivent dans `DECISIONS.md`.

Légende :
- **[vérifié ici]** : lu le 2026-12-07 dans l'arbre de travail de `F:\Projet\Nexus` (branche `chore/coderabbit-docs-facultatif`, qui ne diffère de `origin/master` `c0f3acd` que par `AGENTS.md`), ou dans la dépendance installée.
- **[à vérifier]** : à prouver par l'implémenteur, en général par le test qui le porte.
- **Décisions M1 à M14 (§2)** : **choisies par l'agent sous la délégation totale de Loïc du 2026-11-25** (ADR-024), avec l'option la plus restreinte et la plus réversible ; rédigées par un subagent, **confirmées par le fil principal le 2026-12-07** avant `implementer` (ADR-024 réserve la délégation au fil principal).

---

## 0. Préalables

- [ ] La PR 0 (#231, cadrage et ADR-027) est fusionnée sur `master` (`c0f3acd`). Branche `feat/230-chat-modele` partie de `master` à jour (nom du §11 du cadrage, issue #230).
- [ ] Le corps de la PR porte `Refs #230` (pas `Closes` : six PR suivent).
- [ ] La PR touche une migration et l'invariant « un message en cours par discussion » : ce plan tient lieu de passe `architect` (AGENTS.md, « Model routing ») ; le fil principal relit M1 à M14 avant de lancer `implementer` (fait : M1 à M14 confirmés par le fil principal le 2026-12-07).
- [ ] Ne pas commiter depuis un worktree (le hook husky n'y tourne pas, mémoire « Worktree skips husky hook ») : commits depuis le checkout principal, une fois fusionnée la PR ouverte sur ce checkout, ou comme le fil principal en décide.

## 1. Constats sur le code (2026-12-07) **[vérifié ici]**

1. **Le filtre FTS n'est importé par aucun des sept tests de migration.** `include_object` vit dans `conversations/models.py` (l. 43) et n'a que trois consommateurs : `migrations/env.py` (l. 5), `tests/migration_support.py` (l. 7, dans `schema_diff`) et `tests/test_conversations_models.py` (`test_include_object_hides_only_the_fts_tables`, qui appelle `conv_models.include_object` et fige `conv_models.FTS_TABLES` à cinq noms). Les sept tests passent tous par `migration_support.schema_diff`.
2. **Les sept tests montent déjà à `head` avant de comparer** : `test_runs_migration.py` l. 31, `test_run_model_migration.py` l. 42, les cinq autres par `migrate.upgrade` (qui va à `head`). Rien à changer chez eux pour la tête.
3. **`test_conversations_migration.py` changera par construction** : l. 126 fige la tête à `"0011"` ; l. 132-134 exige que l'écart **non filtré** à `head` soit exactement `models.FTS_TABLES` (cinq `remove_table`) — avec `0012`, il y en aura dix ; l. 138, 139 et 314 lisent `models.FTS_TABLES` comme les cinq noms `conversation_fts*`, ce qui reste vrai si `conversations.models.FTS_TABLES` garde ce sous-ensemble.
4. `conversations/models.py` fait 164 lignes ; `FTS_TABLE`, `FTS_TABLES`, `include_object`, `require_fts5`, `FTS_PROBE`, `NO_FTS5` y vivent. Seul `require_fts5` sert hors des tests (`app.py` l. 105, au démarrage, avant toute migration).
5. `0010_conversations.py` est le modèle à suivre : copie figée des listes fermées, sonde FTS5 **avant** toute création (le DDL SQLite n'est pas transactionnel sous Alembic), `sqlite_autoincrement=True`, `ForeignKeyConstraint(..., ondelete="CASCADE")` déclarée **aussi** dans le modèle, CHECK `length(body) BETWEEN 1 AND 16000 AND instr(body, char(0)) = 0`, FTS à contenu externe, déclencheurs en SQL brut, descente déclencheurs → FTS → index → tables (enfant avant parent).
6. La leçon de `0011` (`ForeignKey` du modèle **sans** `ondelete`) ne vaut que pour une colonne ajoutée par `add_column(..., inline_references=True)` ; avec `create_table`, `0010` déclare `ondelete` des deux côtés et `schema_diff` est vide.
7. `0008_runs.py` et `Run` montrent l'index unique partiel (`sqlite_where=sa.text(...)`, même texte dans le modèle). `compare_metadata` ne compare **ni** les CHECK **ni** la clause `WHERE` d'un index partiel : seuls des tests de comportement les tiennent.
8. `nexus/models.py` (282 lignes) enregistre l'index du lot 1 par `from nexus.conversations import models as _conversation_models  # noqa: F401` (l. 21) : les tables du chat doivent l'être de même, sinon `schema_diff` et `alembic check` les voient en `remove_table`.
9. `config.py` fait **347 lignes** ; ses nombres passent par `_Number`/`_env_number` (ASCII strict, message fixe qui nomme la variable sans recopier la valeur, #208). `config.py` importera `chats/settings.py` : celui-ci ne peut donc pas importer `config` (cycle).
10. `conftest.py` (295 lignes) efface par des fixtures `autouse` les variables que Loïc exporte pour les preuves réelles (`NEXUS_HERMES_BIN`, `NEXUS_HERMES_PROFILE`, `NEXUS_CLAUDE_BIN`, `NEXUS_CONV_*`), parce que le hook lance la suite depuis ce shell. La fixture `settings` construit `Settings(data_dir=…)`.
11. `backup._strip_conversations` nomme ses tables une à une (`_STRIP_STATEMENTS`) puis fait `VACUUM` ; il ne touche à rien d'autre. `VACUUM` garde les `rowid` d'une table à `INTEGER PRIMARY KEY` et la table `sqlite_sequence`. `retention.py` ne nomme que les tables `conversation*` (purge et `rebuild` de `conversation_fts`).
12. `conversations/refs.py` (51 lignes) a une règle par source, indexée par `source` (`message_ref(source, session_id, message_id)`), et `is_message_ref` (utilisé par les seuls tests aujourd'hui). `queries.parse_message_ref` (poignée `nx-msg-`) admet `[0-9]{1,12}`, zéro de tête compris : la règle `nx-chatmsg-` du cadrage (`[1-9][0-9]{0,11}`) est plus stricte et ne se recopie pas de là.
13. Toutes les connexions de `nexus.db` ont `foreign_keys=ON` et `secure_delete=ON` (`db.make_engine`).
14. `pyproject.toml` : `line-length = 100`. Aucun fichier touché ne figure dans `file-size-baseline.json` (seul `demo_agent.py` y est).

## 2. Décisions de la PR 1 (précisions et corrections du cadrage)

Toutes **choisies par l'agent sous la délégation totale de Loïc du 2026-11-25** (ADR-024), confirmées par le fil principal le 2026-12-07 ; reportées au cadrage (tâche 6).

- **M1 — `nexus/fts_tables.py`, pur, sans import de modèle.** Il porte `shadow_set(fts: str) -> frozenset[str]` (la table et ses quatre tables d'ombre `_data`, `_idx`, `_docsize`, `_config`, ensemble exact, jamais un préfixe), `CONVERSATION_FTS = "conversation_fts"`, `CHAT_FTS = "chat_fts"`, `FTS_TABLES = shadow_set(CONVERSATION_FTS) | shadow_set(CHAT_FTS)` (dix noms) et `include_object`. `conversations/models.py` perd `include_object` et garde `FTS_TABLE = fts_tables.CONVERSATION_FTS`, `FTS_TABLES = fts_tables.shadow_set(FTS_TABLE)` (ses cinq noms, lus par ses tests) ; `chats/models.py` expose de même `FTS_TABLES` pour `chat_fts`. `require_fts5` reste où il est (seul `app.py` l'appelle ; il couvre les deux FTS). Aucune réexportation d'`include_object` depuis `conversations/models.py` : une seule définition.
- **M2 — Les sept tests de migration ne changent pas d'import** (constat 1) : seul `migration_support.py` importe le filtre depuis `nexus.fts_tables`. `test_conversations_migration.py` change trois lignes (tête `"0012"`, écart non filtré comparé à `fts_tables.FTS_TABLES`) ; `test_conversations_models.py` appelle `fts_tables.include_object` (même test, même nom).
- **M3 — `last_message_at` non nul, posé à `created_at` à la création.** Une discussion naît sans message (`POST /api/chats` n'appelle pas Hermes) ; nulle, elle tomberait en bas d'une liste triée par `last_message_at DESC` (SQLite met les `NULL` en dernier) alors qu'elle vient d'être créée. Index `ix_chat_threads_last_message_at (last_message_at, id)`.
- **M4 — CHECK de forme par direction (`ck_chat_messages_direction_shape`)**, invariants stables qu'aucun canal futur ne change :
  - entrant : `state = 'received'`, `client_key IS NULL`, `admission_id IS NULL` ;
  - sortant : `state <> 'received'`, `client_key IS NOT NULL`, `in_reply_to IS NULL`, `truncated = 0` (un message sortant n'est jamais coupé, §3.4).
  
  Raison : un entrant ne doit jamais tenir la discussion (index partiel), un sortant sans `client_key` échapperait à la déduplication du double clic, et le corps sortant est « ce qui est envoyé ». Plus deux CHECK de longueur : `client_key` de 8 à 64 caractères, `admission_id` de 1 à 128. Leurs **motifs** (`[A-Za-z0-9_-]`, `[A-Za-z0-9_.:-]`) restent au code (PR 2, PR 3), comme la règle P7 de `hermes_session_id`.
- **M5 — Pas de CHECK** sur `channel`, `agent`, `author`, `created_by`, `state_code`, `hermes_session_id`, `hermes_profile`, `transcript_cursor`, `title` (longueur) : listes ou formes qui grandiront (un canal, un humain, un code de §4.5) ; les changer reconstruirait une table de vérité (L18). Validés par le code des PR suivantes.
- **M6 — Corps immuable, tenu par la base.** Trois déclencheurs : `chat_messages_ai` (insertion dans la FTS), `chat_messages_ad` (suppression de la FTS, cascade comprise) et `chat_messages_body_immutable` (`BEFORE UPDATE OF body … WHEN new.body IS NOT old.body`, `RAISE(ABORT, 'chat_body_immutable')`). Pas de déclencheur `AFTER UPDATE` comme `conversation_messages_au` : il réécrirait la ligne FTS à **chaque** changement d'état (quatre ou cinq par message sortant), alors que le corps ne change jamais (§5.3). Le cadrage disait « trois déclencheurs, comme `conversation_fts` » : trois, mais pas les mêmes.
- **M7 — `author` du message sortant = l'acteur du jeton** (l'humain qui envoie) : c'est le « qui » de l'audit du §5.3, qui nommait `created_by` sur le message alors que la table du §6.1 ne porte `created_by` que sur la discussion. Pas de colonne `created_by` sur `chat_messages`.
- **M8 — `at` et `created_at` tous deux non nuls.** `created_at` : l'instant d'écriture dans Nexus (audit) ; `at` : l'instant affiché et l'ordre du fil (`(thread_id, at, id)`). Pour un sortant, `at = created_at` ; le choix de `at` d'un entrant (instant de la ligne Hermes ou de son écriture) revient à la PR 3, sous la contrainte que l'ordre du fil reste celui des tours. `submitted_at`, `admitted_at`, `settled_at` nuls.
- **M9 — Index de plus** : `ix_chat_messages_thread_id_at (thread_id, at, id)` (cadrage) et `ix_chat_messages_in_reply_to (in_reply_to)` (une clé étrangère `ON DELETE SET NULL` sans index fait balayer la table à chaque suppression d'un sortant). Uniques : `uq_chat_threads_hermes_session_id`, `uq_chat_messages_thread_id_client_key`, `uq_chat_messages_thread_id_hermes_row_id` (sur les deux directions : la ligne `user` et les lignes `assistant` sont des lignes distinctes de Hermes) ; les `NULL` multiples restent permis.
- **M10 — `uq_chat_messages_one_pending`** sur `thread_id`, `WHERE direction = 'out' AND state IN ('queued', 'submitting', 'admitted', 'unknown')` : `PENDING` est une constante de `chats/models.py`, recopiée figée dans la migration ; un test compare le `sql` de `sqlite_master` au texte construit depuis la constante (constat 7).
- **M11 — Règle `nx-chatmsg-` à part dans `refs.py`.** Elle n'entre pas dans `message_ref(source, …)` (pas de session) : `chat_message_ref(message_id: int) -> str | None` (`None` pour un booléen, un entier < 1 ou de plus de 12 chiffres, ou une chaîne que `redact` changerait — même règle que T1 du lot 1), `parse_chat_message_ref(raw: str) -> int | None` (`fullmatch` de `nx-chatmsg-(?P<message>[1-9][0-9]{0,11})`, chiffres ASCII seulement), et `is_message_ref` admet aussi cette forme. `ChatMessage.ref` passe par `chat_message_ref`. La poignée `nx-msg-` n'est pas une référence stable et reste refusée par `is_message_ref`.
- **M12 — `chats/settings.py` autonome.** `ChatSettings` (dataclass figée) : `hermes_gateway: bool = False`, `reply_max_minutes: int = 30`, contrôlés dans `__post_init__` (types exacts : un `bool` n'est pas un entier, et `1` n'est pas un booléen) ; `ChatSettings.from_env(environ=os.environ)` ; messages fixes qui nomment la variable et jamais la valeur, exceptions levées `from None`. Son propre analyseur ASCII strict (`[0-9]{1,9}` en `fullmatch` après `strip`, puis bornes), sans importer `config`. `Settings` reçoit **un** champ `chats: ChatSettings = ChatSettings()` et `from_env` une ligne `chats=ChatSettings.from_env()` (347 → ~351 lignes).
  - `NEXUS_CHAT_HERMES_GATEWAY` : absent, vide ou blanc, `0` → éteint ; `1` → allumé ; toute autre valeur (`true`, `yes`, `01`, `2`, `-1`, chiffre non ASCII) → refus de démarrer, message fixe « NEXUS_CHAT_HERMES_GATEWAY : 0 ou 1 attendu ». Comme `NEXUS_CONV_HERMES_SOURCES` : une faute de frappe sur un interrupteur qui fait parler Nexus à Hermes se voit au démarrage au lieu d'éteindre le canal en silence.
  - `NEXUS_CHAT_REPLY_MAX_MINUTES` : absent, vide ou blanc → 30 (comme les réglages `NEXUS_CONV_*`, la famille la plus récente) ; entier de 1 à 240 ; sinon refus, message fixe « NEXUS_CHAT_REPLY_MAX_MINUTES : un entier de 1 à 240 est attendu ».
- **M13 — Canal allumé = interrupteur ET binaire.** `chats.settings.gateway_enabled(settings) -> bool` rend `settings.chats.hermes_gateway and settings.hermes_bin is not None`. `NEXUS_CHAT_HERMES_GATEWAY=1` sans `NEXUS_HERMES_BIN` **ne refuse pas** le démarrage : le canal reste éteint (§10 du cadrage : « sans `NEXUS_HERMES_BIN`, rien n'est enregistré »), et la PR 3 l'affichera dans l'état du canal. Raison : refuser de démarrer tout Nexus pour un canal de chat inutilisable punirait les tâches et les runs ; éteint est l'état sûr.
- **M14 — Descente destructive, comme `0008`.** `downgrade` supprime les discussions : c'est la vérité, mais une descente est un geste manuel, et la copie de démarrage (prise avant toute migration) ainsi que les sauvegardes les gardent. Une tâche qui porte `origin_message_ref = 'nx-chatmsg-<n>'` n'a pas de clé étrangère : elle survit à la descente avec sa référence.

## 3. Fichiers

| Fichier | Action | Lignes prévues |
|---|---|---|
| `server/src/nexus/fts_tables.py` | nouveau (M1) | ~40 |
| `server/src/nexus/chats/__init__.py` | nouveau : docstring seule | ~3 |
| `server/src/nexus/chats/models.py` | nouveau : `ChatThread`, `ChatMessage`, listes fermées (§5) | ~140 |
| `server/src/nexus/chats/settings.py` | nouveau : `ChatSettings`, `gateway_enabled` (M12, M13) | ~90 |
| `server/src/nexus/migrations/versions/0012_chats.py` | nouveau (§4) | ~170 |
| `server/src/nexus/migrations/env.py` | `from nexus.fts_tables import include_object` | ± 0 |
| `server/src/nexus/conversations/models.py` | filtre parti vers `fts_tables`, `FTS_TABLES` dérivé (M1) | 164 → ~152 |
| `server/src/nexus/conversations/refs.py` | `chat_message_ref`, `parse_chat_message_ref`, `is_message_ref` (M11) | 51 → ~80 |
| `server/src/nexus/models.py` | import d'enregistrement de `nexus.chats.models` | 282 → 283 |
| `server/src/nexus/config.py` | champ `chats`, une ligne dans `from_env` | 347 → ~351 |
| `server/src/nexus/backup.py` | docstrings : les discussions restent dans la copie (§3.5) ; `_STRIP_STATEMENTS` inchangé | 156 → ~160 |
| `server/tests/migration_support.py` | import depuis `nexus.fts_tables` | ± 0 |
| `server/tests/conftest.py` | fixture `autouse` `no_chat_channel_from_the_shell` | 295 → ~303 |
| `server/tests/chats_support.py` | nouveau : `add_thread`, `add_message` en SQL brut (la PR 3 y ajoutera le faux `hermes`) | ~60 |
| `server/tests/test_fts_tables.py` | nouveau | ~50 |
| `server/tests/test_chats_migration.py` | nouveau : cas 1 à 18 | ~420 |
| `server/tests/test_chats_models.py` | nouveau : cas 19 à 22 | ~100 |
| `server/tests/test_chats_settings.py` | nouveau : cas 23 à 30 | ~160 |
| `server/tests/test_chats_backup.py` | nouveau : cas 31 à 34 | ~150 |
| `server/tests/test_conversations_refs.py` | cas 35 à 38 | 108 → ~165 |
| `server/tests/test_conversations_migration.py` | l. 126 `"0012"`, l. 134 `fts_tables.FTS_TABLES` (M2) | ± 2 |
| `server/tests/test_conversations_models.py` | `fts_tables.include_object` (M2) | ± 1 |
| Docs | DATA-MODEL §2.7, §2.8, §6 ; cadrage §6.1, §10, §15 (tâche 8) | — |

Aucun fichier ne dépasse 400 lignes (600 pour un test). `test_chats_migration.py` est le plus gros : s'il dépasse 600, les cas 12 à 15 (index partiel et uniques) partent dans `test_chats_pending_index.py`.

## 4. Migration `0012_chats`

Esquisse (l'implémenteur garde la forme de `0010`) :

```python
"""chat natif : chat_threads, chat_messages, FTS5 chat_fts et ses déclencheurs (ADR-027, PR 1)

Revision ID: 0012
Revises: 0011
Create Date: 2026-12-07
"""

import sqlalchemy as sa
from alembic import op

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None

# Frozen copy of nexus.chats.models: a migration never follows later changes of the model.
DIRECTIONS = ("out", "in")
STATES = ("queued", "submitting", "admitted", "answered", "failed", "failed_after_submit",
          "unknown", "cancelled", "lost", "abandoned", "received")
PENDING = ("queued", "submitting", "admitted", "unknown")
TS = sa.String(length=40)  # AwareDateTime: ISO-8601 UTC
FTS_PROBE = "CREATE VIRTUAL TABLE temp.nexus_fts5_probe USING fts5(x)"
NO_FTS5 = "SQLite sans FTS5"
FTS = ("CREATE VIRTUAL TABLE chat_fts USING fts5(body, content='chat_messages', "
       "content_rowid='id', tokenize='unicode61 remove_diacritics 2')")
TRIGGERS = {
    "chat_messages_ai": "AFTER INSERT ON chat_messages BEGIN "
        "INSERT INTO chat_fts(rowid, body) VALUES (new.id, new.body); END",
    "chat_messages_ad": "AFTER DELETE ON chat_messages BEGIN "
        "INSERT INTO chat_fts(chat_fts, rowid, body) VALUES ('delete', old.id, old.body); END",
    # The body is what was sent (spec §5.3): never rewritten. This also keeps chat_fts in step
    # without an AFTER UPDATE trigger, which would rewrite the FTS row on every state change.
    "chat_messages_body_immutable": "BEFORE UPDATE OF body ON chat_messages "
        "WHEN new.body IS NOT old.body BEGIN SELECT RAISE(ABORT, 'chat_body_immutable'); END",
}
SHAPE = (
    "(direction = 'in' AND state = 'received' AND client_key IS NULL AND admission_id IS NULL)"
    " OR (direction = 'out' AND state <> 'received' AND client_key IS NOT NULL"
    " AND in_reply_to IS NULL AND truncated = 0)"
)
```

`upgrade()` :
1. `_require_fts5()` d'abord (copie de `0010`, même message).
2. `chat_threads` : `id` (`primary_key`), `channel` `String(32)`, `agent` `String(32)`, `title` `String(200)` nul, `created_by` `String(32)`, `created_at` `TS`, `last_message_at` `TS` (M3), `message_count` `Integer` (tous non nuls sauf mention), `hermes_session_id` `String(128)` nul, `hermes_profile` `String(64)` nul, `transcript_cursor` `String(512)` nul ; `UniqueConstraint("hermes_session_id", name="uq_chat_threads_hermes_session_id")` ; `sqlite_autoincrement=True`. Index `ix_chat_threads_last_message_at`.
3. `chat_messages` : `id`, `thread_id` (`ForeignKeyConstraint` → `chat_threads.id`, `ondelete="CASCADE"`), `direction` `String(8)`, `author` `String(32)`, `at` `TS`, `body` `Text`, `redacted` et `truncated` `Boolean`, `state` `String(24)`, `state_code` `String(32)` nul, `client_key` `String(64)` nul, `in_reply_to` `Integer` nul (`ForeignKeyConstraint` → `chat_messages.id`, `ondelete="SET NULL"`), `admission_id` `String(128)` nul, `hermes_row_id` `Integer` nul, `created_at` `TS`, `submitted_at`, `admitted_at`, `settled_at` `TS` nuls. Contraintes : `ck_chat_messages_direction`, `ck_chat_messages_state`, `ck_chat_messages_body` (texte de `0010`), `ck_chat_messages_direction_shape` (`SHAPE`), `ck_chat_messages_client_key` (`client_key IS NULL OR length(client_key) BETWEEN 8 AND 64`), `ck_chat_messages_admission_id` (`admission_id IS NULL OR length(admission_id) BETWEEN 1 AND 128`), les deux uniques de M9 ; `sqlite_autoincrement=True`. Index `ix_chat_messages_thread_id_at`, `ix_chat_messages_in_reply_to`, puis `uq_chat_messages_one_pending` (`unique=True`, `sqlite_where=sa.text(f"direction = 'out' AND state IN ({_in_list(PENDING)})")`).
4. `op.execute(FTS)`, puis chaque déclencheur.

`downgrade()` (M14) : déclencheurs, `DROP TABLE chat_fts` (ses tables d'ombre partent avec), les quatre index, `chat_messages` puis `chat_threads` (enfant avant parent : le moteur de migration a `foreign_keys=ON`). Commentaire : « the chats are lost; the start-up copy and the backups keep them; tasks keep their `nx-chatmsg-` references (no foreign key) ».

## 5. Modèles (`nexus/chats/models.py`)

- Constantes : `CHANNELS = ("hermes-gateway",)`, `DIRECTIONS`, `STATES`, `PENDING`, `FINAL = tuple(s for s in STATES if s not in PENDING)` (informatif, pour les tests), `BODY_MAX = 16000`, `TITLE_MAX = 200`, `CURSOR_MAX = 512`, `FTS_TABLE = fts_tables.CHAT_FTS`, `FTS_TABLES = fts_tables.shadow_set(FTS_TABLE)`. Docstring de tête : vérité dans `nexus.db`, **jamais** purgée, **gardée** par les sauvegardes, à l'inverse de `conversations/models.py` ; FTS créée en SQL brut par `0012`, cachée à Alembic par `fts_tables.include_object`.
- `ChatThread` (`chat_threads`) : colonnes de §4 ; `ref` → `f"nx-chat-{self.id}"`. Commentaires : `hermes_session_id` vérifié par le code (règle P7), jamais servi par l'API ; `transcript_cursor` jamais servi par l'API ; `hermes_profile` posé au premier envoi.
- `ChatMessage` (`chat_messages`) : colonnes de §4 ; `thread_id: Mapped[int] = mapped_column(ForeignKey("chat_threads.id", ondelete="CASCADE"))`, `in_reply_to: Mapped[int | None] = mapped_column(ForeignKey("chat_messages.id", ondelete="SET NULL"))` (`ondelete` **déclaré dans le modèle**, constat 6) ; `__table_args__` identiques à la migration (mêmes noms, même `sqlite_where`) ; `ref` → `refs.chat_message_ref(self.id)`. Pas de `relationship` (comme le lot 1) : la cascade est celle de la base.
- `nexus/models.py` : `from nexus.chats import models as _chat_models  # noqa: F401 — on Base.metadata`, à côté de l'import des conversations **[à vérifier : aucun cycle — `chats.models` n'importe que `nexus.db`, `nexus.fts_tables` et `nexus.conversations.refs`, qui n'importe que `nexus.secrets`]**.

## 6. Références (`conversations/refs.py`, M11)

```python
_CHAT_MESSAGE = re.compile(r"nx-chatmsg-(?P<message>[1-9][0-9]{0,11})")

def chat_message_ref(message_id: int) -> str | None: ...
def parse_chat_message_ref(raw: str) -> int | None: ...
```

La docstring de tête dit que `nx-chatmsg-<n>` est une référence **stable** (vérité, `AUTOINCREMENT`), à l'inverse de la poignée `nx-msg-<n>` ; elle tient en 23 caractères au plus, sous les 200 de `tasks.origin_message_ref`.

## 7. Réglages (`chats/settings.py`, M12, M13)

- `ChatSettings.from_env(environ: Mapping[str, str] = os.environ)` lit les deux variables ; `Settings.from_env` l'appelle une fois.
- `conftest.py` : fixture `autouse` `no_chat_channel_from_the_shell` qui efface `NEXUS_CHAT_HERMES_GATEWAY` et `NEXUS_CHAT_REPLY_MAX_MINUTES` (même raison que `no_hermes_from_the_shell` : Loïc les exportera pour la preuve réelle de la PR 3).
- Rien ne lit `gateway_enabled` en dehors des tests dans cette PR ; la PR 2 s'en sert pour `409 channel_disabled`.
- Pas de doc d'INTEGRATIONS dans cette PR : les variables n'agissent sur rien avant la PR 3, qui les documente (§11 du cadrage) ; le corps de la PR le dit.

## 8. Sauvegarde (`backup.py`)

Aucun changement de code : `_STRIP_STATEMENTS` ne nomme que l'index du lot 1. Les docstrings (module, `backup`, `_strip_conversations`) disent que les discussions du chat natif restent dans chaque copie (ADR-027, cadrage §3.5) et qu'une discussion supprimée survit dans les copies existantes jusqu'à leur rotation (`NEXUS_BACKUP_KEEP`).

## 9. Cas limites (tests d'abord)

Les marqueurs de test sont construits à l'exécution (`"zq" + uuid.uuid4().hex`) ; aucun secret n'est semé dans cette PR (le masquage est le travail du code des PR 2 et 3, et la copie garde le chat exprès).

Migration (`test_chats_migration.py`, fixture `at_0011` : une base `0011` peuplée d'une tâche avec `origin_message_ref = 'nx-chatmsg-1'`, d'un run, d'un événement, d'une conversation et d'un message indexés dans `conversation_fts`) :
1. Montée vers `head` : comptes de `tasks`, `runs`, `events`, `conversations`, `conversation_messages` inchangés, tables du chat vides, `version == head == "0012"`, `conversation_fts` passe `integrity-check`.
2. `schema_diff` vide ; l'écart non filtré est exactement dix `remove_table` aux noms de `fts_tables.FTS_TABLES`.
3. `names(…, "table", "chat_fts%") == chats.models.FTS_TABLES` (cinq noms).
4. `chat_fts` : `content='chat_messages'`, `content_rowid='id'`, `tokenize='unicode61 remove_diacritics 2'` dans son `sql` ; « Échéance réunion » se trouve par `echeance`.
5. Déclencheurs : exactement `{chat_messages_ai, chat_messages_ad, chat_messages_body_immutable}` ; une insertion est trouvée par `MATCH` ; un `UPDATE … SET body = 'autre'` lève `IntegrityError` (`RAISE(ABORT)` donne `SQLITE_CONSTRAINT` **[à vérifier]**) et laisse la FTS inchangée ; un `UPDATE … SET body = body` passe ; un changement de `state` ne touche pas la FTS (`integrity-check` vert, le marqueur se trouve toujours).
6. Suppression d'une discussion : ses messages partent (cascade), `MATCH` du marqueur vide, `integrity-check` vert, `PRAGMA foreign_key_check` vide ; les messages d'une autre discussion restent trouvables.
7. `AUTOINCREMENT` dans le `sql` des deux tables ; ids jamais réattribués : supprimer la dernière discussion et le dernier message, l'insertion suivante prend `max + 1`.
8. Une tâche qui porte `origin_message_ref = 'nx-chatmsg-<n>'` garde sa référence après la suppression de la discussion (aucune clé étrangère).
9. Listes fermées : chaque état de `STATES` passe dans sa direction (`received` en entrant, les dix autres en sortant, dans des discussions distinctes pour l'index partiel) ; `state = 'sent'` et `direction = 'both'` refusés.
10. Corps : 16 000 caractères (y compris 16 000 « é ») acceptés ; vide, 16 001 caractères et un caractère nul au milieu refusés.
11. Forme par direction (M4), un refus par clause : entrant `queued`, entrant avec `client_key`, entrant avec `admission_id`, sortant `received`, sortant sans `client_key`, sortant avec `in_reply_to`, sortant `truncated = 1` ; `client_key` de 7 et de 65 caractères refusés, de 8 et 64 acceptés ; `admission_id` vide et de 129 caractères refusés.
12. Index partiel : pour chaque état de `PENDING`, un second sortant en cours dans la même discussion lève `IntegrityError` ; un en cours plus des sortants dans chaque état final passent ; un en cours dans deux discussions passent ; les entrants ne comptent pas.
13. Passages : `unknown → abandoned` libère la discussion (un nouveau `queued` passe) ; `failed → queued` (Réessayer) est refusé tant qu'un autre sortant est en cours.
14. Le `sql` de `uq_chat_messages_one_pending` dans `sqlite_master` contient `direction = 'out'` et `state IN (<_in_list(chats.models.PENDING)>)` : la copie figée de la migration suit le modèle.
15. Uniques : même `client_key` deux fois dans une discussion refusé, dans deux discussions accepté, `NULL` multiples acceptés ; même `hermes_row_id` deux fois dans une discussion refusé, y compris entre un sortant et un entrant ; même `hermes_session_id` sur deux discussions refusé, plusieurs `NULL` acceptés.
16. Clés : `PRAGMA foreign_key_list(chat_messages)` → `thread_id` vers `chat_threads` en `CASCADE`, `in_reply_to` vers `chat_messages` en `SET NULL` ; un message d'une discussion absente est refusé ; supprimer un sortant par SQL met `in_reply_to` de sa réponse à `NULL` (`foreign_key_check` vide).
17. Descente vers `0011` (M14) : tables, FTS, déclencheurs et index `chat*` partis, comptes des autres tables inchangés, `conversation_fts` intègre, la tâche garde `nx-chatmsg-1`, `version == "0011"` ; remontée puis `schema_diff` vide.
18. Sans FTS5 (réécriture de `USING fts5(` par l'enveloppe de `make_engine`, comme `0010`), depuis `0011` : `RuntimeError("SQLite sans FTS5")`, version `0011`, aucune table `chat%`. Plus : une base vide monte jusqu'à `head` ; `command.check` ne voit aucune dérive.

Modèles (`test_chats_models.py`) :
19. `chat_threads` et `chat_messages` sont sur `Base.metadata` (après `import nexus.models`), aucune table FTS ne l'est.
20. `ChatThread(id=7).ref == "nx-chat-7"`, `ChatMessage(id=12).ref == "nx-chatmsg-12"` ; `parse_chat_message_ref` relit l'id.
21. Écriture et relecture par l'ORM sur une base migrée : instants avec fuseau relus en Europe/Paris (instant sans fuseau refusé, `AwareDateTime`), booléens, `in_reply_to` ; un sortant en cours de trop lève `IntegrityError` au `flush` par l'ORM aussi.
22. `FINAL` et `PENDING` partitionnent `STATES` ; `received` n'est pas dans `PENDING`.

Réglages (`test_chats_settings.py`) :
23. Sans variable : `ChatSettings()` et `Settings(data_dir=…).chats` → éteint, 30 ; `Settings.from_env()` aussi.
24. `NEXUS_CHAT_HERMES_GATEWAY` : `1`, ` 1 ` → allumé ; `0`, vide, blanc → éteint ; `true`, `yes`, `on`, `01`, `2`, `-1`, `1.0`, `１` (pleine chasse), `"ghp_" + "A" * 36` → `ValueError` au message fixe exact, qui ne contient pas la valeur reçue, sans `__cause__` ni `__context__` qui la porte.
25. `NEXUS_CHAT_REPLY_MAX_MINUTES` : `1`, `240`, ` 30 ` admis ; absent, vide, blanc → 30 ; `0`, `241`, `9999999999`, `1_0`, `+5`, `1e2`, `5.0`, `٣` (chiffre arabe-indien), la valeur secrète → `ValueError` au message fixe, sans la valeur.
26. Construction directe : `ChatSettings(reply_max_minutes=True)`, `(reply_max_minutes=0)`, `(reply_max_minutes=241)`, `(reply_max_minutes="30")`, `(hermes_gateway=1)`, `(hermes_gateway="1")` → `ValueError` au message fixe.
27. `gateway_enabled` : vrai seulement avec l'interrupteur **et** `hermes_bin` ; interrupteur seul → faux, sans refus de démarrer (M13) ; binaire seul → faux.
28. `Settings` reste hachable et égal à lui-même avec `chats` (dataclass figée) **[à vérifier : défaut `ChatSettings()` admis par `dataclasses`]**.
29. La fixture `autouse` efface les deux variables : un test qui les pose par `monkeypatch.setenv` ne fuit pas sur le suivant.
30. `dataclasses.replace(settings, conv_claude_root=…)` (utilisé par les tests de conversations) garde `chats` ; `replace(settings, chats=ChatSettings(hermes_gateway=True))` passe par `__post_init__`. Le reste du cas 11 du cadrage (compteur du faux `hermes` à zéro, `409 channel_disabled`) arrive avec les PR 2 et 3.

Sauvegarde (`test_chats_backup.py`, base à `head` avec deux discussions, cinq messages dont des entrants et un `unknown`, un marqueur par message, plus l'index du lot 1 rempli comme `test_conversations_backup.fill`) :
31. La copie garde `chat_threads` et `chat_messages` ligne pour ligne (`SELECT * … ORDER BY id` égal à la source) et les lignes `chat_*` de `sqlite_sequence` ; `chat_fts` trouve chaque marqueur après le `VACUUM` et passe `integrity-check` ; les trois tables de l'index du lot 1 sont vides dans la même copie.
32. Après la suppression de la dernière discussion **avant** la sauvegarde, une base restaurée depuis la copie (copiée à la place de `nexus.db`, démarrée par `create_app`) donne à la discussion et au message suivants `max + 1` des ids jamais servis : une référence `nx-chatmsg-` supprimée n'est pas réattribuée après une restauration.
33. Les sauvegardes déjà faites gardent une discussion supprimée ensuite (limite documentée du §3.5) : une copie faite avant la suppression la contient encore, celle d'après non.
34. Le `VACUUM` de la copie ne change aucun id du chat (`INTEGER PRIMARY KEY`) : compris dans le cas 31.

Références (`test_conversations_refs.py`) :
35. `chat_message_ref(1) == "nx-chatmsg-1"`, `chat_message_ref(999_999_999_999)` ; `0`, `-1`, `10**12`, `True` → `None`.
36. `parse_chat_message_ref` : `nx-chatmsg-1` → 1, 12 chiffres → l'entier ; `nx-chatmsg-0`, `-01`, 13 chiffres, `nx-chatmsg-`, espace avant ou après, `\n` final, majuscules, `nx-chatmsg-١`, `nx-chatmsg-²`, `nx-msg-1`, `nx-chat-1`, `nx-chatmsg-1/2` → `None`.
37. `is_message_ref("nx-chatmsg-5")` vrai ; `is_message_ref("nx-msg-5")` et `("nx-chat-5")` faux ; les règles des trois sources du lot 1 inchangées (tests existants verts).
38. `redact` laisse intactes 1 000 références `nx-chatmsg-` tirées par un `random.Random` à graine fixe, plus les bornes 1 et 999 999 999 999 ; la plus longue fait 23 caractères (≤ 200).

Filtre (`test_fts_tables.py`) :
39. `FTS_TABLES` vaut exactement les dix noms ; `include_object` les cache en type `table` et laisse passer `chat_threads`, `chat_messages`, `conversations`, `chat_fts_extra`, `conversation_fts_extra`, et un **index** nommé `chat_fts`. `fts_tables` n'importe aucun modèle : tenu par la relecture (ses seuls imports sont ceux de la bibliothèque standard), pas par un test.

## 10. Tâches dans l'ordre (TDD : le test d'abord, rouge, puis le code)

Chaque tâche finit par ses tests verts et un commit ; le hook n'exécute que les tests liés (le changement de `conftest.py` et la migration font lancer toute la suite serveur).

### Tâche 1 — Filtre partagé
- [ ] `tests/test_fts_tables.py` (cas 39) ; `test_conversations_models.py` appelle `fts_tables.include_object`.
- [ ] Code : `nexus/fts_tables.py` ; `conversations/models.py` (M1) ; `migrations/env.py` et `tests/migration_support.py` importent depuis `nexus.fts_tables`. Les sept tests de migration et `test_conversations_models.py` restent verts **avant** la migration `0012` (aucun nom `chat_fts*` n'existe encore en base : le filtre plus large ne cache rien de plus).

### Tâche 2 — Références
- [ ] `tests/test_conversations_refs.py` : cas 35 à 38.
- [ ] Code : `conversations/refs.py` (§6).

### Tâche 3 — Migration et modèles
- [ ] `tests/chats_support.py` ; `tests/test_chats_migration.py` (cas 1 à 18) ; `tests/test_chats_models.py` (cas 19 à 22) ; `test_conversations_migration.py` l. 126 et 134 (M2).
- [ ] Code : `chats/__init__.py`, `chats/models.py` (§5), `0012_chats.py` (§4), import d'enregistrement dans `nexus/models.py`. Lancer les sept tests de migration, `test_conversations_models.py` et `test_alembic_check_sees_no_drift_at_head`.

### Tâche 4 — Réglages
- [ ] `conftest.py` (fixture de M12) ; `tests/test_chats_settings.py` (cas 23 à 30).
- [ ] Code : `chats/settings.py`, champ `chats` et ligne de `from_env` dans `config.py`.

### Tâche 5 — Sauvegarde
- [ ] `tests/test_chats_backup.py` (cas 31 à 34) : verts **sans** changer le code (s'il faut toucher `_strip_conversations`, s'arrêter et le dire).
- [ ] Docstrings de `backup.py` (§8).

### Tâche 6 — Docs
- [ ] `docs/DATA-MODEL.md` §2.7 : **réécrire** la partie native (aujourd'hui `nx-conv-<n>` « native », `source = nexus`, `participants`, `task`) : une discussion native est une ligne de `chat_threads` (`nx-chat-<n>`, `AUTOINCREMENT`, jamais réattribuée), ses colonnes (§6.1 du cadrage et M3), `hermes_session_id` et `transcript_cursor` jamais servis par l'API ; `nx-conv-` reste aux poignées de l'index.
- [ ] §2.8 : **réécrire** la partie native (aujourd'hui `from`, `to[]`, `kind`) : `chat_messages` (`nx-chatmsg-<n>`, référence **stable**, provenance d'une tâche à partir de la PR 2), `direction`, `author` (acteur du jeton en sortant, M7), `state` et sa liste fermée, l'index partiel « un en cours par discussion », corps masqué immuable (M6), CHECK de forme (M4), FTS `chat_fts`.
- [ ] §6 : la ligne « Conversations nées dans Nexus » nomme `chat_threads`/`chat_messages`, sans purge automatique, supprimées par Loïc seulement, **gardées par les sauvegardes** (jusqu'à leur rotation pour une discussion supprimée).
- [ ] Cadrage : §6.1 (M3 à M6, M9, M10, M14 ; « sept tests » → `migration_support.py`, M2), §10 cas 10 (la PR 1 en couvre la montée, la descente, l'écart de métadonnées, la sauvegarde et la cascade vers la FTS — `MATCH` vide, `integrity-check` vert ; l'**effacement réel des octets** d'une discussion supprimée — marqueur absent du fichier après suppression, `rebuild` de `chat_fts` et point de contrôle, sous `secure_delete` — reste à la PR 2 avec `DELETE /api/chats`, car la commande `'delete'` de FTS5 laisse des segments jusqu'au `rebuild`), §15 (`fts_tables.py` importé par `env.py` et `migration_support.py`, `conftest.py` modifié) ; entrée « Plan de la PR 1 (2026-12-07) » qui liste M1 à M14 « choisis par l'agent sous la délégation totale de Loïc du 2026-11-25 ».
- [ ] Pas d'addendum d'ADR-027 : M1 à M14 précisent L18 sans le changer. Si le fil principal juge M6 (corps immuable en base) ou M12 (refus au démarrage) assez structurants, une ligne d'addendum datée du jour.

### Tâche 7 — Vérifications finales
- [ ] `pnpm test`, `pnpm lint`, `pnpm check:size` (aucun changement web : pas de build ni de Playwright à exiger, checklist §9).
- [ ] Le corps de la PR suit `docs/agents/review-checklist.md` : §1 (aucun secret semé ; messages des réglages sans la valeur reçue), §2 (listes fermées et formes tenues par la base, motifs laissés au code et nommés), §3 (l'invariant « un en cours » tenu par un index partiel, pas par un compte ; course des routes testée en PR 2), §4 (corps immuable, références jamais réattribuées, sauvegarde qui garde la vérité), §5 (sans objet : aucune route), §6 (sans objet : aucune interface). Il dit aussi que `NEXUS_CHAT_*` n'agit sur rien avant la PR 3.

## 11. Écartés (une ligne chacun)

- Réutiliser `conversations`/`conversation_messages` avec une source `nexus` : un cache purgé et retiré des sauvegardes (L1).
- Un CHECK sur `channel`, `state_code` ou les motifs de `client_key`/`admission_id` : un canal ou un code ajouté plus tard reconstruirait une table de vérité (M5).
- Un déclencheur `AFTER UPDATE` comme celui de `conversation_messages` : réécriture de la FTS à chaque changement d'état, pour un corps qui ne change jamais (M6).
- `last_message_at` nul pour une discussion vide : elle tomberait en bas de la liste juste après sa création (M3).
- Une colonne `created_by` sur `chat_messages` : `author` est déjà l'acteur du jeton (M7).
- Mettre `nx-chatmsg-` dans `message_ref(source, …)` : pas de session à nommer, et une « source » `nexus` n'existe pas dans l'index (M11).
- Importer `_Number`/`_env_number` de `config.py` dans `chats/settings.py` : cycle d'import (M12).
- Refuser de démarrer quand `NEXUS_CHAT_HERMES_GATEWAY=1` sans `NEXUS_HERMES_BIN` : le canal éteint suffit, et les tâches et runs n'ont pas à tomber (M13).
- Refuser la descente quand des discussions existent : précédent de `0008`, copie de démarrage et sauvegardes (M14).
- Réexporter `include_object` depuis `conversations/models.py` : deux définitions possibles du même filtre (M1).
- Un test de la purge du lot 1 sur les tables du chat : `retention.py` ne nomme que ses tables `conversation*` (constat 11), et le chat n'a aucune purge.

## 12. Corrections du cadrage relevées dans le code

- **§6.1 et §15, « `fts_tables.py` importé par les sept tests de migration »** : aucun des sept n'importe le filtre ; tous passent par `tests/migration_support.py` (constat 1). Ce qu'il faut changer : `migration_support.py`, `migrations/env.py`, `test_conversations_models.py`, et trois lignes de `test_conversations_migration.py` (tête et écart non filtré).
- **§6.1, « ceux qui comparent à une révision fixe montent à `head` avant la comparaison »** : déjà le cas des sept (constat 2) ; rien à faire.
- **§6.1, « trois déclencheurs, comme `conversation_fts` »** : un `AFTER UPDATE` réindexerait à chaque changement d'état ; remplacé par un déclencheur qui rend le corps immuable (M6).
- **§6.1, table `chat_threads`** : `last_message_at` non nul, posé à la création (M3) ; il manque l'index de liste (`last_message_at`, `id`).
- **§6.1, table `chat_messages`** : il manque l'index de `in_reply_to` (M9) et les CHECK de forme par direction (M4) ; `hermes_row_id` est unique avec `thread_id` sur les deux directions à la fois (M9).
- **§5.3 contre §6.1** : l'audit nomme `created_by` sur le message, la table ne l'a que sur la discussion ; `author` en tient lieu (M7).
- **§6.1, `at` et `created_at`** : le cadrage liste les deux sans dire en quoi ils diffèrent (M8).
- **§4.2, « Le canal exige `NEXUS_HERMES_BIN` »** : sans dire si l'absence refuse le démarrage ou éteint le canal ; éteint (M13). Valeurs de `NEXUS_CHAT_HERMES_GATEWAY` autres que absent, `0` et `1` non dites : refus (M12).
- **§15, fichiers modifiés** : il manque `server/src/nexus/models.py` (import d'enregistrement, constat 8) et `server/tests/conftest.py` (fixture d'effacement, constat 10).
- **DATA-MODEL §2.7 et §2.8** : la partie « native » (`nx-conv-<n>` natif, `source = nexus`, `from`, `to[]`, `kind`) ne correspond pas au schéma retenu ; la tâche 6 la réécrit au lieu d'ajouter une ligne.

## 13. Écarts d'exécution

Relevés par l'implémenteur le 2026-12-07 :

- **Vérifications préalables** : `"0011"` n'est figé que dans `test_conversations_migration.py` ; `is_message_ref` n'est appelé que par les tests (élargir la règle ne change aucune route avant la PR 2) ; aucun test ne compare un ensemble exact de tables de la base à `head` ; `include_object` n'avait que les trois consommateurs du constat 1.
- **§2, introduction** : « reportées au cadrage (tâche 8) » corrigé en « tâche 6 » (la tâche des docs).
- **`test_chats_pending_index.py` non créé** : les cas 1 à 18 tiennent dans `test_chats_migration.py` (429 lignes, sous 600) ; le découpage prévu n'était qu'en cas de dépassement.
- **`chats/models.py`** porte aussi `PENDING_WHERE` et `DIRECTION_SHAPE` (texte des clauses, construit une fois) ; le cas 14 compare aussi `PENDING_WHERE` au texte attendu. La migration garde sa copie figée.
- **Cas en plus** : `chat_message_ref` refuse aussi `False`, `1.0`, `"1"` et `None` ; `parse_chat_message_ref` refuse aussi la chaîne vide ; la construction directe de `ChatSettings` refuse aussi `reply_max_minutes=30.0` et `hermes_gateway=None` ; le cas 29 est tenu par un test en deux étapes paramétrées (pose, puis vérifie l'absence).
- **`test_chats_backup.py`** réutilise `fill` et `CONVERSATION_TABLES` de `test_conversations_backup.py` (import du module de test) plutôt que de recopier le remplissage de l'index du lot 1. Les cas 31 à 34 passent sans toucher `_strip_conversations` ; seules ses docstrings changent.
- **Ordre TDD de la tâche 3** : `chats/models.py` a été rédigé pendant que le hook de la tâche 1 tournait, mais les tests de la tâche 3 ont été vus rouges (42 échecs) avant la migration `0012` et l'import d'enregistrement dans `nexus/models.py`.
- **Hook** : le premier essai du commit de la tâche 3 s'est figé sur `test_a_cancelled_job_is_closed` (faux processus enfant jamais mort, instabilité connue, #229), sans lien avec ce changement ; le test seul repasse, et le second essai a passé la suite serveur complète (4539 réussis).
