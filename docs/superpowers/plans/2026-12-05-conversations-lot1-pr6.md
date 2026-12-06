# Conversations, lot 1 — PR 6 : lecteur Hermes (`state.db` en lecture seule) — plan d'implémentation

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal :** lire les sessions Hermes `cli` de la base vivante `state.db` (WAL), sans jamais rien y écrire, et les verser dans l'index masqué des conversations, comme les lecteurs Claude Code (PR 2) et Codex (PR 3). Hermes devient visible dans l'API et la vue dès que `NEXUS_CONV_HERMES_DB` est réglé : `reader_not_shipped` disparaît, l'état `incompatible` apparaît.

**Architecture :** trois modules neufs dans `server/src/nexus/conversations/` : `read_hermes.py` (connexion SQLite en lecture seule, contrôles, requêtes), `parse_hermes.py` (ligne → message masqué, pur) et `hermes_rules.py` (plan du curseur, pur). S'y ajoute un pilote de passe à part, `ingest_hermes.py`. `passes.run_pass` reste celui des fichiers : il énumère des chemins, et un lot de `store.write_batch` porte une seule session, alors qu'un lot Hermes, rangé par `messages.id`, en mêle plusieurs. `store.py` gagne une écriture multi-sessions en une transaction, qui pose aussi `last_row_id`, `window_from_id` et `channel`. `retention.py` fait entrer Hermes dans `READ_SOURCES` et remonte `window_from_id` avant de supprimer.

**Tech Stack :** Python 3.13, `sqlite3` de la bibliothèque standard (SQLite 3.53.1), SQLAlchemy 2.1.1, pytest (`uv run --directory server pytest`).

**Spec :** `docs/superpowers/specs/2026-11-25-conversations-lot1-design.md` (§3.3, §3.4, §4.1, §4.2, §5.1, §5.3, §6.1 à §6.6, §8, §11, §13, §15.2, §16), ADR-025 dans `DECISIONS.md` (D1, D4, D6, D8, D9). Il n'y a **pas de `CONTEXT.md`** à la racine (constaté le 2026-12-05 ; déjà noté par le plan de la PR 1) : le contexte vit dans le cadrage et dans ADR-025. Le dossier `docs/adr/` de cette copie de travail n'est pas suivi par git : il ne contient que `0025-conversations-lot1.md`, le brouillon d'ADR-025 d'avant la PR 0. Il ne porte aucune décision en plus de `DECISIONS.md`.

Légende :
- **[relevé]** : mesuré le 2026-12-05 sur la vraie `state.db` de Loïc, en lecture seule (`?mode=ro`, `query_only`), par trois scripts jetables du scratchpad. Ils n'ont affiché que le schéma, des comptes et des formes, jamais un contenu, un titre ni un id.
- **[vérifié ici]** : essayé le 2026-12-05 sur une base inventée, construite dans le scratchpad.
- **[à vérifier]** : à prouver par l'implémenteur, en général par le test qui le porte.
- **Décisions P1 à P14 (§2)** : choisies par l'agent sous la délégation totale de Loïc du 2026-11-25 (ADR-024). Elles corrigent ou précisent le cadrage ; le fil principal les relit avant `implementer`.

---

## 0. Préalables

