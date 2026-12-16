# Conversations, lot 2 — PR 5 : la vue du chat avec Helios — plan d'implémentation

**But :** donner à Loïc l'écran qui parle à `/api/chats…` (§9 du cadrage, L20). Le serveur est livré et fusionné (PR 1 à 4c : routes, canal, travailleur, cinq gestes). Cette PR est **web seulement** (`web/`), plus la documentation. Rien sous `server/`.

**Spec :** `docs/superpowers/specs/2026-12-06-conversations-lot2-design.md` §3.4 (masquage), §7 (API), §9 (interface), §10 (tests) ; ADR-027 dans `DECISIONS.md`. Formes lues dans le code, pas de mémoire : `server/src/nexus/chats/schemas.py`, `api.py`, `api_send.py`, `api_gestures.py`, `channel.py`, `states.py`, `store.py` (refus), `models.py` (états).

**Règles :** tests d'abord (vus rouges), 400 lignes par fichier source et 600 par fichier de test (`pnpm check:size`), texte d'interface en français, identifiants et commentaires en anglais, texte brut (jamais `dangerouslySetInnerHTML`), jeton dans `Authorization` seulement (`request()` de `web/src/api.ts`), aucune API propre au navigateur au-delà de ce que l'écran du lot 1 emploie (ADR-017).

## 1. Découpage : trois sous-PR (le total dépasse 1 500 lignes)

Estimation : 5a ≈ 800, 5b ≈ 1 100, 5c ≈ 900 lignes modifiées (tests compris), soit ≈ 2 800 : on coupe, sur le modèle de la PR 4. Chaque sous-PR part de `master` à jour après la fusion de la précédente (règle de Loïc du 2026-10-17 : pas de PR empilée) ; corps `Refs #230`.

| Sous-PR | Branche | Contenu |
|---|---|---|
| **5a** | `feat/230-chat-vue` | `chatsApi.ts` (types, liste, création, canal), `chatStates.ts` (états, gestes, verrou de saisie, état du canal), `chatQueries.ts`, état du canal dans le panneau des sources, la **bascule** « Discussions » / « Sessions lues », `ChatList.tsx`, « Nouvelle discussion avec Helios », route `#/conversations/nx-chat-N` ; la colonne de droite d'une discussion ouverte dit que le fil arrive avec la sous-PR suivante |
| **5b** | `feat/230-chat-fil` | `ApiError` porte le détail d'un 409 de masquage ; `ChatThread.tsx`, `useChatThread.ts` (lecture, `after=`, sondage 2 s puis 30 s, relecture de l'état du dernier sortant), `ChatComposer.tsx`, `ChatMessageState.tsx`, l'envoi (clé d'idempotence, `chat_capacity`, `chat_rate_limited`, `turn_unsettled`), le **dialogue de confirmation du masquage** |
| **5c** | `feat/230-chat-gestes` | les boutons des cinq gestes (Réessayer, Relire, Arrêter, Clore, Abandonner), « Supprimer la discussion » et son dialogue, la **recherche en deux groupes**, « Née de » (`nx-chatmsg-`) dans le panneau des tâches, e2e Playwright sur la fausse passerelle, ROADMAP et docs |

Chaque ligne du reste de ce plan dit à quelle sous-PR elle appartient.

## 2. Modèle de données côté web

Types calqués sur `schemas.py` (les champs absents du serveur ne sont pas inventés : jamais de `hermes_session_id`, `client_key`, `admission_id`).

- `ChatThread` : `id` (`nx-chat-N`), `channel`, `agent`, `title | null`, `created_by`, `created_at`, `last_message_at`, `message_count`, `source`, `measured_at`. `ChatPage` : `chats`, `next_cursor`. **(5a)**
- `ChatChannel` : `channel`, `agents`, `enabled`, `state` (`disabled`, `pending`, `ok`, `unavailable`, `outdated`, `incompatible`), `code | null`, `last_check_at | null`, `source`, `measured_at`. **(5a)**
- `ChatMessage` : `id` (`nx-chatmsg-N`), `thread`, `direction` (`out`, `in`), `author`, `at`, `body`, `redacted`, `truncated`, `state`, `state_code`, `in_reply_to`, `cursor`, `source`, `measured_at` ; `ChatMessagePage` (`thread`, `messages`, `more_before`, `more_after`). **(5b)**
- `ChatDetail` (`GET /api/chats/{ref}`) : un `ChatThread` plus `current_outgoing` (`message`, `state`, `state_code` | null) et `pending_actions`. `ChatPlace` (`GET /api/chats/messages/{ref}`) : `message`, `thread`, `thread_cursor`, `direction`, `state`, `state_code`, `actions`. **(5b)**
- Refus : `ApiError.code` porte le code fixe du serveur. Le 409 `redaction_confirm_required` est le seul à porter un texte (`redacted_text`, `redacted_sha256`) : `request()` ne garde aujourd'hui que `code` et `message`, donc `ApiError` reçoit un champ `detail` optionnel (objet reçu, jamais affiché tel quel). **(5b)**

