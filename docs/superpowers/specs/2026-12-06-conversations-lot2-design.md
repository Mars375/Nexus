# Conversations, lot 2 : chat natif et passerelle Hermes (lire et envoyer)

- Phase 3 (ROADMAP, « Conversations »), deuxième lot. Issue à ouvrir (PR 0). Suite du lot 1 (#204, ADR-025, cadrage `docs/superpowers/specs/2026-11-25-conversations-lot1-design.md`).
- **Choix marqués (L1 à L22, §12) : choisis par l'agent sous la délégation totale de Loïc du 2026-11-25 (ADR-024), confirmés par le fil principal le 2026-12-07** (heure de Paris, comme toutes les dates de ce document ; ADR-024 réserve la délégation au fil principal ; ce cadrage est rédigé par un subagent). Quand un choix touche aux données de Loïc ou à une dépense, on a pris l'option la plus restreinte et la plus réversible.
- `CONTEXT.md` est absent à la racine du dépôt : les décisions viennent de `DECISIONS.md` (ADR-006, -012, -016, -018, -019, -020, -023 et son addendum D7, -024, -025, -026).
- Lecture faite pour ce cadrage, **en lecture seule** : la documentation et le code de Hermes Agent v0.23.2 installé sur la machine (`%LOCALAPPDATA%\hermes\hermes-agent` : `website/docs/user-guide/features/api-server.md`, `website/docs/developer-guide/programmatic-integration.md`, `gateway-internals.md`, `gateway/AGENTS.md`, `tui_gateway/contracts/*.py`, `hermes_state_ids.py`, `hermes_cli/gateway_queue.py`) et les sorties `--help` de `hermes`, `hermes gateway`, `gateway attach|tickets|status|run|ensure|list` et `hermes send`. **Rien n'a été lancé d'autre** : ni `attach`, ni `ensure`, ni `tickets`, ni `send --list`, ni la passerelle, ni un modèle ; `state.db`, les fichiers `.env`, d'authentification et de jetons n'ont pas été ouverts. Ce qui n'a pas pu être établi par le code est marqué **non vérifié** et renvoyé au relevé de la PR 3 (§4.9).
- Les exemples de ce document sont inventés.

## 0. Ce que la lecture de Hermes a appris

« La passerelle Hermes » (`hermes gateway`) est le processus de Hermes qui relie Helios aux messageries (Telegram, Discord, WhatsApp…) et qui sert aussi les clients locaux (TUI, application de bureau). Trois surfaces permettent à un programme de lui parler ; elles n'ont ni le même rôle ni le même risque :

| Surface | Ce que c'est | Authentification | Constat |
|---|---|---|---|
| **WebSocket de la passerelle** (`ws://127.0.0.1:<port>/api/ws`, protocole `hermes-gateway-v1`, JSON-RPC) | le canal des clients locaux (TUI, bureau). Méthodes `runtime.describe`, `session.create`, `prompt.submit`, `prompt.receipt`, `session.transcript`, `session.interrupt`, `prompt.resolve_unknown`… | un **ticket à usage unique, valable 30 s**, imprimé par `hermes gateway attach --json` pour le seul processus appelant, jamais journalisé par Hermes ; exige une connexion depuis la boucle locale, **sans en-tête `Origin`** | aucun secret durable côté client. Mais le ticket d'`attach` porte la « pleine autorisation interactive » : `shell.exec`, `config.set`, `vault.*`, `cron.*`… sont joignables. D'où une **liste blanche de méthodes** côté Nexus (§4.4). |
| **Serveur d'API compatible OpenAI** (`http://127.0.0.1:8642`, `/v1/runs`, `/api/sessions/{id}/chat`) | une plateforme de la passerelle, **désactivée par défaut** (`API_SERVER_ENABLED`) | une clé statique `API_SERVER_KEY` dans le `.env` de Hermes, qui donne « un accès complet à l'outillage, commandes du terminal comprises » | exigerait que Loïc active une plateforme (modification de configuration de la passerelle, SECURITY §4) et que Nexus détienne une clé durable (ADR-006). Ne peut pas reprendre une session née sur une autre surface (409 `permission_denied`). |
| **`hermes send --to <plateforme:chat>`** | envoie un texte à une cible de messagerie avec les identifiants de la passerelle, **sans modèle** | les identifiants de messagerie de Hermes | c'est la surface du **contact de tiers** (un numéro, un chat), pas « parler à Helios ». Aucune clé d'idempotence ; codes de sortie 0/1/2 seulement. |

Faits établis par le code et la documentation (v0.23.2) :

1. **`hermes gateway attach --json` sans option ne démarre jamais de passerelle** (« Discover the owner that serves the active profile. Never start one. »). Sans passerelle, il sort en erreur avec le code de `ensure` (3 `incompatible`, 4 profil ou autorisation, 5 délai, 6 vidange ou pause de mise à jour, 7 inaccessible ou `ticket_unavailable`), sans `url` ni `ticket`. `--start` et `--recover` démarrent ou redémarrent : Nexus ne les passe jamais (L7).
2. **`session.create`** existe sous **deux contrats** dans `tui_gateway/contracts/` : l'ancien (`SessionCreateParams` : `source`, `title`, `model`, `idempotency_key` — « un `create` rejoué après une réponse perdue rend la même session » — ; résultat `session_id` **et** `stored_session_id`) et le canonique (`CanonicalCreateParams` : `request_id`, `source` parmi `cli`, `tui`, `gui`, `acp`, `tool`, `oneshot`, `toolsets`, `safe_mode`…). La documentation ajoute `client` (`{name, version}`, attribution seulement) quand `runtime.describe` le liste. La ligne de session n'apparaît dans `state.db` qu'au premier message. **Relevé du 2026-12-07** : le contrat canonique s'applique et sa clé d'idempotence est `request_id` (pas d'`idempotency_key`). **Non vérifié** : lequel des deux ids sert aux appels suivants et lequel est l'id de `state.db` (§4.9).
3. **`prompt.submit`** accepte un **`submission_id`** (forme canonique). Le client de Hermes (`hermes_cli/gateway_queue.py`) redemande sous le **même** `submission_id` après une réponse perdue, et le propriétaire « répond avec l'admission qu'il tient déjà » (clé : principal, session, identifiant de requête). Le reçu est `{admission_id, status: queued|started|unknown|terminal, outcome, execution_generation…}`. **Non vérifié** : que la déduplication tienne d'une connexion à l'autre (nouveau ticket, même principal ?) (§4.9).
4. **`prompt.receipt {session_id, admission_id, include_result}`** relit l'état d'une admission et, une fois terminée, son résultat. **`session.transcript`** pagine les lignes d'une session (curseur opaque, ordre ancien ou récent, 2 Mio par page au plus) **sans abonner l'appelant ni lancer d'agent**.
5. **Questions du serveur vers le client** (`approval`, `clarify`, `sudo`, `secret`, `vault.*`…) : un client WebSocket qui n'annonce pas `client.capabilities {server_requests: true}` les voit **refusées d'office par la passerelle** (« une approbation est retirée, pas refusée ») — **tant qu'il est attaché à la session**. Une session **sans client attaché** garde ses questions ouvertes (`open_requests`) jusqu'à la prochaine reprise : le tour reste alors suspendu, rien n'est approuvé.
6. **Redémarrage pendant un tour** : l'admission passe `unknown` (non terminale) et Hermes **suspend les tours suivants de la session** jusqu'à `prompt.resolve_unknown`.
7. **Session occupée** : un `prompt.submit` pendant un tour est mis en file, injecté (`steered`) ou redirigé selon `display.busy_input_mode`.
8. **Ids de session** : les surfaces interactives (CLI, TUI) frappent `AAAAMMJJ_HHMMSS_<6 hex>` (la forme `cli` que le lot 1 sait référencer, P7) ; les clés de la passerelle ont 8 hex. **Non vérifié** : la forme et la longueur des ids des sessions Telegram dans `state.db`, et si `redact` les masque (le lot 1 a vu des ids de 70 caractères masqués pour `acp`, `cron`, `oneshot`, `kanban`, P6).
9. Hermes ne journalise jamais un corps de message au niveau INFO (règle HX017 de `gateway/AGENTS.md`).