- [ ] Les PR 1 à 5 sont fusionnées sur `master` (dernier commit vu : `5a8f7a1`, PR 5).
- [ ] Branche `feat/204-conversations-hermes`, partie de `master` à jour. Le corps de la PR porte `Refs #204` ; c'est `Closes #204` seulement si la PR 7 est déjà fusionnée.
- [ ] Le cadrage §11 impose `architect` avant `implementer` (base vivante d'un autre outil). Ce plan tient lieu de passe `architect` ; le fil principal relit les décisions P1 à P14 avant de lancer l'implémentation.
- [x] La condition d'arrêt du §15.2 tient : si le test de la tâche 2 montre que `mode=ro` modifie `state.db` ou fait grossir son `-wal`, on s'arrête et Hermes est reporté.

## 1. Relevé de la vraie base (2026-12-05) **[relevé]**

- `state.db` fait 554 Mo, avec un `-wal` de 22 Mo et `st_nlink = 1`. Elle est en `journal_mode = wal`. Il y a 48 tables ; `schema_version.version` vaut toujours 33 et `user_version` 0.
- **`sessions`** : `id` est un `TEXT PRIMARY KEY`. Les colonnes du §3.3 sont toutes présentes (`source`, `chat_type`, `title`, `profile_name`, `started_at`, `ended_at`, `cwd`, `archived`, `hidden`). `archived` et `hidden` sont `INTEGER NOT NULL` ; `started_at` est un `REAL NOT NULL`. On compte 66 colonnes en tout, dont `system_prompt`, `model_config`, `origin_json`, `git_branch` et `transcript_revision`.
- **`messages`** : `id INTEGER PRIMARY KEY AUTOINCREMENT` (`sqlite_sequence` présent ; les ids ne sont jamais réattribués). `session_id TEXT NOT NULL`, `role TEXT NOT NULL`, `content TEXT` (nul sur les 51 lignes `session_meta`), `timestamp REAL NOT NULL`, `display_kind TEXT`, `_compressed_summary INTEGER NOT NULL`, et en plus **`active INTEGER NOT NULL`, `compacted INTEGER NOT NULL`** et `message_uid`. On compte 30 colonnes, dont `api_content`, `reasoning*` et `tool_calls`.
- Les déclencheurs de Hermes disent qu'une ligne peut être **réécrite en place** (« prompt expansion, multimodal context, a redaction »). `transcript_revision > 0` ne se voit que sur 5 sessions `cron`.
- **Comptes** : 1 078 sessions ; 48 404 messages, d'id 9 081 à 76 957 (Hermes élague les anciens) ; 2 364 `user`, 19 643 `assistant`, 26 346 `tool` et 51 `session_meta`.
- Sessions par `source` et `chat_type` :

  | source | `dm` | `NULL` | `group` |
  |---|---|---|---|
  | `acp` | 189 | 1 | — |
  | `cli` | — | 78 | — |
  | `cron` | 278 | 175 | — |
  | `kanban` | 4 | — | — |
  | `oneshot` | 210 | 82 | — |
  | `telegram` | 56 | — | 5 |

  Une seule session est `hidden`, aucune n'est `archived` ni `auto_archived` (colonne `INTEGER NOT NULL`, à 0 partout). `created_source` égale `source` partout, sauf une session `telegram` en `unknown`.
- **Forme des ids de session** (§4.2, point ouvert) :
  - tous suivent `[a-z0-9][a-z0-9_-]{0,127}`, en 70 caractères au plus ;
  - `cli` (78 sur 78) : 22 caractères, de la forme `AAAAMMJJ_HHMMSS_<6 hex>` ;
  - `telegram` et `oneshot` : 24 ou 22 caractères en trois blocs séparés par `_` ;
  - `cron` : 33 caractères en quatre blocs, ou 70 ;
  - `acp`, `kanban` et une partie de `cron` et de `oneshot` : 70 caractères, un tiret, lettres et chiffres mêlés.
  - **`redact` masque `hermes-session:<id>/12345` pour tous les ids de 70 caractères** (189 `acp`, 279 `cron`, 210 `oneshot`, 4 `kanban`), et pour aucun id `cli`, `telegram`, ni pour les ids `cron` de 33 caractères.
- `profile_name` vaut `default` sur les 1 078 sessions : tout message `assistant` sera `helios` avec le réglage par défaut.
- **`messages.id` ne suit pas toujours `timestamp`** : 1 876 inversions sur 48 404, jusqu'à environ 14 jours d'écart, surtout sur les lignes compactées (`active = 0`, `compacted = 1`). Il n'y en a **aucune** parmi les messages `cli` retenus.
- **Doublons** : 22 018 lignes `user` ou `assistant` pour 21 292 `message_uid` distincts. Sur les 726 paires, 698 relient une ligne `active = 0, compacted = 0` (la plus ancienne) à une copie plus récente, active ou compactée, de la même session, au contenu le plus souvent identique ; dans les 28 autres, la plus ancienne est déjà `compacted = 1`, donc les deux lignes passent la règle d'affichage. On en voit 705 en `telegram` et 21 en `cron`, **aucune en `cli`**. Les index d'affichage de Hermes filtrent `active = 1 OR compacted = 1`.
- **Messages `cli` retenus** par tous les filtres du §6.5 : 215 (239 sans les filtres de session), de 3 528 caractères au plus. Ils sont tous `active = 1, compacted = 0`, sans aucun `message_uid` en double. **Aucun ne tombe dans la fenêtre de 31 jours** : avec les réglages par défaut, Hermes n'indexerait rien aujourd'hui (§7, P14).
- Coût mesuré des requêtes :

  | requête | durée |
  |---|---|
  | `min(id) WHERE timestamp >= ?` directe | 2,3 s (parcours de la table) |
  | la même par la jointure `sessions` → `messages` filtrée par `source` (index couvrants) | 3,3 ms |
  | un lot vers l'avant de 500 lignes | 3,8 ms |
  | la liste des sessions présentes | 0,3 ms |

- Les runs de Nexus (tableau `nexus`, ADR-023) s'écrivent probablement sous `source = kanban` : 4 sessions, et `created_source = kanban`. Ce n'est **pas prouvé** ; c'est sans effet, puisque seule `cli` est lue.

Essai sur une base WAL inventée **[vérifié ici]** :
- Tant qu'un écrivain tient la base ouverte, une connexion `?mode=ro` + `query_only` lit sans changer `state.db` (octets et `mtime`) ni la taille du `-wal`, et ne crée aucun `-journal`.
- **Quand aucun processus ne tient la base** (ni `-wal` ni `-shm` sur le disque), **la connexion `?mode=ro` crée `state.db-wal` et `state.db-shm`**, puis les laisse après sa fermeture (P1).
- Sous Windows, `?` est interdit dans un nom de fichier : l'URI `Path.as_uri()` a été essayée sur `a#b %c [d]\state.db`.

## 2. Décisions de la PR 6 (corrections et précisions du cadrage)

Toutes **choisies par l'agent sous la délégation totale de Loïc du 2026-11-25** (ADR-024), avec l'option la plus restreinte et réversible. Elles sont reprises au §16 du cadrage et dans un addendum d'ADR-025 D8 (tâche 11).

- **P1 — Fichiers WAL absents : on n'ouvre pas.** Le cadrage dit qu'aucun octet n'est écrit chez une source, or `mode=ro` crée `-wal` et `-shm` quand Hermes ne tourne pas (§1). Si `state.db-wal` **ou** `state.db-shm` manque au `lstat` d'avant la passe, la source passe `unavailable`, code `hermes_idle`, sans connexion. Jamais `immutable=1` (lecture périmée, voire incohérente si Hermes redémarre pendant la passe).
  - Risque résiduel accepté : Hermes s'arrête entre le `lstat` et la connexion, et la connexion recrée les deux fichiers (fenêtre de quelques millisecondes). Hermes les traite comme les siens au démarrage suivant.
  - Une lecture qui tient la connexion pendant que Hermes se ferme peut aussi laisser ces fichiers, que Hermes ne peut plus supprimer à sa fermeture ; c'est le comportement normal de SQLite avec plusieurs connexions.
  - Le `-shm` peut être écrit par SQLite (marques de lecture) : c'est de la mémoire partagée, pas une donnée de Hermes. Le cadrage l'admet déjà (« il peut mapper `-shm` »). Le test ne compare donc pas les octets du `-shm`.
- **P2 — Lignes remplacées (`active = 0 AND compacted = 0`) écartées.** Le cadrage disait que la colonne `active` n'est pas lue. Or le vrai schéma distingue `active` et `compacted`, et ces lignes sont les originaux remplacés par une copie (même `message_uid`). Le filtre SQL prend la règle d'affichage de Hermes, `(m.active = 1 OR m.compacted = 1)`. Les messages compactés restent gardés, comme le voulait le cadrage. `active` et `compacted` entrent dans les colonnes exigées.
  - Limites connues :
    - une ligne lue quand elle était active, puis remplacée par une copie, donnerait un doublon dans l'index ;
    - 28 paires du relevé ont leurs deux lignes visibles (l'ancienne déjà `compacted = 1`) et donneraient aussi un doublon.
    
    Aucun cas en `cli` ; c'est un préalable à l'ouverture d'une autre source (P6).
  - `sessions.auto_archived` (non cité par le cadrage, à 0 partout) est filtré comme `archived` : une session que Hermes range d'elle-même n'est pas lue. La colonne entre dans les colonnes exigées.
- **P3 — La fenêtre se calcule par la jointure filtrée par source**, jamais par `min(id) WHERE timestamp >= ?` : 3,3 ms au lieu de 2,3 s, et aucune lecture des pages de contenu de 554 Mo. Comme `id` et `timestamp` ne suivent pas toujours le même ordre, chaque message est jugé sur son propre `timestamp` contre la rétention (code `old`).
  - Limite connue : un message sauté `old` au-dessus de `window_from_id` n'est pas relu si la rétention s'élargit ensuite. De même, un message purgé par l'âge entre deux ids gardés (dates inversées : ids 1, 2, 3 datés J−2, J−20, J−1) laisse `window_from_id` inchangé, et un élargissement ne le relit pas. Aucun cas en `cli`, puisqu'il n'y a pas d'inversion. Le suivre demanderait de garder les trous de couverture (relecture CodeRabbit de #227) ; ce sera fait avec l'ouverture d'une autre source (P6).
- **P4 — `schema_version` n'est pas lu.** Le §5.3 dit à la fois « une autre `schema_version` que 33 est seulement journalisée » et « aucune autre table que `sessions` et `messages` n'est citée » : c'est contradictoire, puisque `schema_version` est une troisième table. Le code ne cite que `sessions` et `messages`.
  - Le garde-fou est le contrôle des colonnes (`PRAGMA table_info`). S'y ajoute un contrôle de type : `messages.id` doit être déclaré `INTEGER` et clé primaire.
  - Il manque une colonne, ou `messages.id` ne convient pas → `incompatible`, code `schema_columns`.
  - Les filtres sont des listes blanches (rôles, `display_kind` vide, sources), donc une valeur nouvelle chez Hermes est écartée, pas mal lue.
  - **Écart à la consigne du fil principal**, qui demandait un contrôle de version menant à `incompatible`. S'il le maintient, la variante est d'ajouter `SELECT version FROM schema_version` et de rendre `incompatible` (code `schema_version`) pour une autre valeur que 33. Coût de cette variante : une troisième table citée, et Hermes arrêté dans Nexus à chaque montée de version, jusqu'à une PR.
- **P5 — Colonnes exigées = colonnes lues.**
  - `sessions` : `id`, `source`, `chat_type`, `title`, `cwd`, `profile_name`, `archived`, `auto_archived`, `hidden`.
  - `messages` : `id`, `session_id`, `role`, `content`, `timestamp`, `display_kind`, `_compressed_summary`, `active`, `compacted`.
  - `started_at` et `ended_at` (§3.3) ne servent à rien : `started_at` de la conversation vient des messages. Ils ne sont ni lus ni exigés.
  - `sessions.git_branch` existe, mais n'est pas lu (le cadrage ne le liste pas) ; une PR pourra l'ajouter.
- **P6 — `NEXUS_CONV_HERMES_SOURCES` n'admet que `cli` pour l'instant**, par une liste fermée (`HERMES_SOURCES_ADMITTED = ("cli",)` dans `config.py`).
  - Raisons : les ids de 70 caractères (`acp`, `cron`, `oneshot`, `kanban`) sont masqués par `redact` dans une référence de provenance, que la PR 7 ne pourrait donc pas poser (§4.2) ; `telegram` et les groupes sont hors du lot (§2) ; les doublons de P2 n'existent qu'en dehors de `cli`.
  - Ouvrir `acp` demandera une PR avec un relevé, la règle des références et le dédoublonnage.
  - Une valeur hors liste fait refuser le démarrage, avec un message fixe qui ne recopie pas la valeur.
- **P7 — Id de session contrôlé.** Une session dont l'id ne suit pas `[a-z0-9][a-z0-9_-]{0,127}`, ou dont la référence `hermes-session:<id>/1` est signalée par `redact`, est sautée (code `session_id`, ligne comptée mauvaise : c'est un changement de format). Le résultat est mis en cache pour la passe. La règle de la PR 7 en découle : `hermes-session:(?P<session>[a-z0-9][a-z0-9_-]{0,127})/(?P<message>[1-9][0-9]{0,18})`.
- **P8 — Présence comparée à chaque passe complète, pas une fois par heure (§6.6).**
  - `state.listed` est vidé au début de chaque passe et la purge n'agit sur une source que si sa passe du même tour l'a énumérée en entier : une comparaison horaire ne tomberait presque jamais le tour de la purge quotidienne.
  - Coût mesuré : 0,3 ms.
  - « Présentes » veut dire les sessions **retenues** (source admise, `chat_type` vide ou `dm`, ni archivée ni cachée). Une session que Loïc archive ou cache chez Hermes quitte donc l'index 24 h après le deuxième constat, comme une session supprimée.
  - `state.listed["hermes"] = frozenset({"state.db"})` après une passe complète, sinon la purge des curseurs périmés supprimerait le curseur d'un Hermes calme au bout de 24 h.
- **P9 — `incompatible` : ce qui s'arrête et ce qui continue.**
  - « Rien n'est lu et rien n'est purgé » (§5.3) s'entend ainsi : aucune lecture, aucune écriture du curseur, aucun constat d'absence (pas de `state.listed`), donc aucune session retirée pour absence.
  - La rétention par l'âge continue : elle ne lit rien chez Hermes, et garder un message au-delà de 31 jours serait moins restreint.
  - Même règle pour `unavailable` et `interrupted`.
- **P10 — Changement de la liste des sources.** Une empreinte de la liste admise est gardée dans `head_sha256` du curseur `state.db`, une colonne existante, nulle pour Hermes jusqu'ici : `sha256("hermes-sources-v1:" + ",".join(sorted(sources)))`. Pas de migration.
  - Une autre empreinte → nouveau départ : relecture de la fenêtre, idempotente.
  - Les sessions d'une source retirée sortent de la liste « présentes » et partent par l'absence (P8).
  - Avec P6, la liste ne peut aujourd'hui valoir que `cli` ; la règle est posée pour le jour où elle s'ouvrira.
- **P11 — Base remplacée.** Si l'identité de `state.db` change (`file_id`, par exemple une restauration depuis un `.bak` par renommage, ou une réparation qui recrée le fichier), un même id peut désigner un autre message. Les lignes Hermes de l'index sont alors supprimées (même chemin que la purge d'une source désactivée), puis la fenêtre est relue. Code `db_replaced`, et `rebuild_pending` levé.
  - `max(messages.id) < last_row_id` **ne déclenche pas** de remise à zéro. `max(id)` porte sur les lignes qui existent, pas sur la séquence (`sqlite_sequence` est une troisième table, P4) : supprimer les messages les plus récents, ce que Hermes peut faire en effaçant une session, ferait sinon jeter tout l'index Hermes. Le curseur garde alors `last_row_id`, la passe ne lit rien vers l'avant (`upto = max_id`, plage vide) et compte `ids_behind`. Avec `AUTOINCREMENT`, tout nouveau message reçoit un id plus grand que l'ancienne séquence, donc rien n'est manqué.
  - Limite connue : une restauration **en place** (même `file_id`) qui fait réattribuer des ids déjà lus ferait garder l'ancien corps sous cet id (`ON CONFLICT DO NOTHING`) et manquer le nouveau message. Ce n'est pas une fuite.
- **P12 — Une seule connexion par passe**, ouverte après les contrôles et fermée dans un `finally`. Chaque requête est une transaction de lecture courte (`isolation_level=None`, curseur épuisé ou fermé avant le masquage). Aucune transaction n'est ouverte pendant le masquage ni pendant l'écriture dans `nexus.db`. La connexion elle-même reste ouverte pendant la passe, ce que le §5.3 admet (quelques secondes au plus).
- **P13 — Texte lu en octets** (`conn.text_factory = bytes`). Un `content` qui n'est pas de l'UTF-8 valide ferait lever `sqlite3.OperationalError` sur tout le lot ; ici, la ligne seule est sautée (`utf8`). Un `title` ou un `cwd` non décodable devient `None`. Le réglage vaut pour toute la connexion :
  - `check_schema` décode en ASCII les noms de colonnes de `PRAGMA table_info` (colonne 1) et le type déclaré (colonne 2) ; un nom non ASCII ne correspond à rien ;
  - `present_sessions` décode chaque id en ASCII strict et écarte ceux qui échouent ou ne passent pas `valid_session_id` ;
  - `parse_row` décode l'id de session, le rôle, la source, le titre, le dossier et le profil ;
  - `max_id` et `window_start_id` rendent des entiers.
- **P14 — Fenêtre par défaut inchangée (31 jours)**, alors que la vraie base n'a aucun message `cli` dans cette fenêtre. Le critère de fin du lot (§1 du cadrage) ne se démontrera pour Hermes qu'avec une session `cli` récente. Élargir la fenêtre exigerait d'élargir aussi la rétention : c'est le réglage de Loïc, pas un défaut à changer.

## 3. Fichiers

| Fichier | Action | Lignes prévues |
|---|---|---|
| `server/src/nexus/conversations/read_hermes.py` | nouveau : constantes SQL, `check_companions`, `connect`, `check_schema`, `max_id`, `window_start_id`, `fetch`, `present_sessions` | ~190 |
| `server/src/nexus/conversations/parse_hermes.py` | nouveau : `HermesRow`, `parse_row`, `valid_session_id` (pur) | ~110 |
| `server/src/nexus/conversations/hermes_rules.py` | nouveau : `HermesPlan`, `plan_hermes`, `sources_digest` (pur) | ~80 |
| `server/src/nexus/conversations/ingest_hermes.py` | nouveau : `hermes_pass`, codes | ~230 |
| `server/src/nexus/conversations/store.py` | `write_groups` (plusieurs sessions, une transaction), `_upsert_cursor` + `last_row_id`/`window_from_id`, `channel` | 147 → ~190 |
| `server/src/nexus/conversations/state.py` | `CursorWrite.covered_since: datetime \| None`, `last_row_id`, `window_from_id` ; `SessionMeta.channel` | 82 → ~90 |
| `server/src/nexus/conversations/retention.py` | `READ_SOURCES` + `hermes`, remontée de `window_from_id`, `drop_source` public | 229 → ~265 |
| `server/src/nexus/conversations/loop.py` | passe Hermes, `disabled` avec Hermes | 105 → ~120 |
| `server/src/nexus/conversations/sources_view.py` | `_READERS` + Hermes, état `incompatible`, codes et messages, retrait de `reader_not_shipped` | 90 → ~105 |
| `server/src/nexus/config.py` | `conv_hermes_sources`, `HERMES_SOURCES_ADMITTED`, lecture et contrôle | 315 → ~340 |
| `web/src/conversations/vocabulary.ts` | `DISABLED_HELP` cite aussi `NEXUS_CONV_HERMES_DB` | +1 |
| `server/tests/hermes_support.py` | nouveau : fausse `state.db` WAL | ~170 |
| `server/tests/test_conversations_hermes_read.py` | nouveau : lecture seule, fichiers voisins, schéma, URI, identité, SQL émis | ~280 |
| `server/tests/test_conversations_hermes_parse.py` | nouveau : filtres SQL, auteur, masquage, lignes mauvaises, id de session | ~240 |
| `server/tests/test_conversations_hermes_ingest.py` | nouveau : curseur, fenêtre, rattrapage, budget, plantage, base remplacée, arrêt | ~380 |
| `server/tests/test_conversations_hermes_purge.py` | nouveau : rétention, `window_from_id`, absence, source désactivée, `incompatible` | ~220 |
| `server/tests/test_conversations_settings.py` | `NEXUS_CONV_HERMES_SOURCES` | 125 → ~170 |
| `server/tests/test_conversations_retention.py` | deux tests Hermes réécrits par construction | 421 → ~415 |
| `server/tests/test_conversations_api_list.py`, `test_conversations_api_sources.py` | un test Hermes chacun, réécrit par construction | ± 10 |
| Docs | INTEGRATIONS §3, SECURITY §2, README, DATA-MODEL (curseur), cadrage §3.3, §3.4, §4.2, §5.3, §6.2, §6.5, §6.6, §16, addendum d'ADR-025 D8 | — |

Aucun fichier ne dépasse 400 lignes (600 pour un test) ; aucun fichier de `file-size-baseline.json` n'est touché. Les fixtures sont construites à l'exécution, en quelques centaines de lignes au plus, sauf un test à 5 000 messages courts (moins de 1 Mo, en une transaction) : le hook léger ne souffre pas.

## 4. Requêtes SQL exactes

Toutes sont des constantes de `read_hermes.py`, à colonnes nommées, sans `SELECT *`, sur `sessions` et `messages` seulement. Les sources admises sont liées en paramètres (`?` répétés, construits depuis le nombre d'éléments, jamais depuis leur texte).

Connexion (P12, P13) :

```python
uri = root.path.as_uri() + "?mode=ro"           # root = paths.check_root(...), chemin résolu
conn = sqlite3.connect(uri, uri=True, timeout=2.0, isolation_level=None)
conn.text_factory = bytes
conn.execute("PRAGMA query_only=ON")
conn.execute("PRAGMA busy_timeout=2000")
```

Aucun autre `PRAGMA` : ni `journal_mode`, ni `wal_checkpoint`, ni `optimize`.

Contrôle du schéma (P4, P5) :

```sql
PRAGMA table_info(sessions)
PRAGMA table_info(messages)
```

Les colonnes exigées doivent toutes figurer. `messages.id` doit avoir `type = 'INTEGER'` (sans tenir compte de la casse) et `pk = 1`. Sinon → `incompatible`.

Horizon de la passe :

```sql
SELECT max(id) FROM messages
```

Début de la fenêtre (P3) :

```sql
SELECT min(m.id)
FROM sessions AS s JOIN messages AS m ON m.session_id = s.id
WHERE s.source IN (?) AND m.timestamp >= ?
```

Le second paramètre vaut `policy.window_start.timestamp()`, en secondes epoch UTC.

Filtre commun aux lots (`_ELIGIBLE`) :

```sql
s.source IN (?)
AND COALESCE(s.chat_type, '') IN ('', 'dm')
AND COALESCE(s.archived, 0) = 0 AND COALESCE(s.auto_archived, 0) = 0
AND COALESCE(s.hidden, 0) = 0
AND m.role IN ('user', 'assistant')
AND COALESCE(m.display_kind, '') = ''
AND COALESCE(m._compressed_summary, 0) = 0
AND (m.active = 1 OR m.compacted = 1)
AND typeof(m.content) = 'text' AND m.content <> ''
```

Lot vers l'avant :

```sql
SELECT m.id, m.session_id, m.role, m.timestamp, substr(m.content, 1, 65536),
       s.source, s.title, s.cwd, s.profile_name
FROM messages AS m JOIN sessions AS s ON s.id = m.session_id
WHERE m.id > ? AND m.id <= ? AND <_ELIGIBLE>
ORDER BY m.id
LIMIT ?
```

Rattrapage, par id décroissant (§6.2) :

```sql
SELECT <mêmes colonnes>
FROM messages AS m JOIN sessions AS s ON s.id = m.session_id
WHERE m.id >= ? AND m.id < ? AND <_ELIGIBLE>
ORDER BY m.id DESC
LIMIT ?
```

Sessions présentes (P8) :

```sql
SELECT id FROM sessions
WHERE source IN (?) AND COALESCE(chat_type, '') IN ('', 'dm')
  AND COALESCE(archived, 0) = 0 AND COALESCE(auto_archived, 0) = 0
  AND COALESCE(hidden, 0) = 0
```

`fetch(conn, sql, params, max_rows, max_bytes)` avance le curseur SQLite ligne par ligne (`fetchone`). Il s'arrête à `max_rows` lignes, ou quand la somme des `len(content)` (en octets) atteint `max_bytes`, puis ferme le curseur, ce qui clôt la transaction de lecture. Il rend `(rows, exhausted)`, où `exhausted` dit que la requête n'avait plus de ligne. La mémoire reste bornée : au plus 500 lignes de 256 Kio.

## 5. Curseur, fenêtre et rattrapage

Une seule ligne de curseur : `source = 'hermes'`, `path_key = 'state.db'`.

| Colonne | Valeur Hermes |
|---|---|
| `file_id` | `"<st_dev>:<st_ino>"` de `state.db` (`os.lstat`) |
| `size`, `mtime_ns` | du `lstat`, à titre indicatif ; jamais une décision |
| `byte_offset` | 0 |
| `head_sha256` | empreinte des sources (P10) |
| `last_row_id` | plus grand `messages.id` couvert vers l'avant |
| `window_from_id` | plus petit `messages.id` couvert ; l'intervalle couvert est `[window_from_id, last_row_id]` |
| `covered_since`, `session_external_id` | `NULL` |
| `state` | `ok`, ou `partial` s'il reste du travail |

`plan_hermes(cursor, *, file_id, digest, start_id, max_id) -> HermesPlan` est une fonction pure. `start_id` est le début de la fenêtre, `None` s'il n'y a aucun message dans la fenêtre ; `max_id` est l'horizon, 0 si la table est vide. Les règles, dans l'ordre :

1. **Nouveau départ** si le curseur manque, si `last_row_id` est nul, si l'empreinte diffère (P10) ou si `file_id` diffère (P11). Dans ce dernier cas, avec un curseur existant, `reset = True` : les lignes Hermes sont supprimées d'abord.
   - Fenêtre vide (`start_id` nul) : `after = upto = max_id`, `window_from = max_id + 1`, pas de rattrapage. C'est le cas de la vraie base aujourd'hui : rien n'est lu, et un message qui arrive ensuite est lu vers l'avant. Rien de l'historique n'est balayé.
   - Sinon : `after = start_id - 1`, `upto = max_id`, `window_from = start_id` (intervalle couvert vide au départ, puis il grandit vers l'avant).
2. **Suite** : `after = last_row_id`, `upto = max(max_id, last_row_id)`, `window_from = window_from_id` (s'il est nul, `last_row_id + 1`). Si `max_id < last_row_id`, la plage vers l'avant est vide et le code `ids_behind` est compté (P11) ; le curseur garde `last_row_id`.
   - Rattrapage `(start_id, window_from)` si `start_id` n'est pas nul et `start_id < window_from` (fenêtre élargie, ou tranche purgée) ; sinon aucun. Une fenêtre rétrécie ne relit rien.

Déroulé de `hermes_pass` (une passe) :

1. `state.listed.pop("hermes")`, `status.last_pass_at = now`.
2. `paths.check_root(configured, "hermes")` vérifie un fichier ordinaire, ni lien ni point de réanalyse, `st_nlink == 1`, nom `state.db` et identité. Refus → `unavailable` (code `root_*`).
3. `read_hermes.check_companions(root)` passe `state.db-wal` et `state.db-shm` (frères du chemin résolu) par `os.lstat`. Absent → `unavailable`, `hermes_idle` (P1). Lien, point de réanalyse, autre chose qu'un fichier ordinaire, ou `st_nlink != 1` → `unavailable`, `companion_refused`.
4. Connexion (§4). Échec → `unavailable`, `hermes_open`. Juste après, un nouveau `os.lstat(root.path)` doit redonner `root.ident` et `st_nlink == 1` ; sinon fermeture et `unavailable`, `root_substituted`.
5. `check_schema` : échec → `incompatible`, `schema_columns`. On ferme et on sort : pas de curseur écrit, pas de présence (P9).
6. `max_id`, `start_id` et le curseur (`store.load_cursors`) donnent `plan_hermes`. Si `reset` : `retention.drop_source(factory, "hermes", …)`, code `db_replaced`, puis le plan d'un départ neuf.
7. **Vers l'avant d'abord**, tant que `messages_left > 0`, que `read_left >= ROW_MAX_BYTES` (256 Kio, la règle A4 de la PR 2) et que l'arrêt n'est pas demandé :
   - lire `fetch(FORWARD, (after, upto, *sources, n))`, avec `n = min(500, messages_left)` ;
   - analyser et masquer hors transaction (`parse_hermes`, contrôle d'arrêt toutes les 200 lignes) ;
   - grouper par session ;
   - écrire `store.write_groups` avec `last_row_id` = l'id de la dernière ligne lue, ou `upto` si `exhausted`. L'écriture se fait même sans message, pour avancer le curseur au-delà des lignes non retenues ;
   - `after` prend cette valeur ; on sort si `exhausted`.
8. **Rattrapage** ensuite, sous le budget restant : `fetch(CATCH_UP, (start, below, *sources, n))`. Chaque lot écrit `window_from_id` = le plus petit id lu, ou `start` si `exhausted`, dans la même transaction que ses messages. `below` prend cette valeur.
9. État du curseur : `ok` si la lecture vers l'avant est finie et le rattrapage vide ou fini, sinon `partial` (et `status.state = "partial"`).
10. Si la passe est complète (ni arrêt, ni erreur, état `ok` ou `partial`) : `present_sessions` lit les ids sur la même connexion et garde ceux qui passent `valid_session_id`. Puis la connexion est fermée et `store.mark_presence` est appelé, et `state.listed["hermes"] = frozenset({"state.db"})`.
11. `finally` : la connexion est fermée. Puis `passes.log_status("hermes", status, LINE_CODES)` ; la règle `degraded` est celle des fichiers (au moins 20 lignes jugées, dont la moitié mauvaises).

Erreurs pendant la passe :
- `sqlite3.OperationalError` dont le texte contient `locked` ou `busy`, côté Hermes → `interrupted`, `hermes_busy` ;
- toute autre `sqlite3.Error` côté Hermes → `interrupted`, `hermes_error` ;
- `SQLAlchemyError` côté `nexus.db` → `interrupted`, `db_busy` ou `db_error` (`passes.db_code`) ;
- le drapeau d'arrêt → `interrupted`, `stopping`.

Les lots déjà validés restent ; la passe suivante repart du curseur.

Rétention (`retention._apply_retention`, P9 et §6.6) : **avant** de supprimer les messages Hermes, si le curseur `state.db` a un `window_from_id`, la purge le remonte à `max(window_from_id, k)`. `k` vaut `SELECT min(CAST(m.external_id AS INTEGER)) FROM conversation_messages m JOIN conversations c ON c.id = m.conversation_id WHERE c.source = 'hermes' AND m.at >= :threshold`, ou `last_row_id + 1` s'il est nul. On ne fait que remonter : un arrêt entre la remontée et la suppression rend la couverture plus petite, ce qui ne fait que relire, sans jamais créer de trou.

## 6. Écriture (`store.py`)

- `CursorWrite` gagne `last_row_id: int | None = None` et `window_from_id: int | None = None` ; `covered_since` devient `datetime | None`. `_upsert_cursor` écrit les deux nouvelles colonnes (`NULL` pour les fichiers, comme aujourd'hui).
- `SessionMeta` gagne `channel: str | None = None` (`merge` le garde) ; `_session_fields` le pose quand il n'est pas nul.
- Le corps de `write_batch` est extrait en `_write_conversation(session, source, external_id, meta, messages, now) -> bool`, sans changer son comportement (les tests Claude et Codex passent tels quels). Une nouvelle fonction en découle :

  ```python
  def write_groups(factory, *, source: str, groups: list[tuple[str, SessionMeta, list[ParsedMessage]]],
                   cursor: CursorWrite, now: datetime) -> None:
      with factory.begin() as session:
          for external_id, meta, messages in groups:
              _write_conversation(session, source, external_id, meta, messages, now)
          _upsert_cursor(session, source, cursor, now)
  ```

  Une seule transaction ajoute les messages de toutes les sessions du lot, recalcule `message_count`, `started_at`, `last_message_at` et `measured_at`, pose `channel`, `title` et `workspace`, et avance le curseur (§6.4).
- Titre Hermes : `title_kind = "custom"`, donc la valeur de la source remplace l'ancienne à chaque lot qui la porte ; un titre nul ne change rien.

## 7. Extraction (`parse_hermes.parse_row`, pur)

Entrée : une ligne du §4 (octets pour le texte), `helios_profile` et `not_before` (seuil de rétention). Sortie : `HermesRow(kind, reason, session_id, message, meta)`, avec `kind ∈ {"message", "skip", "bad"}`.

1. Id de session : décodé en ASCII strict, puis `valid_session_id` (P7). Échec → `bad`, `session_id`.
2. `timestamp` : un `float` ou un `int` fini, avec `0 < ts < 253402300800` → `datetime.fromtimestamp(ts, UTC)`. Sinon → `bad`, `field`.
3. Plus vieux que `not_before` → `skip`, `old`. La ligne est jugée avant tout masquage (§6.5 : aucun `redact` pour une ligne écartée).
4. `content` décodé en UTF-8 strict. Échec → `bad`, `utf8` (P13).
5. `author` : `unknown` pour `user` (C4) ; pour `assistant`, `helios` si `profile_name` (décodé) égale `helios_profile`, sinon `hermes` (un `profile_name` nul donne aussi `hermes`).
6. `make_message(external_id=str(id), role, author, at, text=content, model=None)`. `None` (texte vide une fois masqué) → `skip`, `empty`.
7. `meta = SessionMeta(title=mask_field(title, TITLE_MAX), title_kind="custom", workspace=mask_field(cwd, WORKSPACE_MAX), channel=source)`. Le masquage du titre et du dossier est fait une fois par session et par passe (cache du pilote).

`LINE_CODES = {"utf8", "field", "session_id", "old", "empty"}`, dont `bad` pour `utf8`, `field` et `session_id`.

`CODES = LINE_CODES | {"hermes_idle", "companion_refused", "hermes_open", "hermes_busy", "hermes_error", "schema_columns", "db_replaced", "ids_behind", "db_busy", "db_error"}`.

## 8. États, codes et messages (`sources_view.py`)

| Situation | `state` | `code` | Message fixe |
|---|---|---|---|
| `NEXUS_CONV_HERMES_DB` absent | `disabled` | — | — |
| réglé, aucune passe depuis le démarrage | `pending` | — | — |
| racine refusée | `unavailable` | `root_*` | ceux de `paths.MESSAGES` |
| `-wal` ou `-shm` absent | `unavailable` | `hermes_idle` | « base Hermes au repos (Hermes arrêté, ou base hors WAL) : lue quand Hermes tourne » |
| `-wal` ou `-shm` refusé | `unavailable` | `companion_refused` | « fichier WAL de la base Hermes refusé : lien, point de jonction ou lien physique » |
| ouverture impossible | `unavailable` | `hermes_open` | « base Hermes illisible : ouverture en lecture seule impossible » |
| identité changée à l'ouverture | `unavailable` | `root_substituted` | celui de `paths` |
| colonne absente ou `messages.id` inattendu | `incompatible` | `schema_columns` | « base Hermes incompatible : colonne attendue absente ou d'un autre type » |
| base occupée par Hermes | `interrupted` | `hermes_busy` | « passe interrompue : base Hermes occupée, reprise au tour suivant » |
| autre erreur SQLite côté Hermes | `interrupted` | `hermes_error` | « passe interrompue : erreur de lecture de la base Hermes » |
| reste du travail | `partial` | — | — |
| au moins 20 lignes jugées, dont la moitié mauvaises | `degraded` | — | — |
| `nexus.db` occupée ou en erreur, arrêt | `interrupted` | `db_busy`, `db_error`, `stopping` | existants |

Changements dans `sources_view.py` :
- `_STATES` gagne `incompatible`, sinon il serait replié en `unavailable`. `SourceOut.state` est un `str` : rien à changer dans l'API.
- `_READERS` gagne `ingest_hermes.SOURCE: "conv_hermes_db"`, donc `visible()` montre Hermes dès qu'il est réglé (O3 inchangé : sans réglage, il est caché partout).
- `KNOWN_CODES` gagne `ingest_hermes.CODES`.
- `reader_not_shipped` disparaît : de `STATUS_CODES`, de `MESSAGES` et de la branche de `view`. Un code inconnu se replie sous `other`, et l'interface affiche déjà un code reçu.
- `codes` reste filtré par la liste blanche.

Changements dans `loop.py` :
- `disabled` ajoute `ingest_hermes.SOURCE: settings.conv_hermes_db` ;
- `_tick` lance `ingest_hermes.hermes_pass(...)` après Codex, si `conv_hermes_db` est réglé et que l'arrêt n'est pas demandé, avec `Policy.at(now, since_days, retention_days)` (sans période de calme), `sources=settings.conv_hermes_sources` et `helios_profile=settings.hermes_profile`.

Dans `retention.py`, `READ_SOURCES` devient `("claude-code", "codex", "hermes")`, et `drop_source(factory, source, state, stopping) -> PurgeResult` est publié (il enveloppe `_drop_source` et lève `rebuild_pending`).

Côté web, `vocabulary.ts` : `DISABLED_HELP` cite `NEXUS_CONV_HERMES_DB`. L'état `incompatible` (« Format incompatible ») et l'auteur `helios` / `hermes` existent déjà. Si un test vérifie le texte exact de `DISABLED_HELP`, il est ajusté.

## 9. Réglages (`config.py`)

- `HERMES_SOURCES_ADMITTED: tuple[str, ...] = ("cli",)`, avec un commentaire qui renvoie à P6.
- Champ `conv_hermes_sources: tuple[str, ...] = ("cli",)`.
- Lecture par `from_env` (`_env_hermes_sources`) :
  - variable absente, ou vide après `strip()` → `("cli",)` (comme `empty_is_default` des nombres) ;
  - sinon découpe sur `,` et `strip()` de chaque élément. Un élément vide (`"cli,"`, `",cli"`), un élément hors de `HERMES_SOURCES_ADMITTED` (casse exacte : `CLI` refusé), ou plus de 8 éléments → `ValueError` avec le message fixe `"NEXUS_CONV_HERMES_SOURCES : liste de sources Hermes séparées par des virgules ; seule cli est admise pour l'instant"`, sans recopier la valeur ;
  - les doublons sont fusionnés, et le tuple trié.
- `__post_init__` refait le contrôle : un tuple vide, ou un élément qui n'est pas une chaîne admise, est refusé avec le même message (un appel direct de `Settings(...)` ne passe pas ce que l'environnement refuse).
- `NEXUS_HERMES_PROFILE` existe déjà (motif `[a-z0-9][a-z0-9_-]{0,63}`, `default`) ; on n'y touche pas.

## 10. Cas limites (tests d'abord)

Lecture seule et confinement :
1. Une passe sur une fausse base WAL **tenue ouverte par un écrivain** laisse identiques :
   - la liste des noms du dossier ;
   - les octets (sha256) et le `mtime_ns` de `state.db` ;
   - la taille du `-wal`.
   
   Aucun `-journal` n'apparaît. Les octets du `-shm` ne sont pas comparés (P1).
2. Écrivain fermé (ni `-wal` ni `-shm`) : `unavailable`, `hermes_idle`, et le dossier est identique après la passe ; aucun fichier n'est créé.
3. Un seul des deux fichiers voisins présent : `hermes_idle`.
4. `state.db` en lien physique → `root_hard_linked` ; `-wal` remplacé par un lien symbolique entre deux passes (`symlink_or_skip`) → `companion_refused` ; `-shm` en lien physique → `companion_refused`.
5. Chemin à caractères spéciaux : `#`, `%`, espace et `[` sous Windows ; plus `?` hors Windows (`skipif win32`, nom interdit sous Windows). L'URI n'ajoute aucun paramètre et la base s'ouvre.
6. Identité substituée entre `check_root` et la connexion (monkeypatch de `os.lstat` au second appel) → `root_substituted`.
7. Toutes les instructions émises sont enregistrées (`sqlite3.connect` enveloppé, `set_trace_callback`). Chacune commence par `SELECT` ou `PRAGMA`, et les seuls `PRAGMA` sont `query_only`, `busy_timeout` et `table_info`. Aucune ne cite une autre table que `sessions` et `messages`, ni `*`, ni `INSERT`, `UPDATE`, `DELETE`, `journal_mode`, `wal_checkpoint` ou `schema_version`.
8. Connexion fermée après la passe : l'écrivain se ferme, puis `os.replace(state.db, state.old)` réussit (sous Windows, un descripteur tenu le ferait échouer).
9. Des colonnes piégées en plus (`sessions.system_prompt`, `sessions.model_config`, `messages.api_content`, `messages.reasoning`), garnies d'un marqueur unique construit à l'exécution : le marqueur n'est jamais dans `nexus.db` (octets bruts de la base et du `-wal`).

Schéma :

10. Une colonne exigée manque (`messages.display_kind`, puis `sessions.hidden`, puis `messages.active`) → `incompatible`, `schema_columns`. Le curseur n'est pas écrit, `state.listed` n'a pas `hermes`, et une conversation Hermes déjà indexée n'est pas marquée absente ; la rétention par l'âge la purge quand même (P9).
11. `messages.id` déclaré `TEXT` → `incompatible`.

Filtres (fixture) :

12. `source` : `cli` lu ; `acp`, `kanban`, `cron`, `oneshot` et `telegram` jamais lus.
13. `chat_type` : `NULL`, `''` et `dm` lus ; `group` exclu.
14. `archived = 1`, `auto_archived = 1` ou `hidden = 1` exclus.
15. `role` : `tool` et `session_meta` exclus.
16. `display_kind` : `NULL` et `''` lus ; `hidden`, `failed_turn`, `internal_notification`, `steer` et `process_complete` exclus.
17. `_compressed_summary` : 0 lu, 1 exclu.
18. `active`/`compacted` : (1,0) et (0,1) lus, (0,0) exclu (P2).
19. `content` : `NULL`, `''` et un BLOB exclus. Un contenu non UTF-8 (octets écrits par `CAST(x'ff' AS TEXT)`) donne `utf8`, sans casser le lot.
20. Auteur : `user` → `unknown` ; `assistant` → `helios` pour `default`, `hermes` pour un autre profil ou pour `NULL`, `helios` pour `NEXUS_HERMES_PROFILE=mnema` quand `profile_name = mnema`.
21. `title` et `cwd` porteurs d'un secret factice (`"ghp_" + "A" * 36`) : masqués. Un message de 70 000 caractères : lu à 65 536, masqué puis coupé à 16 000, `truncated`. Un secret à cheval sur la 16 000ᵉ position est masqué entier.
22. `timestamp` à `NaN`, `inf` ou négatif → `field` ; plus vieux que la rétention → `old`, et le curseur avance au-delà.
23. Id de session hors motif (majuscules, 129 caractères) → `session_id`. Une référence signalée par `redact` est aussi sautée : par exemple un id en minuscules qui ressemble à un jeton, à choisir par l'implémenteur parmi les formes que `redact` signale, construit à l'exécution.
24. `redact("hermes-session:20261105_143022_a1b2c3/48213")` est intact (valeurs inventées, forme réelle `cli`) : c'est le test promis au §4.2 pour la PR 7.

Curseur, fenêtre, rattrapage :

25. Fenêtre vide au premier passage : `last_row_id = max_id`, `window_from_id = max_id + 1`, rien de lu. Un message ajouté ensuite est lu à la passe suivante, sans balayer l'historique.
26. Premier passage avec fenêtre : lecture depuis `start_id`, et les messages plus anciens ne sont pas lus.
27. `id` et `timestamp` inversés (un message à id élevé mais daté d'avant la rétention) : sauté `old`, curseur avancé.
28. Budget : 5 000 messages pour 2 000 par passe → trois passes, sans trou ni doublon (`message_count` exact). Idem avec un budget de lecture réduit (par exemple 1 Mio pour 300 messages de 10 Kio).
29. Exception côté `nexus.db` entre deux lots (monkeypatch de `store.write_groups` au deuxième appel) : `interrupted`, `db_error`, et la passe suivante finit sans doublon ni trou.
30. Fenêtre élargie (`since_days` de 7 à 31, rétention 31) : les messages de `[nouveau start, window_from_id)` sont lus une fois, par id décroissant, et `window_from_id` est abaissé. Un rattrapage plus grand que le budget finit en trois passes, y compris avec une exception entre deux lots. Une fenêtre inchangée ne relit rien (aucune ligne écrite à la passe suivante).
31. Fenêtre rétrécie : rien n'est relu et `window_from_id` reste.
32. Un écrivain ajoute des messages pendant la passe (crochet entre deux lots) : les lignes au-delà de `upto` sont lues à la passe suivante, sans doublon.
33. Base remplacée : une autre base au même chemin (autre `file_id`, par `os.replace`) → `db_replaced`. Les lignes Hermes de l'index sont supprimées puis relues, et un id réutilisé avec un autre texte ne garde pas l'ancien corps.
33 bis. Les messages les plus récents supprimés entre deux passes (`max_id < last_row_id`, même `file_id`) : pas de remise à zéro, l'index Hermes est gardé, `ids_behind` est compté, `last_row_id` ne recule pas, et un message ajouté ensuite (id plus grand que l'ancienne séquence) est lu à la passe suivante.
34. Empreinte des sources changée (curseur écrit avec une autre empreinte) → la fenêtre est relue, sans doublon.
35. Lignes non retenues seules au-delà de `last_row_id` (des `tool` par exemple) : le curseur avance jusqu'à `upto`, et la passe suivante ne les relit pas.
36. Le drapeau d'arrêt levé pendant l'analyse → `interrupted`, `stopping`. Les lots validés restent et la connexion est fermée.
37. `hermes_busy` : un écrivain en `PRAGMA locking_mode=EXCLUSIVE` qui a écrit une fois tient la base (le `BEGIN EXCLUSIVE` ordinaire ne bloque pas un lecteur en WAL) → `interrupted`, `hermes_busy`, rien de perdu. Le `busy_timeout` est court dans le test (constante remplacée par monkeypatch). **[vérifié ici]** : `BEGIN EXCLUSIVE` laisse lire, `locking_mode=EXCLUSIVE` donne `SQLITE_BUSY` au lecteur `mode=ro`. À défaut, injecter une `sqlite3.OperationalError("database is locked")` dans `fetch`.
38. Une table `messages` vide → fenêtre vide, curseur à `max_id = 0`.

Présence, purge :

39. Une session archivée chez Hermes après sa lecture : absente à deux passes complètes, `missing_since`, puis supprimée par la purge 24 h plus tard. Une session revenue avant les 24 h efface `missing_since`.
40. Une passe `unavailable` ou `incompatible` ne marque rien d'absent.
41. Un Hermes calme pendant plus de 24 h garde son curseur `state.db` (`state.listed` le nomme).
42. La rétention purge les messages Hermes trop vieux et remonte `window_from_id` au plus petit id restant, ou à `last_row_id + 1` si tout est purgé. Un élargissement de la fenêtre et de la rétention fait revenir les messages purgés ; un élargissement de la rétention seule, non (§6.6).
43. Une source désactivée (réglage retiré) : lignes et curseur Hermes purgés à la purge suivante (`loop.disabled`), et cachés de l'API dès le retrait du réglage (O3).

API et vue :

44. `/api/conversation-sources` montre Hermes `pending` puis `ok`, `enabled = true`, et ses comptes. `incompatible` est montré tel quel, avec son message, et `reader_not_shipped` n'apparaît plus.
45. `/api/conversations?source=hermes` liste la conversation lue (`channel = "cli"`, `external_ref = "hermes-session:<id>"`), et ses messages portent `author` `helios` ou `unknown`. Sans réglage, la liste est vide.
46. Aucun chemin dans `conversation-sources` ; les journaux ne portent ni chemin, ni id, ni contenu (`caplog` : aucun marqueur semé, aucun id de session inventé).

Tests changés par construction (comme à la PR 3) :
- `test_hermes_rows_stay_hidden_until_its_reader_ships` (`api_list`) devient `test_hermes_rows_are_hidden_without_their_setting_and_shown_with_it` ;
- `test_a_hermes_setting_is_disabled_until_its_reader_ships` (`api_sources`) devient `test_a_hermes_setting_shows_the_source_pending_then_read` ;
- `test_hermes_settings_are_ignored_neither_read_nor_purged` et `test_a_purge_leaves_hermes_rows_alone_until_their_reader_lands` (`retention`) deviennent « une base Hermes sans fichiers WAL (0 octet, donc `unavailable`, `hermes_idle`) n'est pas ouverte et ne marque rien d'absent » et « la purge traite les lignes Hermes comme celles des autres sources ».

## 11. Tâches dans l'ordre (TDD : le test d'abord, rouge, puis le code)

Chaque tâche finit par `(cd server && uv run pytest tests/test_conversations_*.py -q)` vert et un commit. Le hook n'exécute que les tests liés.

### Tâche 1 — Réglage des sources Hermes
- [x] Tests dans `test_conversations_settings.py` : défaut `("cli",)` ; vide et blancs = défaut ; `cli,cli` → `("cli",)` ; `acp`, `CLI`, `cli,`, `,`, `cli,telegram`, `cli,acp` et `x` × 9 refusés avec **le même** message, qui nomme la variable et ne contient aucune des valeurs reçues ; `Settings(conv_hermes_sources=())` et `("acp",)` refusés.
- [x] Code dans `config.py` (§9).

### Tâche 2 — Fausse base et lecture seule (condition d'arrêt du §15.2)
- [x] `tests/hermes_db_support.py` (écart : `tests/hermes_support.py` existe déjà, c'est le support de l'adaptateur Hermes de la PR #181 ; le nouveau fichier prend un autre nom). `HermesDb` y est tenu ouvert par défaut (`held=True`). `HermesDb(tmp_path)` crée `<tmp>/hermes/state.db` en WAL, avec les colonnes du §1 qu'on lit, les colonnes piégées du cas 9, `AUTOINCREMENT` et l'index `(session_id, timestamp)`. Il fournit :
  - `session(source="cli", chat_type=None, title=None, cwd=None, profile="default", archived=0, auto_archived=0, hidden=0) -> str`, dont l'id inventé suit la forme `cli` : `AAAAMMJJ_HHMMSS_<6 hex>`, tiré d'un compteur ;
  - `message(session, role, content, at, display_kind=None, summary=0, active=1, compacted=0) -> int` ;
  - `hold()`, un écrivain tenu ouvert ;
  - `release()` ;
  - `snapshot()`, qui rend les noms, le sha256 et le `mtime_ns` de `state.db`, et la taille du `-wal` ;
  - `fake_secret()`, repris de `conversations_support`.
- [x] Tests rouges dans `test_conversations_hermes_read.py`, **au niveau des fonctions de lecture seulement** (aucune passe n'existe encore) :
  - cas 1 : `check_companions`, `connect`, un `SELECT count(*) FROM messages`, puis la fermeture, sous un écrivain tenu ouvert ; même `snapshot()` avant et après ;
  - cas 2 et 3 : `check_companions` rend `hermes_idle`, et le dossier ne change pas ;
  - cas 4 : `check_root` et `check_companions` ;
  - cas 5 : `connect` ;
  - cas 6 : `connect` lève le refus `root_substituted` ;
  - cas 7 restreint à `connect` + `check_schema` (la trace d'une passe entière vient à la tâche 7) ;
  - cas 8 : après la sortie de `connect` ;
  - cas 10 et 11 : `check_schema` rend faux. L'état `incompatible` et l'absence de constat sont vérifiés à la tâche 7.
- [x] Code de `read_hermes.py` : `check_companions`, `connect` (gestionnaire de contexte), `check_schema` et les constantes SQL. **Si le cas 1 échoue sur `state.db` ou le `-wal`, s'arrêter (§15.2) : Hermes est reporté.**

### Tâche 3 — Extraction pure
- [x] Tests dans `test_conversations_hermes_parse.py`, sur `parse_row` seul (tuples construits à la main) :
  - cas 20 ;
  - cas 21 pour le masquage et la coupe à 16 000 (la borne de 65 536 est du SQL : tâche 4) ;
  - cas 22 pour `field` et `old` (l'avance du curseur : tâche 7) ;
  - cas 23 et 24.
- [x] Code de `parse_hermes.py`.

### Tâche 4 — Filtres SQL et lots
- [x] Tests (même fichier, sur la fixture) : cas 12 à 19, la borne de 65 536 caractères du cas 21, `fetch` borné par `max_rows` et `max_bytes` et qui rend `exhausted`, et le décodage ASCII de `present_sessions` (P13).
- [x] Code : `fetch`, `max_id`, `window_start_id` et `present_sessions` dans `read_hermes.py`.

### Tâche 5 — Plan du curseur
- [x] Tests purs de `plan_hermes` : nouveau départ (fenêtre vide ou non), suite, rattrapage, fenêtre rétrécie, empreinte changée, `file_id` changé, `max_id` en recul, `window_from_id` nul.
- [x] Code de `hermes_rules.py`.

### Tâche 6 — Écriture multi-sessions
- [x] Tests : `write_groups` écrit deux sessions et le curseur (`last_row_id`, `window_from_id`, `channel`) en une transaction ; une erreur au deuxième groupe ne laisse rien (ni message ni curseur). Les tests existants de `write_batch` passent sans changement.
- [x] Code de `state.py` et `store.py` (§6).

### Tâche 7 — Pilote de passe
- [x] Tests dans `test_conversations_hermes_ingest.py` : cas 25 à 38 (dont 33 bis), et au niveau de la passe :
  - la reprise des cas 2 (`unavailable`, `hermes_idle`), 6 et 10 (`incompatible`, sans curseur écrit ni `state.listed`) ;
  - le cas 7 sur une passe entière ;
  - l'avance du curseur au-delà d'une ligne `old` (cas 22).
- [x] Code de `ingest_hermes.py` (§5). `retention.drop_source` est publié à ce moment (P11).

### Tâche 8 — Présence et rétention
- [x] Tests dans `test_conversations_hermes_purge.py` : cas 39 à 43, plus les deux tests de `test_conversations_retention.py` réécrits par construction.
- [x] Code : `READ_SOURCES` et la remontée de `window_from_id` dans `retention.py` ; `state.listed["hermes"]` dans `ingest_hermes.py`.

### Tâche 9 — Boucle, vue des sources, API
- [x] Tests : cas 44 à 46. Les deux tests d'API réécrits par construction. Dans `test_conversations_loop.py`, une passe avec Hermes réglé appelle le lecteur, et une passe sans réglage ne l'appelle pas.
- [x] Code de `loop.py` et `sources_view.py` (§8) ; `DISABLED_HELP` dans `vocabulary.ts` (et son test s'il cite le texte).
- [x] `test_provenance_contract.py` passe sans changement (aucune route nouvelle).

### Tâche 10 — Masquage de bout en bout
- [x] Test : cas 9 (colonnes piégées jamais dans `nexus.db`). Puis, après une passe sur des messages qui portent des secrets factices (corps, titre, `cwd`), ni les octets de `nexus.db` ni ceux de son `-wal` ne les contiennent, et `GET /api/conversations/search?q=ghp_` ne rend rien. Une sauvegarde faite ensuite ne contient aucun corps Hermes (le retrait de la PR 1 suffit déjà ; on le vérifie).

### Tâche 11 — Docs
- [x] `docs/INTEGRATIONS.md` §3, puce **Hermes** :
  - lecture seule de `NEXUS_CONV_HERMES_DB` (`state.db`), et seulement quand Hermes tourne (P1) ;
  - source `cli` seule (`NEXUS_CONV_HERMES_SOURCES`), en `dm` ou sans type, ni archivée (`archived`, `auto_archived`) ni cachée ;
  - messages `user` (`auteur non vérifié`) et `assistant` (`helios` pour `NEXUS_HERMES_PROFILE`, sinon `hermes`) ; sautés : outils, `session_meta`, `display_kind` non vide, résumés de compression, lignes remplacées ;
  - limites : réécritures en place et titre changé après le dernier message non suivis ; une session désarchivée n'est pas relue (la relire : désactiver la source, attendre la purge qui efface son index et son curseur, puis la réactiver ; réactivée avant, `plan_hermes` reprend après `last_row_id`) ;
  - retirer la mention « Hermes (PR 6) à venir ».
- [x] `docs/SECURITY.md` §2 : Hermes en lecture seule (`mode=ro`, `query_only`, aucun `PRAGMA` d'écriture), connexion jamais ouverte quand le WAL manque, colonnes nommées sur deux tables.
- [x] `README.md` : la ligne des conversations cite `NEXUS_CONV_HERMES_SOURCES` (`cli` seul admis).
- [x] `docs/DATA-MODEL.md` (`conversation_cursors`) : pour Hermes, `head_sha256` garde l'empreinte de la liste des sources (P10).
- [x] Cadrage :
  - §3.3 et §3.4 : chiffres du §1, `active`/`compacted`, forme des ids, `kanban` probable pour les runs de Nexus ;
  - §4.2 : forme relevée et règle de la PR 7 (P7) ;
  - §5.3 : P1, P4 et P5 ;
  - §6.2 : P3 ;
  - §6.5 : P2 ;
  - §6.6 : P8, P9 et P11 ;
  - §16, nouvelle entrée « Plan de la PR 6 (2026-12-05) » avec P1 à P14.
- [x] `DECISIONS.md` : addendum d'ADR-025 D8 (2026-12-05), « choisi par l'agent sous la délégation totale de Loïc du 2026-11-25 », qui résume P1, P2, P6, P8 et P11.

### Tâche 12 — Vérifications finales
- [ ] `pnpm test`, `pnpm lint`, `pnpm --dir web build`, `pnpm check:size`.
- [ ] Essai réel, par le fil principal (carte blanche du 2026-11-10), sans afficher de valeur : `NEXUS_CONV_HERMES_DB` pointe sur la vraie base dans un `NEXUS_DATA_DIR` jetable, et une passe tourne. Contrôles :
  - la liste des noms du dossier `hermes` est la même avant et après (seuls les fichiers de Hermes changent, par Hermes lui-même) ;
  - état `ok`, 0 message écrit avec la fenêtre de 31 jours (P14) ;
  - avec `NEXUS_CONV_SINCE_DAYS` et `NEXUS_CONV_RETENTION_DAYS` larges : environ 215 messages, des comptes seulement.
  
  Le `NEXUS_DATA_DIR` jetable est effacé ensuite.
- [ ] Le corps de la PR suit la checklist : §1 (masquage, journaux sans chemin ni id), §2 (réglage refusé sans écho), §3 (curseur et lots idempotents, écrivain concurrent), §4 (intervalle couvert d'un seul tenant), §5 (`source` et `measured_at` inchangés), §6 (vue : seul `DISABLED_HELP` change).

## 12. Écartés (une ligne chacun)

- `hermes sessions export` : la même commande porte `--upload`, `--public` et `--delete-after-verified` (C6).
- `immutable=1` quand le WAL manque : lecture périmée ou incohérente si Hermes redémarre pendant la passe (P1).
- Copier `state.db` pour la lire : 554 Mo par passe, et une copie de messages privés de plus sur le disque (§15.2 : « on n'invente pas de copie »).
- Réutiliser `passes.run_pass` : il énumère des fichiers, et un lot ne porte qu'une session.
- `external_id = message_uid` pour dédoublonner : casse la remontée de `window_from_id` (`CAST(external_id AS INTEGER)`) et la forme de la référence de la PR 7 ; inutile tant que seule `cli` est lue (P2, P6).
- Lire `schema_version` : une troisième table, contraire au §5.3 ; les colonnes suffisent (P4).
- `min(id) WHERE timestamp >= ?` sans jointure : 2,3 s de parcours de la base vivante à chaque passe (P3).
- Admettre les six sources relevées dans `NEXUS_CONV_HERMES_SOURCES` : leurs ids de 70 caractères sont masqués dans une référence, et elles ont des doublons (P6).
- Suivre `sessions.transcript_revision` pour relire une session réécrite : il faudrait un curseur par session, pour 5 sessions `cron` vues et aucune `cli` (limite connue).

## 13. Écarts d'exécution (implémenteur, 2026-12-05)

- Fixture : `tests/hermes_db_support.py`, pas `tests/hermes_support.py`, qui existe déjà (support de l'adaptateur Hermes, PR #181).
- `fetch`, `max_id`, `window_start_id` et `present_sessions` ont été écrits avec la tâche 2 (même module) ; leurs tests de la tâche 4 sont donc passés verts du premier coup.
- `SessionMeta.channel` et les champs Hermes de `CursorWrite` (`last_row_id`, `window_from_id`, `covered_since` facultatif) sont entrés avec la tâche 3, dont `parse_hermes` a besoin.
- `parse_row` prend un cache `metas` (titre et dossier masqués une fois par session et par passe) ; un rôle hors liste blanche donne `field`.
- Tâche 7 : les tests sont dans `test_conversations_hermes_ingest.py` (refus, SQL émis, curseur, budgets, arrêt, erreurs) et `test_conversations_hermes_window.py` (cas 30 à 34), avec les aides communes dans `tests/hermes_pass_support.py`. Le budget de messages se décompte par ligne lue (borne le travail même quand des lignes sont sautées). Le cas 37 tient la base par l'écrivain de la fixture lui-même en `locking_mode=EXCLUSIVE` : un second écrivain ne peut pas prendre le verrou exclusif tant que le premier tient le `-shm`. Une erreur SQLite autre qu'occupée avant la fin du contrôle du schéma donne `unavailable`, `hermes_open` ; après, `interrupted`, `hermes_error`. Sans lot écrit, le curseur n'est écrit que s'il change (aucune écriture dans `nexus.db` pour un Hermes calme).
- Tâche 8 : `loop.py` (`disabled` avec Hermes, passe Hermes dans `_tick`) est entré ici plutôt qu'à la tâche 9, car le test réécrit de `test_conversations_retention.py` passe par `tick`. Le cas 43 côté purge est vérifié dans `test_conversations_hermes_purge.py` ; le masquage dans l'API sans réglage reste à la tâche 9.
- Tâche 9 : les cas 45 et 46 sont dans `test_conversations_hermes_api.py` (passe réelle par `tick`, journaux contrôlés par `caplog`). `without_roots` (support des tests d'API) retire aussi `conv_hermes_db`. Le test web de `SourcesPanel` qui citait `reader_not_shipped` montre maintenant un Hermes désactivé sans code, et son aide cite `NEXUS_CONV_HERMES_DB`.
