# Conversations, lot 2 — PR 2 : API du chat natif (discussions, envoi mis en file, tâche née d'un message) — plan d'implémentation

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal :** ouvrir le chat natif par l'API, **sans aucun appel à Hermes** : créer, lister, lire, chercher et supprimer une discussion ; écrire un message sortant `queued` (masquage, confirmation par empreinte SHA-256, `client_key`, un seul message en cours par discussion, au plus 4 tours en cours, 30 envois par heure) ; créer une tâche depuis un message natif (`nx-chatmsg-<n>`) ; état du canal sans `attach`. Toutes les routes sont réservées aux humains. Il n'y a pas encore de travailleur : un message reste `queued`, et passe `failed` `restart_not_sent` au démarrage suivant.

**Architecture :** deux routeurs (`chats/api.py` pour les lectures, `chats/api_send.py` pour les écritures) qui partagent leurs dépendances (`chats/http.py`) ; un module pur pour le texte sortant (`chats/compose.py`) ; les lectures dans `chats/queries.py`, les écritures et leurs transactions dans `chats/store.py` ; la table des gestes dans `chats/states.py` (pure, aucun geste exposé dans cette PR) ; `permissions.check_chats` ; `to_task.create_from_chat_message` ; le balayage de démarrage dans le lifespan. Aucune migration, aucun processus, aucun WebSocket, aucun événement.

**Tech Stack :** Python 3.13, FastAPI, SQLAlchemy 2.1.1 (pysqlite en mode de transaction hérité), pytest (`uv run --directory server pytest`). Aucun changement côté web (la vue est la PR 5).

**Spec :** `docs/superpowers/specs/2026-12-06-conversations-lot2-design.md` (§3, §4.5, §4.8, §5, §7.1, §7.3, §7.4, §8, §10 cas 2, 3, 7, 9 à 11, §11 ligne PR 2, §15), ADR-027 dans `DECISIONS.md`, plan de la PR 1 (`2026-12-07-conversations-lot2-pr1.md`, M1 à M14). Il n'y a **pas de `CONTEXT.md`** à la racine (constaté de nouveau le 2026-12-07) : les décisions viennent de `DECISIONS.md` (ADR-005, -006, -020, -023, -024, -025, -027).

Légende :
- **[vérifié ici]** : lu ou mesuré les 2026-12-07 et 2026-12-08 dans l'arbre de travail de `F:\Projet\Nexus` (`master` à `9f288c0`, PR 1 fusionnée), avec l'environnement installé (`uv run`).
- **[à vérifier]** : à prouver par l'implémenteur, en général par le test qui le porte.
- **Décisions N1 à N25 (§2)** : **choisies par l'agent sous la délégation totale de Loïc du 2026-11-25** (ADR-024), avec l'option la plus restreinte et la plus réversible ; rédigées par un subagent, **confirmées par le fil principal le 2026-12-08** avant `implementer` (ADR-024 réserve la délégation au fil principal).

---

## 0. Préalables