**Relevé du 2026-12-07 (fil principal, moitié sans modèle, passerelle de Loïc déjà en marche, formes et comptes seulement ; aucun ticket, URL, id ni texte affiché ; aucun `session.create` ni `prompt.submit` envoyé).** Il lève la condition d'arrêt §14.2 :
- `hermes gateway attach --json` sans option : code 0, `state = ready`, `supervisor = none` (passerelle lancée à la main, pas en service) ; clés `client_code_sha`, `detail`, `endpoint` (`api_origin`, `authority_epoch`, `capabilities`, `code_sha`, `control_home`, `instance_id`, `profile_id`, `runtime_protocol`, `supervisor`), `protocol`, `protocols` (2 valeurs), `reason_code`, `start_context`, `state`, `url`, `ticket`. `url` : `ws`, boucle locale, chemin `/api/ws`, **sans requête** (le ticket voyage donc dans `protocols`, pas dans l'URL). `protocol = hermes-gateway-v1`.
- Connexion avec `websockets`, sous-protocoles `protocols`, **sans `Origin`**, ni proxy : acceptée, sous-protocole choisi `hermes-gateway-v1`. Première trame reçue : un évènement (pas un résultat). `runtime.describe` répond.
- **Contrat canonique de `session.create`** : sources admises `acp`, `cli`, `gui`, `oneshot`, `tool`, `tui` (**`tui` y est**) ; paramètres `request_id`, `source`, `title`, `client`, `cwd`, `toolsets`, `safe_mode`, `yolo`, `api_key`, `base_url`, `model`, `provider`… **Pas d'`idempotency_key`** : la clé d'idempotence est `request_id` (le contrat ancien ne s'applique pas ici). Nexus n'enverra jamais `api_key`, `base_url`, `yolo`, `model`, `provider`, `toolsets`, `cwd`, `skills`, `run_budget` (§4.4).
- `profile_id` est un chemin (le « home » du profil) : le nom du profil ne s'y lit pas directement, donc la règle « profil `default` seul » (§4.3, point 7) s'applique telle quelle ; elle ne se lève qu'avec un relevé du nom du profil.
- Capacités annoncées : `durable-admission-v1`, `event-replay-v1`, `session-transcript-v1`, `client-identity-v1`, `session-client-v1` (entre autres) : l'admission durable et le `transcript` du cadrage existent.

## 1. Ce que le lot livre

1. **Le chat natif** : des **discussions** (`nx-chat-<n>`) qui **vivent dans Nexus** — `nexus.db` en est la source de vérité, pas un cache — avec leur fil, leur recherche et « Créer une tâche » depuis un message.
2. **La passerelle Hermes comme premier canal du chat natif** : Loïc écrit à Helios depuis Nexus ; Nexus remet le message à la passerelle (WebSocket, ticket à usage unique) dans une session Hermes **que Nexus a créée**, relit la réponse et la range dans la discussion.
3. **La lecture de la passerelle** : (a) les réponses de Helios dans les sessions de Nexus (relecture, §4.6) ; (b) les conversations privées de Helios sur Telegram (`source = telegram`, `dm`), en lecture seule, par l'élargissement du lecteur Hermes du lot 1 (PR 6, après relevé).
4. **Les règles de gating** de tout envoi, contact de tiers compris (§5), appliquées dès ce lot à la passerelle ; le contact de tiers lui-même attend son canal (lot 3).

Critère de fin du lot : Loïc écrit à Helios dans Nexus, voit sa réponse dans la même discussion sans ouvrir Telegram, la retrouve par la recherche et en tire une tâche ; passerelle arrêtée, Nexus le dit sans rien démarrer ni envoyer plus tard ; aucun ticket ni secret synthétique semé n'apparaît dans `nexus.db`, un journal ou une réponse de l'API ; aucune méthode hors liste blanche n'est jamais envoyée.

## 2. Hors du lot

- **Contact de tiers** (prise de rendez-vous) : règles fixées ici (§5), canal au lot 3 (WhatsApp ou mail, selon la décision de Loïc, §13). Nexus n'appelle jamais `hermes send` dans ce lot.
- **Répondre dans une conversation née ailleurs** (une session Telegram de Helios) : elle se lit (PR 6), on n'y écrit pas. La réponse partirait aussi sur Telegram, et le serveur d'API refuse cette reprise ; à cadrer avec Telegram (lot 3). Loïc poursuit le sujet dans une discussion Nexus.
- **Discuter avec Claude Code ou Codex**, et avec Mnēma ou Aether (ADR-026 : Helios seul). Écartés pour ce lot : un run par message (un run est lié à une tâche, un seul actif par exécutant, ADR-023 D7, avec worktree et commit ; Claude tourne sans persistance de session) ; un nouvel adaptateur `claude -p --resume` (dépense de modèle et chemin d'exécution nouveaux).
- **Agents qui écrivent dans le chat natif par l'API** (ADR-015 b) : toutes les routes du chat sont réservées aux humains (L13). L'ouvrir aux agents amenderait SECURITY §3 ; aucun agent ne lit Nexus pour discuter aujourd'hui.
- **Flux mot à mot** de la réponse (L10), approbations de Hermes relayées dans Nexus (L9), pièces jointes et images, choix du modèle ou des outils de Helios par discussion.
- Les groupes Telegram (« Hermes collective ») et toute autre plateforme que Telegram en lecture.

## 3. Le chat natif

### 3.1 Ce que c'est (L1)

**Décision.** Une discussion native est une conversation **née dans Nexus** entre Loïc et **un** agent, rangée dans des tables à elle (`chat_threads`, `chat_messages`, §6), qui en sont la source de vérité (DATA-MODEL §6 : « Conversations nées dans Nexus — propriétaire »). Chaque discussion a un **canal**, l'adaptateur qui atteint l'agent (ADR-018) ; le seul canal de ce lot est `hermes-gateway` (Helios). « Natif » veut dire que la conversation vit dans Nexus, pas qu'un agent vient la lire.

Écartés :
- Réutiliser l'index du lot 1 (`conversations`, `conversation_messages`) avec une source `nexus` : c'est un cache purgé à 31 jours, retiré des sauvegardes et purgé quand sa source disparaît (ADR-025 D9, D10) ; il faudrait une exception dans chaque purge, la sauvegarde et le CHECK de `source`, et une erreur effacerait de la vérité.
- Un canal `native` où l'agent lit et répond par l'API : rien ne l'utilise aujourd'hui et il élargit les droits des agents (§2).
- Les runs comme chemin de réponse (§2).

### 3.2 Qui répond, par où (L2)

Helios, profil Hermes `NEXUS_HERMES_PROFILE` (`default`, ADR-023 addendum D7), par la passerelle (§4). Nexus ne lance aucun processus de modèle : il remet un message à une passerelle déjà en marche, sur l'acte explicite de Loïc (un clic « Envoyer » = un tour de Helios ; ADR-012, SECURITY §9).

### 3.3 Références

- Discussion : `nx-chat-<n>` ; message : `nx-chatmsg-<n>`. Ids `AUTOINCREMENT` : une référence supprimée n'est jamais réattribuée. Les préfixes `nx-conv-` et `nx-msg-` restent aux poignées de l'index du lot 1 (DATA-MODEL §2.7, amendé par le lot 1) ; DATA-MODEL §2.7 et §2.8 sont amendés pour dire que les conversations natives prennent `nx-chat-` et `nx-chatmsg-`.
- Contrairement à `nx-msg-<n>`, `nx-chatmsg-<n>` est **stable** (vérité, pas poignée d'index) : c'est lui-même la référence de provenance d'une tâche née d'un message natif (§7.4).

### 3.4 Stockage, masquage, longueurs (L3)

- Tout texte (message sortant, réponse, titre) passe par `nexus.secrets.redact` **avant** le stockage, comme les événements (ADR-006) ; masquage puis coupe, comme le lot 1 (§7.1 du cadrage du lot 1).
- **Ce qui est stocké est ce qui est envoyé.** Le texte remis à Helios est le texte **masqué** : Nexus ne transmet jamais un secret (SECURITY §1). Si le masquage change le texte de Loïc, l'envoi est refusé une première fois (409 `redaction_confirm_required`, rien n'est écrit) ; la réponse porte le **texte masqué complet** et son empreinte SHA-256 (UTF-8), avec `no-store` : c'est le seul refus qui recopie un texte, déjà masqué, rendu au seul humain qui vient de l'écrire (exception à la règle du §7). L'interface affiche ce texte en entier (« Helios recevra exactement ce texte : chaque [REDACTED] remplace une valeur qui ressemble à un secret ») et Loïc confirme : la requête renvoie le texte et `confirm_redacted_sha256`. Le serveur masque de nouveau (`redact` est déterministe), recalcule l'empreinte et la compare ; différente (texte modifié entre-temps), nouveau 409 et rien n'est écrit. Le go porte donc sur le texte exact qui part, comme pour un tiers (§5.1), sans état gardé côté serveur.
- Message sortant : 1 à 8 000 caractères **avant et après** masquage (le masquage peut allonger un texte), refusé au-delà (422 `text_too_long`, vérifié **avant** la demande de confirmation du masquage : Loïc ne confirme jamais un texte qui ne pourrait pas partir), jamais coupé ; le corps stocké tient donc toujours dans le CHECK de 16 000 caractères. Réponse reçue : masquée, puis coupée à 16 000 caractères (`truncated`). Sans caractère nul (CHECK), comme le lot 1.
- Écartés : envoyer le texte brut et ne stocker que le masqué (Nexus transmettrait un secret, et le stocké ne dirait plus ce qui a été envoyé) ; couper le message sortant (Helios recevrait une demande tronquée sans le savoir).

### 3.5 Conservation (L4)

- **Pas de purge automatique** : c'est de la vérité, comme les tâches et les événements. Loïc supprime une discussion entière (humain seul, SECURITY §3 « Supprimer »), effacement réel sous `secure_delete=ON` (déjà sur toutes les connexions, note du 2026-11-27 sous ADR-025) puis `rebuild` de la FTS. La session reste chez Hermes : Nexus n'y efface rien (`session.delete` est d'ailleurs refusé par la passerelle).
- **Les sauvegardes gardent les discussions** (contrairement à l'index du lot 1) : une sauvegarde qui perd de la vérité ne restaure rien. Limite assumée et documentée : une discussion supprimée survit dans les sauvegardes existantes jusqu'à leur rotation (`NEXUS_BACKUP_KEEP`, 14 par défaut).
- Écartés : une rétention par défaut (effacerait de la vérité sans geste de Loïc, irréversible) ; retirer les discussions des sauvegardes (une restauration les perdrait toutes).

## 4. La passerelle Hermes

### 4.1 Surface retenue (L5)

**Décision.** Nexus parle à la passerelle par son **WebSocket** `hermes-gateway-v1`, avec un **ticket à usage unique** obtenu à chaque connexion par `hermes gateway attach --json` **sans option**.

Écartés :
- Serveur d'API (`/v1/runs`) : exige une clé durable détenue par Nexus (ADR-006) et que Loïc active une plateforme de sa passerelle (SECURITY §4, configuration de passerelle) ; même puissance que le WebSocket, sans l'expiration du ticket.
- `hermes -z` (mode « oneshot ») : lance un agent hors passerelle, saute les approbations (« approvals are auto-bypassed ») et n'a pas de session à reprendre.
- `hermes send` : surface du contact de tiers, sans modèle ni idempotence (§5).
- Le canal de contrôle local de la passerelle (socket ou tube nommé) parlé directement : évite un processus par connexion, mais réimplémente un protocole d'amorçage privé ; à revoir si le coût de `attach` gêne (§14).
- La lecture de `state.db` pour la réponse : le lot 1 ne la lit que toutes les 60 s et seulement en `cli` ; la passerelle donne la réponse plus tôt, sans ouvrir la base.

### 4.2 Réglages et enregistrement (L6)

- `NEXUS_CHAT_HERMES_GATEWAY` : absent ou `0` → canal désactivé (aucun appel, la route d'envoi rend 409 `channel_disabled`) ; `1` → activé. **Rien n'est actif par défaut** (comme C1).
- Le canal exige `NEXUS_HERMES_BIN` (déjà réglé pour les runs Hermes, sans repli sur le `PATH` : la suite de tests n'atteint jamais le vrai Hermes) et reprend `NEXUS_HERMES_PROFILE`.
- `NEXUS_CHAT_REPLY_MAX_MINUTES` : attente maximale d'une réponse, entier de 1 à 240, 30 par défaut ; hors borne, refus de démarrer avec un message fixe qui nomme la variable sans recopier la valeur.
- Les réglages vivent dans `nexus/chats/settings.py` (`config.py` fait déjà 347 lignes), lus par `Settings.from_env`.

### 4.3 Connexion (L7)

1. `<NEXUS_HERMES_BIN> gateway attach --json`, par le même exécuteur borné que `hermes_cli.call` (liste d'arguments, jamais de shell, groupe de processus à part, sans fenêtre de console sous Windows, délai de 20 s, stdout plafonné à 64 Kio, stderr jamais journalisé), environnement filtré par la même liste blanche (`ENV_ALLOW` de `hermes_cli.py`, sans `HERMES_PROFILE` ni `HERMES_KANBAN_BOARD`). `hermes_cli.call` préfixe toujours `kanban --board nexus` : un appel à part, `chats/gateway_cli.py`, réutilise `codex_process.spawn` et `child_env`. **Jamais `--start`, `--recover`, ni aucune autre sous-commande de `gateway`** (test d'argv).
2. Sortie : un seul objet JSON. Sont lus `url`, `protocol`, `protocols`, `ticket`, `client_code_sha`, `endpoint.code_sha`, `endpoint.profile_id`, `state`, `reason_code` ; tout le reste est ignoré. Le ticket ne vit qu'en mémoire, le temps de la poignée de main : jamais écrit en base, jamais journalisé, jamais dans le message d'une exception (les erreurs portent des codes fixes).
3. `url` doit être `ws://127.0.0.1:<port>/api/ws`, `ws://[::1]:<port>/api/ws` ou `ws://localhost:<port>/api/ws` (port de 1 à 65 535) ; sinon `gateway_not_local`, rien n'est composé. `protocol` doit valoir `hermes-gateway-v1`.
4. Connexion avec la bibliothèque `websockets` (déjà présente par `uvicorn[standard]`, déclarée en dépendance directe par la PR 3), sous-protocoles `protocols`, **sans en-tête `Origin`**, ni proxy ; le sous-protocole choisi par le serveur doit être `hermes-gateway-v1`, sinon fermeture (`gateway_protocol`). Taille de trame reçue plafonnée à 4 Mio.
5. `runtime.describe` d'abord : la source `tui` doit figurer dans les sources admises de `session.create`, sinon `gateway_incompatible`.
6. `client_code_sha` différent de `endpoint.code_sha` (passerelle plus vieille que la CLI, après `hermes update`) → `gateway_outdated`, rien n'est envoyé ; Nexus ne redémarre jamais la passerelle, l'état du canal dit à Loïc de le faire.
7. **Profil** : la passerelle doit servir le profil `NEXUS_HERMES_PROFILE`. **Non vérifié** : comment le nom du profil se lit dans `endpoint` (`profile_id` est un « home » canonique). Tant que ce n'est pas relevé, seul `default` est admis et un `endpoint` qui ne le prouve pas donne `gateway_profile`.
8. Codes de sortie d'`attach` → état du canal : 3 `gateway_incompatible`, 4 `gateway_profile`, 5 `gateway_timeout`, 6 `gateway_draining` (vidange, pause d'urgence ou de mise à jour), 7 `gateway_inaccessible`, autre ou délai dépassé `gateway_down`. Le message de Hermes (`message`, `detail`) n'est jamais recopié.

Écartés : garder une connexion ouverte entre deux envois (un ticket est à usage unique et la reconnexion en exige un neuf ; une socket tenue gênerait les redémarrages de Hermes) ; `attach --start` (Nexus démarrerait un service de Loïc).

### 4.4 Liste blanche des méthodes (L8)

Nexus n'envoie **que** ces méthodes, contrôlées par un `frozenset` avant chaque trame (une autre lève une erreur de programmation, jamais une trame) :

| Méthode | Usage |
|---|---|
| `runtime.describe` | contrat de `session.create`, à chaque connexion |
| `session.create` | une fois par discussion, `source: "tui"`, `client: {name: "nexus", version}` si `runtime.describe` le liste, clé d'idempotence `nexus-nx-chat-<n>` passée comme `request_id` (relevé du 2026-12-07) ; ni `model`, ni `provider`, ni `toolsets`, ni `title`, ni `cwd`, ni `messages`. Nexus garde l'id **de `state.db`** (`stored_session_id` dans l'ancien contrat) dans `hermes_session_id` ; si les appels suivants exigent l'id vivant, il est gardé en mémoire seulement, jamais en base (relevé §4.9) |
| `session.resume`, `session.detach` | `session.resume` pour se rattacher à la session après une reconnexion (pour que les questions du serveur soient refusées d'office, §0.5) ; `session.detach` à la fin de l'attente. **Non vérifié** : si `prompt.submit` l'exige aussi |
| `prompt.submit` | le message, `session_id`, `text` (masqué), `submission_id: "nexus-nx-chatmsg-<n>"` ; aucun paramètre de troncature (`truncate_*`, `confirm_*`), ni `display_kind`, ni `queued` |
| `prompt.receipt` | état et résultat d'une admission ; retrouver une admission par `submission_id` seulement si le relevé montre que c'est une lecture (§4.6, **non vérifié**) |
| `session.transcript` | lecture jusqu'à la fin juste avant `prompt.submit` (curseur de départ du tour), puis relecture du tour depuis ce curseur |
| `session.interrupt` | « Arrêter » (geste de Loïc, §7.2) |
| `prompt.resolve_unknown` | « Clore le tour perdu » (geste de Loïc, §4.7) |

- Nexus **n'appelle jamais** `client.capabilities` : tant qu'il est attaché, la passerelle refuse alors d'office toute question du serveur (`approval`, `clarify`, `sudo`, `secret`, `vault.*`, §0.5). C'est pourquoi le travailleur **reste attaché pendant toute l'attente** d'une réponse (§4.6) : détaché, une question resterait ouverte et le tour suspendu ; rien ne serait approuvé, mais la discussion attendrait jusqu'au délai (`reply_timeout`), puis Loïc arrête le tour (§4.7). Si une telle trame arrive quand même, Nexus répond par l'erreur JSON-RPC `-32601`, **jamais par un résultat** (test : aucune trame `result` en réponse à `sudo`, `secret`, `vault.code`, `vault.unlock_prompt`, `approval`).
- Les évènements reçus (`message.delta`, `tool.*`…) ne sont ni stockés ni journalisés ; seul compte le résultat relu (§4.6).
- **Mise en œuvre (PR 3b)** : `chats/gateway_client.py` (connexion, `ALLOWED`, refus `-32601`, délai unique de 15 s par appel et de 30 s pour `prompt.submit`, fermeture bornée à 2 s) et `chats/gateway_shapes.py` (enveloppes à clés fixes, formes des résultats du contrat de Hermes v0.23.2, à confirmer au relevé du §4.9). Écarts au contrat ancien : `prompt.submit` rend une admission (`admission_id`, `status`, `outcome`), pas de `user_row_id` ; `prompt.receipt` exige `admission_id` ; `session.resume` passe `omit_messages: true` (l'historique ne transite pas) et doit rendre la session demandée ; `session.detach` exige `subscription_id` ; `session.transcript` lit par pages de 200, ordre `oldest`, `reset` obligatoire. Une réponse `voice_stopped` ou sans `admission_id` valide est « sans admission ». Personne n'appelle encore ce client en production (le travailleur arrive avec la PR 3d).

### 4.5 Envoi, idempotence et reprise (L11)

Machine d'état d'un message sortant (colonne `state`, §6) :

```text
queued ──► submitting ──► admitted ──► answered
   │            │             ├──────► failed_after_submit   (issue failed de Hermes)
   │            │             ├──────► cancelled             (Arrêter)
   │            │             └──────► unknown               (reply_timeout, turn_lost, foreign_rows)
   │            ├──────────────────────► unknown             (submit_lost, restart_in_flight, gateway_refused incertain)
   │            └──────────────────────► failed              (échec avant la trame, ou refus qui prouve l'absence d'admission)
   └──────────────────────────────────► failed               (rien n'a été remis à Hermes)
failed  ──► queued      (Réessayer, même submission_id ; dernier sortant ; nouvelle ancre submitted_at)
unknown ──► admitted              (Relire, depuis reply_timeout ou foreign_rows : admission_id en main)
unknown ──► answered              (Relire ; Clore d'un tour réglé completed, depuis turn_lost aussi)
unknown ──► failed_after_submit   (Relire : reçu terminal en échec, depuis reply_timeout ou foreign_rows)
unknown ──► cancelled             (reçu terminal interrompu : Arrêter ou Relire, depuis reply_timeout ou foreign_rows)
unknown ──► unknown               (Relire : recodage turn_lost ou foreign_rows)
unknown ──► lost                  (Clore le tour perdu, turn_lost seulement)
unknown ──► abandoned             (Abandonner : Loïc libère la discussion)
```

Invariants contrôlés par `states.py` : `submitting → failed` n'est admis que pour un échec **strictement avant** la trame `prompt.submit` (codes `gateway_*` du §4.3, `gateway_session_id`, échec de la lecture de départ ; `chat_capacity` ne vient que de `queued`, le message n'étant pris qu'avec une connexion libre) ; après la trame, ou sur un redémarrage pendant `submitting`, c'est `unknown`, avec une seule exception : un refus de `prompt.submit` qui **prouve** l'absence d'admission (point 8). `admitted` exige un `admission_id` en main ; `answered` exige en plus un reçu `terminal` (§4.6).

**Un message `unknown` tient la discussion** comme un message en cours (index partiel, §4.8) : le tour peut encore tourner chez Hermes, et un nouvel envoi tomberait dans son mode « occupé ». La discussion ne se libère que par un geste de Loïc (Relire qui conclut, Arrêter, Clore, Abandonner). **Abandonner** dit seulement « je n'attends plus » : il ne touche pas Hermes, et l'interface prévient qu'un tour encore vivant peut faire mettre le message suivant en file chez Hermes.

1. La route écrit le message `queued` (transaction courte) et rend 202. Le travailleur (§4.8) le prend dans l'ordre.
2. Avant la trame : passage à `submitting` **validé en base** (on sait alors qu'un envoi a pu partir).
3. Première fois dans la discussion : `session.create` avec la clé d'idempotence de la discussion ; l'id rendu doit suivre la règle P7 du lot 1, `[a-z0-9][a-z0-9_-]{0,127}`, vérifiée par le code, sans CHECK en base (sinon `gateway_session_id`, le message passe `failed`, rien n'a tourné) et est écrit sur la discussion **avant** le `prompt.submit`.
3 bis. **Curseur de départ du tour** : sur une session qui a déjà des lignes, `session.transcript` est lu depuis le curseur gardé jusqu'à la fin ; le curseur de fin devient `transcript_cursor`, **validé en base avant la trame** `prompt.submit` (§4.6). Un échec de cette lecture est un échec avant envoi (point 6).
4. `prompt.submit` avec `submission_id = "nexus-nx-chatmsg-<n>"` (dérivé de l'id : identique après un redémarrage de Nexus). Reçu `admission_id` → `admitted`, `admission_id` gardé.
5. **Réponse perdue** (socket coupée après l'envoi de la trame) : une seule nouvelle demande, sur une **nouvelle** connexion, sous le **même** `submission_id`. Le propriétaire rend l'admission qu'il tient (§0.3). Encore perdue → `unknown` (`submit_lost`). **Condition** : si le relevé (§4.9) ne montre pas cette déduplication d'une connexion à l'autre, il n'y a **aucune** nouvelle demande et la première perte donne `unknown`.
6. **Retentatives avant envoi** : quand rien n'est parti (échec d'`attach`, refus de connexion, `runtime.describe` refusé, lecture de départ en échec, pas de connexion d'attente libre, §4.8), au plus 3 essais en 60 s (0, 10, 30 s), puis `failed` (depuis `queued` ou `submitting`) avec le code du §4.3 ou `chat_capacity`. Un message n'est **jamais** envoyé plus tard que ces 60 s : une passerelle revenue une heure après n'envoie pas un message que Loïc croit perdu.
7. **Aucune retentative après envoi**, hors du point 5 et d'un refus de la liste fermée du point 8 (absence d'admission prouvée, Réessayer permis) : un tour de Helios coûte un appel de modèle.
8. **Refus de Hermes** (erreur JSON-RPC rendue à `prompt.submit`) : sans recopier la réponse, code `gateway_refused`. Seuls les codes d'une **liste fermée** dans le code, ceux que le relevé (§4.9, point 4) montre émis **avant toute admission**, prouvent que rien n'a été admis : `submitting → failed`, Réessayer admis. Tout autre refus, `admission_conflict` compris (une admission existe peut-être sous ce `submission_id`), est incertain : `unknown` `gateway_refused`, jamais réessayé, relu (§4.6). Tant que le relevé n'a pas fixé la liste, elle est vide : tout refus donne `unknown`.

**Tranché par la PR 3 (G17, G18, 2026-12-09)** : la déduplication par `submission_id` d'une connexion à l'autre n'étant ni prouvée ni mesurée, le point 5 s'applique sans nouvelle demande : la première réponse perdue donne `unknown` `submit_lost`. La liste fermée du point 8 est vide dans le code (`transitions.PRE_ADMISSION_REFUSALS`) : tout refus de `prompt.submit` donne `unknown` `gateway_refused`. Au démarrage, après le balayage des `queued` (N20), chaque message `submitting` passe `unknown` `restart_in_flight` (`turns.restart_in_flight`), canal allumé ou non (une trame a pu partir) : `admission_id`, curseur de départ et `settled_at` restent nuls ou inchangés. Chaque changement d'état est une transaction courte ouverte par l'`UPDATE … WHERE state = <attendu>` (`chats/turns.py`), vérifiée contre la table pure de `chats/transitions.py`.

Gestes de Loïc : **Réessayer** n'existe que pour `failed` (rien n'est parti) et renvoie **le même** message sous le même `submission_id` ; un `unknown` ne se réessaie **jamais** (on ne sait pas s'il a tourné) : on le **relit** (§4.6), on l'arrête, on clôt le tour perdu ou on l'abandonne, puis on écrit un nouveau message.

Écartés : une file qui envoie quand la passerelle revient (envoi différé, surprise, dépense hors du geste) ; des retentatives automatiques après envoi sans déduplication prouvée (deux tours payés, deux réponses) ; le geste Réessayer de Loïc reste permis après un refus de la liste fermée du point 8, qui prouve l'absence d'admission.

### 4.6 Lecture de la réponse (L10)

- **Attente attachée** : après l'admission, le travailleur **garde la connexion et reste attaché à la session** pendant toute l'attente (jusqu'à `NEXUS_CHAT_REPLY_MAX_MINUTES`), pour que la passerelle refuse d'office les questions du serveur (§0.5), et interroge `prompt.receipt {include_result: false}` toutes les 5 s. Une coupure → reconnexion (nouvel `attach`, `session.resume`) au plus toutes les 30 s ; tant qu'il n'est pas rattaché, une question peut rester ouverte chez Hermes (tour suspendu, rien d'approuvé), ce qui finit en `reply_timeout`.
- **Curseur de départ du tour** : la discussion garde `transcript_cursor`, curseur opaque de `session.transcript` en ordre ancien, **lu jusqu'à la fin de la session juste avant la trame `prompt.submit` et validé en base avant elle** (§4.5, point 3 bis). Il ne bouge plus jusqu'au `prompt.submit` du message suivant : chaque relecture du tour, après un reçu perdu, un redémarrage ou un Relire, repart de ce même curseur, et `hermes_row_id` rend la relecture idempotente. Les lignes d'un tour abandonné, perdu ou arrêté restent donc derrière le curseur du tour suivant. Pour le premier message d'une session neuve, il est nul : la lecture part du début de la session. **Non vérifié** : qu'un curseur pris à la fin du transcript reprenne bien aux lignes écrites ensuite (relevé §4.9, point 5) ; sinon le curseur de départ est le dernier `row_id` lu et la relecture saute les lignes jusqu'à lui.
- **Retrouver le tour** (seulement avec un `admission_id` en main et un reçu `terminal`, donc le message a bien été admis) : la ligne `user` du message est prouvée **par un id**, dans cet ordre : `user_row_id` rendu par `prompt.submit`, puis un champ de la ligne qui porte l'`admission_id` ou le `submission_id` (relevé §4.9, points 5 et 7, **non vérifié**). Sans preuve par id, le texte ne suffit que si une **seule** ligne `user` suit le curseur de départ et que son texte est exactement le corps envoyé (masqué) ; deux lignes `user` ou plus (Loïc a ouvert la même session dans le TUI, même avec un texte identique) → le message passe `unknown` code `foreign_rows`, **rien n'est rangé**. Le `row_id` retrouvé est gardé dans `hermes_row_id` du message sortant. **La réponse** : les lignes `assistant` qui suivent la ligne du message sont attribuées au tour si elles portent l'id de l'admission (relevé §4.9, point 5, **non vérifié**) ou si **aucune autre** ligne `user` ne suit le curseur de départ ; sinon (une autre surface a écrit pendant le tour, et la réponse de Nexus peut venir après sa ligne) l'attribution est ambiguë : `unknown` `foreign_rows`, rien n'est rangé, jamais `answered` sans sa réponse.
- Admission `terminal` : relecture comme ci-dessus. Un reçu `queued` ou `started` ne conclut **jamais** le tour, même si des lignes `assistant` suivent déjà la ligne du message (réponse partielle avant un appel d'outil) : seul un reçu `terminal` fait passer le message `answered`. Sont gardées, dans l'ordre, les lignes `assistant` de ce tour au texte non vide et sans `display_kind` (même règle que le lecteur Hermes du lot 1 : ni outils, ni `session_meta`, ni résumés de compression, ni lignes masquées). Chaque ligne devient un message entrant `received` (`author = helios`), masqué, avec `hermes_row_id` unique dans la discussion : une relecture n'écrit jamais deux fois la même ligne. Puis le message sortant passe `answered` (ou `failed_after_submit` selon `outcome`, la ligne d'erreur de Hermes n'étant jamais recopiée : code fixe).
- Admission `unknown` (passerelle redémarrée pendant le tour) → message `unknown`, code `turn_lost` ; Hermes suspend alors la session (§0.6) : la discussion affiche « Tour perdu : Clore » (§4.7).
- Pas de réponse à `NEXUS_CHAT_REPLY_MAX_MINUTES` → `unknown`, code `reply_timeout`.
- **Relire** (geste de Loïc, sur un `unknown` avec une admission en main : `reply_timeout` ou `foreign_rows`, PR 4b, H6, H7) : une seule passe, **jamais un envoi**. Les codes `submit_lost`, `gateway_refused` et `restart_in_flight` n'ont **pas** d'`admission_id` et ne servent plus Relire (réponse 409 `wrong_state`, aucun appel à Hermes, geste non proposé) : `prompt.receipt` exige l'`admission_id`, les lignes du transcript ne portent ni l'admission ni la soumission, et une ligne au même texte ne prouve pas que c'est la nôtre ; ces messages ne sortent que par Abandonner. Relire ne renvoie **jamais** `prompt.submit` sous le même `submission_id` : si la première trame n'était pas arrivée, ce serait un envoi tardif. Le geste passe par le travailleur (§4.8) : `attach`, `session.resume`, `prompt.receipt`, puis selon le reçu :
  - `terminal` : lecture des lignes depuis le `transcript_cursor` gardé en base (jamais déplacé par un geste), puis l'écriture finale ci-dessus (`answered`, `failed_after_submit`, `cancelled`, y compris depuis `foreign_rows` : un tour interrompu est « Arrêté » quel que soit qui l'a interrompu) ; une attribution ambiguë, ou une ligne déjà rangée dans la discussion (le `hermes_row_id` unique annule l'écriture), recode le message `unknown` `foreign_rows` (rien d'écrit s'il l'est déjà) ;
  - `unknown` : le message est recodé `turn_lost` (Hermes a suspendu la session : Clore devient offert) ;
  - `queued` ou `started` : l'**attente reprend** (`unknown → admitted`) sur la connexion du geste, qui est remise au travailleur, avec un emplacement libre (sinon 409 `chat_capacity` et le message reste `unknown`). `admitted_at` n'est pas réécrit (audit) ; l'échéance de l'attente reprise est `max(admitted_at + NEXUS_CHAT_REPLY_MAX_MINUTES, instant du Relire + NEXUS_CHAT_REPLY_MAX_MINUTES)`, la seconde gardée en mémoire du travailleur : un redémarrage la perd et l'attente reprise part de `admitted_at` (elle finit `reply_timeout` aussitôt, sans rien envoyer : le sens le plus court, jamais plus long). L'emplacement et la réservation de l'attente sont pris **avant** l'écriture, pour qu'un tour du travailleur n'ouvre pas une seconde attente sur le même message.

  Idempotence : sur un message déjà `admitted`, `answered`, `failed_after_submit` ou `cancelled`, 200 avec l'état courant, sans appel à Hermes ; tout autre état ou code → 409 `wrong_state`. La réponse dit toujours l'état validé : 202 (`admitted`) si l'arrêt de Nexus survient juste après l'écriture de la reprise (l'attente reprend au démarrage suivant), jamais un échec après un changement durable.
- **Attribution retenue par la PR 3 (G15, G16, 2026-12-09)** : le `prompt.submit` canonique ne rend pas de `user_row_id` et les lignes du transcript ne portent ni `admission_id` ni `submission_id` (contrats de Hermes v0.23.2) ; il n'y a donc pas de preuve par id. `chats/turn_rows.py` (pur) exige, sur les lignes lues depuis le curseur de départ : aucune page `reset` ; des lignes `message` au `role` texte et au `row_id` entier distinct (les lignes `compaction` sont sautées) ; **une seule** ligne `user`, au texte **exactement** égal au corps masqué envoyé ; aucune ligne `assistant` ou `tool` avant elle ; au plus 500 réponses. Sinon : `unknown` `foreign_rows`, rien n'est rangé. Un reçu `terminal` `completed` sans réponse rangeable donne aussi `foreign_rows`. Les réponses sont masquées puis coupées (`masking.mask_text`) ; `at = created_at` = l'instant de l'écriture finale (horloge de Nexus), l'ordre suit l'id, jamais l'horodatage de Hermes. L'écriture finale (sortant, entrants, comptes de la discussion) est une seule transaction gardée par l'état et l'`admission_id` lus : un Abandonner validé avant elle fait qu'elle n'écrit rien ; un `hermes_row_id` déjà rangé l'annule entière, puis `admitted → unknown` `foreign_rows`.
- **Pas de flux mot à mot** : seul le texte final est rangé ; l'interface affiche « Helios répond… » pendant l'attente (§9). Écartés : relayer `message.delta` à l'interface (nouveau transport, corps en flux, contraire au WebSocket de Nexus qui ne porte que des références, EVENT-PROTOCOL §6) ; stocker les deltas.

### 4.7 Arrêter un tour, clore un tour perdu (L12)

- **Arrêter** (`admitted`, ou `unknown` avec `reply_timeout` ; PR 4c, H12) : par le travailleur (§4.8), `prompt.receipt` d'abord, puis `session.interrupt` **pour la seule `execution_generation` de notre admission** (reçu `started`) : la génération limite l'interruption à notre tour, jamais celui d'une autre surface. Un refus `stale_generation` veut dire que le tour s'est déjà réglé : rien à interrompre. Un reçu `queued` est refusé (409 `turn_not_started` : l'interruption arrêterait le tour qui tourne, pas le nôtre) ; `started` sans génération entière, 503 `gateway_protocol`, rien n'est envoyé ; `terminal` ou `unknown`, aucune trame. **Arrêter n'écrit jamais `cancelled` sur un message `admitted`** : l'attente, restée attachée, lit le reçu `terminal` et fait l'écriture finale (`cancelled` `turn_interrupted` avec la réponse partielle rangée, ou `answered` si la réponse est arrivée avant) ; la route rend 202 avec l'état relu. Sur `unknown` `reply_timeout` (aucune attente), le geste relit le reçu toutes les 2 s pendant 10 s au plus, dans la borne des 45 s : `terminal` donne la même écriture finale que Relire, `unknown` le recodage `turn_lost`, sinon le message reste `unknown` et la route rend 202. Une coupure, la borne ou l'arrêt après la trame `session.interrupt` rendent 202 avec l'état connu, jamais 503. C'est la sortie d'un tour suspendu sur une question restée ouverte (§0.5).
- **Clore le tour perdu** (`unknown` avec `turn_lost` ; PR 4c, H13) : `prompt.resolve_unknown` avec l'`admission_id` (gardé) et l'`execution_generation`, que le geste relit par un `prompt.receipt` juste avant (la génération n'est jamais stockée : elle change d'un redémarrage de Hermes à l'autre). Reçu `unknown` : la trame part, et son résultat décide ; reçu déjà `terminal` (Hermes l'a réglé : dernier client parti) : aucune trame ; `queued` ou `started` : 409 `turn_not_lost`, rien d'écrit ; génération absente : 503 `gateway_protocol`. **Clore n'écrit que `answered` ou `lost`** : `completed` avec une réponse attribuée donne `answered` (une réponse produite n'est jamais cachée), tout autre cas (autre issue, ambiguïté, ligne déjà rangée dans la discussion, aucune réponse) donne `lost`, rien n'est rangé, la discussion redevient libre. Un résultat non `terminal`, une coupure, la borne ou l'arrêt après la trame rendent 202 avec l'état connu (`unknown` `turn_lost`), rien n'est écrit ; refaire Clore relit un reçu devenu `terminal` et écrit sans seconde trame. Un rejeu exact rend le même accusé (idempotent côté Hermes).
- **Abandonner** (`unknown`, tout code) : côté Nexus seulement, le message passe `abandoned` et la discussion redevient libre (§4.5).
- **Écriture finale conditionnelle** : toute fin de tour écrite par une relecture (Relire ou le travailleur : lignes de Helios, puis l'état du message sortant) se fait en **une seule transaction**, conditionnée à l'état lu au départ de la relecture (`UPDATE … WHERE state = <état lu>`). Si un geste l'a changé entre-temps (Abandonner, Clore ; Arrêter ne change l'état qu'au reçu `terminal`, par cette même écriture), la relecture n'écrit rien, ni lignes ni état : une réponse lue après un abandon n'est pas rangée. Les gestes eux-mêmes passent par la même condition, donc le premier validé gagne et l'autre rend l'état courant (§7.2).
- Ces gestes sont des actions de Loïc, jamais du travailleur seul.

### 4.8 Travailleur, concurrence, débit (L11)

- Une tâche `chats_loop` dans le lifespan, à côté de `conversations_loop` et du superviseur des runs (un seul processus serveur, ADR-021 D4) : les **envois** passent un à la fois (verrou), les **attentes** de réponse tournent en parallèle, **au plus 4 tours attachés** pour tout Nexus, chacun sur sa connexion, jamais une attente détachée faute de connexion. La route d'envoi refuse un cinquième tour (409 `chat_capacity`, compté sur les messages `queued`, `submitting` et `admitted` de toutes les discussions, rien n'est écrit) ; ce compte n'est qu'un confort, deux routes concurrentes pouvant le passer toutes deux : c'est le **travailleur** qui tient la règle, en ne prenant un message `queued` que si une connexion d'attente est libre ; sinon le message attend dans la borne des 60 s du §4.5, point 6, puis passe `failed` `chat_capacity` (jamais d'envoi tardif). Les gestes de Loïc (§4.7) ouvrent une connexion brève, hors de ce compte ; mais Relire ne remet un message `admitted` (attente reprise) que si une connexion d'attente est libre, sinon il reste `unknown` avec son code et le geste rend 409 `chat_capacity`. **Gestes par le travailleur (PR 4b)** : les gestes qui parlent à Hermes (`ChatWorker.gesture`) sont des tâches du travailleur, arrêtées avec lui ; un seul à la fois par message (garde `ChatWorker.hold`, que prend aussi Abandonner : 409 `gesture_pending` dans les deux sens) et au plus **4** vers Hermes en vol pour tout Nexus (`GESTURES_MAX`, même code), hors des emplacements d'attente. Leurs échanges avec Hermes partagent une borne de 45 s (503 `gateway_timeout`) ; leurs écritures n'y sont pas soumises et vont à leur terme, même à l'arrêt : la réponse dit l'état validé, jamais un échec après un changement durable. `attach` dans `asyncio.to_thread`, la socket en `asyncio`.
- **Un seul message sortant en cours par discussion**, garanti en base par un index unique partiel sur `chat_messages(thread_id) WHERE direction = 'out' AND state IN ('queued','submitting','admitted','unknown')` : une seconde route d'envoi concurrente reçoit 409 `reply_pending` (ou `turn_unsettled` quand le message en cours est `unknown`). Nexus ne remet donc jamais un tour à Hermes pendant qu'un tour de Nexus peut encore tourner dans la même session ; limite : un tour abandonné par Loïc (§4.5) ou une ligne écrite par une autre surface dans la même session peuvent encore solliciter le mode « occupé » de Hermes.
- Double clic : `client_key` (8 à 64 caractères `[A-Za-z0-9_-]`, unique par discussion), comme les runs (ADR-023 D1) : le même `client_key` rend le même message.
- Débit : au plus 30 envois par heure pour tout Nexus (`chat_rate_limited`, 429 avec `Retry-After`) ; ce n'est pas une limite de Hermes (dont le plafond est 10 tours simultanés, 429 côté serveur d'API), c'est un garde-fou contre une interface qui boucle.
- **Redémarrage de Nexus** : `queued` → `failed` (`restart_not_sent`, rien n'est parti) ; `submitting` → `unknown` (`restart_in_flight`, sans `admission_id` : Relire suit le §4.6) ; `admitted` → la relecture reprend avec son `admission_id` (lire n'est pas relancer). Rien n'est renvoyé seul (ADR-023 D3).
- **Réalisé (PR 3d-iii, `chats/loop.py`)** : le travailleur ne démarre que si `gateway_enabled(settings)` ; une passe par seconde (`POLL_SECONDS`, sommeil d'abord) reprend l'attente de **chaque** message `admitted` qui n'en a pas (au premier tour après un redémarrage, et plus tard pour ceux qu'un emplacement libre permet de reprendre ; jamais deux attentes pour un message), puis envoie les `queued` un à un par id croissant. Quatre emplacements (`Slots`, la même valeur que `store.CAPACITY`), pris avant la préparation et rendus à la fin de l'attente, ou dès l'échec de l'envoi ; sans emplacement, `Sender.expire(no_slot=True)` fait échouer le message `chat_capacity` à sa borne. L'arrêt (`stop`, avant `engine.dispose()`) lève le drapeau de `Db`, annule la passe et les attentes, ferme la connexion d'une attente qui n'a jamais démarré, attend les fils d'`attach` (jusqu'à 25 s : les 20 s d'`attach` plus 5 s de purge de sa sortie, soit plus que les 20 s de la consigne ; compté par le travailleur, un `attach` qui démarre après l'arrêt est refusé) puis l'écriture en cours (30 s, avertissement, puis sans borne). Une attente en échec n'est pas reprise avant 30 s. Les codes vus à l'ouverture d'une connexion vont à `app.state.chat_channel` (G12).
- Arrêt : drapeau d'arrêt contrôlé entre deux étapes ; la socket est fermée ; un message `admitted` le reste.
- **Passerelle arrêtée** (lot 1, P1 : Hermes lu seulement quand il tourne) : rien n'est démarré ; l'envoi échoue en 60 s au plus (`failed`, `gateway_down`), l'état du canal le dit, et `GET /api/chat-channels` refait au plus un `attach` par minute pour le dire (sans `runtime.describe` si personne ne regarde la vue).

### 4.9 Relevé à faire dans la PR 3 (formes et comptes seulement)

Fait par le fil principal, passerelle de Helios **déjà en marche** (jamais démarrée pour l'occasion), par un script qui n'affiche que des noms de clés, des types et des comptes, jamais un ticket, une URL complète, un id ni un texte :

1. les clés de la sortie d'`attach --json` et de `endpoint` ; comment le profil servi se lit (fait le 2026-12-07 : `profile_id` est un chemin, le nom ne s'y lit pas) ;
2. `runtime.describe` : sources et paramètres de `session.create`, présence de `submission_id` et de `request_id` (fait le 2026-12-07 : `request_id`, pas d'`idempotency_key`) ;
3. si `prompt.submit` exige `session.resume` sur une nouvelle connexion ;
4. la déduplication par `submission_id` **d'une connexion à l'autre**, et la forme de `prompt.receipt` (champs, `outcome`) ; si `prompt.receipt` retrouve une admission par `submission_id` **sans rien soumettre** ; les codes d'erreur de `prompt.submit` émis avant toute admission ;
5. la forme des lignes de `session.transcript` (`role`, `display_kind`, `row_id`, curseur) ; si une ligne `user` porte l'`admission_id` ou le `submission_id` ; si un curseur pris à la fin du transcript reprend aux lignes écrites ensuite ;
6. la forme de l'id d'une session `tui` créée par Nexus ;
7. le contrat de `session.create` appliqué (ancien ou canonique, §0.2) : nom de la clé d'idempotence, lequel de `session_id` / `stored_session_id` sert aux appels suivants et lequel est l'id de `state.db` ; si `prompt.submit` rend `user_row_id` ;
8. qu'une question du serveur (`approval`) à un client attaché sans `client.capabilities` est refusée et que l'outil échoue fermé ; qu'une question ouverte pendant un détachement est refusée à la reprise ou reste ouverte (`open_requests`). Ce point se relève par un **second** tour de la preuve réelle : une commande que la configuration de Hermes soumet à approbation (configuration lue, jamais modifiée), dont le seul effet serait un fichier témoin dans un dossier temporaire ; le fichier doit rester absent.

**État au 2026-12-09 (PR 3d-iii)** : le relevé **n'est pas fait** : il exige un jeton `loic` que seul Loïc émet et une vraie passerelle ; le protocole (deux tours au plus, commandes permises et interdites) est au §9 du plan de la PR 3. Le travailleur est en place et testé contre une fausse passerelle ; le canal reste éteint par défaut et ne s'active pas chez Loïc avant ce relevé.

Les points 3 à 6 exigent un vrai tour de Helios (un appel de modèle) : ils se relèvent pendant la preuve réelle de la PR 3, déclenchée par le fil principal (comme les runs réels, ADR-023 D8), avec une question sans outil (« réponds OK ») ; le point 8, par le second tour décrit ci-dessus. Tant qu'ils ne sont pas relevés, les choix restrictifs des §4.3 (profil `default` seul), §4.4 (`session.resume`), §4.5 (point 5) et §4.6 s'appliquent : sans `admission_id`, aucune reprise (le message reste `unknown`) ; sans preuve par id, l'attribution au texte exige une seule ligne `user` après le curseur de départ.

### 4.10 Lire les conversations de Helios sur la passerelle (L14)

- Les conversations privées de Helios sur Telegram s'écrivent dans `state.db` sous `source = telegram`, `chat_type = dm`. **Décision** : la PR 6 ajoute `telegram` aux valeurs admises de `NEXUS_CONV_HERMES_SOURCES` (liste fermée, P6), `dm` seulement (les groupes restent exclus), avec les garanties du lecteur du lot 1 (lecture seule, masquage, humains seuls, purge à 31 jours, hors des sauvegardes). Le réglage par défaut reste `cli` : Loïc l'élargit lui-même (comme C1).
- **Ce n'est pas un simple réglage.** Le plan de la PR 6 du lot 1 pose trois préalables à l'ouverture d'une autre source que `cli` : la règle des références (P6, P7 : ids de 70 caractères masqués ailleurs), les **doublons** de lignes remplacées (P2 : une ligne lue active puis remplacée par sa copie, et des paires dont les deux lignes restent visibles, « aucun cas en `cli` ») et les **trous de couverture** quand `messages.id` et `timestamp` s'inversent (P3 : 1 876 inversions relevées, surtout sur des lignes compactées). La PR 6 commence donc par un **relevé** (comptes seulement, base en lecture seule, comme au lot 1) sur les sessions `telegram` `dm` : forme des ids et verdict de `redact`, paires `message_uid` visibles deux fois, inversions id/date. Elle ne continue que si les trois comptes sont nuls, ou si le dédoublonnage par `message_uid` (une colonne lue de plus, exigée par le contrôle de schéma) et le suivi des trous tiennent dans la PR ; sinon elle s'arrête et le note dans l'issue (§14).
- L'auteur `user` reste `unknown` (C4) : rien ne prouve que c'est Loïc qui écrit sur Telegram. Une conversation privée avec Helios peut aussi être tenue par un autre interlocuteur que la liste d'autorisation de Hermes laisse passer ; cette liste n'est pas vérifiée par Nexus.
- Les sessions `tui` créées par Nexus ne sont **jamais** admises dans `NEXUS_CONV_HERMES_SOURCES` (elles apparaîtraient deux fois, en discussion native et en session lue) ; la liste fermée l'interdit, un test le vérifie.
- Écartés : lire Telegram par `session.list` / `session.transcript` de la passerelle (un second chemin de lecture des mêmes données, avec son propre format, sa propre purge et un ticket de pleine autorisation pour une lecture) ; répondre dans ces sessions (§2).

## 5. Gating, permissions, audit

### 5.1 Quels envois exigent un go de Loïc (L15)

| Envoi | Qui l'écrit | Go exigé | Dans ce lot |
|---|---|---|---|
| Loïc → Helios (passerelle) | Loïc | le clic « Envoyer » **est** le go : un clic, un tour ; aucune relance après envoi | oui |
| Agent → Helios, agent → Loïc par le chat | un agent | interdit (routes réservées aux humains) | non |
| **Tout message à un humain tiers** (rendez-vous, contact) | Loïc ou un agent (brouillon) | **toujours** un go de Loïc **par message**, lié au canal, au destinataire et à l'empreinte SHA-256 du texte exact (masqué) qui part ; toute modification invalide le go | règle fixée ici ; canal au lot 3 |

Règles du contact de tiers, fixées maintenant pour que le lot 3 n'ait qu'à les appliquer :

1. **C'est Loïc qui appuie sur « Envoyer », au moment de l'envoi.** Le go n'est pas une approbation qu'on enregistre et qui déclenche l'envoi plus tard : aujourd'hui « valider ne déclenche rien » (EVENT-PROTOCOL §6 ter), et un envoi différé déclenché par une décision serait un comportement nouveau. Un brouillon d'agent est une proposition que Loïc relit, corrige et envoie lui-même.
2. Le dialogue de confirmation montre le canal, le destinataire en clair et le texte exact ; le serveur recalcule l'empreinte du texte reçu et la compare à celle que l'interface a montrée.
3. Un agent ne contacte jamais un tiers par Nexus ; il prépare un brouillon (forme au lot 3).
4. Nexus ne réessaie jamais un envoi à un tiers après l'avoir remis au canal ; une issue inconnue est `unknown`, relue (ARCHITECTURE §4.5, read-back), jamais renvoyée seule.
5. Les approbations d'ADR-019 ne servent pas à ces envois : leur contenu vit dans un événement lisible par tous les agents (`/api/events`), alors qu'un message à un tiers est sensible. Écarté pour cette raison ; le lot 3 dira si une demande `needs_human` porte seulement la référence du brouillon.

**Limite assumée (L16)** : pendant un tour lancé depuis Nexus, Helios garde ses outils (ceux de son profil), comme depuis Telegram aujourd'hui ; Nexus ne peut pas filtrer ce que Helios envoie lui-même par ses outils de messagerie. Ce que Nexus garantit : il ne répond à aucune question du serveur (§4.4) ; attaché, la passerelle les refuse d'office, donc un outil soumis à approbation chez Hermes échoue fermé dans un tour né de Nexus ; détaché (coupure), la question reste ouverte et le tour suspendu jusqu'à ce que Loïc l'arrête : dans les deux cas, **rien n'est approuvé** (**non vérifié** : que Hermes traite une approbation retirée comme un refus, relevé §4.9, point 8, et condition d'arrêt §14.6). Écartés : imposer `toolsets` ou `safe_mode` à la session (Helios ne servirait plus à rien de ce que Loïc lui demande, et la sémantique de `safe_mode` n'est pas lue) ; relayer les approbations de Hermes dans Nexus (lot suivant, via ADR-019).

### 5.2 Permissions (L13)

- `permissions.check_chats(actor)` : 403 `human_only` pour tout agent, sur **toutes** les routes `/api/chats…` et `/api/chat-channels`, en dépendance du routeur, **avant** toute validation (422) et toute recherche (404), comme `check_conversations` (ADR-025 D11). Un test parcourt toutes les routes déclarées sous ces préfixes avec chaque agent, y compris celles ajoutées plus tard.
- SECURITY §3 est amendé : la colonne « Lire » ne vaut pas pour les agents sur le chat natif ; « Publier/Envoyer » par le chat est réservé aux humains.
- Supprimer une discussion : humain seul (SECURITY §3 « Supprimer »).

### 5.3 Audit (L17)

- Le message sortant **est** la trace : qui (`created_by`, l'acteur du jeton), quoi (texte tel qu'envoyé, masqué ; jamais réécrit), quand (`created_at`, `submitted_at`, `admitted_at`, `settled_at`), l'issue (`state`, `state_code` fixe) et la preuve côté Hermes (`admission_id`, `submission_id`). Le corps n'est jamais modifié après l'insertion ; l'état n'avance que selon la machine du §4.5 (contrôlé par une fonction pure, testée).
- Aucun événement du journal (`events`) n'est écrit pour un message : le journal est lisible par tous les agents (C10).
- La suppression d'une discussion écrit une ligne de journal à mots fixes (référence, acteur, nombre de messages), sans contenu.
- Journaux : jamais un texte, un titre, un ticket, une URL, un id de session Hermes ; seulement des références `nx-chat-`/`nx-chatmsg-`, des comptes et des codes fixes.

## 6. Modèle de données et migration

### 6.1 Migration `0012_chats` (PR 1, L18)

Réversible : `downgrade` supprime les déclencheurs, la FTS, les index, puis les tables ; descente destructive comme `0008` : les discussions sont perdues, la copie de démarrage et les sauvegardes les gardent, une tâche garde sa référence `nx-chatmsg-` (pas de clé étrangère) (M14 du plan de la PR 1). Sonde FTS5 avant toute création (même raison qu'en `0010`).

**`chat_threads`** (`nx-chat-<n>`) :

| Colonne | Notes |
|---|---|
| `id` | entier `AUTOINCREMENT` |
| `channel` | `hermes-gateway` ; **sans CHECK** (comme `runs.model`, validé par le code) : un canal ajouté plus tard ne reconstruit pas une table de vérité |
| `agent` | `helios` (validé par le code contre les agents servis par le canal) |
| `title` | masqué, 200 caractères au plus, nul permis (l'interface affiche « Discussion avec Helios » et la date) |
| `created_by` | acteur du jeton (humain) |
| `created_at`, `last_message_at` | `AwareDateTime`, non nuls ; `last_message_at` posé à `created_at` à la création, pour qu'une discussion vide reste en haut de la liste ; index `ix_chat_threads_last_message_at (last_message_at, id)` (M3) |
| `message_count` | recalculé par `COUNT(*)` dans la transaction qui écrit un message |
| `hermes_session_id` | nul jusqu'au premier envoi ; règle P7 `[a-z0-9][a-z0-9_-]{0,127}`, vérifiée par le code (pas de CHECK) ; unique |
| `hermes_profile` | profil au premier envoi ; un profil réglé différent ensuite fait refuser l'envoi (`profile_changed`) plutôt que d'écrire dans une session d'un autre profil |
| `transcript_cursor` | curseur opaque de `session.transcript` (ordre ancien), 512 caractères au plus, nul pour une session neuve ; curseur de départ du tour en cours, posé avant chaque `prompt.submit` et inchangé jusqu'au suivant (§4.5, §4.6) ; jamais renvoyé par l'API |

**`chat_messages`** (`nx-chatmsg-<n>`) :

| Colonne | Notes |
|---|---|
| `id` | entier `AUTOINCREMENT` |
| `thread_id` | clé étrangère `ON DELETE CASCADE`, indexée avec `at`, `id` |
| `direction` | `out` ou `in` (CHECK) |
| `author` | sortant : l'acteur du jeton qui envoie, le « qui » de l'audit du §5.3 (pas de `created_by` sur le message, M7) ; entrant : `helios` ; sans CHECK (ADR-005, comme le lot 1) |
| `at` | `AwareDateTime`, non nul : instant affiché et ordre du fil ; `created_at` est l'instant d'écriture dans Nexus ; pour un sortant, `at = created_at` ; le choix pour un entrant revient à la PR 3 (M8) |
| `body` | masqué, 1 à 16 000 caractères, sans NUL (CHECK) ; immuable, tenu par un déclencheur (M6) |
| `redacted`, `truncated` | booléens |
| `state` | `queued`, `submitting`, `admitted`, `answered`, `failed`, `failed_after_submit`, `unknown`, `cancelled`, `lost`, `abandoned`, `received` (CHECK) |
| `state_code` | code fixe (liste blanche du §4), nul si rien à dire |
| `client_key` | sortant ; unique avec `thread_id` ; de 8 à 64 caractères (CHECK), motif au code (M4) |
| `in_reply_to` | entrant : clé étrangère vers le message sortant, `ON DELETE SET NULL` ; indexée (`ix_chat_messages_in_reply_to`, M9) |
| `admission_id` | sortant, de 1 à 128 caractères (CHECK), motif `[A-Za-z0-9_.:-]` au code (M4) |
| `hermes_row_id` | sortant : la ligne `user` retrouvée ; entrant : la ligne `assistant` ; entier, unique avec `thread_id` sur les deux directions à la fois (relecture idempotente, M9) |
| `created_at`, `submitted_at`, `admitted_at`, `settled_at` | instants ; `submitted_at` posé au passage à `submitting` |

Index unique partiel : `uq_chat_messages_one_pending` sur `thread_id` `WHERE direction = 'out' AND state IN ('queued','submitting','admitted','unknown')` (§4.5, §4.8). Le `submission_id` n'est pas stocké : il se dérive de l'id (`nexus-nx-chatmsg-<n>`). Le texte de la clause est construit depuis la constante `PENDING` de `chats/models.py`, recopiée figée dans la migration ; un test compare le `sql` de `sqlite_master` à ce texte (M10).

CHECK de forme par direction (`ck_chat_messages_direction_shape`, M4) : un entrant est `received`, sans `client_key` ni `admission_id` ; un sortant n'est jamais `received`, porte un `client_key`, ne répond à rien (`in_reply_to` nul) et n'est jamais coupé. Pas de CHECK sur `channel`, `agent`, `author`, `created_by`, `state_code`, `hermes_session_id`, `hermes_profile`, `transcript_cursor` ni sur la longueur de `title` (M5).

**`chat_fts`** : FTS5 à contenu externe sur `chat_messages.body`, `tokenize='unicode61 remove_diacritics 2'`, trois déclencheurs, mais pas les mêmes que ceux de `conversation_fts` : insertion, suppression (cascade comprise), et `chat_messages_body_immutable` qui refuse toute réécriture du corps (`RAISE(ABORT, 'chat_body_immutable')`) ; pas de déclencheur `AFTER UPDATE`, qui réécrirait la ligne FTS à chaque changement d'état (M6).

- **Filtre `include_object`** : l'ensemble exact des noms écartés passe de 5 à 10 (`chat_fts` et ses quatre tables d'ombre). Il est déplacé de `nexus/conversations/models.py` vers un module partagé (`nexus/fts_tables.py`) importé par `migrations/env.py` et par `tests/migration_support.py` : les sept tests de migration passent tous par `migration_support.schema_diff` et n'importent pas le filtre eux-mêmes ; ils montent déjà à `head` avant de comparer (M2 du plan de la PR 1).
- **Aucune colonne ajoutée à `tasks`** : une tâche née d'un message natif porte `origin_message_ref = "nx-chatmsg-<n>"` (stable), `origin_message_id` reste nul (il vise l'index du lot 1). `refs.py` reçoit une quatrième règle, `nx-chatmsg-[1-9][0-9]{0,11}`. Écartée : une colonne `origin_chat_message_id` (migration de `tasks` pour un lien que la référence stable donne déjà).
- **Sauvegardes** : `backup.py` ne touche pas aux tables du chat (§3.5) ; un test vérifie qu'une copie les garde et qu'elle reste purgée de l'index du lot 1.
- Écartés : un CHECK sur `channel` (voir la table) ; stocker les évènements de flux (§4.6) ; une table d'essais d'envoi (la machine d'état et ses instants suffisent).

## 7. API

Toutes les routes : jeton exigé (ADR-020), `human_only` d'abord (§5.2), `Cache-Control: no-store` sur chaque réponse réussie (et sur le 409 `redaction_confirm_required`), erreurs à mots fixes sans recopier une valeur reçue (seule exception : ce 409 rend le texte masqué et son empreinte, §3.4), 503 `index_busy` / 500 `index_error` comme le lot 1. Chaque élément porte `source` (`nexus.db`) et `measured_at`.

### 7.1 Discussions et messages

| Route | Rôle |
|---|---|
| `GET /api/chats?before=&limit=` | discussions par `last_message_at`, `id` décroissants ; curseur `c1.` du lot 1 ; `limit` 1 à 100 |
| `POST /api/chats` | `{agent: "helios", title?}` ; crée la discussion **sans appeler Hermes** (la session Hermes naît au premier envoi) ; 409 `channel_disabled` si le canal est éteint |
| `GET /api/chats/{nx-chat-n}` | métadonnées, état du message en cours, `pending_actions` (parmi `retry`, `readback`, `stop`, `resolve_lost`, `abandon`) ; jamais `hermes_session_id` ni curseur |
| `DELETE /api/chats/{nx-chat-n}` | corps `{"confirm": true}` exigé ; refusé (409 `reply_pending`) tant qu'un message est `submitting` ou `admitted` (un `unknown` n'empêche pas la suppression : Nexus n'attend plus rien) |
| `GET /api/chats/{nx-chat-n}/messages?after=&before=&limit=` | même pagination que le lot 1 (`m1.`, `more_before`, `more_after`, `cursor_conflict`) |
| `POST /api/chats/{nx-chat-n}/messages` | `{text, client_key, confirm_redacted_sha256?}` → 202 et le message `queued` ; 409 `reply_pending`, `turn_unsettled`, `redaction_confirm_required` (avec le texte masqué et son empreinte, §3.4), `channel_disabled`, `profile_changed`, `chat_capacity` (§4.8) ; 422 `text_too_long`, `text_empty` ; 429 `chat_rate_limited` |
| `GET /api/chats/search?q=&limit=` | mêmes règles de `q` et d'extrait que le lot 1 (code partagé `conversations/search.py`, importé, pas recopié) ; déclarée **avant** `/{nx-chat-n}`, sinon FastAPI lit `search` comme une référence |
| `GET /api/chat-channels` | par canal : `enabled`, `state` (`disabled`, `pending`, `ok`, `unavailable`, `outdated`, `incompatible`), `code`, `last_check_at` ; **ni URL, ni port, ni ticket, ni profil home** |

Précisions de la PR 2 (plan `2026-12-07-conversations-lot2-pr2.md`, N3 à N18) :

- **Ordre des refus de l'envoi** (N3) : 403 `human_only` (seul un JSON mal formé le précède, 422 `json_invalid`) ; 422 de forme ; 404 ; 422 `text_empty`, `text_invalid`, `text_too_long` sur le texte brut ; 422 `secret_in_client_key` ; masquage puis `text_too_long` et `text_empty` sur le texte masqué ; rejeu (200, ou 409 `client_key_reused`) ; 409 `channel_disabled` ; 409 `profile_changed` ; 409 `reply_pending` ou `turn_unsettled` ; 409 `chat_capacity` ; 429 `chat_rate_limited` ; 409 `redaction_confirm_required` ; puis la transaction, qui refait les trois refus d'état sous le verrou d'écriture, après l'`INSERT` (N9) → 202.
- **Texte** (N4) : jamais retaillé ni réécrit ; vide = blancs seuls ; caractère de contrôle C0 (hors tabulation, saut de ligne, retour chariot) ou DEL → `text_invalid` ; longueur en points de code ; un texte que le masquage réduit à des marques et des blancs → `text_empty`.
- **`client_key`** (N5) : `[A-Za-z0-9_-]{8,64}`, unique par discussion ; refusée (422 `secret_in_client_key`) si le masquage la change, d'où un UUID **avec tirets** côté interface.
- **Rejeu** (N6) : contrôlé après le masquage et avant tout refus d'état ; même clé et même corps masqué → 200 avec le message tel qu'il est maintenant, sans empreinte exigée, même canal éteint ; autre corps → 409 `client_key_reused`.
- **Confirmation** (N7) : toute empreinte fournie doit égaler celle du texte masqué recalculé, même quand le masquage ne change rien.
- **Débit** (N10) : toute ligne sortante créée dans l'heure glissante (stricte), quel que soit son état, toutes discussions confondues ; `Retry-After` = secondes entières jusqu'à la sortie de la plus ancienne, au moins 1.
- **`GET /api/chat-channels` sans `attach`** (N14) : `disabled` (`channel_off` ou `hermes_bin_missing`) ou `pending`, `source: "nexus.settings"` ; la PR 3 ajoute la vérification et les autres états.
- **`GET /api/chat-channels` par `attach`** (PR 3a, G12) : canal allumé, au plus un `attach` par minute, un seul à la fois (une lecture concurrente rend le dernier état, ou `pending` sans état) ; `ok`, `outdated` (`gateway_outdated`), `incompatible` (`gateway_incompatible`), sinon `unavailable` avec le code, **`hermes_bin_missing` compris** (interrupteur et binaire configuré mais introuvable, sans processus) ; `source: "hermes-gateway"` et `last_check_at` après une vérification. Un binaire non configuré reste `disabled` `hermes_bin_missing` (M13).
- **`DELETE`** (N18) : 204, puis 404 ; un `queued` ou un `unknown` n'empêche pas la suppression.
- **`current_outgoing`** (N13) : le détail d'une discussion porte le message sortant en cours, sinon le dernier sortant, et `pending_actions` filtrés par les routes de gestes existantes (aucune en PR 2).

### 7.2 Gestes sur un message sortant (§4.5 à §4.7)

| Route | Admis depuis | Effet |
|---|---|---|
| `POST /api/chats/messages/{ref}/retry` | `failed` | repasse `queued`, même `submission_id`, nouvelle borne de 60 s ; dernier sortant seulement ; compté dans les 30 envois par heure (PR 4a, H2) |
| `POST /api/chats/messages/{ref}/readback` | `unknown` (`reply_timeout`, `foreign_rows` : les seuls codes qui portent une admission, §4.6) | une passe de relecture, jamais un envoi (§4.6) ; retour à `admitted` seulement avec une connexion d'attente libre, sinon 409 `chat_capacity` (§4.8) ; 200 idempotent depuis `admitted`, `answered`, `failed_after_submit`, `cancelled` ; refus dans l'ordre : 404, 200 idempotent, 409 `wrong_state`, 409 `channel_disabled`, puis le geste (409 `gesture_pending`, 503 des codes de la passerelle) |
| `POST /api/chats/messages/{ref}/stop` | `admitted`, `unknown` (`reply_timeout`) | `prompt.receipt`, `session.interrupt` de la génération de notre admission (§4.7) ; 202 sur `admitted` (l'attente règle) ou si l'état n'est pas encore réglé, 200 si l'écriture finale est faite ici ; 200 idempotent depuis `cancelled` ; refus dans l'ordre : 404, 200 idempotent, 409 `wrong_state`, 409 `channel_disabled`, puis le geste (409 `turn_not_started`, `gesture_pending`, 503 des codes de la passerelle) (PR 4c, H12) |
| `POST /api/chats/messages/{ref}/resolve-lost` | `unknown` (`turn_lost`) | `prompt.receipt` (génération courante), `prompt.resolve_unknown`, puis `lost` ou `answered` (§4.7) ; 200 idempotent depuis `lost`, `answered` ; 202 si l'état reste `unknown` après la trame ; mêmes refus dans l'ordre, avec 409 `turn_not_lost` (PR 4c, H13) |
| `POST /api/chats/messages/{ref}/abandon` | `unknown` | `abandoned`, côté Nexus seulement ; livré avec le travailleur (PR 3, §11) |

Hors de l'état admis : 409 `wrong_state`. **Abandonner (PR 3, G19)** : sans corps (un corps est ignoré), humains seuls ; 404 « message introuvable » pour une référence invalide ou absente ; `UPDATE … WHERE direction = 'out' AND state = 'unknown'` puis relecture : 200 avec le message (son `state_code` est gardé, `settled_at` posé), 200 identique sur un message déjà `abandoned`, sinon 409 `wrong_state` « message : ce geste n'est pas permis dans son état actuel ». Aucun appel à Hermes, canal allumé ou éteint ; `pending_actions` et `actions` ne servent que les gestes dont la route existe : `abandon`, depuis la PR 4a `retry` (sur le dernier sortant de la discussion), depuis la PR 4b `readback` (sur `reply_timeout` et `foreign_rows`), depuis la PR 4c `stop` (sur `admitted` et `reply_timeout`) et `resolve_lost` (sur `turn_lost`) : les cinq gestes de la PR 4 sont livrés. Chaque geste est idempotent : le refaire sur un message déjà passé à l'état suivant rend l'état courant.

**Réessayer (PR 4a, H2)** : sans corps ; 404, puis 409 `channel_disabled`, 409 `profile_changed` (comme l'envoi), puis une transaction dont l'`UPDATE` gardé est la première écriture (`failed`, sortant, sans `admission_id`, aucun sortant plus récent dans la discussion) ; ensuite l'index unique (409 `reply_pending` ou `turn_unsettled`), la capacité (409 `chat_capacity`) et le débit (429 `chat_rate_limited` avec `Retry-After`) ; l'écriture pose `submitted_at` (ancre de la nouvelle borne de 60 s du `Sender`, qui lit `submitted_at` sinon `created_at`), efface le code et `settled_at`. Aucune trame ne part d'un message `failed` (il n'a jamais atteint la trame), donc le même `submission_id` repart une seule fois. Un message plus ancien que le dernier sortant : 409 `retry_superseded`. Un second clic sur un message déjà `queued` rend le même 200. Chaque Réessayer accepté est inscrit dans un registre en mémoire (`RetryLedger`) qui compte, avec les lignes de l'heure, dans les 30 envois par heure, pour l'envoi comme pour Réessayer ; il est perdu au redémarrage. L'ancre ne survit pas à la sortie de `queued` sans prise : le balayage du démarrage et `fail_queued` remettent `submitted_at` à nul.

### 7.3 Lien et tâche

| Route | Rôle |
|---|---|
| `GET /api/chats/messages/{nx-chatmsg-n}` | place du message (`thread`, `thread_cursor`), sans corps, pour « Née de » ; pour un message sortant, aussi `state`, `state_code` et ses gestes possibles, **quel que soit l'état** (le sondage du fil s'en sert, §9) |
| `POST /api/chats/messages/{nx-chatmsg-n}/tasks` | comme la route du lot 1 (quatre champs exactement, rien du message recopié, C12) ; `origin_message_ref = nx-chatmsg-<n>` |

### 7.4 Tâche née d'un message natif

`conversations/to_task.py` reçoit une variante qui n'écrit que la référence (l'id de l'index reste nul). « Née de » (`TaskPaneOrigin.tsx`) reconnaît `nx-chatmsg-` et ouvre la discussion ; une discussion supprimée affiche la référence seule (404 « message introuvable »).

## 8. Protocole d'événements (L19)

- **Aucun message WebSocket pour le chat**, comme C10 : `/api/ws` est ouvert à tout acteur muni d'un ticket, agents compris, et un `chat_changed` dirait au moins qu'une discussion a bougé. L'interface relit par REST (§9).
- Aucun nouvel événement dans le journal (§5.3), aucun `kind` nouveau.
- EVENT-PROTOCOL §6 reçoit une phrase : le chat natif ne passe pas par le WebSocket ni par le journal.
- Écartés : un message mince réservé aux sockets humaines (`live.py` ne filtre pas par acteur aujourd'hui ; à faire si l'attente de 2 s gêne) ; relayer le flux de Hermes (§4.6).

## 9. Interface (L20)

- Dans la vue **Conversations**, une bascule en tête de la colonne de gauche : **« Discussions »** (le chat natif) et **« Sessions lues »** (l'index du lot 1). Deux listes, deux paginations ; pas de liste fusionnée (deux curseurs à entrelacer, et deux natures : vérité contre cache daté).
- Bouton « Nouvelle discussion avec Helios » (désactivé, avec la raison, quand le canal est éteint ou indisponible). Fil, puis zone de saisie en bas ; Entrée envoie, Maj+Entrée va à la ligne ; le bouton est désactivé pendant la requête et tant qu'un message est en cours (`reply_pending`).
- États affichés en clair sous le message de Loïc : « En file », « Envoyé à Helios », « Helios répond… », « Répondu », « Non envoyé : passerelle arrêtée » + **Réessayer**, « Issue inconnue » + **Relire** / **Arrêter** / **Abandonner**, « Tour perdu » + **Clore** / **Abandonner**, « Arrêté », « Abandonné ». Tant qu'un message est « Issue inconnue » ou « Tour perdu », la saisie est désactivée et dit pourquoi (`turn_unsettled`). Pendant « Helios répond… », bouton **Arrêter**.
- Données qui changent (checklist §6) : le fil ouvert se relit par `after=` toutes les **2 s** tant qu'un message est `queued`, `submitting` ou `admitted`, puis toutes les 30 s ; `after=` ne rend que les messages nouveaux, donc chaque passe relit aussi l'**état** du dernier message sortant affiché qui n'est pas final (`queued`, `submitting`, `admitted`, `unknown`, et celui qui vient d'en sortir) par `GET /api/chats/messages/{ref}` (§7.3) : un `queued` passé `failed` sans nouveau message affiche **Réessayer** ; la liste toutes les `poll_seconds` quand la vue est visible ; sélection et défilement gardés ; un message qui change d'état est remplacé à sa place. Une saisie refusée par `chat_capacity` le dit (« Helios traite déjà quatre discussions ; réessayez dans un instant »).
- La confirmation de masquage (§3.4) est un dialogue qui affiche **le texte masqué complet** qui partira, et renvoie son empreinte avec la confirmation ; « Supprimer la discussion » aussi (irréversible, dit que les sauvegardes existantes la gardent jusqu'à leur rotation).
- La recherche interroge les deux routes et affiche deux groupes, « Discussions » puis « Sessions lues » (les scores bm25 de deux index ne se comparent pas).
- Texte en clair, jamais `dangerouslySetInnerHTML` ; libellés en français ; l'état du canal s'affiche dans le panneau des sources.
- Fichiers : `web/src/conversations/chats/` (`ChatList.tsx`, `ChatThread.tsx`, `ChatComposer.tsx`, `ChatMessageState.tsx`, `chatsApi.ts`, `chatStates.ts`, `useChatThread.ts`) ; `ConversationsView.tsx` (184 lignes) ne reçoit que la bascule.
- Écartés : une vue « Chat » à part (VIEWS §3 veut une liste unique des conversations, à qui je réponds) ; afficher les réponses en flux (§4.6).

## 10. Tests à écrire d'abord

Aucun vrai Hermes en CI : sans `NEXUS_HERMES_BIN`, rien n'est enregistré, et la suite (hook de pre-commit compris) ne l'atteint jamais. Les tests montent :

- un **faux `hermes`** (script Python lancé par un `.cmd` sous Windows, comme les faux Codex et Hermes existants) qui imprime une sortie d'`attach` scénarisée (succès, codes 3 à 7, JSON illisible, URL non locale, `code_sha` différent, délai dépassé) et enregistre son argv ;
- une **fausse passerelle** : un serveur `websockets` sur `127.0.0.1`, port éphémère, qui exige le sous-protocole et le ticket, enregistre chaque trame et l'en-tête `Origin`, et joue des scénarios (`runtime.describe`, `session.create`, `prompt.submit` avec reçu, perte de réponse, déduplication par `submission_id`, `prompt.receipt` `queued → started → terminal|unknown`, `session.transcript` paginé, questions du serveur `sudo`/`secret`/`approval`).

Les secrets et tickets de test sont construits à l'exécution (`"ghp_" + "A" * 36`, ticket aléatoire). Convention plate : `tests/test_chats_*.py`.

Cas limites, à écrire avant le code (dans cet ordre de priorité) :

1. **Liste blanche** : sur tous les scénarios, l'ensemble des méthodes envoyées est inclus dans celle du §4.4 ; `client.capabilities` n'est jamais envoyé ; une question `sudo`, `secret`, `vault.*` ou `approval` reçoit `-32601`, jamais un `result`.
2. **Ticket** : le ticket semé n'apparaît ni dans `nexus.db` (lecture de toutes les tables, octets du fichier), ni dans les journaux (`caplog`), ni dans une réponse de l'API, ni dans un message d'exception ; aucun en-tête `Origin` ; URL non locale refusée sans connexion ; argv d'`attach` sans `--start` ni `--recover`.
3. **Idempotence** : deux `POST` du même `client_key` → un message ; deux `POST` concurrents dans une discussion → un 202 et un 409 `reply_pending` (index partiel, deux sessions SQLAlchemy) ; réponse perdue → une seule nouvelle demande sous le même `submission_id`, la fausse passerelle compte une admission ; perdue deux fois → `unknown`, aucune troisième trame.
4. **Pas d'envoi tardif** : passerelle absente → trois essais en 60 s (horloge simulée), puis `failed` **depuis `submitting`** (transition admise par `states.py` pour les seuls codes d'avant la trame : `attach`, connexion, `runtime.describe`, `gateway_session_id`, lecture de départ, plus `gateway_refused` pour les seuls codes de la liste fermée du §4.5 point 8 ; `chat_capacity` seulement depuis `queued`) ; `states.py` refuse `submitting → failed` avec un code d'après la trame hors de cette liste (`submit_lost`, `restart_in_flight`, tout autre refus) ; la passerelle revenue ensuite ne reçoit rien.
4 bis. **Capacité** : quatre tours attachés, un cinquième `POST` dans une autre discussion → 409 `chat_capacity`, rien n'est écrit ; deux `POST` concurrents qui passent tous deux le compte de la route → le travailleur n'ouvre jamais une cinquième connexion d'attente (la fausse passerelle compte au plus 4 connexions) : le message en trop part si une attente se termine dans les 60 s, sinon `failed` `chat_capacity` ; Relire sur un `unknown` dont le reçu dit `started`, quatre tours déjà attachés → 409 `chat_capacity`, le message reste `unknown` ; aucune attente ne se fait détachée faute de connexion.
5. **Redémarrage** : `queued` → `failed`, `submitting` → `unknown` (le curseur de départ, validé avant la trame, est relu), `admitted` → relecture reprise sans nouveau `prompt.submit`.
6. **Relecture** : lignes `assistant` gardées, outils, `display_kind` et lignes vides sautés ; relue deux fois, chaque ligne écrite une fois (`hermes_row_id`) ; réponse au-delà de 16 000 caractères coupée, `truncated` ; secret semé dans la réponse masqué avant le stockage et dans la FTS.
6 bis. **Tour non fini** : reçu `started` alors que des lignes `assistant` suivent déjà la ligne du message (avant un appel d'outil) → le message reste `admitted` (ou `unknown`), jamais `answered` ; le reçu `terminal` suivant range toutes les lignes du tour.
6 ter. **Attribution** : une ligne `user` du TUI au **même texte**, après le curseur de départ, avant ou après celle de Nexus, sans preuve par id → `unknown` `foreign_rows`, aucune ligne rangée ; avec `user_row_id` mais une ligne `user` étrangère écrite pendant le tour (la réponse de Nexus arrive après elle) → `foreign_rows`, rien n'est rangé, jamais `answered` sans sa réponse, sauf si les lignes `assistant` portent l'id de l'admission (relevé) ; sans ligne `user` étrangère après le curseur, la réponse est rangée.
6 quater. **Curseur de départ** : reçu perdu, Relire avec un reçu `started` → `admitted`, `transcript_cursor` inchangé ; puis reçu `terminal` → la relecture repart du **même** curseur et range toute la réponse ; aucune relecture ne déplace le curseur, seul le `prompt.submit` suivant le fait. Après un message `abandoned`, `lost` ou `cancelled`, le message suivant prend un curseur de départ lu juste avant sa trame : les lignes de l'ancien tour ne le font pas passer `foreign_rows`.
7. **Masquage sortant** : un texte de 8 000 caractères ou moins que le masquage allonge au-delà de 8 000 (un motif court répété) → 422 `text_too_long` **avant** toute demande de confirmation, rien n'est écrit ; un secret dans le texte → 409 `redaction_confirm_required` sans écriture, qui porte le texte masqué complet et son empreinte SHA-256, `no-store` ; `redact` rend la même chaîne pour le même texte (déterministe) ; avec `confirm_redacted_sha256` égal, le texte stocké **et** la trame `prompt.submit` portent exactement le texte montré ; texte modifié ou empreinte différente → nouveau 409, rien n'est écrit.
8. **Tour perdu et issue inconnue** : reçu `unknown` → `turn_lost`, envoi suivant 409 `turn_unsettled`, `resolve-lost` relit le reçu puis envoie l'`admission_id` et la génération lue, message `lost`, discussion libérée. De même `reply_timeout`, `submit_lost` et `restart_in_flight` tiennent la discussion jusqu'à Relire (qui conclut), Arrêter ou Abandonner ; `readback` sans `admission_id` n'envoie jamais `prompt.submit` (la fausse passerelle en compte zéro), ne passe jamais `admitted` ni `answered` sans avoir retrouvé l'admission par une lecture, et sinon reste `unknown` sans rien ranger ; le premier message d'une session neuve se relit depuis un curseur nul.
8 bis. **Tour suspendu** : la fausse passerelle pose une question `approval` pendant une coupure (Nexus détaché) ; aucun `result` n'est jamais envoyé, le message finit `reply_timeout`, Arrêter envoie `session.interrupt`.
8 ter. **Fins de tour** : Relire sur un `unknown` avec `admission_id`, reçu `terminal` en échec → `failed_after_submit`. Refus JSON-RPC de `prompt.submit` d'un code de la liste fermée « avant admission » → `failed` `gateway_refused`, Réessayer admis ; `admission_conflict` ou code hors liste → `unknown` `gateway_refused`, Réessayer refusé (409 `wrong_state`).
8 quater. **Gestes concurrents** : Abandonner pendant une relecture en vol (Relire ou travailleur) dont le reçu est `terminal` → l'écriture finale constate l'état changé et n'écrit rien : aucune ligne de Helios rangée, le message reste `abandoned` ; inversement, une relecture validée avant le geste fait répondre au geste l'état courant.
9. **Permissions** : toutes les routes `/api/chats…` et `/api/chat-channels`, avec chaque agent, rendent 403 avant 422 et 404 pour un corps bien formé ; un corps JSON mal formé rend 422 `json_invalid` avant le 403 (FastAPI décode le corps avant les dépendances, constat de la PR 7 du lot 1), sans écho ; `no-store` sur chaque réponse réussie ; `/api/chats/search` n'est pas lue comme une référence.
10. **Données** (la PR 1 couvre la montée, la descente, l'écart de métadonnées, la sauvegarde et la cascade vers la FTS — `MATCH` vide, `integrity-check` vert ; l'**effacement réel des octets** d'une discussion supprimée — marqueur absent du fichier, `rebuild` de `chat_fts` et point de contrôle sous `secure_delete` — revient à la PR 2 avec `DELETE /api/chats`, car la commande `'delete'` de FTS5 laisse des segments jusqu'au `rebuild`) : `0012` monte et descend ; écart de métadonnées vide dans les sept tests de migration ; suppression d'une discussion → messages et FTS vides (`secure_delete` déjà en place) ; une sauvegarde garde les discussions et reste vidée de l'index du lot 1 ; une tâche née de `nx-chatmsg-<n>` garde sa référence, « Née de » rend 404 une fois la discussion supprimée.
11. **Canal éteint** : sans `NEXUS_CHAT_HERMES_GATEWAY`, aucun processus lancé (compteur du faux `hermes` à zéro) et `POST /api/chats` rend 409 `channel_disabled`.
12. **PR 6** : `telegram` admis seulement en `dm` ; `tui` refusé au démarrage dans `NEXUS_CONV_HERMES_SOURCES` ; un id `telegram` signalé par `redact` est sauté (P7).
13. **Interface** (Vitest et Playwright sur la fausse passerelle) : envoi, « Helios répond… », réponse affichée sans recharger ; double clic → une requête ; chaque état et son geste ; un message affiché qui passe `queued → failed` **sans nouveau message** affiche « Non envoyé » et **Réessayer** au sondage suivant ; bascule Discussions / Sessions lues sans perdre la sélection ; recherche en deux groupes ; confirmation de masquage qui affiche le texte masqué complet et renvoie son empreinte.
14. **Découpage** : dès la PR 3, `POST …/abandon` libère une discussion `unknown` sans aucune trame vers la passerelle.
15. **Relevé §4.9, point 8** (preuve réelle, pas en CI) : la commande soumise à approbation n'a laissé aucun effet (fichier témoin absent) ; sinon, ou si le point n'est pas établi, la condition d'arrêt §14.6 s'applique.

## 11. Découpage en PR (L21)

Chaque PR part de `master` à jour, sur sa branche, et ne dépend d'aucune PR ouverte : elles se fusionnent dans l'ordre, la suivante partant du `master` qui contient la précédente (pas de PR empilée, règle de Loïc du 2026-10-17). Chacune garde ses fichiers sous 400 lignes (600 pour un test).

| PR | Branche | Contenu | `architect` avant `implementer` | Docs mises à jour |
|---|---|---|---|---|
| 0 | `docs/<n>-conversations-lot2` | ce cadrage, l'issue, ADR-027 « Conversations, lot 2 » (L1 à L22) | — | DECISIONS, ROADMAP (statut) |
| 1 | `feat/<n>-chat-modele` | migration `0012_chats`, modèles `nexus/chats/models.py`, `nexus/fts_tables.py` et les sept tests de migration, règle `nx-chatmsg-` de `refs.py`, `chats/settings.py` (canal éteint par défaut), test de sauvegarde | **oui** (migration, invariant « un message en cours ») | DATA-MODEL §2.7, §2.8, §6 |
| 2 | `feat/<n>-chat-api` | routes du §7.1 et §7.3 (sans les gestes du §7.2), `check_chats`, confirmation de masquage, `client_key`, débit, tâche née d'un message natif ; le travailleur n'existe pas encore : un message reste `queued` (et passe `failed` `restart_not_sent` au redémarrage) | **oui** (permissions, concurrence de l'envoi) | SECURITY §2, §3 |
| 3 | `feat/<n>-chat-passerelle-hermes` | relevé du §4.9 (formes seulement, points 1 et 2 avant le code, points 3 à 6 à la preuve réelle), `chats/gateway_cli.py`, `chats/gateway_client.py` (liste blanche), `chats/sender.py` (machine d'état, retentatives, relecture), `chats/loop.py` dans le lifespan, état du canal, fausse passerelle, route **Abandonner** du §7.2 (côté Nexus seulement, aucune méthode de Hermes) pour qu'un `unknown` ait une sortie dès que le travailleur existe ; preuve réelle : un message à Helios depuis Nexus, déclenchée par le fil principal | **oui** (ticket, concurrence, processus externe) | INTEGRATIONS §3, ARCHITECTURE §3.2 |
| 4 | `feat/<n>-chat-gestes` | routes du §7.2 (Réessayer, Relire, Arrêter, Clore le tour perdu ; Abandonner est déjà livré en PR 3), côté serveur | **oui** (concurrence avec le travailleur) | INTEGRATIONS §3 |
| 5 | `feat/<n>-chat-vue` | bascule, liste, fil, saisie, états et leurs gestes, recherche en deux groupes, « Née de », e2e Playwright sur la fausse passerelle | non | VIEWS §3 |
| 6 | `feat/<n>-hermes-telegram-lecture` | relevé des ids `telegram` (comptes seulement), dédoublonnage par `message_uid` et suivi des trous testés (dettes P2, P3 et P6 du lot 1), `telegram` admis dans `NEXUS_CONV_HERMES_SOURCES` (`dm`), test « `tui` jamais admis » | **oui** (base vivante d'un autre outil, périmètre de données) | INTEGRATIONS §3, SECURITY §2 |

La PR 6 ne dépend que du lot 1 : elle peut passer avant la PR 1 si le relevé est prêt. La PR 2 sans la PR 3 laisse un canal sans travailleur : le canal reste éteint par défaut (`NEXUS_CHAT_HERMES_GATEWAY` absent), donc rien n'est visible tant que la PR 3 n'est pas fusionnée. Entre les PR 3 et 4, un `unknown` ne sort que par Abandonner (un `turn_lost` abandonné laisse la session suspendue chez Hermes) : le canal reste éteint chez Loïc hors de la preuve réelle jusqu'à la fusion de la PR 4.

## 12. Choix pris sous la délégation (confirmés par le fil principal le 2026-12-07)

Chacun est **choisi par l'agent sous la délégation totale de Loïc du 2026-11-25 (ADR-024)**, rédigé par un subagent, **confirmé par le fil principal le 2026-12-07** (ADR-027).

- **L1** : chat natif = tables à lui, vérité dans `nexus.db`, un canal par discussion (§3.1). Raison : l'index du lot 1 est un cache purgeable ; mélanger les deux exposerait de la vérité aux purges.
- **L2** : Helios seul répond, par la passerelle ; ni runs, ni Claude Code, ni Codex, ni Mnēma ou Aether (§3.2, §2). Raison : périmètre minimal, aucun nouveau chemin d'exécution.
- **L3** : ce qui est stocké est ce qui est envoyé, masqué, avec confirmation quand le masquage change le texte : le dialogue montre le texte masqué complet et la confirmation porte son empreinte SHA-256, recalculée par le serveur (§3.4). Raison : Nexus ne transmet jamais un secret.
- **L4** : pas de purge automatique ; suppression par Loïc ; sauvegardes gardées (§3.5). Raison : c'est de la vérité ; l'effacement automatique serait irréversible.
- **L5** : WebSocket de la passerelle avec ticket d'`attach`, pas le serveur d'API ni `hermes send` (§4.1). Raison : aucun secret durable dans Nexus, aucune configuration de Hermes à changer.
- **L6** : canal éteint par défaut (`NEXUS_CHAT_HERMES_GATEWAY`), `NEXUS_HERMES_BIN` exigé (§4.2). Raison : rien ne parle à Hermes sans un réglage que Loïc voit.
- **L7** : jamais `--start` ni `--recover` ; URL locale seulement ; pas d'`Origin` ; passerelle plus vieille que la CLI refusée ; profil `default` seul tant que le relevé ne dit pas lire le profil (§4.3). Raison : Nexus ne démarre ni ne redémarre un service de Loïc.
- **L8** : liste blanche de neuf méthodes ; `client.capabilities` jamais envoyé ; `-32601` à toute question du serveur (§4.4). Raison : le ticket a une pleine autorisation interactive ; Nexus n'en utilise qu'une tranche.
- **L9** : approbations de Hermes non relayées dans ce lot (§2, §5.1). Raison : répondre à une approbation de commande depuis Nexus est un nouveau pouvoir ; il passera par ADR-019.
- **L10** : pas de flux mot à mot ; relecture par `prompt.receipt` et `session.transcript` ; interface qui relit toutes les 2 s pendant l'attente (§4.6, §9). Raison : le WebSocket de Nexus ne porte que des références.
- **L11** : machine d'état, un message en cours par discussion (en base), aucune retentative automatique après envoi sauf la demande unique sous le même `submission_id` si sa déduplication est relevée (le geste Réessayer de Loïc reste permis après un refus de la liste fermée du §4.5 point 8, absence d'admission prouvée), retentatives avant envoi bornées à 60 s, 30 envois par heure, au plus 4 tours attachés ; `answered` seulement sur un reçu `terminal`, attribution d'une ligne par un id ou par un texte sans ambiguïté, pas de reprise sans `admission_id` retrouvé par une lecture (§4.5, §4.6, §4.8). Raison : un tour coûte un appel de modèle, et un envoi tardif surprendrait.
- **L12** : Arrêter, Clore le tour perdu et Abandonner sont des gestes de Loïc ; un message `unknown` tient la discussion jusqu'à l'un d'eux ou une relecture qui conclut (§4.5, §4.7). Raison : rien ne se décide seul chez Hermes, et un tour peut encore tourner.
- **Plan de la PR 4** (H1 à H16, choisis par l'agent sous la même délégation, 2026-12-09) : `docs/superpowers/plans/2026-12-09-conversations-lot2-pr4.md`. Livré par 4a : H2 (Réessayer, ancre `submitted_at`, dernier sortant, débit avec registre) et H4 (gardes de code de `unknown`) ; 4b : Relire ; 4c : Arrêter (H12) et Clore (H13) : la PR 4 est livrée côté serveur, la vue est la PR 5.
- **L13** : toutes les routes du chat réservées aux humains (§5.2). Raison : messages privés de Loïc, et pas d'agent qui écrive par Nexus.
- **L14** : la lecture de la passerelle côté Telegram passe par le lecteur du lot 1 élargi à `telegram` `dm`, sur réglage, après relevé ; `tui` jamais admis (§4.10). Raison : un seul lecteur de `state.db`, déjà éprouvé.
- **L15** : le go d'un envoi à un tiers est le clic de Loïc sur le texte exact, au moment de l'envoi ; pas d'approbation qui déclenche un envoi ; règles fixées dès ce lot, canal au lot 3 (§5.1). Raison : « valider ne déclenche rien » reste vrai.
- **L16** : limite assumée : Nexus ne filtre pas les outils de Helios pendant un tour (§5.1). Raison : brider les outils rendrait Helios inutile ; la limite est celle de Telegram aujourd'hui.
- **L17** : le message sortant est la trace ; rien dans le journal d'événements (§5.3). Raison : le journal est lisible par les agents.
- **L18** : migration `0012_chats`, `channel` sans CHECK, `tasks` inchangée (§6). Raison : une table de vérité ne se reconstruit pas pour ajouter un canal ; la référence stable suffit.
- **L19** : aucun message WebSocket pour le chat (§8). Raison : C10.
- **L20** : bascule Discussions / Sessions lues dans la vue Conversations ; recherche en deux groupes (§9). Raison : deux natures de données, deux paginations.
- **L21** : sept PR, `architect` pour 1, 2, 3, 4 et 6 ; Abandonner livré avec le travailleur (PR 3), les autres gestes (PR 4) avant la vue (PR 5), pour qu'un tour perdu ait une sortie dès que le travailleur existe (§11).
- **L22** : preuve réelle de la PR 3 déclenchée par le fil principal (deux tours de Helios au plus : une question sans outil, puis la commande soumise à approbation du §4.9, point 8). Raison : ADR-023 D8 (aucune CI ne lance de modèle) et la carte blanche de fin de projet (runs réels faits par l'agent) ; deux tours au plus, sur le modèle déjà configuré pour Helios, et la garantie de L16 n'est pas tenue pour acquise sans preuve (§14.6).

### Plan de la PR 1 (2026-12-07)

Précisions du plan `docs/superpowers/plans/2026-12-07-conversations-lot2-pr1.md`, **choisies par l'agent sous la délégation totale de Loïc du 2026-11-25** (ADR-024), confirmées par le fil principal le 2026-12-07 :

- **M1** : `nexus/fts_tables.py`, pur, porte `shadow_set`, les dix noms et `include_object` ; une seule définition du filtre.
- **M2** : seuls `migration_support.py`, `env.py`, `test_conversations_models.py` et deux lignes de `test_conversations_migration.py` changent pour le filtre.
- **M3** : `last_message_at` non nul, posé à `created_at`.
- **M4** : CHECK de forme par direction ; longueurs de `client_key` (8 à 64) et `admission_id` (1 à 128) ; motifs au code.
- **M5** : pas de CHECK sur les listes et formes qui grandiront.
- **M6** : corps immuable, tenu par un déclencheur ; pas d'`AFTER UPDATE`.
- **M7** : `author` du sortant = l'acteur du jeton ; pas de `created_by` sur le message.
- **M8** : `at` et `created_at` non nuls, rôles distincts.
- **M9** : index `ix_chat_messages_thread_id_at` et `ix_chat_messages_in_reply_to` ; trois uniques.
- **M10** : `uq_chat_messages_one_pending` construit depuis `PENDING`, comparé par un test.
- **M11** : `chat_message_ref`, `parse_chat_message_ref` ; `is_message_ref` admet `nx-chatmsg-`.
- **M12** : `chats/settings.py` autonome ; `NEXUS_CHAT_HERMES_GATEWAY` (0 ou 1, sinon refus de démarrer) et `NEXUS_CHAT_REPLY_MAX_MINUTES` (1 à 240, 30 par défaut).
- **M13** : canal allumé = interrupteur **et** `NEXUS_HERMES_BIN` ; l'interrupteur seul laisse le canal éteint sans refuser le démarrage.
- **M14** : descente destructive, comme `0008`.

### Plan de la PR 2 (2026-12-07)

Précisions du plan `docs/superpowers/plans/2026-12-07-conversations-lot2-pr2.md`, **choisies par l'agent sous la délégation totale de Loïc du 2026-11-25** (ADR-024), confirmées par le fil principal le 2026-12-08 :

- **N1** : deux routeurs (lecture, écriture) aux mêmes dépendances ; modules `http`, `schemas`, `compose`, `states`, `queries`, `store`.
- **N2** : `permissions.check_chats`, 403 `human_only` en dépendance de routeur.
- **N3** : ordre canonique des refus de l'envoi (§7.1).
- **N4** : texte jamais retaillé ; contrôles refusés ; 8 000 points de code avant et après masquage ; secret seul = `text_empty` ; empreinte SHA-256 jamais journalisée.
- **N5** : `client_key` refusée (422) si le masquage la change ; UUID avec tirets côté interface.
- **N6** : rejeu avant tout refus d'état.
- **N7** : toute empreinte fournie doit être juste.
- **N8** : refus d'état avant la confirmation, refaits sous le verrou.
- **N9** : « écrire d'abord, compter ensuite » ; relecture après une `IntegrityError`.
- **N10** : ce qui compte dans les 30 envois par heure, et `Retry-After`.
- **N11** : `profile_changed` comparé, jamais écrit par la route.
- **N12** : canal lu à chaque requête ; lectures, suppression et tâche marchent canal éteint.
- **N13** : table des gestes, rien de servi avant leurs routes ; `current_outgoing`.
- **N14** : `chat-channels` sans `attach`.
- **N15** : `POST /api/chats` sans clé d'idempotence ; titre masqué, jamais envoyé.
- **N16** : pagination du lot 1 extraite (`ordered_page`) et partagée.
- **N17** : recherche propre à `chat_fts`, règles de `q` du lot 1.
- **N18** : suppression en une transaction avec `rebuild`, point de contrôle confié à la boucle s'il est occupé.
- **N19** : tâche née d'un message natif, message relu après l'écriture de la tâche.
- **N20** : balayage `queued` → `failed` `restart_not_sent` au démarrage.
- **N21** : 503 `index_busy` / 500 `index_error` à mots fixes.
- **N22** : `source = nexus.db`, colonnes de Hermes et clé jamais servies.
- **N23** : journaux sans texte, titre, empreinte ni clé.
- **N24** : paramètres de chemin `{chat_ref}` et `{chat_msg_ref}`.
- **N25** : ni WebSocket ni journal d'événements.

Corrections du cadrage relevées par ce plan (son §9) : la capacité devient exacte à la route (N9) mais reste tenue par le travailleur en PR 3 ; canal allumé sans travailleur, quatre messages `queued` bloquent tout envoi jusqu'au redémarrage ; `hermes_profile` n'est écrit que par le travailleur (N11) ; `chat-channels` porte `source: "nexus.settings"` (N14) ; `redact` ne masque pas toujours `uuid4().hex` (environ 82 % des tirages), ce qui ne change pas la règle (une clé est refusée si et seulement si le masquage la change).

### Plan de la PR 3 (2026-12-08)

Précisions du plan `docs/superpowers/plans/2026-12-08-conversations-lot2-pr3.md`, **choisies par l'agent sous la délégation totale de Loïc du 2026-11-25** (ADR-024) ; les écarts de 3b à 3d s'y ajouteront :

- **G1** : quatre PR sans empilement (3a `attach` et état du canal, 3b client WebSocket, 3c tours, 3d travailleur et preuve réelle).
- **G2** : exécuteur propre d'`attach`, argv exact, environnement filtré, `spawn(hide_window=True)`, 20 s, 64 Kio, stderr jeté.
- **G3** : codes de sortie et lecture de la sortie, dans un ordre fixe.
- **G4** : URL locale `ws://<boucle locale>:<port>/api/ws`, rien d'autre ; refus sans connexion.
- **G5** : profil `default` seul (nom nu, ou chemin hors de `profiles/`).
- **G6** : ticket jamais gardé ; `GatewayError(code)` levée hors de tout `except`.
- **G7** : connexion WebSocket sans proxy ni `Origin`, journal `websockets` muet (3b).
- **G8** : JSON-RPC en liste blanche de neuf méthodes, questions du serveur → `-32601` (3b).
- **G9** : enveloppes et formes des réponses (3b).
- **G10** : codes fermés d'avant et d'après la trame, permanents et transitoires.
- **G11** : issue d'un reçu `terminal` en table fermée (3c, 3d).
- **G12** : état du canal par `attach`, au plus une fois par minute, un seul à la fois.
- **G13** : table des transitions pure (3c).
- **G14** : une transaction courte par changement d'état, ouverte par l'`UPDATE` gardé (3c).
- **G15** : attribution stricte des lignes du tour, sinon `foreign_rows` (3c).
- **G16** : messages entrants masqués, horodatés par Nexus (3c).
- **G17** : balayage `submitting → unknown` `restart_in_flight` au démarrage (3c).
- **G18** : aucune nouvelle demande après la trame ; liste des refus d'avant admission vide (3c, 3d).
- **G19** : route Abandonner (3c).
- **G20** : préparer en `queued`, prendre juste avant la trame (3d).
- **G21** : borne des 60 s ancrée sur `created_at`, revérifiée avant la prise (3d).
- **G22** : `session.create` perdu renvoyé sous le même `request_id` (3d).
- **G23** : curseur de départ lu jusqu'à une page vide (3d).
- **G24** : attente attachée, reçus toutes les 5 s, échéance persistante (3d).
- **G25** : `ChatWorker` dans le lifespan, un envoi à la fois, au plus 4 tours attachés (3d).
- **G26** : `admitted` canal éteint : reste `admitted` (3d).
- **G27** : journaux à références, comptes et codes fixes seulement.

## 13. Questions qui reviennent à Loïc

Rien ne bloque le lot 2 : il n'exige ni connexion, ni jeton, ni achat, ni configuration de Hermes. Restent à Loïc (ADR-024, « Ce qui reste à Loïc ») :

1. **Le canal du contact de tiers** (lot 3, critère de sortie « un rendez-vous réel pris depuis Nexus ») : WhatsApp par l'API officielle (numéro dédié, modèles approuvés par Meta, webhook entrant : achat et compte possibles) ou par le pont WhatsApp de la passerelle Hermes (`hermes whatsapp` ; Hermes propose aussi `hermes whatsapp-cloud`, l'API officielle). **Non vérifié** : que le pont soit une bibliothèque non officielle sur le numéro personnel (risque de bannissement, SECURITY §8) et qu'il soit déjà appairé chez Loïc (aucun fichier de configuration n'a été lu), ou le mail (Phase 4, OAuth Gmail). C'est un choix de compte et de risque : **il bloque la sortie de la Phase 3, pas ce lot**.
2. Si Loïc préfère que Nexus **démarre** la passerelle quand elle est arrêtée (`attach --start`), il le dit ; par défaut Nexus ne démarre rien (L7).

Le reste est tranché ci-dessus.

## 14. Conditions d'arrêt

1. **Relevé §4.9, point 4** : si la déduplication par `submission_id` ne tient pas d'une connexion à l'autre, la PR 3 garde « aucune nouvelle demande après envoi » (§4.5, point 5) et le note ; si elle ne tient pas même sur une connexion, toute perte après envoi donne `unknown`.
2. **Relevé §4.9, points 1 et 2** : si `attach` sans option ne rend pas de ticket utilisable par un client externe (refus, `ticket_unavailable` permanent) ou si `session.create` n'admet pas `tui`, on s'arrête avant la PR 3 : le choix L5 est rouvert (canal de contrôle, ou serveur d'API avec une clé, ce qui reviendrait à Loïc).
3. **Coût d'`attach`** : si une connexion (processus Python, environ 2 s mesurés pour `hermes kanban`) dépasse 10 s en médiane sur la machine de Loïc, on mesure et on tranche (canal de contrôle direct) avant la PR 4.
4. **PR 6** : ids `telegram` hors motif ou signalés par `redact`, ou doublons (P2) et inversions (P3) du lot 1 présents dans les sessions `telegram` `dm` sans dédoublonnage ni suivi des trous qui tiennent dans la PR → la PR s'arrête, notée dans l'issue ; aucune règle de masquage n'est assouplie pour eux.
5. **Version de Hermes** : le protocole est relevé sur v0.23.2 ; une montée de version qui change une méthode de la liste blanche fait passer le canal `incompatible` (`runtime.describe`), jamais un envoi à l'aveugle.
6. **Relevé §4.9, point 8** : si un outil soumis à approbation s'exécute après le retrait de son approbation, si la question n'est pas refusée, ou si le point ne peut pas être établi (aucune commande soumise à approbation dans la configuration de Hermes), le canal n'est pas activé chez Loïc hors de la preuve réelle et le choix L16 est rouvert avant la fusion de la PR 3 ; la garantie « rien n'est approuvé » du §5.1 n'est pas tenue pour acquise sans cette preuve.

**Au 2026-12-09 (PR 3d-iii)** : aucune de ces conditions n'est encore levée ou déclenchée, car le relevé réel n'a pas tourné (jeton `loic` et passerelle de Helios requis, §4.9). Le canal reste éteint par défaut, le travailleur ne fait rien canal éteint (D19), et la preuve reste à lancer avec un jeton de Loïc.

## 15. Fichiers et tailles (seuils de 400 et 600 lignes)

Nouveaux (serveur) : `server/src/nexus/chats/__init__.py`, `models.py`, `settings.py`, `api.py` (routes de lecture), `api_send.py` (envoi et gestes), `store.py` (écritures, machine d'état), `states.py` (fonction pure des transitions), `queries.py`, `gateway_cli.py` (`attach`), `gateway_client.py` (JSON-RPC, liste blanche), `sender.py`, `loop.py` ; `server/src/nexus/fts_tables.py` ; migration `server/src/nexus/migrations/versions/0012_chats.py`. Chacun visé sous 250 lignes.

Modifiés (taille actuelle) : `server/src/nexus/app.py` (276 : boucle du chat, routeurs), `server/src/nexus/config.py` (347 : un appel à `chats/settings.py` ; en PR 6, `telegram` dans `HERMES_SOURCES_ADMITTED`), `server/src/nexus/permissions.py` (99 : `check_chats`), `server/src/nexus/conversations/refs.py` (51), `server/src/nexus/conversations/to_task.py` (52), `server/src/nexus/conversations/models.py` (164 : le filtre part vers `fts_tables.py`), `server/src/nexus/migrations/env.py`, `server/pyproject.toml` (`websockets` en dépendance directe), `server/src/nexus/models.py` (import d'enregistrement des tables du chat), `server/tests/conftest.py` (fixture qui efface `NEXUS_CHAT_*`), `server/tests/migration_support.py` (le filtre vient de `fts_tables.py`), `test_conversations_models.py` et `test_conversations_migration.py` (tête `0012`, écart non filtré à dix noms).

Interface : nouveaux fichiers sous `web/src/conversations/chats/` (§9) ; modifiés `web/src/conversations/ConversationsView.tsx` (184), `web/src/conversations/ConversationSearch.tsx`, `web/src/conversations/SourcesPanel.tsx`, `web/src/tasks/TaskPaneOrigin.tsx` (25).

Tests : `server/tests/test_chats_*.py`, `server/tests/chats_support.py` (faux `hermes`, fausse passerelle), `web/src/conversations/chats/*.test.tsx`, un e2e Playwright.

Docs : `DECISIONS.md` (ADR-027), `docs/DATA-MODEL.md` §2.7, §2.8, §6 ; `docs/SECURITY.md` §2, §3, §4 ; `docs/INTEGRATIONS.md` §3 et la matrice ; `docs/ARCHITECTURE.md` §3.2 ; `docs/EVENT-PROTOCOL.md` §6 ; `docs/VIEWS.md` §3 ; `docs/ROADMAP.md` (statut).
