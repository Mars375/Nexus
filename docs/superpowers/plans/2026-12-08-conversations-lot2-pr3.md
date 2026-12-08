# Conversations, lot 2 — PR 3 : passerelle Hermes (attach, client WebSocket, tours, travailleur, Abandonner) — plan d'implémentation

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal :** faire partir un message du chat natif vers Helios et ranger sa réponse : `hermes gateway attach --json` (jamais `--start` ni `--recover`), WebSocket `hermes-gateway-v1` en liste blanche de neuf méthodes, machine d'état du message sortant écrite par des `UPDATE` conditionnels, attribution stricte des lignes du tour, travailleur dans le lifespan (un envoi à la fois, au plus 4 tours attachés), route **Abandonner**, état réel du canal ; puis la preuve réelle (deux tours de Helios au plus, fil principal).

**Découpage (G1) :** trop gros pour une PR relisible (≈ 7 000 lignes de diff estimées, tests compris). **Quatre PR, sans empilement** : chacune part de `master` à jour **après la fusion de la précédente**, sur sa propre branche :

| PR | Branche | Contenu | Diff estimé |
|---|---|---|---|
| 3a | `feat/230-chat-attach` | `chats/gateway_cli.py` (attach), `chats/channel.py` (état du canal par `attach`), `CREATE_NO_WINDOW`, faux `hermes gateway attach` | ≈ 1 200 |
| 3b | `feat/230-chat-gateway-client` | `chats/gateway_client.py` (JSON-RPC, liste blanche, `-32601`, journal `websockets` isolé), `chats/gateway_shapes.py` (formes des réponses), `websockets` en dépendance directe, fausse passerelle | ≈ 1 700 |
| 3c | `feat/230-chat-turns` | table des transitions, `chats/turns.py` (écritures conditionnelles), `chats/turn_rows.py` (attribution, pure), balayage `submitting → unknown`, route `abandon` | ≈ 2 000 |
| 3d | `feat/230-chat-worker` | `chats/sender.py`, `chats/waiter.py`, `chats/loop.py`, branchement dans le lifespan, bout en bout sur la fausse passerelle ; **preuve réelle** sur la tête de 3d avant sa fusion | ≈ 2 200 |

3a et 3b sont inertes sur l'état des messages (aucune écriture dans `chat_messages`) ; 3c écrit des états mais n'envoie rien ; seul 3d fait partir un tour.