Les requêtes vivent sous la clé `['conversations', 'chats', …]` : le verrou ou un jeton oublié qui retire `conversationsKey` retire aussi tous les corps de discussion (même règle que le lot 1, O6).

## 3. Machine d'états : chaque état × chaque geste

`chatStates.ts` est une table pure, testée seule. **L'interface ne calcule jamais quels gestes sont permis** : elle affiche ceux que le serveur rend (`actions` d'un message, `pending_actions` d'une discussion), dans l'ordre fixe `retry, readback, stop, resolve_lost, abandon`. Un geste inconnu d'une version future est ignoré (jamais un bouton au libellé brut).

| État serveur (`state` / `state_code`) | Libellé sous le message | Gestes (rendus par le serveur) | Saisie |
|---|---|---|---|
| `queued` | En file | — | désactivée (`reply_pending`) |
| `submitting` | Envoyé à Helios | — | désactivée |
| `admitted` | Helios répond… | **Arrêter** | désactivée |
| `answered` | Répondu | — | libre |
| `failed` | Non envoyé : passerelle arrêtée | **Réessayer** (dernier sortant seulement) | libre ; Réessayer ou nouvel envoi |
| `failed_after_submit` | Helios n'a pas pu répondre | — | libre |
| `unknown` + `reply_timeout` | Issue inconnue | **Relire**, **Arrêter**, **Abandonner** | désactivée, dit pourquoi (`turn_unsettled`) |
| `unknown` + `foreign_rows` | Issue inconnue | **Relire**, **Abandonner** | désactivée |
| `unknown` + `submit_lost`, `gateway_refused`, `restart_in_flight` | Issue inconnue | **Abandonner** | désactivée |
| `unknown` + `turn_lost` | Tour perdu | **Clore**, **Abandonner** | désactivée |
| `cancelled` | Arrêté | — | libre |
| `lost` | Tour clos | — | libre |
| `abandoned` | Abandonné | — | libre |
| `received` (entrant) | aucun libellé | — | — |

Choix de l'agent sous la délégation de Loïc (à noter dans la PR) : les libellés `failed_after_submit` (« Helios n'a pas pu répondre ») et `lost` (« Tour clos ») ne sont pas dans le §9, qui ne nomme que les états de gestes ; un état inconnu d'une version future s'affiche « État non reconnu par cette version de l'interface » (jamais son texte brut, comme `stateLabel` du lot 1).

Chaque geste : `POST /api/chats/messages/{ref}/<geste>` sans corps, idempotent côté serveur. Côté web : un seul envoi en vol par message et par geste (bouton désactivé pendant la requête **et** garde par référence, pour qu'un double clic dans le même rendu ne parte qu'une fois) ; après la réponse, le message est remplacé à sa place par l'état rendu, puis la relecture normale reprend. Refus attendus : 409 `wrong_state` (« ce geste n'est plus permis » : relecture de l'état), 409 `channel_disabled`, 409 `gesture_pending`, 409 `chat_capacity`, 409 `turn_not_started`, 409 `turn_not_lost`, 409 `retry_superseded`, 429 `chat_rate_limited` (avec le délai), 503 des codes de la passerelle : chacun dit sa cause en français, sans recopier de valeur reçue. **(5c)**

## 4. Données qui changent (checklist §6) : sondage et cas limites