- [ ] La PR 1 (#233, migration `0012_chats`) est fusionnée sur `master` (`9f288c0`). Branche `feat/230-chat-api` partie de `master` à jour (nom du §11 du cadrage, issue #230).
- [ ] Le corps de la PR porte `Refs #230` (pas `Closes` : cinq PR suivent).
- [ ] La PR touche les permissions et la concurrence de l'envoi : ce plan tient lieu de passe `architect` (AGENTS.md, « Model routing ») ; le fil principal relit N1 à N25 avant de lancer `implementer`.
- [ ] Commits depuis le checkout principal, pas depuis un worktree (le hook husky n'y tourne pas).

## 1. Constats sur le code (2026-12-07) **[vérifié ici]**

1. **Mode de transaction hérité.** SQLAlchemy 2.1.1, Python 3.13.15, SQLite 3.53.1 : la connexion pysqlite a `autocommit = -1` (`LEGACY_TRANSACTION_CONTROL`) et `isolation_level = ''` ; après un `SELECT`, `in_transaction` est faux. Un `BEGIN` (différé) n'est émis qu'avant la première écriture. Conséquences : une lecture faite avant l'`INSERT` ne tient **ni verrou ni instantané** (un compte lu avant peut être périmé au moment d'écrire) ; mais la **première écriture** d'une transaction prend le verrou d'écriture en réessayant sous le délai d'attente (5 s par défaut), avec un instantané frais, et toute lecture qui la suit dans la même transaction voit l'état validé le plus récent (personne d'autre ne peut valider tant que le verrou est tenu). La checklist (§3) s'appuie déjà sur ce mode.
2. **`redact` masque des clés ordinaires.** `uuid4().hex` (32 hex), `token_hex(32)`, `token_urlsafe(24)` et un SHA-256 hexadécimal sont masqués (`high_entropy`) ; un UUID **avec tirets** (36 caractères) et `"a" * 8` ne le sont pas : **0 sur 10 000** UUID v4 avec tirets tirés par `random.Random(230)` sont signalés. `chats_support.key()` (PR 1) rend `uuid4().hex` : bon pour le SQL brut, refusé par l'API si l'on suit le précédent des runs (N5).
3. **`runs.service.create_run`** est le modèle de l'idempotence : `known()` relit `(acteur, client_key)`, un rejeu identique rend la ligne (200), une clé réutilisée pour autre chose est refusée (`client_key_reused`) ; sur `IntegrityError`, `rollback` puis relecture, jamais l'analyse du message d'erreur. Les runs refusent une clé que `redact` changerait (`secret_in_client_key`).
4. **`conversations/api.py` fait 356 lignes** : le chat a ses propres routeurs. Réutilisables tels quels : `queries.Position` (curseurs `c1.`/`m1.`), `search.build_match`, `search.cut_snippet`, `passes.db_code`, `to_task.MessageTaskIn`, `masking.mask_field`, `retention.checkpoint`. **Non réutilisables** : `search.run` et son `_SQL` (liés à `conversation_fts`), `queries.message_page` (lié aux colonnes de `ConversationMessage`, N16).
5. **`no_store` en dépendance ne couvre pas une erreur** : un `HTTPException` construit sa propre réponse ; le 409 `redaction_confirm_required` doit poser `Cache-Control: no-store` lui-même. De même, une route qui **rend** un `Response` construit à la main perd les en-têtes posés par une dépendance (FastAPI ne les fusionne que dans la réponse qu'il construit) **[à vérifier par le test]** : le `DELETE` déclare `status_code=204` et rend `None`.
6. **Un corps JSON mal formé** est décodé et refusé (422 `json_invalid`) par FastAPI **avant** les dépendances, donc avant le 403 (constat de la PR 7 du lot 1).
7. **`test_provenance_contract.py`** (193 lignes) parcourt toutes les routes `GET /api/…` et remplit les paramètres de chemin **par leur nom** depuis `seed()` : `{msg_ref}` y vaut déjà `nx-msg-<n>` (lot 1). Les routes du chat prennent donc des noms distincts (`{chat_ref}`, `{chat_msg_ref}`, N24). `test_auth_enforcement.py` exige le jeton sur toute route nouvelle sans rien changer.
8. **`settings.hermes_bin` pointant vers un fichier absent** n'enregistre aucun adaptateur (`shutil.which` rend `None`) et ne lance rien : les tests règlent `hermes_bin = str(tmp_path / "pas-de-hermes")` pour allumer le canal (M13).
9. **La boucle du lot 1 retente le point de contrôle à chaque passe** (`state.checkpoint_pending`, `retention.checkpoint` sur 0,25 s), qu'aucune racine soit réglée ou non : la suppression d'une discussion peut lui confier un point de contrôle occupé (N18).
10. Tailles : `app.py` 276, `permissions.py` 99, `conversations/queries.py` 179, `conversations/to_task.py` 52, `tests/chats_support.py` 113, `tests/conftest.py` 303, `tests/test_provenance_contract.py` 193. Seul `demo_agent.py` figure dans `file-size-baseline.json`.

## 2. Décisions de la PR 2 (précisions et corrections du cadrage)

Toutes **choisies par l'agent sous la délégation totale de Loïc du 2026-11-25** (ADR-024), confirmées par le fil principal le 2026-12-08 ; reportées au cadrage (tâche 9).

- **N1 — Découpage.** `chats/http.py` (dépendances communes et erreurs), `chats/schemas.py` (modèles Pydantic d'entrée et de sortie), `chats/compose.py` (pur : règles du texte sortant, masquage, empreinte), `chats/states.py` (pur : gestes par état), `chats/queries.py` (lectures), `chats/store.py` (écritures et leurs transactions), `chats/api.py` (routes de lecture), `chats/api_send.py` (routes d'écriture). Deux routeurs avec les **mêmes** dépendances (`*Authenticated`, `human_chat_actor`, `no_store`), inclus dans `app.py` lecture puis écriture.
- **N2 — `permissions.check_chats(actor)`** : 403 `human_only`, « discussions : réservées aux humains (messages privés de Loïc) », en dépendance de routeur, avant toute validation et toute lecture, comme `check_conversations`.
- **N3 — Ordre canonique des contrôles de `POST /api/chats/{chat_ref}/messages`** (chaque paire voisine a son test, cas 24) :
  1. 403 `human_only` (dépendance) ; avant lui seulement le 422 `json_invalid` d'un JSON mal formé (constat 6) ;
  2. 422 de forme (Pydantic : champ inconnu, types, motif de `client_key` et de `confirm_redacted_sha256`, demi-paire UTF-16) ;
  3. 404 `not_found` « discussion introuvable » ;
  4. 422 sur le texte brut : `text_empty`, `text_invalid`, `text_too_long` (N4) ;
  5. 422 `secret_in_client_key` (N5) ;
  6. masquage, puis 422 `text_too_long` et `text_empty` sur le texte masqué (N4) ;
  7. rejeu : 200 avec le message existant, ou 409 `client_key_reused` (N6) ;
  8. 409 `channel_disabled` (N12) ;
  9. 409 `profile_changed` (N11) ;
  10. 409 `reply_pending` ou `turn_unsettled` (lecture préalable) ;
  11. 409 `chat_capacity` (lecture préalable) ;
  12. 429 `chat_rate_limited` (lecture préalable) ;
  13. 409 `redaction_confirm_required` (N7) ;
  14. transaction d'écriture (N9), qui refait 10 à 12 sous le verrou → 202.

  Principe (celui du cadrage pour `text_too_long`, étendu) : Loïc ne confirme jamais un texte qui serait refusé ensuite ; d'où les refus d'état (8 à 12) **avant** la confirmation (13).
- **N4 — Texte sortant** (`compose.check_raw`, `compose.mask`) : le texte n'est **jamais** retaillé ni réécrit (ce qui est stocké est ce qui part, au masquage près). Vide = `text.strip() == ""` → `text_empty`. Caractères de contrôle C0 hors `\t`, `\n`, `\r`, et `\x7f` → `text_invalid` (« texte : caractère de contrôle interdit ») : NUL casserait le CHECK, `\x02`/`\x03` sont les marques de `snippet()`, et les retirer changerait le texte en silence. Longueur en points de code (comme `length()` de SQLite) : plus de 8 000 → `text_too_long`, vérifié **avant** `redact` (pas de plafond Pydantic, qui rendrait le 422 générique au lieu du code ; la mesure est en O(1), `redact` ne tourne jamais sur un texte trop long). Puis `masked = secrets.redact(text)[0]` ; plus de 8 000 → `text_too_long` ; texte changé par le masquage **et** fait seulement de marques `[REDACTED]` et de blancs → `text_empty` (un tour de Helios pour rien). Empreinte : `hashlib.sha256(masked.encode("utf-8")).hexdigest()` ; elle n'entre jamais dans `redact` (qui la masquerait, constat 2), dans un journal ni en base.
- **N5 — `client_key`** : motif Pydantic `^[A-Za-z0-9_-]{8,64}$` sans retaille (une espace est un 422) ; une clé que `redact` changerait est refusée, comme pour les runs, sous le **même code** `secret_in_client_key` (« client_key : ne doit contenir aucun secret ; un UUID avec tirets convient »), sans recopie, mais en **422** et non en 409 comme `runs.service` : c'est une valeur d'entrée choisie par le client, pas un conflit d'état, et le cadrage range les refus d'entrée du chat en 422 (écart voulu). Raison : la clé est stockée et comparée ; masquée, deux clés deviendraient égales (checklist §1). Conséquences : la PR 5 envoie `crypto.randomUUID()` (36 caractères, avec tirets) ; les tests de l'API prennent `str(uuid.uuid4())` (`chats_support.api_key()`), `key()` reste au SQL brut.
- **N6 — Rejeu.** Contrôlé après le masquage et **avant** tout refus d'état et la confirmation : une fois accepté, le premier message tient lui-même la discussion, un rejeu contrôlé plus tard recevrait `reply_pending`. Même `(discussion, client_key)` et même corps masqué → **200** avec le message tel qu'il est maintenant (y compris `failed` `restart_not_sent`), sans exiger `confirm_redacted_sha256` (le corps stocké a déjà été confirmé ou n'avait rien à masquer), même canal éteint. Corps différent → 409 `client_key_reused`, rien n'est écrit. Un rejeu ne crée aucune ligne et ne compte pas dans le débit.
- **N7 — Confirmation du masquage.** Exigée si `masked != text` : absente ou différente de l'empreinte recalculée → 409 `{code: "redaction_confirm_required", message, redacted_text, redacted_sha256}` avec `Cache-Control: no-store` (constat 5), rien n'est écrit, rien n'est journalisé. **Toute empreinte fournie** doit égaler l'empreinte recalculée, même quand le masquage ne change rien (lecture littérale du §3.4 et du cas 7 du §10, et l'option la plus stricte) : une empreinte périmée dit que le texte a changé depuis le dialogue, donc nouveau 409 avec le texte (masqué, ici identique au texte reçu) et son empreinte. Sans empreinte et sans masquage, pas de 409. Motif Pydantic de l'empreinte : `^[0-9a-f]{64}$`.
- **N8 — Refus d'état avant la confirmation** (N3, étapes 8 à 12), puis refaits sous le verrou (N9) : la lecture préalable n'est qu'un confort pour l'ordre des codes ; la vérité est la transaction.
- **N9 — Transaction « écrire d'abord, compter ensuite ».** Première écriture : l'`INSERT` du message (`flush`), qui prend le verrou avec un instantané frais (constat 1). Puis, dans la même transaction : capacité (messages `queued`, `submitting`, `admitted` de toutes les discussions, le nôtre compris) > 4 → `rollback`, 409 `chat_capacity` ; débit (N10) > 30 → `rollback`, 429 ; puis `UPDATE chat_threads SET message_count = (SELECT count(*) …), last_message_at = :at` ; `commit` → 202. Sur `IntegrityError` : `rollback`, puis relecture dans cet ordre, sans analyser le message de SQLite : `(discussion, client_key)` trouvé → rejeu (N6) ; discussion absente → 404 (clé étrangère : supprimée entre-temps) ; un message en cours → `turn_unsettled` s'il est `unknown`, sinon `reply_pending` ; rien de tout cela (le message en cours vient de se conclure) → 409 `reply_pending`, l'interface relit. `OperationalError` (verrou tenu plus de 5 s) → 503 `index_busy`. La capacité devient exacte à la route aussi ; elle **reste** tenue par le travailleur en PR 3 (cadrage §4.8) : ne pas l'y retirer.
- **N10 — Ce qui compte comme un envoi (30 par heure).** Toute ligne sortante dont `created_at` est dans l'heure glissante (`created_at > now − 3600 s`, strict), quel que soit son état (`failed` `restart_not_sent` compris), toutes discussions confondues. Ne comptent pas : un rejeu, une requête refusée (rien n'est écrit), les messages entrants, ceux d'une discussion supprimée (limite assumée : le débit est un garde-fou contre une interface qui boucle, pas un quota). `Retry-After` = `ceil(plus ancien created_at de la fenêtre + 3600 s − now)`, au moins 1, en secondes entières. Le passage `failed → queued` de Réessayer (PR 4) ne crée pas de ligne : la PR 4 dira s'il compte. Balayage sans index sur `created_at` (aucune migration ici ; volume humain) **[à mesurer si lent]**.
- **N11 — `profile_changed`** : la route **compare** seulement — `hermes_session_id IS NOT NULL AND hermes_profile IS DISTINCT FROM settings.hermes_profile` → 409 — et n'écrit jamais `hermes_profile` : le travailleur de la PR 3 le pose avec `hermes_session_id` au premier `session.create`. En PR 2, seul un test qui sème les colonnes atteint ce refus.
- **N12 — Canal éteint.** `chats.settings.gateway_enabled(app.state.settings)` lu à chaque requête. Il ne refuse (409 `channel_disabled`) que `POST /api/chats` et l'envoi ; un message vers une discussion dont `channel` n'est pas dans `CHANNELS`, ou dont l'agent n'est pas servi par ce canal, aussi. Les lectures, la suppression et la tâche marchent canal éteint : c'est de la vérité, Loïc la relit et la supprime après avoir éteint le canal.
- **N13 — Gestes exposés.** `states.actions_for(state, code)` rend la table du §7.2 (`failed` → `retry` ; `admitted` → `stop` ; `unknown` → `readback` pour `reply_timeout`, `submit_lost`, `restart_in_flight`, `foreign_rows`, `gateway_refused`, `stop` pour `reply_timeout`, `resolve_lost` pour `turn_lost`, `abandon` pour tout code) ; ce qui est servi est filtré par `AVAILABLE_ACTIONS = frozenset()` dans cette PR (la PR 3 y ajoute `abandon`, la PR 4 le reste) : l'interface ne propose jamais un geste dont la route n'existe pas. Le détail d'une discussion porte `current_outgoing` = le message sortant en cours s'il y en a un, sinon le dernier sortant par id (après un Réessayer de la PR 4, l'en-cours n'est pas forcément le dernier), et `pending_actions` = ses gestes servis.
- **N14 — `GET /api/chat-channels` sans `attach`.** Un élément `hermes-gateway` : `agents: ["helios"]`, `enabled`, `state` `disabled` ou `pending` (allumé, jamais vérifié), `code` `channel_off` (interrupteur absent ou `0`), `hermes_bin_missing` (interrupteur seul, M13) ou nul, `last_check_at` nul, `source: "nexus.settings"`, `measured_at`. Aucun processus, aucune URL, aucun port, aucun chemin, aucun profil. La PR 3 ajoute la vérification par `attach` et les autres états (`ok`, `unavailable`, `outdated`, `incompatible`), avec `source: "hermes-gateway"`.
- **N15 — `POST /api/chats`** : `{agent: Literal["helios"], title?: Title | None}` (Pydantic : `title` retaillé, 1 à 200 caractères bruts) ; titre stocké par `masking.mask_field(title, TITLE_MAX)` (contrôles retirés, masqué, retaillé, coupé sans casser une marque ; blanc → nul), jamais envoyé à Hermes. `channel = "hermes-gateway"`, `created_by` = acteur, `created_at = last_message_at = now()`, `message_count = 0`. 201. Pas de `client_key` pour une discussion (il faudrait une colonne, donc une migration) : un double clic crée deux discussions vides, que Loïc supprime ; l'interface désactive le bouton pendant la requête.
- **N16 — Pagination partagée.** `conversations/queries.py` reçoit `ordered_page(session, model, mine, *, after, before, limit)` (colonnes `model.at`, `model.id`), extraite de `message_page`, qui devient un appel de trois lignes à signature inchangée ; tous les tests du lot 1 restent verts sans changement. La liste des discussions suit `list_page` (même forme, sa propre requête : `last_message_at` n'est jamais nul, M3).
- **N17 — Recherche.** `chats/queries.search` a son propre SQL sur `chat_fts` (jointures `chat_messages`, `chat_threads`), `snippet(chat_fts, 0, char(2), char(3), '…', 24)`, ordre `bm25` puis `id` décroissant ; `search.build_match` et `search.cut_snippet` importés. `q` de 1 à 200, `limit` de 1 à 50 (20 par défaut), comme le lot 1.
- **N18 — `DELETE /api/chats/{chat_ref}`.** Corps `{"confirm": true}` (`Literal[True]`, sinon 422). Une seule transaction : `DELETE FROM chat_threads WHERE id = :id AND NOT EXISTS (SELECT 1 FROM chat_messages WHERE thread_id = :id AND direction = 'out' AND state IN ('submitting', 'admitted')) RETURNING message_count` (première écriture, atomique ; `message_count` est exact, recalculé à chaque écriture de message), puis `INSERT INTO chat_fts(chat_fts) VALUES('rebuild')` (la commande `'delete'` de FTS5 laisse les termes dans les segments jusqu'au `rebuild`) ; `commit`. Puis `retention.checkpoint(settings.db_path)` ; s'il est occupé, `app.state.conversations.request_checkpoint()` : un `threading.Event` que `_tick` consomme (`clear()`, puis `state.checkpoint_pending = True`) juste avant son étape de point de contrôle, sous son propre verrou ; la route n'écrit jamais `state.checkpoint_pending` elle-même (la passe en cours l'écraserait par `not checkpointed`). Un événement levé après la consommation reste levé pour la passe suivante ; au pire, le contrôle du `-wal` au redémarrage le reprend (constat 9). Aucune ligne supprimée → relecture : discussion absente → 404, sinon 409 `reply_pending`. Un `queued` ou un `unknown` n'empêche pas la suppression (cadrage §7.1) ; la PR 3 prendra un `queued` par un `UPDATE … WHERE state = 'queued'` conditionnel, qui ne trouvera rien. 204 (décorateur, la route rend `None`, constat 5) ; un second `DELETE` → 404 (checklist §3). Une ligne de journal INFO à mots fixes : `chat : discussion nx-chat-<n> supprimée par <acteur> (<m> messages)`.
- **N19 — Tâche née d'un message natif.** `to_task.create_from_chat_message(session, message_id, body, actor)` : lecture du message (404 rapide), `service.create_task` (son `flush` est la première écriture : verrou), puis, **dans la même transaction**, relecture de l'existence du message ; disparu (discussion supprimée entre-temps) → `rollback`, 404, aucune tâche. Données : `origin = origin_message_ref = "nx-chatmsg-<n>"`, `origin_message_id` nul (il vise l'index du lot 1). Tout message est admis, quelle que soit sa direction ou son état (le texte de Loïc reste le sien même non envoyé). Route `POST /api/chats/messages/{chat_msg_ref}/tasks`, 201, `TaskOut` ; `MessageTaskIn` réutilisé (quatre champs, rien du message recopié, C12).
- **N20 — Balayage de démarrage.** `store.mark_restart(factory) -> int` : `UPDATE chat_messages SET state = 'failed', state_code = 'restart_not_sent', settled_at = :now WHERE direction = 'out' AND state = 'queued'`, appelé dans le lifespan juste après `supervisor.mark_lost`, avant le `yield`, canal allumé ou non. Il ne touche ni `submitting`, ni `admitted`, ni `unknown` (règles de la PR 3, qui ne peuvent pas exister avant elle). Une ligne de journal fixe quand le compte est non nul.
- **N21 — Erreurs de base.** `http.db_errors(route)`, comme `index_errors` du lot 1 : 503 `index_busy` (`Retry-After: 1`) ou 500 `index_error`, messages « discussions : base occupée, réessaie dans un instant » et « discussions : base illisible », ligne de journal `chats api : <route> (<code>, <nom>)` sans SQL ni paramètre. Les `IntegrityError` attendues sont traitées dans `store` avant d'y arriver.
- **N22 — Sorties.** `source = "nexus.db"`, `measured_at = now()` à la lecture (comme les runs). Jamais servis : `hermes_session_id`, `hermes_profile`, `transcript_cursor`, `admission_id`, `hermes_row_id`, `client_key`. Un message : `id`, `thread`, `direction`, `author`, `at`, `body`, `redacted`, `truncated`, `state`, `state_code`, `in_reply_to` (référence ou nul), `cursor` (`m1.`), `source`, `measured_at`.
- **N23 — Journaux.** Jamais un texte, un titre, une empreinte, une clé ; seulement `nx-chat-`/`nx-chatmsg-`, des comptes, des codes fixes et l'acteur du jeton (une valeur connue, pas reçue).
- **N24 — Noms des paramètres de chemin** : `{chat_ref}` (`nx-chat-<n>`, motif `nx-chat-[1-9][0-9]{0,11}` en `fullmatch`, ASCII) et `{chat_msg_ref}` (`refs.parse_chat_message_ref`), distincts du `{msg_ref}` du lot 1 (constat 7).
- **N25 — Ni WebSocket ni journal d'événements** (L19, §5.3) : aucune écriture dans `events`, rien pour `live.changes_since` ; seule la tâche née d'un message passe par l'historique des tâches, comme au lot 1.

## 3. Fichiers

| Fichier | Action | Lignes prévues |
|---|---|---|
| `server/src/nexus/chats/http.py` | nouveau : `human_chat_actor`, `no_store`, `db_errors`, `parse_chat_ref`, réponses 404 fixes, `NO_STORE` | ~90 |
| `server/src/nexus/chats/schemas.py` | nouveau : `ChatIn`, `ChatMessageIn`, `ChatDeleteIn`, `ChatThreadOut`, `ChatDetailOut`, `OutgoingStateOut`, `ChatMessageOut`, pages, `ChatHitOut`, `ChatPlaceOut`, `ChannelOut` | ~150 |
| `server/src/nexus/chats/compose.py` | nouveau, pur (N4, N5, N7) | ~90 |
| `server/src/nexus/chats/states.py` | nouveau, pur (N13) | ~50 |
| `server/src/nexus/chats/queries.py` | nouveau : liste, détail, page, recherche, place, comptes | ~200 |
| `server/src/nexus/chats/store.py` | nouveau : `create_thread`, `enqueue`, `delete_thread`, `mark_restart` (N9, N18, N20) | ~240 |
| `server/src/nexus/chats/api.py` | nouveau : routes de lecture | ~200 |
| `server/src/nexus/chats/api_send.py` | nouveau : `POST /api/chats`, envoi, `DELETE`, tâche | ~200 |
| `server/src/nexus/permissions.py` | `check_chats` (N2) | 99 → ~112 |
| `server/src/nexus/conversations/queries.py` | `ordered_page` extraite (N16) | 179 → ~190 |
| `server/src/nexus/conversations/to_task.py` | `create_from_chat_message` (N19) | 52 → ~90 |
| `server/src/nexus/conversations/loop.py` | `request_checkpoint()` et sa consommation dans `_tick` (N18) | 112 → ~122 |
| `server/src/nexus/app.py` | deux routeurs, `mark_restart` au démarrage | 276 → ~284 |
| `server/tests/chats_support.py` | `chat_settings`, `api_key`, `new_thread`, `send`, `seed_out`, `db_bytes` | 113 → ~200 |
| `server/tests/test_chats_access.py` | nouveau : cas 1 à 8 | ~190 |
| `server/tests/test_chats_compose.py` | nouveau : cas 9 à 14 | ~170 |
| `server/tests/test_chats_threads.py` | nouveau : cas 15 à 22 | ~300 |
| `server/tests/test_chats_send.py` | nouveau : cas 23 à 32 | ~520 |
| `server/tests/test_chats_rate.py` | nouveau : cas 33 à 35 | ~200 |
| `server/tests/test_chats_send_races.py` | nouveau : cas 36 à 41 | ~260 |
| `server/tests/test_chats_read.py` | nouveau : cas 42 à 45 | ~380 |
| `server/tests/test_chats_states.py` | nouveau : cas 46 | ~70 |
| `server/tests/test_chats_delete.py` | nouveau : cas 47 à 54 | ~300 |
| `server/tests/test_chats_to_task.py` | nouveau : cas 55 à 60 | ~240 |
| `server/tests/test_chats_restart.py` | nouveau : cas 61 à 63 | ~130 |
| `server/tests/test_provenance_contract.py` | discussions et messages semés, `QUERY` de `/api/chats/search`, canal allumé (constat 7) | 193 → ~215 |
| Docs | SECURITY §2, §3 ; cadrage §7, §12 ; DATA-MODEL §2.8 (tâche née de `nx-chatmsg-`) | — |

Aucun fichier ne dépasse 400 lignes (600 pour un test). `test_chats_send.py` est le plus gros : au-delà de 600, les cas 25 et 26 (confirmation, rejeu) partent dans `test_chats_send_confirm.py`. `chats/store.py` au-delà de 300 : `delete_thread` part dans `chats/erase.py`.

## 4. Routes

Routeur de lecture (`chats/api.py`), dans cet ordre de déclaration (les chemins fixes avant `{chat_ref}`) :

| Route | Réponse |
|---|---|
| `GET /api/chats?before=&limit=` | `{chats: [ChatThreadOut], next_cursor}` ; `last_message_at`, `id` décroissants ; `c1.` ; `limit` 1 à 100 (50) |
| `GET /api/chats/search?q=&limit=` | `{hits: [ChatHitOut]}` (N17) : `message`, `thread`, `thread_title`, `snippet`, `at`, `author`, `direction`, `rank`, `thread_cursor`, `source`, `measured_at` |
| `GET /api/chats/messages/{chat_msg_ref}` | `ChatPlaceOut` : `message`, `thread`, `thread_cursor`, sans corps ; pour un sortant `state`, `state_code`, `actions` (servis, N13), nuls pour un entrant |
| `GET /api/chats/{chat_ref}` | `ChatDetailOut` = `ChatThreadOut` + `current_outgoing` (`{message, state, state_code}` ou nul) + `pending_actions` (N13) |
| `GET /api/chats/{chat_ref}/messages?after=&before=&limit=` | `{thread: ChatThreadOut, messages: [ChatMessageOut], more_before, more_after}` ; `m1.` ; `cursor_conflict` ; `limit` 1 à 200 (100) |
| `GET /api/chat-channels` | `{channels: [ChannelOut]}` (N14) |

Routeur d'écriture (`chats/api_send.py`) :

| Route | Réponse |
|---|---|
| `POST /api/chats` | 201 `ChatThreadOut` ; 409 `channel_disabled` ; 422 (N15) |
| `POST /api/chats/{chat_ref}/messages` | 202 `ChatMessageOut` (`queued`) ; 200 rejeu ; 404 ; 409 `client_key_reused`, `channel_disabled`, `profile_changed`, `reply_pending`, `turn_unsettled`, `chat_capacity`, `redaction_confirm_required` ; 422 `text_empty`, `text_invalid`, `text_too_long`, `secret_in_client_key` ; 429 `chat_rate_limited` avec `Retry-After` (N3) |
| `DELETE /api/chats/{chat_ref}` | 204 ; 404 ; 409 `reply_pending` ; 422 (N18) |
| `POST /api/chats/messages/{chat_msg_ref}/tasks` | 201 `TaskOut` ; 404 « message introuvable » ; 422 (N19) |

Un rejeu pose `response.status_code = 200` sur la réponse injectée (comme `runs.api.dispatch`). Toute réponse réussie et le 409 `redaction_confirm_required` portent `Cache-Control: no-store` ; les autres erreurs ne portent que des mots fixes.

## 5. Transactions et concurrence (résumé)

| Opération | Ce qui tient la règle | Perdant d'une course |
|---|---|---|
| Un message en cours par discussion | `uq_chat_messages_one_pending` (base) | `IntegrityError` → relecture → `reply_pending` / `turn_unsettled` |
| Double clic | `uq_chat_messages_thread_id_client_key` (base) | `IntegrityError` → relecture → 200 (même corps) ou 409 `client_key_reused` |
| 30 envois par heure | compte **après** l'`INSERT`, sous le verrou d'écriture (N9) | 429, `rollback` |
| 4 tours en cours | compte après l'`INSERT` (route) ; le travailleur (PR 3) reste la règle | 409 `chat_capacity`, `rollback` |
| Envoi pendant une suppression | clé étrangère `ON DELETE CASCADE` | `IntegrityError` (`FOREIGN KEY`) → 404 ; ou suppression après l'`INSERT` (un `queued` se supprime) |
| Suppression pendant un tour | `DELETE … WHERE NOT EXISTS (submitting, admitted)`, une instruction | 409 `reply_pending` |
| Tâche pendant une suppression | relecture du message après le `flush` de la tâche, même transaction | `rollback`, 404 |

Écarté : `BEGIN IMMEDIATE` (un crochet d'événement sur chaque connexion du moteur, qui changerait le mode de transaction dont dépendent les autres chemins de course, checklist §3) ; un compteur en mémoire (faux après un redémarrage et entre deux moteurs).

## 6. Cas limites (tests d'abord)

Marqueurs construits à l'exécution (`"zq" + uuid.uuid4().hex[:10]`), secrets aussi (`"ghp_" + "A" * 36`). Clés de l'API : `str(uuid.uuid4())` (N5). Canal allumé par `chats_support.chat_settings(tmp_path)` : `Settings(data_dir=…, chats=ChatSettings(hermes_gateway=True), hermes_bin=str(tmp_path / "pas-de-hermes"))`. Aucun test ne lance de processus : `subprocess.Popen` est remplacé par une fonction qui échoue dans les tests d'envoi, de création et de `chat-channels`.

Accès (`test_chats_access.py`) :
1. Toutes les routes déclarées sous `/api/chat` (lues dans `app.openapi()`, au moins 10), avec chaque agent d'`actors.AGENTS` et `json={}` → 403 `human_only`.
2. Le parcours échoue sur un routeur jouet `/api/chats-oops` sans le contrôle.
3. 403 avant 422 et 404 : `limit=0`, curseur faux, `q` absent, `nx-chat-999999`, `nx-chat-x`, corps bien formé mais invalide (champ inconnu, texte de 8 001 caractères), envoi vers une discussion absente, `DELETE` sans `confirm`, tâche sur `nx-chatmsg-999999`.
4. JSON mal formé → 422 `json_invalid` avant le 403 ; le marqueur semé dans le corps n'est pas dans la réponse.
5. Un agent n'atteint jamais une lecture ni une écriture : chaque fonction publique de `chats.queries`, `chats.store`, `chats.compose` et `nexus.secrets.redact` remplacée par une fonction qui lève → toujours 403.
6. Sans jeton → 401 `auth_required` partout ; jeton révoqué → 401 `invalid_token` ; `X-Nexus-Actor: helios` avec le jeton de `loic` → 403 `actor_mismatch`.
7. `no-store` sur chaque réponse réussie (200, 201, 202, 200 de rejeu, 204, 201 de la tâche) et sur le 409 `redaction_confirm_required`.
8. Créer, envoyer, supprimer : `live.changes_since` vide et aucune ligne de plus dans `events` (N25).

Texte sortant (`test_chats_compose.py`, pur) :
9. `""`, `"   \n\t"` → `text_empty` ; 8 000 caractères, 8 000 « é », 8 000 « 😀 » admis ; 8 001 → `text_too_long`.
10. `\x00`, `\x02`, `\x03`, `\x1b`, `\x7f` → `text_invalid` ; `\t`, `\n`, `\r` admis ; messages fixes, sans la valeur.
11. Masquage qui allonge : un motif court répété (`"password=x "` × n, n choisi pour ≤ 8 000 bruts) dont le test **vérifie d'abord** que `len(redact(t)[0]) > 8000` (**[vérifié ici]** : `"password=x "` devient `"password=[REDACTED] "`, 11 → 20 caractères) → `text_too_long` après masquage.
12. Secret seul (`"ghp_…"`, avec blancs autour) → `text_empty` ; `"ghp_… ?"` → pas vide (confirmation demandée).
13. Empreinte égale à `hashlib.sha256(masked.encode("utf-8")).hexdigest()` sur un texte accentué avec emoji ; deux calculs égaux (`redact` déterministe) ; le test note que `redact(empreinte)` la masque (raison de N4).
14. `client_key` : UUID avec tirets admis ; `uuid4().hex`, `token_urlsafe(24)` et `"ghp_" + "A" * 36` → 422 `secret_in_client_key` ; 7 et 65 caractères, une espace, un `.` → 422 de forme ; 10 000 UUID v4 avec tirets tirés par `random.Random(230)` passent tous (**[vérifié ici]** : 0 signalé), comme le cas 38 de la PR 1 pour les références.

Discussions (`test_chats_threads.py`) :
15. `POST /api/chats {agent: "helios"}` → 201, `nx-chat-<n>`, `last_message_at == created_at`, `message_count == 0`, aucune clé `hermes_*` ni `transcript_cursor` dans le JSON ; aucun processus lancé.
16. Canal éteint (réglages par défaut), interrupteur sans binaire, binaire sans interrupteur → 409 `channel_disabled`, rien d'écrit.
17. `agent` `mnema`, `loic`, `""`, absent → 422 ; champ inconnu → 422 ; titre `"titre ghp_…"` stocké `"titre [REDACTED]"` ; 200 caractères admis, 201 → 422 ; blanc → nul ; caractère de contrôle retiré.
18. Liste : ordre `last_message_at` puis `id` décroissants ; une discussion qui reçoit un message remonte ; deux discussions au même instant triées par id ; pagination `before` sans doublon ni trou ; `limit` 0 et 101 → 422 ; curseur `m1.` ou forgé → 422 `invalid_cursor` sans écho ; heure de recul (`2026-10-25T02:15:00+01:00` après `02:30:00+02:00`) triée par instant (checklist §7), ces discussions semées **par l'ORM** ou par l'horloge remplacée (`AwareDateTime` écrit en UTC ; `chats_support.add_thread` écrit des chaînes brutes, qu'une heure `+01:00`/`+02:00` littérale ferait mal trier).
19. Détail : `current_outgoing` nul pour une discussion vide ; `queued` après un envoi ; avec des lignes semées, l'en-cours avant le dernier sortant, sinon le dernier sortant (`failed`) ; `pending_actions == []` (N13).
20. 404 « discussion introuvable » pour `nx-chat-0`, `nx-chat-01`, `nx-chat-²`, `nx-chat-١`, 13 chiffres, `nx-chat-1 `, une discussion supprimée ; la valeur reçue n'est jamais recopiée.
21. Canal éteint après coup : liste, détail, page, recherche, place → 200 ; `DELETE` → 204 ; tâche → 201 (N12).
22. `chat-channels` : éteint → `enabled: false`, `disabled`, `channel_off` ; interrupteur seul → `hermes_bin_missing` ; allumé → `pending`, code nul ; le chemin du binaire, `ws://`, un port ou le profil n'apparaissent pas dans le texte de la réponse ; aucun processus.

Envoi (`test_chats_send.py`) :
23. Envoi simple → 202, `queued`, `out`, `author == "loic"`, `body == text`, `redacted: false`, `at == created_at`, `state_code` nul ; `message_count == 1` et `last_message_at == at` sur la discussion ; `chat_fts` trouve le marqueur ; relu plus tard, le message est toujours `queued` (aucun travailleur).
24. Ordre (N3), une paire voisine par test : discussion absente + texte vide → 404 ; texte vide + clé `uuid4().hex` → `text_empty` ; clé refusée + texte trop long après masquage → `secret_in_client_key` ; trop long après masquage + secret → `text_too_long`, jamais la confirmation ; rejeu canal éteint → 200 ; canal éteint + profil changé → `channel_disabled` ; profil changé + message en cours → `profile_changed` ; en cours + capacité pleine → `reply_pending` ; capacité pleine + débit atteint → `chat_capacity` ; débit atteint + secret → 429, pas de confirmation.
25. Confirmation : secret dans le texte → 409, `redacted_text == redact(text)[0]` en entier (texte de 8 000 caractères compris), `redacted_sha256` juste, `no-store`, rien d'écrit (comptes, FTS) ; renvoi avec l'empreinte → 202, corps stocké `== redacted_text`, `redacted: true` ; empreinte d'un autre texte, texte modifié avec l'ancienne empreinte → nouveau 409 ; empreinte fournie mais fausse pour un texte que le masquage ne change pas → 409 avec ce texte et son empreinte, rien d'écrit, puis renvoi avec la bonne empreinte ou sans empreinte → 202 (N7) ; empreinte en majuscules ou de 63 caractères → 422 de forme.
26. Rejeu : même clé, même texte → 200, même id, une ligne ; après un passage `failed` `restart_not_sent` (SQL) → 200 avec `failed` ; texte confirmé rejoué sans empreinte → 200 ; même clé, autre texte → 409 `client_key_reused`, rien d'écrit ; même clé dans une autre discussion → 202 (unique par discussion).
27. En cours : un second message (autre clé) pendant un `queued` → `reply_pending` ; `submitting`, `admitted` semés → `reply_pending` ; `unknown` → `turn_unsettled` ; le premier passé `failed`, `answered`, `abandoned`, `lost`, `cancelled`, `failed_after_submit` → 202.
28. Profil : `hermes_session_id` et `hermes_profile = "autre"` semés → 409 `profile_changed` ; session nulle → pas de refus ; profil égal → 202 ; après un envoi, `hermes_profile` reste nul (N11).
29. Canal éteint à l'envoi → 409, rien d'écrit ; discussion semée avec `channel = "whatsapp"` ou `agent = "mnema"` → 409 `channel_disabled`.
30. Capacité : quatre discussions tenant `queued`, `submitting`, `admitted` (mélange semé) → envoi dans une cinquième → 409 `chat_capacity`, rien d'écrit ; quatre `unknown` ne comptent pas → 202.
31. 422 de forme sans écho : champ inconnu, `text` non texte, `client_key` absent, demi-paire UTF-16.
32. Aucun secret en clair : après un envoi confirmé, le secret semé n'est ni dans les octets de `nexus.db` et de `nexus.db-wal`, ni dans `caplog`, ni dans une réponse ; l'empreinte n'est dans aucun journal.

Débit (`test_chats_rate.py`, horloge remplacée dans `chats.store`) :
33. 29 sortants réglés semés (`answered`, `failed`, `failed` `restart_not_sent`) dans la dernière heure → l'envoi passe (30ᵉ) ; 30 semés → 429 `chat_rate_limited`, rien d'écrit ; `created_at = now − 3600 s` ne compte pas, `now − 3599 s` compte ; les entrants ne comptent pas ; un rejeu et un 409 ne créent rien.
34. `Retry-After` entier ≥ 1 égal à `ceil(plus ancien + 3600 − now)` ; corps à mots fixes.
35. Instants de l'heure de recul et un instant à microsecondes nulles comptés par instant (N10, checklist §7), semés par l'ORM ou l'horloge remplacée, jamais en chaînes brutes à décalage non UTC.

Courses (`test_chats_send_races.py`, `threading.Barrier`, lectures préalables remplacées pour que chaque fil les passe avant toute écriture, comme `test_runs_races.py`) :
36. Deux envois, une discussion, deux clés → `[202, 409 reply_pending]`, une ligne.
37. Trois envois, même clé → `[202, 200, 200]`, un seul id.
38. 29 envois dans l'heure, deux envois dans **deux discussions** en même temps → `[202, 429]`, 30 dans la fenêtre.
39. Trois en cours, deux envois dans deux discussions → `[202, 409 chat_capacity]`.
40. Envoi contre suppression : la discussion supprimée entre la lecture et l'`INSERT` → 404, aucune ligne orpheline, `PRAGMA foreign_key_check` vide ; dans l'autre ordre, la suppression emporte le `queued`.
41. Base occupée (`OperationalError` « database is locked » levée par `store.enqueue` remplacé) → 503 `index_busy`, `Retry-After: 1`, une ligne de journal fixe.

Lecture (`test_chats_read.py`) :
42. Page : ordre ancien d'abord ; sans curseur les `limit` derniers ; `before`, `after`, `cursor_conflict`, `more_before`, `more_after` ; `limit` 1 à 200 ; curseur `c1.` refusé ; aucun message d'une autre discussion ; ni `client_key`, ni `admission_id`, ni `hermes_row_id` ; `in_reply_to` d'un entrant semé donne `nx-chatmsg-<n>`.
43. Recherche : le texte masqué est trouvé, le secret jamais (un fragment `ghp_AAAA` ne trouve rien) ; accents repliés ; règles de `q` du lot 1 (`query_control_char`, `query_too_many_terms`, `query_empty`) ; extrait borné ; `after=<thread_cursor>` rend le message en premier ; la recherche du lot 1 ne rend aucune ligne du chat et inversement.
44. Place : `nx-chatmsg-<n>` → discussion et curseur, sans corps ; sortant → `state`, `state_code`, `actions == []` ; entrant → nuls ; 404 pour `nx-chatmsg-0`, `nx-msg-1`, un id inconnu, une discussion supprimée.
45. Ordre des routes : `GET /api/chats/search?q=pont` n'est pas lu comme une référence ; `GET /api/chats/messages/messages` → 404 « message introuvable », ni 422 ni 500.

Gestes (`test_chats_states.py`, pur) :
46. `actions_for` rend la table de N13 pour chaque état et chaque code (code inconnu sur `unknown` → `abandon` seul) ; les états finaux et `queued`, `submitting` → aucun ; ce qui est servi (`served(...)`) est vide tant qu'`AVAILABLE_ACTIONS` l'est.

Suppression (`test_chats_delete.py`) :
47. `{"confirm": true}` → 204 ; discussion et messages partis ; `MATCH` du marqueur vide ; `integrity-check` de `chat_fts` vert ; le marqueur absent des octets de `nexus.db` **et** de `nexus.db-wal` après la réponse (comme `test_conversations_purge_bytes.py`) ; une autre discussion intacte et trouvable.
48. Corps absent, `{}`, `{"confirm": false}`, `{"confirm": "true"}`, champ en plus → 422.
49. `submitting` ou `admitted` semé → 409 `reply_pending`, rien de supprimé ; `queued`, `unknown`, `failed` → supprimée.
50. Second `DELETE` → 404 ; référence inconnue → 404.
51. Point de contrôle occupé (`retention.checkpoint` rend `False`) → 204 quand même, l'événement de `request_checkpoint` levé ; une passe déjà en cours qui finit son point de contrôle après la suppression ne l'efface pas ; la passe suivante de la boucle du lot 1 (`conversations.tick()`) tronque le WAL : marqueur absent des octets.
52. Une seule ligne INFO `chat : discussion nx-chat-<n> supprimée par loic (<m> messages)`, `m` exact ; ni texte ni titre dans `caplog`.
53. Une tâche née d'un message de la discussion garde `origin_message_ref` ; sa place rend 404 ensuite.
54. `rebuild` en échec (`OperationalError`) → toute la transaction est annulée : la discussion est encore là, 503.

Tâche (`test_chats_to_task.py`) :
55. Quatre champs → 201, `origin == origin_message_ref == "nx-chatmsg-<n>"`, `origin_message` nul, `backlog`, `lead_agent` nul, `human_owner == created_by == "loic"` ; pour un sortant `queued`, un sortant `failed` et un entrant.
56. Rien du message recopié : le marqueur absent de la tâche et de son historique.
57. 404 : id inconnu, `nx-msg-1`, `nx-chatmsg-0`, discussion supprimée ; discussion supprimée **entre** la lecture et l'écriture (fonction remplacée qui supprime avant `create_task`) → 404 et aucune tâche.
58. Champ en plus, titre blanc → 422 ; un agent → 403 avant 422.
59. Canal éteint → 201.
60. La route du lot 1 n'admet pas la forme native : `POST /api/conversations/messages/nx-chatmsg-1/tasks` → 404.

Redémarrage (`test_chats_restart.py`) :
61. Une base semée (`queued`, `submitting`, `admitted`, `unknown`, `failed`, `answered`, un entrant, chacun dans sa discussion) puis `create_app` → seul le `queued` passe `failed` `restart_not_sent` avec `settled_at` ; les autres inchangés ; la discussion libérée accepte un nouvel envoi (canal allumé) ; une ligne de journal avec le compte ; aussi canal éteint ; aucun processus.
62. La première requête après le démarrage voit déjà `failed` (le balayage précède le `yield`).
63. Un second démarrage ne change rien.

Provenance (`test_provenance_contract.py`) : canal allumé dans le `settings` du module ; `seed()` crée une discussion, un message (et un entrant semé), rend `chat_ref` et `chat_msg_ref` ; `QUERY["/api/chats/search"] = {"q": "pont"}` ; chaque route `GET` du chat porte `source` et `measured_at`.

## 7. Tâches dans l'ordre (TDD : le test d'abord, rouge, puis le code)

Chaque tâche finit par ses tests verts et un commit ; le hook ne lance que les tests liés.

### Tâche 1 — Permissions et socle
- [ ] `tests/test_chats_access.py` (cas 1 à 7, sur des routes encore absentes : rouge) ; `chats_support.py` (aides de l'API).
- [ ] Code : `permissions.check_chats`, `chats/http.py`, `chats/schemas.py`, squelette des deux routeurs, inclusion dans `app.py`.

### Tâche 2 — Texte sortant et gestes (pur)
- [ ] `tests/test_chats_compose.py` (cas 9 à 14), `tests/test_chats_states.py` (cas 46).
- [ ] Code : `chats/compose.py`, `chats/states.py`.

### Tâche 3 — Discussions et canal
- [ ] `tests/test_chats_threads.py` (cas 15 à 22).
- [ ] Code : `store.create_thread`, `queries` (liste, détail, `current_outgoing`), routes `GET /api/chats`, `POST /api/chats`, `GET /api/chats/{chat_ref}`, `GET /api/chat-channels`.

### Tâche 4 — Envoi
- [ ] `tests/test_chats_send.py` (cas 23 à 32), `tests/test_chats_rate.py` (cas 33 à 35), `tests/test_chats_send_races.py` (cas 36 à 41).
- [ ] Code : `store.enqueue` (N9), route d'envoi (N3).

### Tâche 5 — Lecture
- [ ] `tests/test_chats_read.py` (cas 42 à 45) ; les tests du lot 1 (`test_conversations_api_*.py`) restent verts **sans changement** après l'extraction de N16.
- [ ] Code : `queries.ordered_page` (lot 1), page, recherche, place ; routes de lecture.

### Tâche 6 — Suppression
- [ ] `tests/test_chats_delete.py` (cas 47 à 54).
- [ ] Code : `store.delete_thread` (N18), `Conversations.request_checkpoint` dans `conversations/loop.py`, route `DELETE` ; `test_conversations_loop.py` reste vert sans changement.

### Tâche 7 — Tâche née d'un message natif
- [ ] `tests/test_chats_to_task.py` (cas 55 à 60).
- [ ] Code : `to_task.create_from_chat_message`, route.

### Tâche 8 — Redémarrage, WebSocket, provenance
- [ ] `tests/test_chats_restart.py` (cas 61 à 63), cas 8, `test_provenance_contract.py`.
- [ ] Code : `store.mark_restart`, appel dans le lifespan.

### Tâche 9 — Docs
- [ ] `docs/SECURITY.md` §2 : le chat natif (`chat_threads`, `chat_messages`) est **sensible** : humains seuls sur `/api/chats…` et `/api/chat-channels` (403 avant toute validation et toute lecture), `no-store`, jamais sur le WebSocket ni dans le journal d'événements, **gardé** par les sauvegardes (contrairement à l'index), texte sortant masqué avant le stockage et l'envoi ; **seule exception à « rien de reçu n'est recopié »** : le 409 `redaction_confirm_required` rend le texte **masqué** et son empreinte à l'humain qui vient de l'écrire.
- [ ] §3 : « Lire » ne vaut pas pour les agents sur le chat natif ; « Publier/Envoyer » par le chat réservé aux humains ; supprimer une discussion : humain seul, irréversible, survit dans les sauvegardes existantes jusqu'à leur rotation.
- [ ] `docs/DATA-MODEL.md` §2.8 : une tâche née d'un message natif porte `origin = origin_message_ref = nx-chatmsg-<n>`, `origin_message_id` nul.
- [ ] Cadrage : §7.1 (ordre des refus N3, `client_key` N5, rejeu N6, confirmation N7, débit N10, `chat-channels` N14, réponse 204 de `DELETE` N18, `current_outgoing` N13), §12 « Plan de la PR 2 (2026-12-07) » listant N1 à N25 « choisis par l'agent sous la délégation totale de Loïc du 2026-11-25 », et les corrections du §9 ci-dessous.

### Tâche 10 — Vérifications finales
- [ ] `pnpm test`, `pnpm lint`, `pnpm check:size` (aucun changement web : pas de build ni de Playwright, checklist §9).
- [ ] Corps de la PR selon `docs/agents/review-checklist.md` : §1 (masquage avant stockage, clé refusée plutôt que masquée, seule recopie = texte masqué du 409, empreinte jamais journalisée), §2 (`extra="forbid"`, références strictes, bornes), §3 (index partiel et unique, écrire d'abord puis compter, relecture sur conflit, courses testées), §4 (balayage de démarrage, `profile_changed`, suppression conditionnelle), §5 (`source`, `measured_at`, contrat de provenance étendu), §6 (sans objet : aucune interface). Il dit aussi qu'aucun message ne part vers Hermes avant la PR 3 et qu'avec le canal allumé, quatre messages `queued` bloquent tout envoi jusqu'au redémarrage (§9, point 3).

## 8. Écartés (une ligne chacun)

- `BEGIN IMMEDIATE` pour le débit : change le mode de transaction de chaque connexion ; « écrire d'abord, compter ensuite » donne la même exactitude (N9).
- Lire puis compter avant l'`INSERT` : deux requêtes à 29 passent toutes deux (constat 1).
- Analyser le texte de l'`IntegrityError` pour choisir le code : fragile (SQLite nomme des colonnes, pas l'index partiel) ; on relit (N9).
- Un plafond Pydantic `max_length=8000` sur `text` : 422 générique au lieu de `text_too_long` (N4).
- Retailler ou nettoyer le texte sortant (contrôles retirés, blancs coupés) : ce qui part ne serait plus ce que Loïc a tapé (N4).
- Masquer une `client_key` au lieu de la refuser : deux clés masquées se confondraient (N5).
- Contrôler le rejeu après les refus d'état : un double clic recevrait `reply_pending` de son propre premier clic (N6).
- La confirmation avant les refus d'état : Loïc confirmerait un texte refusé ensuite (N3, N8).
- Ignorer une empreinte fausse quand le masquage ne change rien : plus lâche que le §3.4, et une empreinte périmée signale un texte changé depuis le dialogue (N7).
- Écrire `hermes_profile` à la route : un profil figé pour une session qui n'existe pas encore (N11).
- Exposer dès maintenant les gestes du §7.2 dans `pending_actions` : l'interface proposerait des routes absentes (N13).
- Un `attach` dans `GET /api/chat-channels` dès la PR 2 : processus externe, c'est la PR 3 (N14).
- Une clé d'idempotence pour `POST /api/chats` : migration pour un doublon vide que Loïc supprime (N15).
- Recopier `message_page` du lot 1 pour le chat : deux pagination à maintenir (N16).
- Un `rebuild` différé à une boucle du chat : il n'y en a pas avant la PR 3 ; dans la transaction de suppression, il est atomique avec elle (N18).
- Tâche sans relecture du message après l'écriture : une tâche pourrait naître d'un message déjà supprimé (N19).
- Basculer aussi `submitting` et `admitted` au démarrage : ils n'existent pas avant le travailleur, leurs règles sont celles de la PR 3 (N20).

## 9. Incohérences et manques du cadrage relevés pour cette PR

1. **§4.8, « `client_key` … comme les runs (ADR-023 D1) »** : les runs ont un autre motif (`[A-Za-z0-9._:-]{1,128}`, unique par acteur) et refusent une clé que `redact` change ; or `redact` masque `uuid4().hex` et `token_urlsafe`, et `chats_support.key()` de la PR 1 en produit (constat 2). À dire : clé refusée si `redact` la change, UUID **avec tirets** côté interface (N5).
2. **§4.8, capacité « qui n'est qu'un confort »** : avec l'écriture d'abord (N9), le compte de la route devient exact ; la règle du travailleur reste nécessaire en PR 3 (envois qui sortent de `queued`).
3. **§11, « un message reste `queued` »** : canal allumé sans travailleur, quatre messages `queued` dans quatre discussions bloquent **tout** envoi (`chat_capacity`) jusqu'au redémarrage, et le débit de 30 par heure n'est atteignable que par des lignes réglées. Sans danger (canal éteint par défaut), mais à écrire.
4. **§7.1, `pending_actions` du « message en cours »** : `retry` vaut pour `failed`, qui n'est pas « en cours » ; il faut la notion de message sortant courant (en cours, sinon le dernier) (N13). Les gestes n'existent pas avant les PR 3 et 4 : filtrés.
5. **§6.1, `hermes_profile` « profil au premier envoi »** contre `profile_changed` (§7.1) : qui l'écrit et quand le refus s'applique ne sont pas dits (N11).
6. **§7.1, `GET /api/chat-channels`** : ses états supposent un `attach` (PR 3) ; et §7 dit que chaque élément porte `source` `nexus.db`, ce qui est faux pour un état de canal (N14).
7. **§7.1, `DELETE`** : code de succès et rejeu non dits (204, puis 404) ; un `queued` supprimable oblige la PR 3 à prendre un `queued` par une écriture conditionnelle (N18). Le §5.3 veut le nombre de messages dans le journal : lu par `RETURNING message_count`, exact.
8. **§3.4 et §7.1, texte sortant** : rien sur les caractères de contrôle (NUL, `\x02`/`\x03` du `snippet()`), sur la retaille, ni sur un texte réduit à `[REDACTED]` (`text_empty` ?) ; ni sur une empreinte fournie quand le masquage ne change rien (lue littéralement : elle doit égaler l'empreinte recalculée, N7) (N4, N7).
9. **§7.1, débit** : « 30 envois par heure » sans dire ce qui compte (lignes créées, états réglés, rejeux, Réessayer de la PR 4) ni comment se calcule `Retry-After` (N10).
10. **§7.1, ordre des refus** : seul `text_too_long` avant la confirmation est dit ; l'ordre complet des 403, 404, 409, 422 et 429 manque, et le rejeu doit précéder tout refus d'état (N3, N6).
11. **§7.3, « comme la route du lot 1 »** : le lot 1 filtre par source visible et refuse un message sans référence stable ; pour le chat, tout message (toute direction, tout état) est admis, et la disparition concurrente se tranche par une relecture dans la transaction (N19).
12. **§10 cas 9 et contrat de provenance** : les paramètres de chemin sont remplis par leur nom ; `{msg_ref}` est déjà pris par le lot 1 (N24).
13. **§15, fichiers** : il manque `chats/http.py`, `chats/schemas.py`, `chats/compose.py`, `conversations/queries.py` (N16), `conversations/loop.py` (N18), `tests/test_provenance_contract.py` ; `states.py` naît ici avec la table des gestes, sans les transitions (PR 3).

## 10. Écarts d'exécution

Relevés par l'implémenteur (2026-12-08) :

1. **Constat 2 inexact** : `redact` ne masque pas toujours `uuid4().hex` (environ 18 % des tirages passent, mesuré sur 3 000) ni `token_urlsafe(24)` (environ 1 %). La règle N5 ne change pas (une clé est refusée si et seulement si le masquage la change), mais un test qui tire une clé au hasard serait instable : les tests prennent des clés tirées d'un générateur à graine fixe (`chats_support.HEX_KEY`, `random.Random(230)`), vérifiées refusées.
2. **Ordre des commits** : chaque route arrive avec la tâche qui la porte, et le test d'accès (cas 1 à 8) grandit avec elles (au moins 7, 8, 9 puis 10 routes) au lieu d'être complet dès la tâche 1, où les routes n'existent pas encore (le hook n'accepte pas un commit rouge). Les routes de lecture (page, recherche, place) arrivent avec la tâche 3, avec `ordered_page` (N16), dont `chats.queries` a besoin ; leurs tests détaillés (tâche 5) suivent dans un commit `test:`.
3. **Titre** (N15, cas 17) : `title` n'a qu'une borne de 200 caractères bruts, sans retaille ni longueur minimale dans Pydantic ; sinon un titre blanc serait un 422 au lieu de « blanc → nul » (`masking.mask_field`).
4. **`text_empty` après masquage** (N4) : calculé comme « marques `[REDACTED]` et blancs seuls », pas par `secrets.is_blank`, plus large (il retire aussi les étiquettes `clé=` et ne garde que les mots) : `"ghp_… ?"` doit demander une confirmation (cas 12).
5. **`test_chats_send.py`** : les cas 25 et 26 sont d'emblée dans `test_chats_send_confirm.py` (lisibilité), sans attendre le seuil de 600 lignes.
6. **Cas 53** (tâche puis suppression de la discussion) : dans `test_chats_to_task.py`, qui a la route de la tâche.
7. **Cas 18, « une discussion qui reçoit un message remonte »** : dans `test_chats_threads.py` par une mise à jour SQL de `last_message_at` (en UTC), la route d'envoi venant ensuite ; l'envoi met lui-même `last_message_at` à jour (cas 23).
8. **Contrat de provenance** : la discussion, le message sortant et l'entrant sont semés par l'ORM (`chats_support.seed_out`), pas par la route d'envoi.
9. **Lectures préalables** (N3, étapes 10 à 12) : regroupées dans `store.check_turn`, que les tests de course retiennent à une barrière.
10. **`ChatPlaceOut`** porte aussi `direction`.
11. **Messages fixes choisis** (le cadrage n'en donne pas) : `reply_pending` « discussion : un message attend encore sa réponse ; réessaie ensuite » (suppression : « discussion : un message est en cours d'envoi ; supprime-la ensuite ») ; `turn_unsettled` « discussion : le tour précédent est dans un état inconnu ; règle-le d'abord » ; `chat_capacity` « discussions : 4 tours en cours au plus ; réessaie plus tard » ; `chat_rate_limited` « discussions : 30 envois par heure au plus ; réessaie plus tard » ; `client_key_reused` « client_key : déjà utilisée pour un autre message de cette discussion » ; `channel_disabled` « canal du chat éteint : ni nouvelle discussion ni envoi » ; `profile_changed` « profil Hermes changé depuis le début de cette discussion : ouvre une nouvelle discussion » ; `redaction_confirm_required` « texte masqué : Helios recevra exactement ce texte ; confirme-le » ; `text_empty` « texte : un message vide ne part pas » ; `text_invalid` « texte : caractère de contrôle interdit » ; `text_too_long` « texte : 8000 caractères au plus, masquage compris ». Ligne de journal du balayage : `chat : messages en file non envoyés au démarrage, passés failed (restart_not_sent) : <n>`.