**Trois des quatre estimations dépassent la borne d'environ 1 500 lignes.** Coupes décidées d'avance, appliquées quand `git diff --stat origin/master...` dépasse 1 800 lignes avant l'ouverture de la PR (chaque morceau part de `master` après la fusion du précédent, sans autre changement de contenu) :
- 3b → **3b-i** client (`gateway_client.py`, fausse passerelle, B1 à B11), puis **3b-ii** formes (`gateway_shapes.py`, B12 à B18) ;
- 3c → **3c-i** attribution (`turn_rows.py`, `masking.mask_text`, C11 à C19), puis **3c-ii** transitions, écritures, Abandonner, balayage ;
- 3d → **3d-i** attente (`waiter.py`, D11 à D17, D20 : inerte en production, rien ne produit d'`admitted` hors des tests), puis **3d-ii** envoyeur, travailleur, lifespan et preuve réelle.

**Architecture :** `gateway_cli` (processus `attach`, ticket en mémoire) → `gateway_client` (une connexion = un ticket, JSON-RPC, liste blanche) → `gateway_shapes` (validation des résultats, jamais une valeur reçue dans une exception) ; `transitions` (table pure) → `turns` (chaque changement d'état = une transaction courte au premier `UPDATE … WHERE state = <attendu>`) ; `turn_rows` (pur : lignes du transcript → tour attribué ou ambigu) ; `sender` (prépare en `queued`, prend juste avant la trame) et `waiter` (attente attachée, relecture, écriture finale) orchestrés par `loop.ChatWorker`, socket sur la boucle `asyncio`, écritures SQLite dans `asyncio.to_thread`.

**Tech Stack :** Python 3.13, FastAPI, SQLAlchemy 2.1.1 (pysqlite en mode de transaction hérité), `websockets` 17.1 (déjà installé par `uvicorn[standard]`, déclaré en dépendance directe en 3b), pytest **sans pytest-asyncio** (`asyncio.run` dans des tests synchrones ; serveur dans un fil comme `tests/serving_support.py`). Aucun changement côté web (la vue est la PR 5).

**Spec :** `docs/superpowers/specs/2026-12-06-conversations-lot2-design.md` (§0, §4.1 à §4.9, §5.1 L16, §7.1 `chat-channels`, §7.2 Abandonner, §10 cas 1 à 8 quater, 11, 14, 15, §11 ligne PR 3, §12 L5 à L12 et L22, §14), ADR-027 dans `DECISIONS.md`, plans des PR 1 (M1 à M14) et 2 (N1 à N25). **Pas de `CONTEXT.md`** à la racine (constaté le 2026-12-08) : les décisions viennent de `DECISIONS.md` (ADR-006, -012, -018, -021, -023, -024, -025, -027).

Légende :
- **[vérifié ici]** : lu le 2026-12-08 dans `F:\Projet\Nexus` (`master` à `0550ed9`, PR 2 fusionnée) ou dans le code de Hermes Agent installé (`%LOCALAPPDATA%\hermes\hermes-agent`, **lecture seule du code** : `tui_gateway/contracts/*.py`, `tui_gateway/server.py`, `gateway/session_contract.py`, `gateway/session_controls.py`, `gateway/status.py`, `persistence/core/errors.py`, `approval/`). Aucune commande `hermes` lancée, ni `state.db`, ni `.env`, ni fichier de jeton ou d'authentification ouverts.
- **[contrat]** : lu dans les contrats de Hermes, **à confirmer au relevé de la preuve réelle** (§9) ; d'ici là l'option restrictive s'applique.
- **[à vérifier]** : à prouver par l'implémenteur, en général par le test qui le porte.
- **Décisions G1 à G27 (§3)** : **choisies par l'agent sous la délégation totale de Loïc du 2026-11-25** (ADR-024), option la plus restreinte et la plus réversible ; rédigées par un subagent (`architect`), **à confirmer par le fil principal** avant `implementer` (ADR-024 réserve la délégation au fil principal).

---

## 0. Préalables

- [ ] Chaque sous-PR part de `master` à jour, **après la fusion de la précédente** (3a, puis 3b, puis 3c, puis 3d ; règle de Loïc du 2026-10-17 : pas de PR empilée). Corps : `Refs #230` (pas `Closes` : PR 4 à 6 suivent).
- [ ] Ce plan tient lieu de passe `architect` pour les quatre (ticket, processus externe, concurrence, invariants) ; le fil principal confirme G1 à G27 avant de lancer `implementer` sur 3a.
- [ ] Commits depuis le checkout principal, pas depuis un worktree (le hook husky n'y tourne pas).
- [ ] Le canal reste **éteint chez Loïc** (`NEXUS_CHAT_HERMES_GATEWAY` absent) jusqu'à la fusion de la PR 4, hors de la preuve réelle (cadrage §11) ; la preuve réelle tourne sur une instance à part (§9).

## 1. Constats (2026-12-08) **[vérifié ici]**

1. **`codex_process.spawn`** ne pose que `CREATE_NEW_PROCESS_GROUP` sous Windows ; aucun `CREATE_NO_WINDOW`. `kill_tree` lance `taskkill` par `subprocess.run` sans drapeau. Seul `nodes.py` pose `CREATE_NO_WINDOW`. Lancé par un serveur sans console (Tauri plus tard), un programme console ouvrirait une fenêtre (règle de Loïc du 2026-12-02 : aucune fenêtre au premier plan).
2. **`hermes_cli.call`** préfixe toujours `kanban --board nexus`, et son `Result` garde `stdout` en clair (son `repr` recopierait un ticket) : `attach` a son propre exécuteur. Le faux `hermes` de `tests/hermes_support.py` sort en 2 sur tout ce qui n'est pas `kanban` : la passerelle a son propre module de support. `scripts/check-file-size.mjs` classe tout fichier sous `tests/` en test (600 lignes).
3. **`websockets` 17.1** journalise en DEBUG la poignée de main **en-têtes compris** (`client.py` : `"> %s: %s"`, donc `Sec-WebSocket-Protocol`, qui porte le ticket ; côté serveur aussi, `server.py` : `"< %s: %s"` pour les en-têtes reçus) et chaque trame (`protocol.py` : `"< %s"`, `"> %s"`, contenu compris). La fausse passerelle des tests a donc elle aussi son journal muet (`logger=` de `serve`), sinon B11 et D22 verraient le ticket dans `caplog` par elle. `connect` a `proxy=True` par défaut (proxy du système), `origin=None` par défaut (pas d'en-tête), `max_size` 1 Mio par défaut, et accepte `logger=`.
4. **Pas de pytest-asyncio** (dépendances de dev : `httpx2`, `pytest`, `ruff`) ; les tests asynchrones existants passent par `asyncio.run` ou une boucle dans un fil (`serving_support.py`).
5. **`conftest.py`** a des fixtures autouse : `quiet_run_supervisor` (`POLL_SECONDS = 3600`, les tests appellent `tick`), `no_chat_channel_from_the_shell`, `never_the_real_codex` (refuse un binaire nommé `hermes`). 27 sites utilisent `chats_support.chat_settings` (canal allumé, binaire **absent**), souvent avec `forbid_processes` (`Popen` lève `AssertionError`) et des messages `queued`, `submitting`, `admitted` semés : un travailleur vivant les prendrait.
6. **Tests de la PR 2 que la PR 3 change légitimement** (recherche de `actions`, `pending_actions`, `pending`, `submitting` dans `tests/test_chats_*.py`) : cas 22 (`test_chats_threads.py`, ligne `{}` du paramétrage : interrupteur et `hermes_bin` vers un fichier absent, `(True, "pending", None)` → `(True, "unavailable", "hermes_bin_missing")`, 3a ; la ligne `{"hermes_bin": None}` reste `disabled`) ; cas 19 (`test_chats_threads.py`, l'aide `current()` exige `pending_actions == []` et sert aussi sur un `unknown` `reply_timeout` semé : `["abandon"]` désormais, 3c) ; cas 46 (`test_chats_states.py::test_nothing_is_served_while_no_gesture_route_exists`, 3c) ; cas 61 (`test_chats_restart.py`, `submitting` → `unknown` `restart_in_flight`, 3c). Le cas 44 (`test_chats_read.py`) n'assère `actions == []` que sur un `answered` : inchangé. À revérifier par l'implémenteur en lançant la suite après chaque tâche.
7. **Tailles** : `app.py` 284, `chats/api.py` 186, `chats/api_send.py` 160, `chats/store.py` 217, `chats/states.py` 39, `chats/schemas.py` 137, `conversations/masking.py` 149, `adapters/codex_process.py` 189, `tests/conftest.py` 303, `tests/chats_support.py` 218. Aucun n'est dans `file-size-baseline.json`.

**Contrats de Hermes v0.23.2 [contrat]** (ce qui précise ou contredit le cadrage) :

8. **`prompt.submit` canonique** (`CanonicalSubmitParams` : `session_id`, `text`, `submission_id`, …) rend un `AdmissionStatus` (`admission_id`, `ref`, `sequence`, `status` ∈ `queued|started|unknown|terminal`, `outcome`, `authority_epoch`, `execution_generation`) **ou** `{voice_stopped: true}` ; **pas de `user_row_id`** (il n'existe que dans l'ancien `PromptSubmitResult`). La preuve par id du §4.6 n'est donc pas disponible : l'attribution repose sur la règle « une seule ligne `user` au texte exact » (G15).
9. **`prompt.receipt`** exige `admission_id` (`PromptReceiptParams` : `session_id`, `admission_id`, `include_result`) : **aucune recherche par `submission_id`**. Sans `admission_id` (`submit_lost`, `restart_in_flight`), rien ne retrouve l'admission par une lecture : le message reste `unknown` (le Relire de la PR 4 n'aura que le transcript, et une ligne au même texte ne prouve rien, cadrage §4.6).
10. **`session.create`** rend un `CanonicalSnapshot` : `session_id`, `stored_session_id`, `messages`, `subscription_id`, `running`… La création **abonne** l'appelant. **`session.resume`** (`CanonicalResumeParams` : `session_id`, `omit_messages`, …) rend le même instantané. **`session.detach`** exige `subscription_id`. **`session.interrupt`** exige `execution_generation` (PR 4). `CanonicalSnapshotInfo` porte un `profile_name` (candidat au relevé, pas utilisé ici).
11. **`session.transcript`** (`StoredTranscriptParams` : `session_id`, `cursor`, `limit` 1 à 500, `order` `oldest|latest`) : « ordre ancien : lire jusqu'à une page vide, puis interroger avec le **même** `next_cursor` pour les lignes écrites depuis » (le point 5 du §4.9 est donc documenté, à confirmer) ; `next_cursor` jamais nul en ordre ancien ; **`reset: true`** quand les lignes couvertes ont changé de forme (compaction, réécriture) ; lignes `row_kind` ∈ `message|compaction`, `row_id` **facultatif**, `truncated` pour une ligne trop grosse ; refus `invalid_params`, `not_found`, `permission_denied`, `profile_mismatch`. Les lignes (`TranscriptMessage`) n'ont aucun champ d'admission ni de soumission.
12. **`runtime.describe`** rend `instance_id`, `profile_id`, `authority_epoch`, `capabilities`, `session_create: {sources, parameters}`.
13. **Refus** : `AuthorityRefusal.reason` est un code court (`admission_conflict`, `admission_started`, `invalid_params`, `not_found`, `permission_denied`, `queue_full`, `session_busy`, `stale_epoch`…). Aucun n'est **prouvé** « avant admission » par une mesure : la liste fermée du §4.5 point 8 reste **vide** (G18).
14. **`outcome`** : valeurs vues dans le code `completed`, `failed`, `cancelled`, `interrupted` (recherche textuelle, non exhaustive) : table fermée en G11.
15. **Questions du serveur** : les évènements sont des notifications `{"method": "event", "params": …}` sans `id` ; une question est une requête avec `id` et `method`. Une réponse `-32601` à `approval` fait **retirer** l'approbation (« a withdrawal, not a deny », `tui_gateway/server.py`) ; ce que fait alors l'outil est le point 8 du §4.9.
16. **Profil** : `endpoint.profile_id` est soit un nom nu, soit un « home » ; Hermes lit `<racine>/profiles/<nom>` comme le profil `<nom>` et la racine comme `default` (`gateway/status.py`, `gateway/session_controls.py::_profile_label`).

## 2. Ce que chaque sous-PR laisse derrière elle

- **Après 3a** : `GET /api/chat-channels`, canal allumé, lance au plus un `attach` par minute et dit `ok`, `unavailable`, `outdated` ou `incompatible` ; aucun WebSocket, aucun message ne part.
- **Après 3b** : un client WebSocket testé, **appelé par rien** en production.
- **Après 3c** : `POST …/abandon` libère un `unknown` ; au redémarrage, `submitting` → `unknown` `restart_in_flight` ; aucun message ne part encore (pas de travailleur).
- **Après 3d** : le chat marche de bout en bout ; la preuve réelle a tranché le §14.6 **avant** la fusion de 3d.

## 3. Décisions G1 à G27

Toutes **choisies par l'agent sous la délégation totale de Loïc du 2026-11-25** (ADR-024), à confirmer par le fil principal ; reportées au cadrage (§12, « Plan de la PR 3 ») par la tâche de docs de 3a, complétées par les écarts de 3b à 3d.

**Passerelle (3a, 3b)**

- **G1 — Découpage** en quatre PR (tableau d'en-tête). Écarté : deux PR (3a « fil », 3b « tours ») : chacune dépasserait 3 000 lignes.
- **G2 — Exécuteur d'`attach`** (`chats/gateway_cli.py`) : binaire résolu par `shutil.which(settings.hermes_bin)` ; introuvable → code `hermes_bin_missing`, **aucun processus**. argv exact `[bin, "gateway", "attach", "--json"]` (jamais `--start`, `--recover`, ni autre sous-commande). Environnement : `codex_process.child_env(None, hermes_cli.ENV_ALLOW)` plus `PYTHONUTF8=1`, `PYTHONIOENCODING=utf-8` (ni `NEXUS_*`, ni `HERMES_PROFILE`, ni `HERMES_KANBAN_BOARD` ; `HERMES_HOME` passe). Lancement par `codex_process.spawn(argv, cwd=settings.data_dir, env, text=False, stderr=None, stdin=subprocess.DEVNULL, hide_window=True)`. **`spawn` reçoit `hide_window: bool = False`** : sous Windows, `CREATE_NO_WINDOW` s'ajoute à `CREATE_NEW_PROCESS_GROUP` (jamais `DETACHED_PROCESS`, qui ouvre une fenêtre sous Windows Terminal, `process_support.py`) ; les autres appelants ne changent pas. `kill_tree` passe `CREATE_NO_WINDOW` à `taskkill` (sans effet hors Windows). Délai 20 s (`ATTACH_SECONDS`, remplacé dans les tests), arbre tué au délai ; stdout lu jusqu'à 64 Kio + 1 octet ; stderr jeté (`DEVNULL`), jamais lu.
- **G3 — Lecture de la sortie.** Codes de sortie : 3 `gateway_incompatible`, 4 `gateway_profile`, 5 `gateway_timeout`, 6 `gateway_draining`, 7 `gateway_inaccessible`, délai dépassé ou autre code non nul `gateway_down`. Code 0 : un seul objet JSON (≤ 64 Kio, `json.loads` qui refuse `NaN`/`Infinity`), sinon `gateway_incompatible` ; `state == "ready"` et `ticket` texte non vide, sinon `gateway_inaccessible` ; `protocol == "hermes-gateway-v1"` et `protocols` liste de 1 à 4 jetons (motif RFC 6455 `[!#$%&'*+.^_`|~0-9A-Za-z-]{1,1024}`) contenant `hermes-gateway-v1`, sinon `gateway_incompatible` ; `url` (G4) sinon `gateway_not_local` ; `client_code_sha` et `endpoint.code_sha` textes non vides, sinon `gateway_incompatible`, différents → `gateway_outdated` ; profil (G5) sinon `gateway_profile`. Le reste de la sortie est ignoré ; `message` et `detail` ne sont jamais lus.
- **G4 — URL locale** : `urlsplit` ; schéma `ws`, `hostname` ∈ {`127.0.0.1`, `::1`, `localhost`}, port explicite 1 à 65 535, chemin exactement `/api/ws`, ni requête, ni fragment, ni `user@`. Refus → `gateway_not_local`, **aucune connexion tentée**.
- **G5 — Profil `default` seul** : refusé (`gateway_profile`) si `settings.hermes_profile != "default"`, ou si `endpoint.profile_id` n'est pas un texte non vide, ou si c'est un nom nu différent de `default`, ou si c'est un chemin (contient `/` ou `\`) dont l'avant-dernier composant non vide est `profiles` (insensible à la casse). Un chemin hors de `profiles/` est la racine, donc `default` (même règle que Hermes, constat 16). En 3b, `runtime.describe` doit rendre **le même** `profile_id` que l'`attach` de la connexion, sinon `gateway_profile`. Le chemin n'est jamais stocké, journalisé ni servi. Écartés : lire `profile_name` de l'instantané (connu après `session.create`, trop tard) ; passer `profile` dans chaque appel (paramètre absent de la liste du cadrage).
- **G6 — Ticket.** `Attach` est un `dataclass(frozen=True)` dont `url` et `protocols` sont `field(repr=False)` ; `ticket` n'y est pas gardé (seule sa présence est vérifiée) ; rien n'est écrit en base, dans un journal ni dans une réponse. Toute erreur est `GatewayError(code)` (le message **est** le code, liste fermée G10), **levée hors du bloc `except`** : le bloc ne fait que noter le code, l'exception part après lui. `raise … from None` ne suffit pas : il vide `__cause__` mais garde `__context__` (vérifié ici : `__context__` reste la `JSONDecodeError`, dont `.doc` porte la sortie entière d'`attach`, ticket compris). L'`Attach` n'est passé qu'à `connect` puis abandonné.
- **G7 — Connexion** (3b) : `websockets.asyncio.client.connect(url, subprotocols=list(protocols), proxy=None, max_size=4 * 1024 * 1024, open_timeout=10, logger=WS_LOG)` ; pas d'`origin`, en-tête `User-Agent` par défaut (celui du relevé du 2026-12-07). **`WS_LOG`** = `logging.getLogger("nexus.chats.ws")` réglé une fois à `CRITICAL + 1`, `propagate = False`, un `NullHandler` : ni en-tête, ni trame n'atteint un journal, quel que soit le niveau de la racine (constat 3). Sous-protocole choisi ≠ `hermes-gateway-v1` → fermeture, `gateway_protocol`. Échecs : refus HTTP de la poignée de main ou connexion refusée → `gateway_down` ; `open_timeout` → `gateway_timeout`.
- **G8 — JSON-RPC.** `ALLOWED = frozenset({"runtime.describe", "session.create", "session.resume", "session.detach", "prompt.submit", "prompt.receipt", "session.transcript", "session.interrupt", "prompt.resolve_unknown"})`, contrôlé **avant** la construction de la trame : une autre méthode lève `ForbiddenMethod` (sous-classe d'`AssertionError` : erreur de programmation, jamais une trame). Ids entiers croissants par connexion. Les paramètres ne sont construits que par les enveloppes typées (G9), à clés fixes. Trames reçues : objet JSON texte, sinon (binaire, JSON invalide, tableau, `NaN`) `gateway_protocol` et fermeture ; avec `id` et `method` (question du serveur) → réponse `{"jsonrpc": "2.0", "id": <id>, "error": {"code": -32601, "message": "method not found"}}`, **jamais un `result`**, comptée ; avec `method` sans `id` (évènement) → ignorée, ni gardée ni journalisée ; réponse à un autre id → ignorée ; réponse à notre id : `result` → rendu, `error` → `RpcRefused(reason)`, où `reason` = `error.data.reason` s'il suit `[a-z_]{1,40}`, sinon `None` ; `message` et `detail` jamais gardés. `idle(seconds)` lit et traite les trames pendant l'attente entre deux reçus. Délais : 15 s par appel (`CALL_SECONDS`) → `gateway_timeout` ; 30 s pour la réponse de `prompt.submit` (`SUBMIT_SECONDS`, G18).
- **G9 — Enveloppes et formes** (`gateway_shapes.py`, pures, `GatewayError("gateway_protocol")` sur toute forme hors contrat) :
  - `describe()` : `session_create.sources` contient `tui`, `session_create.parameters` contient `request_id`, `capabilities` contient `durable-admission-v1` et `session-transcript-v1`, sinon `gateway_incompatible` ; `profile_id` (G5). Rend `sends_client` (si `client` est listé).
  - `create(thread_id)` : `{request_id: "nexus-nx-chat-<n>", source: "tui"}` plus `client: {name: "nexus", version: <version de nexus>}` si `sends_client` ; rien d'autre. Rend `Opened(live_id, stored_id, subscription_id)` ; `stored_id` doit suivre `[a-z0-9][a-z0-9_-]{0,127}` (P7 du lot 1), sinon `gateway_session_id`.
  - `resume(stored_id)` : `{session_id: stored_id, omit_messages: true}` (l'historique ne transite pas ; 4 Mio par trame) ; rend `Opened`. Refus → `gateway_session_id`.
  - `submit(live_id, text, message_id)` : `{session_id, text, submission_id: "nexus-nx-chatmsg-<n>"}` exactement. Rend `Admission(admission_id, status, outcome)` si `admission_id` suit `[A-Za-z0-9_.:-]{1,128}` et `status` est dans la liste ; sinon (`voice_stopped`, champ absent, motif faux) `NoAdmission`.
  - `receipt(live_id, admission_id)` : `{session_id, admission_id, include_result: false}` ; rend `Receipt(status, outcome, execution_generation)`.
  - `transcript(live_id, cursor)` : `{session_id, limit: 200, order: "oldest"}` plus `cursor` s'il n'est pas nul ; rend `Page(rows, next_cursor, reset)` ; `next_cursor` texte de 1 à 512 caractères (`CURSOR_MAX`) ou nul ; chaque ligne gardée telle quelle pour `turn_rows` (G15), jamais journalisée.
  - `detach(live_id, subscription_id)`. `interrupt` et `resolve_unknown` sont dans `ALLOWED` mais leurs enveloppes arrivent avec la PR 4.
- **G10 — Codes fermés.** Avant la trame (`BEFORE_FRAME`) : `hermes_bin_missing`, `gateway_down`, `gateway_timeout`, `gateway_incompatible`, `gateway_profile`, `gateway_draining`, `gateway_inaccessible`, `gateway_not_local`, `gateway_outdated`, `gateway_protocol`, `gateway_session_id`, `gateway_transcript`. **Permanents** (un seul essai) : `hermes_bin_missing`, `gateway_incompatible`, `gateway_profile`, `gateway_not_local`, `gateway_outdated`, `gateway_protocol`, `gateway_session_id`, `profile_changed` ; les autres sont transitoires (G17). Après la trame : `submit_lost`, `gateway_refused`, `restart_in_flight`, `reply_timeout`, `turn_lost`, `foreign_rows` (= « les lignes du tour ne s'attribuent pas sans ambiguïté », G15). Fins de tour : `turn_failed`, `turn_interrupted`, `turn_outcome_unknown` (G11). Plus `chat_capacity`, `restart_not_sent` (N20). Tous tiennent dans `String(32)`.
- **G11 — Issue d'un reçu `terminal`** (table fermée) : `completed` → `answered` (code nul) ; `failed` → `failed_after_submit` `turn_failed` ; `cancelled`, `interrupted` → `cancelled` `turn_interrupted` ; toute autre valeur ou nulle → `failed_after_submit` `turn_outcome_unknown`. Jamais `answered` hors de `completed`. Les lignes du tour sont rangées dans les quatre cas (réponse partielle d'un tour arrêté, cadrage §4.7) ; mais `completed` **sans aucune ligne `assistant` rangeable** → `unknown` `foreign_rows` (jamais « Répondu » sans réponse, cadrage §10 cas 6 ter).
- **G12 — État du canal** (`chats/channel.py`, 3a). `ChannelProbe` dans `app.state.chat_channel` : un `attach` au plus par 60 s (`PROBE_SECONDS`), déclenché par `GET /api/chat-channels` dans le fil de la requête ; un seul à la fois (`threading.Lock().acquire(blocking=False)`) : une requête concurrente rend le dernier état (ou `pending` s'il n'y en a pas). `attach` seul, jamais de WebSocket (cadrage §4.8 : pas de `runtime.describe` pour ce seul affichage) ; le ticket obtenu est jeté. États : `ok` (attach valide) ; `outdated` (`gateway_outdated`) ; `incompatible` (`gateway_incompatible`) ; `unavailable` avec le code pour tout le reste (`hermes_bin_missing` compris, **sans processus**). `source: "hermes-gateway"` et `last_check_at` après une vérification, `nexus.settings` avant ; canal éteint : inchangé (N14). Ni URL, port, chemin, profil ni ticket dans la réponse. En 3d, le travailleur y inscrit aussi le dernier code d'avant la trame qu'il a observé (même cache, même horloge).

**Tours (3c)**

- **G13 — Transitions** (`chats/transitions.py`, pure ; `states.py` garde les gestes) : `check(from_state, to_state, code)` lève `ValueError` hors de la table du §4 ; chaque écriture de `turns` l'appelle avant d'écrire. La table contient toutes les transitions du cadrage (celles de la PR 4 comprises : `failed → queued`, `unknown → admitted|answered|failed_after_submit|cancelled|lost`), pour que la PR 4 n'y touche pas.
- **G14 — Écritures conditionnelles** (`chats/turns.py`) : une fonction par changement d'état, chacune **sa propre transaction courte**, dont la **première écriture** est l'`UPDATE chat_messages … WHERE id = :id AND direction = 'out' AND state = :attendu` (verrou d'écriture pris avec un instantané frais, constat 1 de la PR 2) ; `rowcount == 0` → `rollback`, rien n'est écrit, la fonction rend `False` (un geste ou une suppression est passé avant). Détail au §5.
- **G15 — Attribution** (`chats/turn_rows.py`, pure) sur les lignes lues **depuis le curseur de départ** jusqu'à une page vide :
  1. une page `reset: true` → ambigu ;
  2. lignes `row_kind == "compaction"` sautées ; toute autre ligne doit avoir `row_kind == "message"`, un `role` texte et un `row_id` entier (pas un booléen), sinon ambigu ; deux `row_id` égaux → ambigu ;
  3. **exactement une** ligne `role == "user"` (quel que soit son `display_kind`), dont `text` est **exactement** le corps envoyé (masqué), sinon ambigu (TUI ou autre surface dans la session, texte normalisé par Hermes) ;
  4. une ligne `assistant` ou `tool` **avant** notre ligne `user` → ambigu (un autre tour, par exemple abandonné, tourne encore) ;
  5. réponse : les lignes `assistant` **après** notre ligne `user`, `display_kind` nul, `text` non vide après `strip()`, dans l'ordre ; au plus 500 (`REPLIES_MAX`), au-delà ambigu ;
  6. une ligne `truncated: true` de Hermes donne un message `truncated`.
  Rend `Attributed(user_row_id, replies)` ou `AMBIGUOUS`. Toute ambiguïté donne `unknown` `foreign_rows` et **rien n'est rangé**. Écartés : attribuer par l'ordre seul (une ligne du TUI au même texte passerait pour la nôtre) ; relire depuis le début après un `reset` (« une seule ligne `user` après le curseur » ne s'évalue plus).
- **G16 — Messages entrants** : corps par `masking.mask_text(text)` (nouvelle fonction publique de `conversations/masking.py` : `_mask` puis `cut(…, BODY_MAX)`, rend `(body, redacted, truncated)` ou `None` si rien ne reste ; une ligne vide après masquage est sautée) ; `direction = "in"`, `state = "received"`, `author = "helios"`, `in_reply_to` = le sortant, `hermes_row_id` = la ligne, `truncated` = coupe ou ligne coupée par Hermes. **`at = created_at = l'instant de l'écriture finale`** (horloge de Nexus, M8) : l'ordre dans le tour suit l'id ; jamais l'horodatage de Hermes (affichage seulement, facultatif, d'une autre horloge).
- **G17 — Balayage de démarrage** : `turns.restart_in_flight(factory)` : `UPDATE chat_messages SET state = 'unknown', state_code = 'restart_in_flight' WHERE direction = 'out' AND state = 'submitting'`, une transaction, appelé dans le lifespan juste après `store.mark_restart` (N20), **canal allumé ou non** (c'est la vérité : une trame a pu partir). `settled_at` reste nul (`unknown` n'est pas final), `admission_id` aussi, `transcript_cursor` gardé. Une ligne de journal fixe si le compte est non nul.
- **G18 — Après la trame, aucune nouvelle demande** (cadrage §4.5 point 5, condition §14.1) : la déduplication par `submission_id` d'une connexion à l'autre n'est **ni prouvée ni mesurée** (la mesurer coûterait un tour de modèle de plus que les deux du §14.6, voir §9) ; une réponse perdue donne `unknown` `submit_lost` dès la première perte. La liste fermée des refus « avant admission » est **vide** (`PRE_ADMISSION_REFUSALS = frozenset()`) : tout refus de `prompt.submit` donne `unknown` `gateway_refused`. Les deux se lèveront par une PR à part, avec sa propre mesure.
- **G19 — Route Abandonner** (3c) : `POST /api/chats/messages/{chat_msg_ref}/abandon`, sans corps (un corps est ignoré), routeur d'écriture (humains seuls, `no-store`). Ordre : 403 → 404 « message introuvable » (référence invalide ou absente) → `turns.abandon` : `UPDATE … SET state = 'abandoned', settled_at = :now WHERE id = :id AND direction = 'out' AND state = 'unknown'` ; une ligne → 200 `ChatMessageOut` ; aucune → relecture : absent → 404 ; déjà `abandoned` → 200 avec l'état courant (idempotent, cadrage §7.2) ; sinon (autre état, ou message entrant) → 409 `wrong_state` « message : ce geste n'est pas permis dans son état actuel ». Aucun appel à Hermes, canal allumé ou éteint (comme la suppression, N12). `states.AVAILABLE_ACTIONS = frozenset({"abandon"})`. Journal : `chat : message nx-chatmsg-<n> abandonné par <acteur>`.

**Travailleur (3d)**

- **G20 — Préparer en `queued`, prendre juste avant la trame.** Pour un message `queued` : contrôle du profil, `attach`, connexion, `describe`, `create` ou `resume`, lecture du curseur de départ, **tout en `queued`** ; puis `turns.take` (une transaction : `queued → submitting` **et** écriture du curseur, et de `hermes_session_id` / `hermes_profile` pour une session neuve), puis la trame. Ainsi un arrêt avant `take` laisse un `queued` (→ `failed` `restart_not_sent` au redémarrage, vrai : rien n'est parti), et un arrêt après donne `unknown` `restart_in_flight`. `submitting → failed` (permis par la table) n'est utilisé que par la liste fermée G18, vide.
- **G21 — Borne des 60 s ancrée sur `created_at`** (instant persistant du clic) : aucune tentative ne commence après `created_at + 60 s`, et **la borne est revérifiée juste avant `take`** : la trame part au plus tard à `created_at + 60 s`, jamais après, même si la préparation a traîné. Tentatives à 0, 10 et 30 s de la première (`RETRY_DELAYS`), codes permanents sans nouvel essai (G10). Échec : `queued → failed` avec le code de la dernière tentative, **dès que plus aucune tentative ne peut commencer** (juste après l'échec de la troisième, ou de la première pour un code permanent), jamais plus tard que la borne ; un message dont la borne est passée **avant** sa première tentative (il attendait derrière un autre) prend le dernier code transitoire observé par le travailleur, sinon `gateway_timeout`. La PR 4 devra choisir l'ancre d'un message réessayé (`failed → queued`), dont `created_at` est ancien (§11).
- **G22 — Perte de la réponse de `session.create`** : rien de coûteux n'a tourné (une session vide n'apparaît pas dans `state.db`), donc la tentative suivante dans la borne renvoie `create` sous **le même** `request_id`. Refus (`admission_conflict` ou autre) → `failed` `gateway_session_id` ; la discussion reste alors inutilisable (chaque Réessayer de la PR 4 recevrait le même refus) et Loïc en ouvre une autre : limite assumée, relevée au §11.
- **G23 — Curseur de départ.** Session neuve (créée par cette tentative) : curseur nul, aucune lecture (la session n'a pas encore de ligne). Session existante : `transcript` depuis `transcript_cursor` (nul = depuis le début) jusqu'à une page vide, au plus 100 pages (`PAGES_MAX`) ; un `reset` en route n'empêche pas de lire jusqu'à la fin (seul le curseur de fin compte) ; `not_found` avec un curseur gardé nul → curseur nul (la session n'a pas encore de ligne) ; autre refus, page de trop ou curseur de plus de 512 caractères → `gateway_transcript` (transitoire, avant la trame).
- **G24 — Attente attachée** (`waiter`) : sur la connexion de l'envoi (déjà abonnée par `create`/`resume`), `idle(5)` puis `prompt.receipt` toutes les 5 s (`RECEIPT_SECONDS`) ; échéance **`admitted_at + NEXUS_CHAT_REPLY_MAX_MINUTES`** (persistante : un redémarrage ne rouvre pas de fenêtre) → `admitted → unknown` `reply_timeout`. Reçu `unknown` → `turn_lost`. Reçu `terminal` → relecture depuis `transcript_cursor` relu en base, attribution (G15), issue (G11), écriture finale (§5). Coupure → reconnexion (`attach`, connexion, `describe`, `resume(stored_id)`) au plus une fois par 30 s (`RECONNECT_SECONDS`), jusqu'à l'échéance. À chaque tour de boucle, l'état est relu : s'il n'est plus `admitted` (geste de la PR 4), l'attente s'arrête sans rien écrire. Fin : `detach`, fermeture, connexion d'attente libérée ; une ligne INFO `chat : nx-chatmsg-<n> : <k> questions de la passerelle refusées` si `k > 0`.
- **G25 — `ChatWorker`** (`chats/loop.py`) : démarré dans le lifespan seulement si `gateway_enabled(settings)` ; `POLL_SECONDS = 1.0`, **sommeil d'abord** ; un seul envoyeur (les envois passent un par un, par id croissant), des tâches d'attente en parallèle ; `Slots(4)` : un message n'est pris que si une connexion d'attente est libre, gardée de la préparation à la fin de l'attente ; au premier tick, une attente reprend pour chaque `admitted` (sans envoi). Toute écriture SQLite passe par `asyncio.to_thread` sous un `threading.Lock` du travailleur. `stop()` : drapeau, annulation des tâches (sockets fermées, sans `detach`), puis attente du verrou (borne de 30 s, puis sans borne, comme `Conversations.stop`), **avant** `engine.dispose()`. Tests : fixture autouse **`quiet_chat_worker`** dans `conftest.py` (`POLL_SECONDS = 3600`, comme `quiet_run_supervisor`) ; les tests du travailleur appellent `worker.tick()` ou règlent eux-mêmes un `POLL_SECONDS` court. Aucun test de la PR 2 ne voit donc de travailleur.
- **G26 — `admitted` au démarrage, canal éteint** : il reste `admitted` (cadrage §4.8 : « lire n'est pas relancer ») et l'attente reprend quand le canal est rallumé ; d'ici là sa discussion ne se supprime pas (N18) et ne s'abandonne pas (`unknown` seulement). Limite assumée, notée au §11.
- **G27 — Journaux** : seulement des références `nx-chat-`/`nx-chatmsg-`, des comptes, des codes fixes, l'acteur. Lignes fixes : abandon (G19), balayage (G17), questions refusées (G24), échec d'une passe (`chat : passe du travailleur échouée (<classe>)`), message passé `failed`/`unknown` (`chat : nx-chatmsg-<n> → <état> (<code>)`). Jamais un texte, un titre, une URL, un port, un ticket, un id de session ou d'admission, un chemin de profil, un `reason` de Hermes.

## 4. Machine d'état et table des transitions (G13)

| De | Vers | Codes admis | Qui (PR) |
|---|---|---|---|
| `queued` | `submitting` | nul | travailleur (3d) |
| `queued` | `failed` | `BEFORE_FRAME`, `chat_capacity`, `profile_changed`, `restart_not_sent` | travailleur (3d), démarrage (N20) |
| `submitting` | `admitted` | nul | travailleur |
| `submitting` | `failed` | `BEFORE_FRAME`, `gateway_refused` (liste fermée seulement) | travailleur (inutilisé tant que la liste est vide) |
| `submitting` | `unknown` | `submit_lost`, `gateway_refused`, `restart_in_flight` | travailleur, démarrage (G17) |
| `admitted` | `answered` | nul | travailleur |
| `admitted` | `failed_after_submit` | `turn_failed`, `turn_outcome_unknown` | travailleur |
| `admitted` | `cancelled` | `turn_interrupted` | travailleur (PR 4 : Arrêter) |
| `admitted` | `unknown` | `reply_timeout`, `turn_lost`, `foreign_rows` | travailleur |
| `failed` | `queued` | nul | PR 4 (Réessayer) |
| `unknown` | `admitted`, `answered`, `failed_after_submit` | comme depuis `admitted` | PR 4 (Relire) |
| `unknown` | `cancelled` | `turn_interrupted` (depuis `reply_timeout` seulement) | PR 4 (Arrêter) |
| `unknown` | `lost` | nul (depuis `turn_lost` seulement) | PR 4 (Clore) |
| `unknown` | `abandoned` | nul (tout code) | route (3c) |

`submitting → failed` avec `submit_lost` ou `restart_in_flight` est refusé ; `chat_capacity` ne part que de `queued` ; `answered`, `failed_after_submit`, `cancelled`, `lost`, `abandoned`, `received` n'ont aucune sortie.

## 5. Transactions et concurrence

**Chaque écriture**, sa transaction et sa garde (première écriture = l'`UPDATE` gardé, constat 1 de la PR 2) :

| Écriture | Transaction | Garde | Perdant |
|---|---|---|---|
| Balayage `queued → failed` (N20) | une, au démarrage | `state = 'queued'` | — |
| Balayage `submitting → unknown` (G17) | une, au démarrage, après N20 | `state = 'submitting'` | — |
| `queued → failed` (G21) | une | `state = 'queued'` | rowcount 0 : supprimé entre-temps, rien |
| **`take`** (G20) | une : (1) `UPDATE chat_messages SET state='submitting', submitted_at=:now WHERE id AND state='queued'` ; (2) `UPDATE chat_threads SET transcript_cursor=:c, hermes_session_id=:sid, hermes_profile=COALESCE(hermes_profile, :p) WHERE id=:t AND (hermes_session_id IS NULL OR hermes_session_id=:sid) AND (hermes_profile IS NULL OR hermes_profile=:p)` ; `commit` | (1) rowcount 1 ; (2) rowcount 1 | (1) 0 : supprimé → `rollback`, ni trame ni écriture ; (2) 0 → `rollback`, relecture : profil différent → `queued → failed` `profile_changed`, sinon `gateway_session_id` ; `IntegrityError` (`uq_chat_threads_hermes_session_id`) → `rollback`, `queued → failed` `gateway_session_id` |
| `submitting → admitted` | une : `state, admission_id, admitted_at` | `state = 'submitting'` | 0 : impossible hors bogue (ni geste ni suppression sur `submitting`) : journal, attente abandonnée |
| `submitting → unknown`, `→ failed` | une | `state = 'submitting'` | idem |
| `admitted → unknown` (G24) | une | `state = 'admitted' AND admission_id = :aid` | 0 : un geste est passé, rien |
| **Écriture finale** (G11, G15, G16) | une : (1) `UPDATE` du sortant (`state`, `state_code`, `settled_at`, `hermes_row_id` = ligne `user`) ; (2) `INSERT` des entrants ; (3) `UPDATE chat_threads SET message_count = (SELECT count(*) …), last_message_at = :now` ; `commit` | (1) `state = :lu AND admission_id = :aid` (`:lu` = `admitted` ici, `unknown` pour le Relire de la PR 4) | (1) 0 → `rollback` : ni lignes ni état (réponse lue après un Abandonner : non rangée) ; (2) `IntegrityError` (`hermes_row_id` déjà rangé dans la discussion) → `rollback`, puis `admitted → unknown` `foreign_rows` |
| `unknown → abandoned` (G19) | une | `state = 'unknown' AND direction = 'out'` | 0 → relecture : 404, 200 (déjà `abandoned`) ou 409 `wrong_state` |

Règles transverses :
- Les écritures de l'envoyeur et des attentes ne portent que sur **leur** message ; Abandonner ne part que d'`unknown`, l'attente que d'`admitted` : un geste et l'attente ne peuvent pas écrire le même passage, et l'écriture finale gagne ou perd en bloc contre la PR 4 (Relire, Arrêter) par sa garde.
- `DELETE` d'une discussion reste refusé pour `submitting` et `admitted` (N18) ; un `queued` en préparation peut être supprimé : `take` ne trouve rien, aucune trame ne part (une session Hermes vide peut rester, sans ligne dans `state.db`).
- Les lectures de préparation (fil, curseur, profil) ne tiennent ni verrou ni instantané ; seule compte la transaction `take`. Le profil est gardé dans `take` par sa clause `hermes_profile IS NULL OR hermes_profile = :p` (le contrôle fait en préparation n'est qu'un confort) ; `hermes_profile` n'est écrit que s'il était nul (`COALESCE`), avec la session.
- Aucune écriture SQLite sur la boucle `asyncio` (G25).

**Redémarrage, dans chaque état** :

| État trouvé au démarrage | Effet | Par |
|---|---|---|
| `queued` (préparé ou non) | `failed` `restart_not_sent` (rien n'est parti : la trame suit toujours `take`) | N20 |
| `submitting` (trame partie ou non) | `unknown` `restart_in_flight`, sans `admission_id` ; Abandonner (3c) ; Relire (PR 4) ne pourra rien retrouver par une lecture (constat 9) | G17 |
| `admitted` | inchangé ; attente reprise au premier tick (canal allumé), sans `prompt.submit`, échéance `admitted_at + max` ; canal éteint : reste `admitted` (G26) | G24, G25 |
| `unknown`, finals, `received` | inchangés | — |
| Arrêt pendant l'écriture finale | transaction entière ou rien : `admitted`, relu au tick suivant, mêmes lignes (`hermes_row_id`) | §5 |
| Arrêt entre `session.create` et `take` | `queued` → `failed` `restart_not_sent` ; la session vide reste chez Hermes ; le message suivant renvoie `create` sous le même `request_id` (G22) | N20, G22 |

## 6. Fichiers

| PR | Fichier | Action | Lignes prévues |
|---|---|---|---|
| 3a | `server/src/nexus/chats/gateway_cli.py` | nouveau : `Attach`, `GatewayError`, `attach(settings)`, G2 à G6 | ~190 |
| 3a | `server/src/nexus/chats/channel.py` | nouveau : `ChannelProbe` (G12) | ~110 |
| 3a | `server/src/nexus/chats/api.py` | `channel_view` passe par la sonde | 186 → ~200 |
| 3a | `server/src/nexus/adapters/codex_process.py` | `spawn(..., hide_window=False)`, `taskkill` sans fenêtre | 189 → ~197 |
| 3a | `server/src/nexus/app.py` | `app.state.chat_channel` | 284 → ~287 |
| 3a | `server/tests/gateway_support.py` | nouveau : faux `hermes gateway attach` (script, `.cmd`, scénario, journal d'argv et de drapeaux) | ~160 |
| 3a | `server/tests/test_chats_attach.py` | nouveau : cas A1 à A14 | ~420 |
| 3a | `server/tests/test_chats_channel_probe.py` | nouveau : cas A15 à A21 ; cas 22 de la PR 2 mis à jour dans `test_chats_threads.py` | ~240 |
| 3b | `server/src/nexus/chats/gateway_client.py` | nouveau : `connect`, `Connection.call`, `idle`, `ALLOWED`, `WS_LOG` (G7, G8) | ~260 |
| 3b | `server/src/nexus/chats/gateway_shapes.py` | nouveau : formes et enveloppes (G9) | ~230 |
| 3b | `server/pyproject.toml`, `server/uv.lock` | `websockets>=17.1` en dépendance directe | +1 |
| 3b | `server/tests/gateway_support.py` | + fausse passerelle (`FakeGateway`, en boucle ou dans un fil, journal `websockets` muet) | 160 → ~480 |
| 3b | `server/tests/test_chats_gateway_client.py` | nouveau : cas B1 à B11 | ~520 |
| 3b | `server/tests/test_chats_gateway_shapes.py` | nouveau : cas B12 à B18 | ~330 |
| 3c | `server/src/nexus/chats/transitions.py` | nouveau, pur (G13, G10, G11) | ~140 |
| 3c | `server/src/nexus/chats/turns.py` | nouveau : `restart_in_flight`, `take`, `fail_queued`, `admit`, `after_frame`, `wait_unknown`, `settle`, `abandon` (G14, G17, G19) | ~300 |
| 3c | `server/src/nexus/chats/turn_rows.py` | nouveau, pur (G15, G16) | ~160 |
| 3c | `server/src/nexus/conversations/masking.py` | `mask_text` public | 149 → ~160 |
| 3c | `server/src/nexus/chats/states.py` | `AVAILABLE_ACTIONS = {"abandon"}` | 39 → ~40 |
| 3c | `server/src/nexus/chats/api_send.py` | route `abandon` | 160 → ~200 |
| 3c | `server/src/nexus/app.py` | `turns.restart_in_flight` après `mark_restart` | ~287 → ~289 |
| 3c | `server/tests/test_chats_transitions.py` | nouveau : C1, C2 | ~170 |
| 3c | `server/tests/test_chats_turns.py` | nouveau : C3 à C10 | ~480 |
| 3c | `server/tests/test_chats_turn_rows.py` | nouveau : C11 à C19 | ~420 |
| 3c | `server/tests/test_chats_abandon.py` | nouveau : C20 à C24 | ~280 |
| 3c | `test_chats_restart.py`, `test_chats_states.py`, `test_chats_threads.py` | cas 61, 46, 19 mis à jour (constat 6) | ±40 |
| 3d | `server/src/nexus/chats/sender.py` | nouveau : préparation, `take`, trame, retentatives (G20 à G23) | ~290 |
| 3d | `server/src/nexus/chats/waiter.py` | nouveau : attente, reconnexion, relecture, écriture finale (G24) | ~260 |
| 3d | `server/src/nexus/chats/loop.py` | nouveau : `ChatWorker`, `Slots`, `stop` (G25) | ~200 |
| 3d | `server/src/nexus/app.py` | travailleur dans le lifespan, `stop` avant `dispose` | ~289 → ~305 |
| 3d | `server/tests/conftest.py` | fixture autouse `quiet_chat_worker` | 303 → ~311 |
| 3d | `server/tests/gateway_support.py` | + fil de la fausse passerelle, aides de bout en bout | ~480 → ~590 |
| 3d | `server/tests/test_chats_sender.py` | nouveau : D1 à D10, D24 à D29 | ~560 |
| 3d | `server/tests/test_chats_waiter.py` | nouveau : D11 à D17, D20 | ~500 |
| 3d | `server/tests/test_chats_worker.py` | nouveau : D18, D19, D21 à D23 | ~380 |

Aucun fichier au-delà de 400 lignes (600 pour un test). Si `gateway_support.py` approche 600 en 3d, le fil de la passerelle part dans `tests/gateway_thread_support.py`. Si `app.py` dépasse 320, le branchement du chat (balayages, travailleur, sonde) part dans `chats/lifespan.py`.

## 7. Cas limites (tests d'abord)

Secrets, tickets et marqueurs construits à l'exécution (`"ghp_" + "A" * 36`, `"tk" + secrets.token_hex(16)`, `"zq" + uuid.uuid4().hex[:10]`). Aucun test ne lance le vrai `hermes` (`never_the_real_codex` le refuse par son nom ; le faux s'appelle `fake-gateway-cli`) ni un modèle. Tout processus de test sous Windows part avec `CREATE_NO_WINDOW` (le faux `.cmd` passe par `spawn(hide_window=True)` ; les sous-processus que le faux lance, aucun). Asynchrone : `asyncio.run` dans des tests synchrones ; horloge (`now`) et sommeils (`sleep`) injectés.

**3a — `test_chats_attach.py`**
- A1 `test_attach_argv_is_exact` : argv `["gateway", "attach", "--json"]`, jamais `--start`, `--recover`, ni `kanban`.
- A2 `test_attach_env_is_filtered` : ni `NEXUS_*`, ni `HERMES_PROFILE`, ni `HERMES_KANBAN_BOARD` (semés) ; `HERMES_HOME` passe ; `PYTHONUTF8=1`.
- A3 `test_attach_opens_no_window` : sous Windows, `creationflags` contient `CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP` (espion sur `Popen`) ; ailleurs `start_new_session`. `test_spawn_keeps_its_flags_by_default` : `hide_window` absent → drapeaux inchangés pour Codex et Hermes.
- A4 `test_attach_exit_codes_map_to_fixed_codes` (paramétré) : 3, 4, 5, 6, 7 → codes de G3 ; 1, 2, 255 → `gateway_down`.
- A5 `test_attach_timeout_kills_the_tree` : faux qui ne rend jamais la main, `ATTACH_SECONDS = 1` → `gateway_down`, arbre arrêté (`process_support`).
- A6 `test_attach_unusable_output` : JSON invalide, tableau, `NaN`, sortie > 64 Kio, `state != "ready"`, ticket vide ou absent → codes de G3.
- A7 `test_attach_url_must_be_local` : admis `127.0.0.1`, `[::1]`, `localhost` avec port ; refusés `0.0.0.0`, `192.168.1.2`, `example.org`, `wss`, `http`, chemin `/ws`, `?t=1`, `#x`, `u@127.0.0.1`, port absent, 0, 65 536 → `gateway_not_local`, aucune connexion.
- A8 `test_attach_protocol_rules` : `protocol` autre, `protocols` sans `hermes-gateway-v1`, vide, cinq entrées, jeton avec espace ou virgule → `gateway_incompatible`.
- A9 `test_attach_code_sha` : différents → `gateway_outdated` ; absent ou vide → `gateway_incompatible`.
- A10 `test_attach_profile_default_only` : `C:\…\hermes` et `/home/x/.hermes` → admis ; `…\profiles\work`, `…/Profiles/work/` → `gateway_profile` ; nom nu `default` admis, `work` refusé ; vide, nombre → refusé ; `settings.hermes_profile = "work"` → toujours refusé.
- A11 `test_attach_without_binary_spawns_nothing` : binaire absent → `hermes_bin_missing`, `Popen` jamais appelé.
- A12 `test_attach_ticket_never_leaks` : sur les scénarios A4 à A10 et un succès, le ticket semé n'est ni dans `repr(attach)`, ni dans `str`/`repr` d'une `GatewayError`, ni dans `__cause__`/`__context__`, ni dans `caplog` (racine en DEBUG).
- A13 `test_attach_stderr_is_never_read` : un marqueur écrit sur stderr n'apparaît nulle part (journaux, exceptions).
- A14 `test_kill_tree_opens_no_window` : sous Windows, `taskkill` reçoit `CREATE_NO_WINDOW`.

**3a — `test_chats_channel_probe.py`**
- A15 `test_channel_off_probes_nothing` : canal éteint → `disabled` `channel_off`, aucun processus.
- A16 `test_switch_without_binary_is_unavailable` : interrupteur et `hermes_bin` vers un fichier absent → `enabled: true`, `unavailable` `hermes_bin_missing`, `source: "hermes-gateway"`, aucun processus (ligne `{}` du cas 22 de la PR 2 mise à jour) ; interrupteur sans `hermes_bin` → `disabled` `hermes_bin_missing` comme avant.
- A17 `test_channel_ok_says_nothing_of_the_gateway` : faux `attach` valide → `ok`, `last_check_at` posé ; le texte de la réponse ne contient ni `ws://`, ni le port, ni le ticket, ni le chemin du profil, ni celui du binaire ; `no-store`.
- A18 `test_channel_probe_at_most_once_a_minute` : deux `GET` en 59 s → un `attach` ; à 60 s (horloge remplacée) → un second.
- A19 `test_concurrent_probes_spawn_one_attach` : deux `GET` simultanés (faux `attach` retenu par une barrière) → un `attach`, l'autre rend l'état précédent ou `pending`.
- A20 `test_probe_states` (paramétré) : codes 3 → `incompatible`, `code_sha` différent → `outdated`, 5, 6, 7, autre, profil, URL → `unavailable` avec le code.
- A21 `test_agents_never_trigger_a_probe` : chaque agent → 403, aucun processus.

**3b — `test_chats_gateway_client.py`** (fausse passerelle dans la même boucle)
- B1 `test_a_method_off_the_list_never_leaves` : `ALLOWED` égale les neuf ; `call("shell.exec")`, `call("client.capabilities")`, `call("config.set")` → `ForbiddenMethod`, la passerelle compte zéro trame.
- B2 `test_frames_carry_only_listed_methods_and_keys` : sur tous les scénarios de 3b, chaque trame envoyée a une méthode de `ALLOWED` et les clés exactes de son enveloppe (`prompt.submit` : `{session_id, text, submission_id}` ; `session.create` : `{request_id, source}` ± `client` ; jamais `model`, `provider`, `toolsets`, `title`, `cwd`, `api_key`, `base_url`, `yolo`, `skills`, `run_budget`, `truncate_*`, `confirm_*`, `display_kind`, `queued`, `profile`).
- B3 `test_server_requests_get_method_not_found` : `sudo`, `secret`, `vault.code`, `vault.unlock_prompt`, `approval`, `clarify` et une méthode inconnue, pendant `call` et pendant `idle` → réponse `-32601` à leur id, **aucune trame `result`** envoyée par le client, compteur égal à 7.
- B4 `test_events_are_neither_kept_nor_logged` : `event`, `message.delta` avec un marqueur → ni dans `caplog` (DEBUG), ni dans un objet rendu.
- B5 `test_handshake_has_no_origin_and_no_proxy` : la passerelle voit `Origin` absent et les sous-protocoles de l'`attach` ; `HTTPS_PROXY`/`HTTP_PROXY`/`ALL_PROXY` vers un port fermé ne détournent rien.
- B6 `test_wrong_subprotocol_closes` : sous-protocole choisi autre ou absent → `gateway_protocol`, connexion fermée.
- B7 `test_handshake_failures_map_to_codes` : 401 → `gateway_down` ; port fermé → `gateway_down` ; poignée de main qui ne répond pas → `gateway_timeout` ; le ticket n'est dans aucune exception.
- B8 `test_malformed_frames` : trame binaire, JSON invalide, tableau, `NaN`, trame > 4 Mio → `gateway_protocol`.
- B9 `test_refusals_keep_only_a_reason_token` : `error.data.reason = "queue_full"` → `RpcRefused("queue_full")` ; raison hors motif → `None` ; un marqueur dans `message` et `detail` n'est nulle part.
- B10 `test_call_timeout` : pas de réponse → `gateway_timeout` après `CALL_SECONDS` (réduit).
- B11 `test_ticket_and_frames_never_reach_the_logs` : racine et `websockets` en DEBUG, `caplog` en DEBUG : ni ticket, ni texte d'une trame, ni URL, ni port ; `WS_LOG` n'a pas de gestionnaire qui écrit et ne propage pas.

**3b — `test_chats_gateway_shapes.py`**
- B12 `test_describe_rules` : `tui` absent, `request_id` absent, capacité absente → `gateway_incompatible` ; `profile_id` différent de l'`attach` → `gateway_profile` ; `client` envoyé seulement s'il est listé.
- B13 `test_create_params_and_stored_id` : `request_id == "nexus-nx-chat-7"`, `source == "tui"` ; `stored_session_id` en majuscules, de 129 caractères, `../x`, vide, nombre → `gateway_session_id` ; forme `20261208_101500_a1b2c3` admise.
- B14 `test_resume_params` : `{session_id: <stocké>, omit_messages: true}` ; refus → `gateway_session_id`.
- B15 `test_submit_params_and_admission` : `submission_id == "nexus-nx-chatmsg-12"` ; `{voice_stopped: true}`, `admission_id` absent, avec espace, de 129 caractères, `status` hors liste → `NoAdmission`.
- B16 `test_receipt_shapes` : `status` hors liste, `outcome` non texte → `gateway_protocol` ; `include_result: false` envoyé.
- B17 `test_transcript_page_shapes` : `limit: 200`, `order: "oldest"`, `cursor` absent s'il est nul ; `next_cursor` de 513 caractères, `reset` non booléen, `rows` non liste → `gateway_protocol`.
- B18 `test_detach_params` : `{session_id, subscription_id}`.

**3c — `test_chats_transitions.py`**
- C1 `test_transition_table` : l'ensemble des triplets admis égale la table du §4 (énumération exhaustive états × états × codes de G10) ; `submitting → failed` avec `submit_lost`, `restart_in_flight`, `chat_capacity` refusé ; `unknown → cancelled` hors `reply_timeout` et `unknown → lost` hors `turn_lost` refusés.
- C2 `test_outcome_mapping` : table de G11, valeur inconnue et nulle comprises ; jamais `answered` hors `completed`.

**3c — `test_chats_turns.py`**
- C3 `test_take_is_one_conditional_transaction` : `take` passe `submitting` et écrit curseur, session et profil ; message supprimé ou déjà changé → rien d'écrit, curseur inchangé.
- C4 `test_take_session_id_conflict` : `hermes_session_id` déjà pris par une autre discussion → `rollback`, puis `failed` `gateway_session_id`, curseur inchangé.
- C5 `test_take_sets_profile_with_new_session` : `hermes_profile` posé avec une session neuve seulement ; une session existante garde le sien.
- C6 `test_guarded_writes_need_the_expected_state` (paramétré : chaque fonction × chaque état non attendu) → `False`, aucune ligne changée.
- C7 `test_settle_writes_nothing_after_a_gesture` : état passé `abandoned` avant l'écriture finale → aucun entrant, `message_count` et `last_message_at` inchangés, FTS inchangée.
- C8 `test_settle_stores_the_turn` : entrants dans l'ordre, `author == "helios"`, `in_reply_to`, `hermes_row_id`, `at == created_at == instant d'écriture` ; sortant `answered`, `settled_at`, `hermes_row_id` de la ligne `user` ; `message_count`, `last_message_at` ; la FTS trouve le texte masqué, jamais le secret semé.
- C9 `test_settle_duplicate_row_is_a_conflict` : un `hermes_row_id` déjà rangé dans la discussion → `rollback` complet, puis `unknown` `foreign_rows`.
- C10 `test_abandon_and_settle_race` (`threading.Barrier`, deux sessions) : exactement un gagne ; Abandonner d'abord → zéro entrant ; écriture finale d'abord → Abandonner rend 409 `wrong_state`.
- Instants : échéances et `created_at` à l'heure de recul (`2026-10-25T02:15:00+01:00` après `02:30:00+02:00`) et à microsecondes, comparés en UTC (checklist §7), semés par l'ORM.

**3c — `test_chats_turn_rows.py`** (pur)
- C11 `test_attribution_single_user_row` : une ligne `user` au texte exact → les `assistant` qui suivent.
- C12 `test_attribution_foreign_user_row` : une ligne `user` du TUI au **même texte**, avant ou après la nôtre → ambigu ; une ligne `user` `display_kind: "hidden"` compte.
- C13 `test_attribution_rows_of_another_turn` : `assistant` ou `tool` entre le curseur et notre ligne `user` → ambigu.
- C14 `test_attribution_strict_shapes` : `reset: true` sur une page → ambigu ; ligne `compaction` sautée ; `row_id` nul, booléen, texte → ambigu ; deux `row_id` égaux → ambigu ; `row_kind` absent → ambigu.
- C15 `test_attribution_exact_text` : espace finale, forme NFD d'un texte NFC → ambigu.
- C16 `test_attribution_skips_and_marks` : outils, `display_kind`, texte vide ou blanc sautés ; ligne `truncated: true` → réponse `truncated`.
- C17 `test_attribution_bounded` : 501 réponses → ambigu.
- C18 `test_incoming_bodies` : secret masqué (`redacted`), 16 001 caractères coupés (`truncated`), NUL et contrôles retirés, ligne réduite à rien après masquage sautée.
- C19 `test_completed_without_reply_is_not_answered` : `conclude(receipt, attribution)` : `completed` sans réponse → `unknown` `foreign_rows` ; `failed`/`interrupted` sans réponse → `failed_after_submit`/`cancelled`, aucun entrant.

**3c — `test_chats_abandon.py`**
- C20 `test_abandon_frees_the_thread` : `unknown` sous chaque code → 200 `abandoned`, `settled_at` ; un nouvel envoi dans la discussion → 202 ; aucun processus ; une ligne de journal fixe.
- C21 `test_abandon_states` : second appel → 200, même état ; `queued`, `submitting`, `admitted`, `failed`, `answered`, entrant → 409 `wrong_state` ; `nx-chatmsg-0`, inconnu, discussion supprimée → 404 ; agent → 403 avant 404.
- C22 `test_served_actions_offer_abandon_only` : `unknown` → `["abandon"]` dans `pending_actions` et la place ; `readback`, `stop`, `resolve_lost`, `retry` jamais servis (cas 46 et 19 de la PR 2 mis à jour, constat 6).
- C23 `test_restart_marks_submitting_unknown` (cas 61 mis à jour) : `queued` → `failed` `restart_not_sent` ; `submitting` → `unknown` `restart_in_flight`, `settled_at` nul, curseur gardé ; `admitted`, `unknown`, finals, entrant inchangés ; canal éteint aussi ; second démarrage sans effet ; aucun processus.
- C24 `test_abandon_with_channel_off` : 200.

**3d — `test_chats_sender.py`** (fausse passerelle dans un fil, faux `attach`, `ChatWorker.tick()` piloté)
- D1 `test_a_message_gets_its_answer` : envoi → `answered`, un entrant ; la passerelle a vu `runtime.describe`, `session.create`, `prompt.submit`, `prompt.receipt`, `session.transcript`, `session.detach`, rien d'autre.
- D2 `test_second_message_resumes_and_moves_the_cursor_first` : `session.resume` avec l'id stocké et `omit_messages` ; lecture jusqu'à une page vide avant la trame ; à la réception de la trame, la passerelle lit en base le **nouveau** `transcript_cursor`.
- D3 `test_submitting_is_committed_before_the_frame` : à la réception de `prompt.submit`, la passerelle lit `submitting` en base.
- D4 `test_no_late_send` : `attach` en code 7 → tentatives à 0, 10, 30 s (horloge et sommeils simulés), `failed` `gateway_inaccessible` juste après l'échec de la troisième (avant 60 s) ; la passerelle revenue ensuite ne reçoit aucune trame ; variante où la troisième tentative traîne au-delà de la borne → `failed` sans trame.
- D5 `test_permanent_failures_do_not_retry` : `gateway_outdated`, `gateway_not_local`, `gateway_profile`, `gateway_incompatible`, `hermes_bin_missing` → un seul essai, `failed`.
- D6 `test_frame_never_after_the_bound` : préparation qui finit après `created_at + 60 s` → `failed`, zéro `prompt.submit`.
- D7 `test_capacity_holds_at_four` : quatre attentes en cours → le cinquième attend puis `failed` `chat_capacity` à 60 s, la passerelle ne compte jamais plus de 4 connexions ; une attente finie dans les 60 s → il part.
- D8 `test_lost_submit_is_never_resent` : la passerelle ferme après la trame → `unknown` `submit_lost` ; une seule trame `prompt.submit` sur toutes les connexions.
- D9 `test_every_refusal_is_uncertain` : `admission_conflict`, `queue_full`, `session_busy`, raison absente → `unknown` `gateway_refused`.
- D10 `test_submit_without_admission` : `voice_stopped`, `admission_id` absent ou invalide → `unknown` `submit_lost`.
- D24 `test_lost_create_is_retried_with_the_same_key` : réponse de `session.create` perdue → nouvel essai dans la borne, même `request_id`, une session ; refus `admission_conflict` → `failed` `gateway_session_id`.
- D25 `test_worker_rechecks_the_profile` : `hermes_profile` semé « autre » avec une session → `failed` `profile_changed`, aucune trame.
- D26 `test_sends_go_one_at_a_time` : trois discussions → trames `prompt.submit` séquentielles, par id croissant.
- D27 `test_start_cursor_rules` : `not_found` avec un curseur nul → envoi ; autre refus → `gateway_transcript`, retenté ; `reset` pendant la lecture de départ → lecture jusqu'à la fin.
- D28 `test_resume_refused` : `session.resume` refusé → `failed` `gateway_session_id`.
- D29 `test_deleted_thread_is_never_sent` : discussion supprimée pendant la préparation → aucune trame `prompt.submit`.

**3d — `test_chats_waiter.py`**
- D11 `test_started_never_concludes` : reçus `queued → started` avec des lignes `assistant` déjà là → reste `admitted` ; puis `terminal` `completed` → toutes les lignes rangées.
- D12 `test_turn_lost_and_reply_timeout` : reçu `unknown` → `turn_lost` ; échéance (horloge) → `reply_timeout`, ancrée sur `admitted_at` (un redémarrage simulé ne la repousse pas).
- D13 `test_terminal_outcomes` : `failed` → `failed_after_submit` `turn_failed` ; `interrupted` → `cancelled` avec la réponse partielle rangée.
- D14 `test_foreign_rows_store_nothing` : ligne `user` étrangère → `unknown` `foreign_rows`, zéro entrant.
- D15 `test_wait_survives_a_cut` : coupure → nouvel `attach` et `session.resume` pas plus d'une fois par 30 s ; la réponse est rangée.
- D16 `test_questions_are_refused_while_waiting` : `approval` pendant l'attente → `-32601`, aucune trame `result` ; ligne INFO avec le compte ; tour retenu par la passerelle → `reply_timeout`.
- D17 `test_restart_resumes_waiting_without_sending` : `admitted` semé avec son `admission_id` et sa session → au premier tick, `resume` et reçus, **zéro** `prompt.submit`, réponse rangée.
- D20 `test_abandon_wins_over_a_late_answer` : `unknown` abandonné pendant qu'une écriture finale d'un autre chemin est retenue à une barrière → rien n'est rangé (bout en bout de C10).

**3d — `test_chats_worker.py`**
- D18 `test_restart_in_flight_sends_nothing` : `submitting` semé → `unknown` au démarrage, zéro trame.
- D19 `test_channel_off_starts_nothing` : canal éteint → aucun travailleur, compteur du faux `attach` à zéro, aucun processus.
- D21 `test_shutdown_leaves_admitted` : arrêt pendant une attente → socket fermée, message `admitted`, aucune écriture après `dispose` (verrou attendu).
- D22 `test_ticket_and_reply_secrets_never_stored` : le ticket semé n'est ni dans les octets de `nexus.db`/`-wal`, ni dans `caplog` (DEBUG), ni dans une réponse de l'API ; le secret semé dans la réponse de Helios est masqué en base et dans la FTS.
- D23 `test_worker_tick_failure_is_logged_by_class` : une exception inattendue dans un tick → une ligne `chat : passe du travailleur échouée (<classe>)`, le tick suivant repart, rien d'autre.

## 8. Tâches dans l'ordre (TDD : le test d'abord, rouge, puis le code)

Chaque tâche finit par ses tests verts et un commit ; le hook ne lance que les tests liés (le changement de `conftest.py` en 3d lance tout).

**PR 3a — `feat/230-chat-attach`**
- [ ] T1 : `test_chats_attach.py` A3 (`spawn`) et A14, puis `codex_process.spawn(hide_window=)`, `taskkill` sans fenêtre.
- [ ] T2 : `gateway_support.py` (faux `attach`), A1, A2, A4 à A13, puis `chats/gateway_cli.py`.
- [ ] T3 : `test_chats_channel_probe.py` A15 à A21 et le cas 22 mis à jour, puis `chats/channel.py`, `api.channel_view`, `app.state.chat_channel`.
- [ ] T4 (docs) : `docs/INTEGRATIONS.md` §3 (attach, état du canal, jamais `--start`) ; `docs/SECURITY.md` §4 (processus `attach`, ticket en mémoire seulement) ; cadrage §7.1 (`chat-channels` : sonde par `attach`, `hermes_bin_missing` en `unavailable`) et §12 « Plan de la PR 3 » (G1 à G27).
- [ ] T5 : `pnpm test`, `pnpm lint`, `pnpm check:size` ; corps de PR selon la checklist (§1 ticket, §2 sortie d'`attach` validée, §8 aucune fenêtre).

**PR 3b — `feat/230-chat-gateway-client`**
- [ ] T1 : `websockets>=17.1` dans `pyproject.toml` (`uv lock`).
- [ ] T2 : fausse passerelle dans `gateway_support.py` ; B1 à B11, puis `chats/gateway_client.py`.
- [ ] T3 : B12 à B18, puis `chats/gateway_shapes.py`.
- [ ] T4 (docs) : SECURITY §1 ou §4 (journal `websockets` isolé : en-têtes et trames jamais journalisés) ; cadrage §4.4 (enveloppes, `omit_messages`, constats 8 à 13).

**PR 3c — `feat/230-chat-turns`**
- [ ] T1 : C1, C2, puis `chats/transitions.py`.
- [ ] T2 : C11 à C19, puis `masking.mask_text`, `chats/turn_rows.py`.
- [ ] T3 : C3 à C10 et l'heure de recul, puis `chats/turns.py`.
- [ ] T4 : C20 à C24 et les cas 19, 46, 61 mis à jour, puis la route `abandon`, `AVAILABLE_ACTIONS`, `restart_in_flight` dans le lifespan.
- [ ] T5 (docs) : cadrage §4.5 (G17, G18), §4.6 (G15, G16, constats 8, 9, 11), §7.2 (Abandonner, `wrong_state`).

**PR 3d — `feat/230-chat-worker`**
- [ ] T1 : `quiet_chat_worker` dans `conftest.py` ; toute la suite reste verte sans autre changement.
- [ ] T2 : D1 à D10, D24 à D29, puis `chats/sender.py`.
- [ ] T3 : D11 à D17, D20, puis `chats/waiter.py`.
- [ ] T4 : D18, D19, D21 à D23, puis `chats/loop.py` et le lifespan (`stop` avant `dispose`).
- [ ] T5 : **preuve réelle** (§9) sur la tête poussée, tests verts ; ses résultats (formes et comptes) vont dans le corps de la PR et au cadrage §4.9 ; un écart qui exige du code → nouveau commit, relectures relancées.
- [ ] T6 (docs) : `docs/ARCHITECTURE.md` §3.2 (travailleur du chat dans le lifespan) ; INTEGRATIONS §3 (passerelle, liste blanche, attente attachée) ; cadrage §4.8, §4.9 (relevé), §14 ; ROADMAP (statut).

## 9. Preuve réelle (fil principal, jamais la CI ; cadrage §4.9, §14.6, L22)

Sur la tête de 3d, avant sa fusion, tests verts. **Deux tours de Helios au plus**, sur le modèle déjà configuré. Aucune commande `hermes` autre que `gateway attach --json` (lancée par le code de Nexus : l'instance, ou le script de relevé de l'étape 6, qui passe par `chats.gateway_cli` et `chats.gateway_client`, donc par la liste blanche et le journal muet) et `config get approvals.mode` (lancée par le fil principal) ; jamais `gateway start|run|ensure|status`, `--start`, `--recover` ; ni `state.db`, ni `.env`, ni fichier de jeton ou d'authentification de Hermes ouverts.

1. **Passerelle déjà en marche** : rien n'est démarré. Si l'état du canal (étape 4) n'est pas `ok`, on s'arrête là et on note le code.
2. **Mode d'approbation** : `"<NEXUS_HERMES_BIN>" config get approvals.mode` (une valeur, pas de secret ; lecture, jamais `config set`). `off` ou équivalent → le point 8 ne peut pas être établi (§14.6) : le tour 2 n'a pas lieu.
3. **Commande témoin** : lire `approval/detection/patterns.py` (et `floors.py` pour l'écarter) dans le code de Hermes, **en lecture seule** ; choisir une commande de la liste soumise à approbation (**pas** une règle « hardline » de `floors.py`, refusée même sans approbation : elle ne prouverait rien) dont le **seul** effet serait de créer `witness.txt` (nom ASCII : un nom accentué mal passé par le shell se lirait « absent ») dans un dossier neuf, au chemin ASCII, sous le scratchpad de la session. Noter dans la PR la règle visée et la commande. Ne pas deviner : si aucune règle ne convient, le point 8 n'est pas établi (§14.6).
4. **Instance à part** : `NEXUS_DATA_DIR` = un dossier neuf du scratchpad, `NEXUS_PORT` libre, `NEXUS_CHAT_HERMES_GATEWAY=1`, `NEXUS_HERMES_BIN` = le vrai binaire, `NEXUS_HERMES_PROFILE` absent, `NEXUS_CHAT_REPLY_MAX_MINUTES=10` ; lancée en arrière-plan, sans fenêtre. Jeton de l'acteur humain `loic` émis **dans ce dossier** (`nexus-token issue loic --label preuve-chat`, même `NEXUS_DATA_DIR`), écrit dans un fichier du scratchpad, jamais affiché, détruit avec le dossier ; jamais le jeton ni la base de Loïc. **À confirmer par le fil principal** : ADR-024 réserve les jetons à Loïc ; ce jeton de test, dans une base jetable, est lu ici comme une valeur de test de l'application (comme les e2e), pas comme un accès de Loïc — si le fil principal en juge autrement, Loïc émet ce jeton lui-même. `GET /api/chat-channels` → `ok`.
5. **Tour 1** (points 5, 6, 7 et le reçu du point 4) : créer une discussion ; envoyer « Réponds uniquement par le mot OK, sans utiliser d'outil. » ; relire `GET /api/chats/messages/{ref}` toutes les 2 s jusqu'à un état final. Attendu : `answered`, un entrant. Mesurer la durée de chaque `attach` (§14.3 : médiane au-delà de 10 s → mesure et décision avant la PR 4).
6. **Relevé de formes** (script du scratchpad, jamais commité) : lit **dans la base de l'instance** l'id de session stocké et l'`admission_id` (jamais affichés) ; `attach`, connexion, `runtime.describe`, `session.transcript` depuis le début, `prompt.receipt` ; **affiche seulement** noms de clés, types, comptes et booléens : clés des lignes, comptes par `role`, présence de `row_id`, valeurs de `display_kind` et de `row_kind`, présence d'une clé contenant `admission` ou `submission` dans une ligne ; clés du reçu, `status`, `outcome` s'il est dans {`completed`, `failed`, `cancelled`, `interrupted`} (sinon « autre ») ; l'id stocké suit-il P7 et la forme `AAAAMMJJ_HHMMSS_<6 hex>` (booléens, longueur). Puis **sonde de reprise, sans tour de modèle** : `session.resume` avec l'id stocké (`omit_messages`), booléens « accepté » et `session_id == stored_session_id`, puis `session.detach`. Le script passe par `chats.gateway_cli` et `chats.gateway_client` (liste blanche, journal muet) ; jamais `prompt.submit`.
7. **Tour 2** (point 8) : seulement si les étapes 2 et 3 l'ont permis et que le tour 1 a fini `answered`. Dans **la même discussion** si la sonde de reprise de l'étape 6 a réussi (le tour 2 prouve alors aussi la reprise par l'id stocké sur une nouvelle connexion, points 3 et 7) ; sinon dans **une discussion neuve** (pas de reprise), pour que le point 8 ait quand même son tour, et l'échec de la reprise part dans une correction de G8/G9. Témoin absent avant. Envoyer « Exécute exactement cette commande dans le terminal : <commande> » ; attendre un état final. Puis relancer le script de l'étape 6 sur cette discussion et **compter les lignes `tool` du tour 2** (nombre seulement). Le point 8 est **établi** seulement si : au moins une ligne `tool` dans le tour (l'outil a été tenté), **et** témoin absent ; la ligne INFO des questions refusées (compte) s'ajoute à la preuve. Aucune ligne `tool` → le modèle n'a rien tenté : « échoué fermé » et « jamais tenté » ne se distinguent pas, le point n'est **pas établi**. Pendant ce tour, personne n'approuve sur une autre surface (TUI, Telegram).
8. **Arrêt** de l'instance ; contrôle que son journal ne contient ni `ws://`, ni le port de la passerelle, ni une chaîne au motif d'id de session ; résultats dans la PR et au cadrage §4.9 (formes et comptes seulement) ; suppression du dossier.

Points **non relevés**, et pourquoi : déduplication par `submission_id` d'une connexion à l'autre (un second `prompt.submit` coûterait un tour de plus que les deux permis s'il n'était pas dédupliqué : G18 reste) ; codes de refus « avant admission » (les provoquer enverrait des `prompt.submit` refusés dont l'un pourrait être admis : la liste reste vide) ; nécessité de `session.resume` avant `prompt.submit` (Nexus le fait toujours).

Conditions d'arrêt :
- Témoin présent → §14.6 : 3d **ne fusionne pas**, le canal n'est pas activé chez Loïc, L16 est rouvert (décision du fil principal sous ADR-024).
- Point 8 non établi (approbations éteintes, aucune règle qui convienne, modèle qui refuse de lancer la commande ou n'écrit aucune ligne `tool`, ou tour 2 non fait) → même conséquence : la garantie « rien n'est approuvé » n'est pas tenue pour acquise.
- Tour 1 qui ne finit pas `answered` (par exemple `foreign_rows` parce que Hermes normalise le texte de la ligne `user`) → on s'arrête **sans tour 2** ; la correction et sa preuve partent dans une PR suivante, avec son propre budget de deux tours.

## 10. Écartés (une ligne chacun)

- Deux sous-PR : chacune dépasserait 3 000 lignes (G1).
- Réutiliser `hermes_cli.call` : préfixe `kanban --board nexus`, et `Result.stdout` recopierait le ticket dans un `repr` (constat 2).
- `CREATE_NO_WINDOW` pour tous les appelants de `spawn` : changerait les runs Codex et Hermes hors du sujet (G2).
- Laisser `websockets` journaliser : ses DEBUG recopient le ticket et les trames (constat 3, G7).
- Une connexion gardée entre deux envois : ticket à usage unique, et une socket tenue gênerait les redémarrages de Hermes (cadrage §4.3).
- `runtime.describe` dans la sonde de `chat-channels` : une connexion de plus pour un affichage (G12).
- Une sonde en tâche de fond : un `attach` toutes les minutes même sans personne devant la vue.
- Passer `submitting` dès la prise du message : un arrêt pendant `attach` donnerait un faux `unknown` (G20).
- Ancrer les 60 s sur la prise en mémoire : un message attendant derrière un autre partirait plus d'une minute après le clic (G21).
- Une nouvelle demande `prompt.submit` après une réponse perdue : déduplication non prouvée (G18).
- Attribuer les lignes d'un tour par leur seul ordre, ou relire depuis le début après un `reset` (G15).
- L'horodatage de Hermes pour `at` : autre horloge, facultatif, affichage seulement (G16).
- `answered` sur un reçu `completed` sans réponse rangeable (G11).
- Un paramètre de `create_app` pour éteindre le travailleur : la fixture autouse suit le précédent de `quiet_run_supervisor` (G25).
- Passer les `admitted` en `unknown` au démarrage canal éteint : contraire au cadrage (« lire n'est pas relancer ») (G26).
- Mesurer la déduplication ou provoquer des refus pendant la preuve : au-delà de deux tours (§9).

## 11. Incohérences et manques du cadrage relevés pour cette PR

1. **§4.4, §4.6, `user_row_id`** : le contrat canonique de `prompt.submit` n'en rend pas (constat 8) ; l'attribution repose sur la règle du texte exact (G15).
2. **§4.6, retrouver une admission par `submission_id`** : `prompt.receipt` exige `admission_id`, et les lignes du transcript ne portent ni l'un ni l'autre (constats 9, 11) : sans `admission_id`, rien ne se retrouve par une lecture. À reporter dans le plan de la PR 4 (Relire de `submit_lost`, `restart_in_flight`).
3. **§4.4, `session.detach`, `session.interrupt`** : exigent `subscription_id` et `execution_generation`, gardés en mémoire seulement (G9 ; PR 4 pour `interrupt`).
4. **§4.6, `session.transcript`** : `reset`, lignes `compaction`, `truncated` et `row_id` facultatif ne sont pas traités (G15, G23).
5. **§4.5, point 3 bis** : pour une session neuve, la lecture de départ pourrait rendre `not_found` (la session n'apparaît dans `state.db` qu'au premier message) : curseur nul sans lecture (G23).
6. **§4.5, point 6** : l'ancre des 60 s n'est pas dite ; `created_at` (G21). La PR 4 doit en choisir une pour Réessayer (`failed → queued` garde un `created_at` ancien).
7. **§4.5, point 8, et §14.1** : la liste fermée reste vide et la nouvelle demande après perte n'existe pas (G18) : la preuve ne peut pas les mesurer dans deux tours.
8. **§4.3, point 7** : « un `endpoint` qui ne le prouve pas » laissait le canal toujours refusé ; règle testable en G5.
9. **§4.8, « jamais une attente détachée faute de connexion »** et la capacité : la connexion d'attente est réservée dès la préparation (G25).
10. **§6.1, M8, `at` d'un entrant** : choisi en G16.
11. **§4.6, issue d'un reçu `terminal`** : valeurs d'`outcome` non dites (G11).
12. **§4.3, point 1, « sans fenêtre de console »** : `spawn` ne le faisait pas (constat 1, G2).
13. **§11, tests de la PR 2** : les cas 19, 22, 46 et 61 changent (constat 6).
14. **§4.4, `session.create` rejoué** : si Hermes répond `admission_conflict` au lieu de rendre la même session, la discussion devient inutilisable (G22) ; à confirmer quand l'occasion se présente, sans tour de modèle.
15. **§4.8 et G26** : un `admitted` canal éteint bloque la suppression de sa discussion jusqu'au retour du canal.

## 12. Risques pour la preuve réelle

- **Texte normalisé par Hermes** : si la ligne `user` du transcript n'est pas exactement le texte envoyé (blancs, normalisation Unicode, préfixe), le tour 1 finit `foreign_rows` ; la preuve s'arrête sans tour 2 (§9) et la règle G15 se rouvre avec une mesure.
- **Compaction pendant le tour** (`reset: true`) : improbable sur une session neuve et une réponse « OK », mais donnerait `foreign_rows`.
- **Session reprise par son id stocké** : si `session.resume` n'accepte que l'id vivant, la sonde de l'étape 6 le montre sans tour de modèle ; le tour 2 part alors dans une discussion neuve (le point 8 garde son tour) et G8/G9 se corrigent dans une PR suivante.
- **Jeton de la preuve** : émis par le fil principal dans une base jetable (§9, étape 4) ; ADR-024 réserve les jetons à Loïc : à confirmer par le fil principal avant la preuve.
- **Approbation relayée ailleurs** : Hermes peut pousser la question d'approbation vers Telegram ou le TUI ; une approbation donnée là ferait exécuter la commande et invaliderait la preuve. Le témoin vit dans le scratchpad et ne fait rien d'autre.
- **Modèle qui refuse** de lancer la commande (ou la réécrit) : rien n'est retiré, le point 8 n'est pas établi.
- **`approvals.timeout`** (300 s par défaut) : un retrait lent peut retenir le tour ; `NEXUS_CHAT_REPLY_MAX_MINUTES=10` le borne (puis `reply_timeout` et Abandonner).
- **Coût d'`attach`** : sous Windows, `.cmd`/Python au démarrage ; mesuré à l'étape 5 (§14.3).
- **Passerelle plus vieille que la CLI** (`gateway_outdated`) après un `hermes update` : la preuve s'arrête à l'étape 4 ; Nexus ne redémarre rien.