- **Liste des discussions** : relue toutes les `poll_seconds` du serveur (bornées 10 à 300 s comme `pollMs` du lot 1) tant que la vue est visible (`refetchIntervalInBackground` désactivé) ; chaque page chargée est relue depuis son propre curseur, dédoublonnée par `id` ; la sélection (l'`href` courant) est gardée quand une discussion remonte en tête ; elle ne rétrécit pas. **(5a)**
- **Fil ouvert** : `after=` toutes les **2 s** tant qu'un message est `queued`, `submitting` ou `admitted`, puis toutes les **30 s** ; chaque passe relit aussi l'état du dernier sortant non final (`queued`, `submitting`, `admitted`, `unknown`, et celui qui vient d'en sortir) par `GET /api/chats/messages/{ref}`, car `after=` ne rend que des messages nouveaux : un `queued` passé `failed` sans nouveau message doit afficher **Réessayer**. Un message qui change d'état est remplacé **à sa place** ; le défilement n'est repris vers le bas que si Loïc y était ; une réponse qui arrive après un changement de discussion ou un verrou est ignorée (génération, comme `useThread`). **(5b)**
- **Envoi** : `client_key` = UUID **avec tirets** (une clé que le masquage change est refusée, `secret_in_client_key`) ; la clé est créée une fois par texte saisi et **gardée** tant que l'envoi n'a pas abouti, de sorte qu'un clic double, un rejeu après réponse perdue ou un clic de nouveau après une erreur réseau repartent avec la même clé (le serveur rend 200 avec le message déjà créé) ; le bouton est désactivé pendant la requête et une garde par référence empêche le second départ du même rendu. **(5b)**
- **`chat_capacity`** (409) : « Helios traite déjà quatre discussions ; réessayez dans un instant » (le serveur dit 4 : le nombre vient d'un libellé fixe de l'interface, pas du message reçu). **`chat_rate_limited`** (429) : « Trente envois par heure au plus » avec le délai du `Retry-After` quand `request()` le garde (sinon sans délai). **`reply_pending`**, **`turn_unsettled`**, **`channel_disabled`**, **`profile_changed`**, **`text_too_long`**, **`text_empty`**, **`text_invalid`** : chacun a son libellé fixe ; le texte saisi est **toujours gardé** dans la zone de saisie après un refus. **(5b)**
- **Canal éteint ou indisponible** : `GET /api/chat-channels`, relu toutes les 60 s (le serveur ne vérifie qu'une fois par minute) ; « Nouvelle discussion avec Helios » est désactivé avec la raison affichée à côté (pas seulement en infobulle) pour `disabled` et pour `unavailable`, `outdated`, `incompatible` ; `pending` ou `ok` l'autorisent ; tant que l'état du canal n'est pas lu, le bouton est désactivé et le dit. La raison par code : `channel_off`, `hermes_bin_missing`, `gateway_down`, `gateway_timeout`, `gateway_draining`, `gateway_inaccessible`, `gateway_profile`, `gateway_not_local`, `gateway_protocol`, `gateway_outdated`, `gateway_incompatible` ; un code inconnu donne une phrase générique, jamais le code brut dans une phrase (le code brut reste dans le détail technique, comme `codes` du lot 1). **(5a)** Le même état coupe la zone de saisie d'une discussion ouverte (409 `channel_disabled` à l'envoi). **(5b)**
- **`turn_unsettled`** : tant qu'un message est `unknown`, la zone de saisie est désactivée et dit pourquoi (« Le tour précédent a une issue inconnue : relis-le, arrête-le ou abandonne-le avant d'écrire ») ; le texte déjà tapé reste. **(5b)**
- **Masquage** (§3.4) : 409 `redaction_confirm_required` → dialogue qui affiche **le texte masqué complet** (texte brut, `white-space: pre-wrap`), l'explication (« Helios recevra exactement ce texte : chaque [REDACTED] remplace une valeur qui ressemble à un secret ») et deux boutons ; « Envoyer ce texte » renvoie la **même** requête avec `confirm_redacted_sha256` = l'empreinte reçue ; « Modifier » ferme et garde la saisie ; un second 409 (texte modifié entre-temps) rouvre le dialogue avec le nouveau texte ; le dialogue ne s'ouvre jamais sans texte masqué lisible ; le texte masqué n'est ni journalisé ni gardé au-delà du dialogue (état local, pas dans le cache des requêtes). **(5b)**
- **401** : `request()` verrouille déjà l'écran ; la vue ne montre aucun corps quand `locked` ou sans jeton ; les requêtes de chat sont retirées avec `conversationsKey` ; un envoi en vol ne pose rien après le verrou ; le texte saisi est gardé dans l'état du composant (comme les brouillons du lot 1). **(5a pour la liste, 5b pour le fil)**
- **Bascule et route** : l'ouverture de `#/conversations/nx-chat-N` force « Discussions » ; « Sessions lues » depuis une discussion ouverte revient à `#/conversations` ; la liste ouverte, la sélection et la saisie d'une discussion ne sont pas perdues en passant d'un mode à l'autre sans recharger (les requêtes restent dans le cache jusqu'à `gcTime`). **(5a)**
- **Création** : un double clic sur « Nouvelle discussion avec Helios » = **une** requête (la création n'est pas idempotente : jamais rejouée par TanStack, `retry: false`, comme `useCreateTaskFromMessage`) ; refusée en 409 `channel_disabled`, le message du serveur est affiché ; réussie, la liste est relue et la discussion s'ouvre. **(5a)**
- **Discussion supprimée** pendant qu'elle est ouverte : 404 « discussion introuvable » vide le fil sans nouvel essai (comme `isGone`). **(5b)**
- **Recherche** : deux routes interrogées à l'envoi (`/api/conversations/search` puis `/api/chats/search`), deux groupes « Discussions » puis « Sessions lues », jamais fusionnés (scores bm25 incomparables) ; l'échec d'un groupe ne cache pas l'autre. **(5c)**

## 5. Fichiers (seuils de 400 et 600 lignes)

Sous `web/src/conversations/chats/` : `chatsApi.ts`, `chatStates.ts`, `chatQueries.ts`, `ChatList.tsx`, `ChatsScreen.tsx` (colonne de gauche et volet de droite en mode « Discussions »), `ModeToggle.tsx`, `NewChat.tsx` **(5a)** ; `ChatThread.tsx`, `useChatThread.ts`, `ChatComposer.tsx`, `ChatMessageState.tsx`, `RedactionDialog.tsx` **(5b)** ; `ChatGestures.tsx`, `DeleteChatDialog.tsx`, `ChatSearchResults.tsx` **(5c)**. Le spec §9 liste `ChatList`, `ChatThread`, `ChatComposer`, `ChatMessageState`, `chatsApi`, `chatStates`, `useChatThread` ; les autres sont des découpages pour tenir les seuils.

`ConversationsView.tsx` (184 lignes) ne reçoit que la bascule : l'état du mode, trois lignes de branche vers `ChatsScreen`, et le canal passé au panneau des sources. Il reste très en dessous de 400 et n'est pas dans `file-size-baseline.json`. `SourcesPanel.tsx` reçoit une ligne de canal (propre composant, `channel` en prop facultative : le test existant sans fournisseur de requêtes continue de passer). `route.ts` reçoit `chat?: string` et `chatHash`.

## 6. Tests à écrire d'abord

**5a (cette sous-PR, vus rouges avant le code) :**

1. `route.test.ts` : `#/conversations/nx-chat-3` donne `chat: 'nx-chat-3'` ; `nx-chat-` sans chiffre, avec 13 chiffres, `nx-chat-3?x=1` sont ignorés ; `chatHash` aller-retour ; `isConversationsHash` l'accepte.
2. `chatStates.test.ts` : libellés des états (table du §3, y compris `unknown` selon son code, état inconnu) ; ordre et libellés des gestes, geste inconnu écarté ; verrou de saisie par état (`queued`, `submitting`, `admitted` : réponse attendue ; `unknown` : tour non réglé ; états finaux : libre) ; état du canal par état et par code (libellé, ton, création permise ou raison).
3. `ChatList.test.tsx` : ligne (titre ou « Discussion sans titre », Helios, âge, nombre de messages), discussion ouverte `aria-current`, liste vide, échec avec et sans liste déjà lue, « Discussions plus anciennes » (page suivante, doublon d'un id déjà vu écarté).
4. `ConversationsChats.test.tsx` (vue entière, `serve` du lot 1) : la bascule montre « Sessions lues » par défaut et n'appelle jamais `/api/chats` ; « Discussions » appelle `/api/chats` et plus `/api/conversations` ; l'ouverture directe de `#/conversations/nx-chat-1` ouvre le mode ; retour à « Sessions lues » depuis une discussion ; relecture périodique qui garde la sélection et la page ; bouton de création désactivé avec sa raison (canal éteint, binaire manquant, indisponible, obsolète, incompatible, état pas encore lu), actif sur `ok` et `pending` ; clic = `POST /api/chats` `{agent: 'helios'}` puis ouverture de la discussion ; **double clic = une requête** ; 409 `channel_disabled` affiché sans navigation ; verrou : aucun corps ni appel quand `locked`.
5. `SourcesPanel.test.tsx` : la ligne du canal (éteint, en ordre, indisponible avec sa raison) ; absente quand la prop manque.

**5b, 5c :** listés au §4 ; les cas à écrire d'abord de chaque sous-PR sont repris dans son corps de PR avant le code.

## 7. Vérifications avant de rendre la main (5a)

`pnpm --dir web test`, `pnpm --dir web lint`, `pnpm --dir web build`, `pnpm check:size` ; relecture de `git diff` (aucun jeton, aucun `console.log`, aucun fichier d'essai) ; passage par le hook husky, sans `--no-verify`. Pas de Playwright en 5a (aucun parcours serveur nouveau) : il arrive en 5c sur la fausse passerelle.

## 8. Questions ouvertes

- Faut-il un compteur « Discussions » / « Sessions lues » sur la bascule (nombre de discussions) ? Non en 5a : la liste est paginée, un compte exact exigerait une route.
- `GET /api/chats/{ref}` (détail) ne sert pas encore en 5a : il arrive avec le fil (5b).
