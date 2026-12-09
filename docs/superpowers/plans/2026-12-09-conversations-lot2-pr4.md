# Conversations, lot 2 — PR 4 : gestes du chat (Réessayer, Relire, Arrêter, Clore, Abandonner) — plan d'implémentation

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal :** donner une sortie à chaque message sortant qui n'est pas fini, côté serveur : **Réessayer** (`failed`), **Relire** (`unknown` avec une admission), **Arrêter** (`admitted`, `unknown` `reply_timeout`), **Clore le tour perdu** (`unknown` `turn_lost`), **Abandonner** (déjà livré, PR 3c) ; chaque geste est une route humaine, gardée par l'état en base, idempotente, sans jamais renvoyer un `prompt.submit` ; ceux qui parlent à Hermes passent par le travailleur du chat (mêmes verrous, même arrêt) et n'utilisent que des méthodes de la liste blanche (`prompt.receipt`, `session.transcript`, `session.resume`, `session.detach`, `session.interrupt`, `prompt.resolve_unknown`).

**Découpage (H1) :** trois PR, sans empilement, chacune depuis `master` à jour **après la fusion de la précédente** :

| PR | Branche | Contenu | Diff estimé |
|---|---|---|---|
| 4a | `feat/230-chat-reessayer` | table des transitions resserrée (H4), `turns.retry`, ancre de la borne d'un message réessayé dans le `Sender` (H2), route `retry`, `served(…, latest)` ; `AVAILABLE_ACTIONS = {abandon, retry}` | ≈ 1 100 |
| 4b | `feat/230-chat-relire` | enveloppes `interrupt` et `resolve_unknown` (H9), lecture des lignes d'un tour partagée avec l'attente (`chats/turn_read.py`), `ChatWorker.gesture` (H8), `turns.resume_wait`, `turns.recode`, échéance en mémoire d'une attente reprise, route `readback` ; `+ readback` | ≈ 1 500 |
| 4c | `feat/230-chat-arreter-clore` | routes `stop` et `resolve-lost` (H5, H6), docs ; `AVAILABLE_ACTIONS` = les cinq | ≈ 1 200 |

Chaque sous-PR n'ajoute à `AVAILABLE_ACTIONS` que les gestes dont elle livre la route : l'interface ne propose jamais un geste absent (N13). Coupe décidée d'avance si `git diff --stat origin/master...` dépasse 1 800 lignes : 4b → **4b-i** (enveloppes, `turn_read`, `ChatWorker.gesture` sans route, inertes) puis **4b-ii** (route `readback`).

**Architecture :** les routes des gestes vivent dans un nouveau `chats/api_gestures.py` (routeur d'écriture, mêmes dépendances : humains seuls, `no-store`) ; Abandonner reste dans `api_send.py`. Réessayer n'écrit qu'en base (comme Abandonner). Relire, Arrêter et Clore sont des routes `async` qui délèguent à `ChatWorker.gesture(message_id, kind)` : le geste tourne sur la boucle du travailleur, ses écritures passent par `Db` (fil, verrou, `Stopping`), son `attach` par `Attaching` (compté à l'arrêt), sa connexion est brève et hors des quatre emplacements d'attente, sauf quand Relire rend le message `admitted` : la connexion est alors remise à une attente, avec un emplacement.

**Tech Stack :** comme la PR 3 (Python 3.13, FastAPI, SQLAlchemy 2.1.1 en mode de transaction hérité, `websockets` 17.1, pytest sans pytest-asyncio). Aucun changement côté web (la vue est la PR 5). **Aucune migration** (H2, H7 : décision prise exprès pour l'éviter, voir §9).

**Spec :** `docs/superpowers/specs/2026-12-06-conversations-lot2-design.md` (§4.5 à §4.8, §7.2, §9, §10 cas 4 bis, 6 quater, 8, 8 bis, 8 ter, 8 quater, §11 ligne PR 4, §12 L11, L12), ADR-027 dans `DECISIONS.md`, plan de la PR 3 (`2026-12-08-conversations-lot2-pr3.md`, G1 à G27, §11 points 2, 3, 6, 14). **Pas de `CONTEXT.md`** à la racine (constaté le 2026-12-09) : les décisions viennent de `DECISIONS.md` (ADR-006, -012, -021, -023, -024, -027).

Légende :
- **[vérifié ici]** : lu le 2026-12-09 dans `F:\Projet\Nexus` (`master` à `f0e9f99`, PR 3d-iii fusionnée) ou, **en lecture seule du code**, dans Hermes Agent v0.23.2 installé (`tui_gateway/contracts/canonical.py`, `canonical_sessions.py`, `sessions.py`, `gateway/session_controls.py`, `gateway/session_authority.py`). Aucune commande `hermes` lancée, ni `state.db`, ni `.env`, ni fichier de jeton ouverts.
- **[contrat]** : lu dans le code de Hermes, à confirmer par une preuve réelle (§10) ; d'ici là l'option restrictive s'applique.
- **Décisions H1 à H16 (§3)** : **choisies par l'agent sous la délégation totale de Loïc du 2026-11-25** (ADR-024), option la plus sûre et la plus réversible ; rédigées par un subagent (`architect`), **à confirmer par le fil principal** avant `implementer` (ADR-024 réserve la délégation au fil principal).

---

## 0. Préalables

- [ ] Chaque sous-PR part de `master` à jour, après la fusion de la précédente (4a, puis 4b, puis 4c ; règle de Loïc du 2026-10-17 : pas de PR empilée). Corps : `Refs #230` (la PR 5, vue, et la PR 6, Telegram, suivent).
- [ ] Ce plan tient lieu de passe `architect` pour les trois (concurrence avec le travailleur, invariants de la machine d'état) ; le fil principal confirme H1 à H16 avant `implementer` sur 4a.
- [ ] Commits depuis le checkout principal (le hook husky ne tourne pas dans un worktree).
- [ ] Le canal reste **éteint chez Loïc** jusqu'à la fusion de 4c **et** la preuve réelle de la PR 3 (cadrage §4.9, toujours à faire au 2026-12-09 : jeton `loic` requis).

## 1. Constats (2026-12-09)

**Code de Nexus [vérifié ici]**

1. `transitions._TABLE` contient déjà les passages de la PR 4, mais avec des gardes de code qui ne tiennent pas ensemble : `unknown → cancelled` n'est admis que depuis `reply_timeout`, alors que `unknown → answered` et `→ failed_after_submit` le sont depuis **tout** code. Un Relire sur `foreign_rows` (seul autre code qui porte une admission) dont le reçu dit `terminal` `interrupted` lèverait donc `ValueError` dans `turns.settle` : une 500. H4 tranche.
2. `turns.settle(…, expected="unknown")` ne traite l'`IntegrityError` (ligne déjà rangée) que pour `expected == "admitted"` ; pour `unknown` il rend `None` sans rien écrire. `turn_rows.conclude` rend `Conclusion("unknown", "foreign_rows", …)` pour une attribution ambiguë : depuis `unknown`, c'est `unknown → unknown`, absent de la table (H4).
3. `Sender._left(created_at)` : la borne des 60 s part de `created_at` (G21). Un message `failed` puis réessayé garde son `created_at` : sans autre ancre, la borne serait déjà passée et le message échouerait aussitôt (`gateway_timeout` ou `chat_capacity`) sans essai (H2).
4. `Waiter._left` : échéance `admitted_at + NEXUS_CHAT_REPLY_MAX_MINUTES`, instant persistant. Un `unknown → admitted` par Relire garde l'ancien `admitted_at` : l'attente reprise finirait aussitôt `reply_timeout` (H7).
5. `ChatWorker._resume` reprend une attente pour **chaque** `admitted` sans attente au tick suivant. Si Relire écrit `unknown → admitted` avant d'avoir inscrit son attente, un tick intercalé ouvrirait une seconde attente sur le même message (H8).
6. `submitted_at` n'est écrit que par `turns.take` et n'est servi par aucune route ni lu par l'interface (`grep` : `models.py`, `turns.py`, migration `0012`). Un message `queued` a toujours `submitted_at` nul aujourd'hui.
7. Les codes `submit_lost`, `gateway_refused` et `restart_in_flight` ne naissent que de `submitting → unknown`, où `admission_id` est toujours nul (`turns.admit` est la seule écriture qui le pose) ; `reply_timeout`, `turn_lost` et `foreign_rows` ne naissent que d'`admitted → unknown`, avec l'`admission_id`. Le code dit donc à lui seul si une admission est en main.
8. `failed` n'est atteint que depuis `queued` (aucune trame) ou depuis `submitting` par `after_frame(…, "failed")`, appelé seulement quand `take` revient après la borne (la trame n'est pas partie) ou pour un refus de `PRE_ADMISSION_REFUSALS` (vide). **Aucun message `failed` n'a vu partir sa trame** : c'est l'invariant qui rend Réessayer sûr (H2).
9. `chat_worker` vaut `None` canal éteint (`app.py`, ligne 147) ; les routes existantes sont synchrones (`def`) avec `SessionDep`.
10. Tailles : `api_send.py` 184, `turns.py` 224, `transitions.py` 93, `states.py` 39, `waiter.py` 242, `sender.py` 279, `loop.py` 301, `gateway_shapes.py` 212, `app.py` 301 ; tests `test_chats_turns.py` 462, `test_chats_waiter.py` 473, `test_chats_worker_stop.py` 435. Aucun dans `file-size-baseline.json`.

**Contrats de Hermes v0.23.2 [contrat]**

11. `prompt.receipt` rend un `AdmissionStatus` : `status`, `outcome`, `execution_generation` (entier ou nul). `prompt.receipt` exige `admission_id` : aucune recherche par `submission_id` (déjà constat 9 de la PR 3).
12. `session.interrupt` canonique : `CanonicalControlParams` = `{session_id, execution_generation}` ; rend `CanonicalSessionHandle` (`execution_generation`, `execution_state` ∈ `idle|running|waiting|unknown|terminal`, …). Le propre `prompt.cancel` de Hermes (`gateway/session_controls.py::cancel`) fait exactement : lire le reçu ; s'il est `started`, `interrupt` avec **sa** `execution_generation` ; un refus `stale_generation` veut dire « le tour s'est déjà réglé ». La génération garde donc l'interruption au tour de cette admission.
13. `prompt.resolve_unknown` : paramètres **exactement** `{session_id, admission_id, execution_generation}` (Hermes refuse `invalid_params` sur toute autre clé) ; rend un `AdmissionStatus`. « Never requeues the lost input. » Mais (`session_authority.resolve_unknown`) un tour fini dont seule la réponse n'a pas été écrite est **réglé `completed` avec sa réponse** ; et Hermes règle lui-même un tour `unknown` quand le **dernier client** d'une session la quitte (`resolve_unknown_as_owner`, `session_viewer_close`) : après le `detach` de l'attente, Clore trouvera souvent un reçu déjà `terminal`.
14. `prompt.cancel` existe (« retire une admission en file ; interrompt celle qui a commencé ») mais **n'est pas dans la liste blanche** (L8, neuf méthodes) : ce plan ne l'ajoute pas (H5).

## 2. Ce que chaque sous-PR laisse derrière elle

- **Après 4a** : un `failed` se réessaie (dernier sortant de sa discussion seulement), avec une nouvelle borne de 60 s ; la table des transitions ne permet plus `unknown → admitted|answered|failed_after_submit` sans admission en main.
- **Après 4b** : un `unknown` `reply_timeout` ou `foreign_rows` se relit : réglé, recodé (`turn_lost`, `foreign_rows`) ou remis en attente ; les trois codes sans admission n'offrent plus que Abandonner.
- **Après 4c** : Arrêter et Clore marchent ; un `turn_lost` ne laisse plus la session suspendue chez Hermes ; le canal peut s'allumer chez Loïc après la preuve réelle.

## 3. Décisions H1 à H16

Toutes **choisies par l'agent sous la délégation totale de Loïc du 2026-11-25** (ADR-024), à confirmer par le fil principal ; reportées au cadrage (§12, « Plan de la PR 4 ») par la tâche de docs de 4a.

**Réessayer (4a)**

- **H1 — Découpage** en trois PR (tableau d'en-tête). Écarté : une PR (≈ 3 800 lignes) ; quatre (Arrêter et Clore partagent le chemin « reçu, puis geste, puis écriture finale »).
- **H2 — Réessayer** (`POST /api/chats/messages/{ref}/retry`, sans corps, réponse 200) :
  - **Sûreté.** Seul `failed → queued`, et constat 8 : un message `failed` n'a jamais vu partir sa trame. Le même message repart sous **le même** `submission_id` (`nexus-nx-chatmsg-<n>`, dérivé de l'id), donc même si l'invariant était un jour faux, Hermes déduplique sur la même connexion. Le `client_key` du message ne change pas (pas de nouvelle ligne) ; l'`admission_id` est nul et le reste : l'`UPDATE` gardé exige `admission_id IS NULL`. Un Réessayer **ne peut pas** faire partir deux trames : une trame ne part que de `submitting`, atteint seulement par `take` depuis `queued`, une fois par message `queued`, et après la trame le message n'est plus jamais `failed`.
  - **Ancre de la borne.** La route écrit `submitted_at = <instant du geste>` (UTC) avec `state = 'queued'`, `state_code = NULL`, `settled_at = NULL`. Le `Sender` lit l'ancre d'un message `queued` comme **`submitted_at` s'il n'est pas nul, sinon `created_at`** (`Queued.anchor`), dans `send`, `expire`, `_attempt` et la dernière vérification sous le verrou avant `take`. Constat 6 : un `queued` n'a `submitted_at` non nul que s'il a été réessayé ; `take` l'écrase ensuite avec l'instant de la prise (sens inchangé : « passé à `submitting` »). Les essais (0, 10, 30 s) repartent de zéro : `send` est un nouvel appel, ses compteurs sont en mémoire. `last_code` du `Sender` reste global. Un redémarrage avant la prise fait passer le message `failed` `restart_not_sent` (N20) : aucune ancre n'a besoin de survivre au redémarrage. **L'ancre ne survit pas à la sortie de `queued` sans prise** : `store.mark_restart` (balayage N20) et `turns.fail_queued` écrivent aussi `submitted_at = NULL` (pour un `queued` jamais réessayé, il l'est déjà : rien ne change). Règle tenue ensuite : un message qui n'a jamais atteint `submitting` depuis son dernier Réessayer a `submitted_at` nul ; seuls `take` (vers `submitting`) l'écrit avec l'instant de la prise, et `after_frame(…, "failed")` le garde (le message a bien atteint `submitting`). La valeur d'avant le Réessayer (un `take` revenu après la borne) n'est pas restaurée : la route l'a déjà écrasée, et la garder n'apprendrait rien de vrai sur la tentative réessayée. Changement de code de 4a : `store.mark_restart` et `turns.fail_queued` (une colonne de plus dans leur `UPDATE`). Écartés : nouvelle colonne `queued_at` (migration, voir §9) ; ancre en mémoire passée par la route au travailleur (couplage route → travailleur, et course entre le `commit` et la note) ; réécrire `at` ou `created_at` (ordre du fil, curseurs `m1.`, débit N10 et audit faussés).
  - **Dernier sortant seulement.** Réessayer n'est admis que si aucun message sortant d'id plus grand n'existe dans la discussion (clause `NOT EXISTS` de l'`UPDATE`) ; sinon 409 `retry_superseded` « message : un message plus récent a déjà été envoyé ; écris-le de nouveau ». Raison : renvoyer un ancien message après une réponse plus récente le ferait lire hors d'ordre par Helios (« annule ça » arriverait après la suite). `served` reçoit `latest` (H10).
  - **Ordre des refus** : 403 → 404 (référence invalide ou absente) → 409 `channel_disabled` (canal lu à chaque requête, N12) → 409 `profile_changed` (comme l'envoi, N11) → verrou du registre → transaction : l'`UPDATE` gardé est la première écriture (`WHERE id AND direction='out' AND state='failed' AND admission_id IS NULL AND NOT EXISTS (sortant plus récent)`) ; `IntegrityError` sur `uq_chat_messages_one_pending` → `rollback`, 409 `reply_pending` ou `turn_unsettled` (même `_holder_refusal`) ; puis `in_flight > CAPACITY` → `rollback`, 409 `chat_capacity` (« écrire d'abord, compter ensuite », N9) ; puis débit (lignes + registre ≥ 30 dans l'heure) → `rollback`, 429 `chat_rate_limited` ; `commit`, inscription au registre → 200 `queued`. Aucune ligne → relecture : absent → 404 ; `queued` → 200 avec l'état courant (idempotent) ; `failed` avec un sortant plus récent → 409 `retry_superseded` ; tout autre état (et un entrant) → 409 `wrong_state`.
  - **Débit** (remarque de relecture, décision du fil principal du 2026-12-09) : Réessayer **compte** dans les 30 envois par heure (N10) et en est refusé (429 `chat_rate_limited`, `Retry-After`). Les trois essais et les quatre emplacements ne bornent **pas** à eux seuls une interface qui boucle : un code permanent d'avant la trame (`gateway_outdated`, `gateway_profile`…) remet le message `failed` presque aussitôt, et chaque nouveau Réessayer relancerait un `attach`. Réessayer ne crée pas de ligne : chaque Réessayer **accepté** est inscrit dans un registre en mémoire, `RetryLedger` (`chats/retry_ledger.py`, dans `app.state.chat_retries` : instants UTC des Réessayer de l'heure glissante, un `threading.Lock`), et le compte de N10 devient « lignes sortantes créées dans l'heure **plus** Réessayer du registre dans l'heure », pour l'envoi comme pour Réessayer. Ordre des verrous, toujours le même pour éviter un interblocage : le verrou du registre d'abord, puis la transaction (l'envoi et Réessayer tiennent le verrou du registre autour de leur transaction ; l'instant n'est inscrit qu'après le `commit`) : le compte est exact entre envois et Réessayer concurrents. `Retry-After` part du plus ancien des deux (ligne ou Réessayer). Le registre est perdu au redémarrage (il ne sert qu'à arrêter une boucle ; les lignes, elles, restent comptées) ; aucune migration. Un Réessayer reste au plus **un** tour de modèle par message (un message admis n'est plus jamais `failed`).
  - Aucun appel à Hermes dans la route ; le travailleur prend le message au tick suivant. Journal : `chat : message nx-chatmsg-<n> réessayé par <acteur>`.
- **H3 — Transitions de Réessayer** : `("failed", "queued")` reste admis depuis tout code (`restart_not_sent`, `chat_capacity`, codes d'avant la trame, `profile_changed`) ; les codes permanents ne sont pas refusés à la route : la tentative suivante échouera de nouveau sans essai (G10), ce qui dit la vérité ; `profile_changed` est refusé avant par la route (même règle que l'envoi).

**Table des transitions (4a)**

- **H4 — Gardes de code alignées sur l'admission en main** (`transitions._TABLE`, constats 1, 2, 7). Les codes « avec admission » sont `WITH_ADMISSION = {reply_timeout, foreign_rows, turn_lost}` :
  - `unknown → admitted` : depuis `reply_timeout`, `foreign_rows` (Relire) ; plus depuis tout code.
  - `unknown → answered` : depuis `reply_timeout`, `foreign_rows`, `turn_lost` (Relire ; Clore d'un tour réglé `completed`, constat 13).
  - `unknown → failed_after_submit` (`turn_failed`, `turn_outcome_unknown`) : depuis `reply_timeout`, `foreign_rows`.
  - `unknown → cancelled` (`turn_interrupted`) : depuis `reply_timeout` **et `foreign_rows`**. **Décision** (point 2 de la demande) : la restriction « seulement depuis `reply_timeout` » du cadrage visait le **geste** Arrêter, qui reste n'être servi que sur `admitted` et `unknown` `reply_timeout` (`states.actions_for`, inchangé) ; mais l'**écriture finale** d'une relecture écrit ce que dit le reçu `terminal` de Hermes : un tour interrompu est « Arrêté », quel que soit qui l'a interrompu, comme `failed_after_submit` l'est déjà depuis `foreign_rows`. Sans cela, constat 1 : une 500 et un message bloqué. `submit_lost`, `gateway_refused`, `restart_in_flight` n'y mènent jamais (pas d'admission, donc pas de reçu).
  - **nouveau** `unknown → unknown` : codes `turn_lost`, `foreign_rows` ; depuis `reply_timeout`, `foreign_rows` (Relire qui lit un reçu `unknown`, ou un tour fini mais non attribuable). Un recodage vers le même code n'écrit rien (l'appelant le saute).
  - `unknown → lost` : depuis `turn_lost` seulement (inchangé, Clore).
  - `unknown → abandoned` : depuis tout code (inchangé).
  - Le reste de la table ne change pas. Ainsi un message sans admission ne peut plus jamais passer `admitted` ni être réglé par une lecture (cadrage §4.6 : « jamais `admitted` ni `answered` sans avoir retrouvé l'admission par une lecture »).

**Relire (4b)**

- **H5 — Arrêter n'interrompt que le tour de notre admission, jamais un autre** (point 3) : voir H12. Écarté : ajouter `prompt.cancel` à la liste blanche (retirerait aussi une admission encore en file ; amendement de L8 et d'ADR-027 qui mérite sa propre décision ; noté au §9).
- **H6 — Relire sans `admission_id`** (point 2, constat 9 de la PR 3) : `submit_lost`, `gateway_refused` et `restart_in_flight` **ne servent plus `readback`** (`READBACK_CODES = {reply_timeout, foreign_rows}`) et la route rend 409 `wrong_state` sans appel à Hermes. Raison : `prompt.receipt` exige l'`admission_id`, les lignes du transcript ne portent ni l'admission ni la soumission, et une ligne au même texte ne prouve pas que c'est la nôtre (cadrage §4.6) : aucune lecture ne peut rien retrouver ; offrir le geste promettrait ce qu'il ne fera jamais. Le message ne sort que par **Abandonner** ; renvoyer `prompt.submit` sous le même `submission_id` pour « retrouver » l'admission reste interdit (envoi tardif). Limite assumée, documentée dans INTEGRATIONS §3 : si ce tour inconnu devient `unknown` chez Hermes après un redémarrage de la passerelle, la session reste suspendue jusqu'à ce que Hermes le règle (dernier client parti, constat 13) ou que Loïc le clôe depuis le TUI ; sinon il ouvre une nouvelle discussion.
- **H7 — Relire** (`POST …/readback`, `unknown` `reply_timeout` ou `foreign_rows`) : une seule passe, **jamais un `prompt.submit`**. Par `ChatWorker.gesture` (H8) : connexion brève (`attach`, `describe`, `session.resume(stored_id)`), `prompt.receipt(admission_id)` :
  - `terminal` → lecture des lignes depuis `transcript_cursor` relu en base (`turn_read.read_rows`, extrait de `Waiter._conclude` : pages jusqu'à une page vide, `PAGES_MAX`, page de lignes sans curseur suivant = non attribuable), `conclude`, puis : `Conclusion` `unknown` `foreign_rows` → `turns.recode(…, current, "foreign_rows")` (rien si le code est déjà `foreign_rows`) ; sinon `turns.settle(…, expected="unknown", admission_id, done, current=<code lu>)`. Une `IntegrityError` (ligne déjà rangée) → `rollback` puis la branche de `settle` pour `expected == "unknown"` (constat 2), **selon le code lu** : `current` ∈ {`reply_timeout`, `foreign_rows`} (Relire, Arrêter) → recodage `foreign_rows` (rien si le code l'est déjà) ; `current == "turn_lost"` (Clore, H13) → `unknown → lost`, rien de rangé ; tout autre `current` est une erreur de programmation (`ValueError` levée **avant** toute écriture, jamais atteinte : les gestes ne règlent que ces trois codes). Aucune branche ne demande un passage hors de la table H4.
  - `unknown` → `turns.recode(…, current, "turn_lost")` : le geste Clore devient offert (Hermes a suspendu la session).
  - `queued` ou `started` → **reprendre l'attente** (cadrage §4.8, §7.2) : il faut un emplacement libre (`Slots.take()`), sinon 409 `chat_capacity` et le message reste `unknown` avec son code. Avec l'emplacement : réservation de l'attente dans le travailleur **avant** l'écriture (H8), `turns.resume_wait` (`unknown → admitted`, garde `state='unknown' AND state_code=:lu AND admission_id=:aid`), puis la connexion (déjà reprise) est remise à une `Waiter` qui la garde. L'échéance de cette attente est **`max(admitted_at + max, instant du Relire + max)`**, la seconde gardée **en mémoire** du travailleur (`ChatWorker.deadlines[message_id]`, UTC) : `admitted_at` n'est pas réécrit (audit, cadrage §5.3). Après un redémarrage, l'échéance en mémoire est perdue : l'attente reprise au premier tick part de `admitted_at` et finit `reply_timeout` aussitôt, sans rien envoyer (sens sûr : plus courte, jamais plus longue). Écartés : réécrire `admitted_at` (l'audit dirait une fausse admission) ; une passe sans reprise d'attente (contraire au cadrage §4.8 et au cas 4 bis du §10).
  - `transcript_cursor` n'est jamais déplacé par un geste (cadrage §4.6, cas 6 quater).
  - Idempotence : sur un message déjà `admitted`, `answered`, `failed_after_submit` ou `cancelled`, 200 avec l'état courant, sans appel à Hermes ; `unknown` avec un autre code, ou tout autre état → 409 `wrong_state`.

**Gestes qui parlent à Hermes (4b)**

- **H8 — `ChatWorker.gesture(message_id, kind)`** : la route `async` lit l'état (404, idempotence, 409 `wrong_state`) dans un fil sur une session neuve, puis, si le travailleur est absent (canal éteint) → 409 `channel_disabled` ; sinon elle attend `worker.gesture(...)`, qui :
  - refuse (409 `gesture_pending`, « un geste est déjà en cours sur ce message ; réessaie dans un instant ») un second geste sur le **même** message tant que le premier tourne, **Abandonner compris** (H14), et au-delà de **4** gestes vers Hermes en vol pour tout Nexus (`GESTURES_MAX`, même code ; Abandonner n'y compte pas : il n'ouvre aucune connexion) : les gestes sont hors des emplacements d'attente (cadrage §4.8) mais pas illimités. La garde est `ChatWorker.hold(message_id)`, un gestionnaire de contexte **utilisable depuis un fil** (un `set[int]` sous un `threading.Lock`, pris sans attendre, jamais tenu à travers un `await` sous ce verrou) : la route synchrone d'Abandonner et la tâche du geste prennent la même. Le geste prend la garde **avant** de relire l'état, puis relit l'état sous elle avant toute trame vers Hermes : la lecture faite par la route n'est qu'un confort pour l'ordre des codes ;
  - court comme une tâche inscrite dans le travailleur (`_gestures`) : `stop()` l'annule comme une attente. **La réponse dit toujours ce qui est validé, jamais un échec après un changement durable** (remarque de relecture, décision du fil principal du 2026-12-09) : chaque écriture d'un geste est lancée sous `asyncio.shield` ; une annulation pendant elle attend sa fin (le fil n'est pas interrompu par l'annulation de la tâche) et le geste rend l'état qu'elle a validé. La route rend 503 `chat_stopping` (« Nexus s'arrête : geste non fait ») **seulement** si rien n'a été validé **et** aucune trame à effet (`session.interrupt`, `prompt.resolve_unknown`) n'est partie : `Stopping` levé sous le verrou de `Db` avant l'écriture, ou annulation avant elle ;
  - borne ses échanges avec Hermes à **45 s** (`GESTURE_SECONDS`, `asyncio.timeout`) : au-delà, connexion fermée, 503 `gateway_timeout` si aucune trame à effet n'est partie (sinon 202, point suivant). **L'écriture en base n'est pas sous cette borne** : une fois les lignes lues, l'écriture (dans un fil, sous le verrou de `Db`) va à son terme, sinon la route pourrait rendre 503 pendant qu'un fil valide quand même ;
  - réserve l'attente **avant** l'écriture `unknown → admitted` (constat 5) : `_claimed.add(id)` sur la boucle, puis l'écriture ; `_resume` saute `_waits ∪ _claimed` ; écriture refusée (geste concurrent, Abandonner) → réservation et emplacement rendus, connexion détachée et fermée ;
  - réservation et inscription de l'attente **avant** l'écriture `unknown → admitted` (point précédent) ; si l'arrêt a commencé **après** le `commit` de cette écriture, `_spawn` refuse (connexion fermée sans `detach`, réservation et emplacement rendus) et la route rend **202 avec le message `admitted`** (l'état validé) : l'attente reprend au démarrage suivant, depuis `admitted_at` (H7, K10). Jamais 503 dans ce cas ;
  - une trame à effet partie (`session.interrupt`, `prompt.resolve_unknown`) puis une coupure, la borne de 45 s ou l'arrêt → **202 avec l'état connu** (rien d'écrit en base, l'effet chez Hermes est possible) : Relire ou Clore refait le dira ; jamais 503 « geste non fait » ;
  - termine chaque connexion qu'il ne remet pas à une attente par `session.detach` puis fermeture (fermeture seule si annulé), comme `Waiter._release`.
  Codes rendus par la route : échecs d'ouverture → 503 avec le code de G10 (`gateway_down`, `gateway_timeout`, `gateway_outdated`, `gateway_profile`, `hermes_bin_missing`…) ; `session.resume` refusé → 503 `gateway_session_id` ; refus de Hermes sur `prompt.receipt`, `session.interrupt` (hors `stale_generation`) ou `prompt.resolve_unknown` → 503 `gateway_refused`, rien n'est écrit. Messages à mots fixes, jamais un `reason`, un id ou une valeur reçue.
- **H9 — Enveloppes** (`gateway_shapes.py`) : `interrupt(conn, live_id, generation)` → `{session_id, execution_generation}` exactement (`generation` entier non booléen, sinon `ValueError`) ; rend `Handle(execution_state)` si `execution_state` ∈ {`idle`, `running`, `waiting`, `unknown`, `terminal`}, sinon `gateway_protocol` ; refus laissé à l'appelant (`RpcRefused`). `resolve_unknown(conn, live_id, admission_id, generation)` → `{session_id, admission_id, execution_generation}` exactement (Hermes refuse toute autre clé, constat 13) ; rend un `Receipt` (mêmes règles que `receipt`). Les ids restent hors de tout `repr`. La docstring du module perd « leurs enveloppes arrivent avec la PR 4 ».

**Arrêter et Clore (4c)**

- **H10 — Gestes servis** (`states.py`) : `AVAILABLE_ACTIONS` grandit par sous-PR (4a `retry`, 4b `readback`, 4c `stop`, `resolve_lost`). `READBACK_CODES = {reply_timeout, foreign_rows}` (H6). `served(state, code, *, latest=True)` : `retry` seulement si `latest` ; `read_message_place` le calcule (aucun sortant d'id plus grand dans la discussion, une requête), `read_chat` passe `True` (`current_outgoing` est déjà le dernier ou le message en cours).
- **H11 — Codes nouveaux** (`String(32)`, mots fixes) : `retry_superseded`, `gesture_pending`, `turn_not_started`, `turn_not_lost`, `chat_stopping` ; ce sont des codes de **réponse**, jamais écrits dans `state_code`. Statuts : 409 pour un refus d'état, 503 pour la passerelle et l'arrêt, 202 pour Arrêter sur `admitted` (le réglage viendra du travailleur).
- **H12 — Arrêter** (`POST …/stop`, `admitted` ou `unknown` `reply_timeout` ; point 3). Par `ChatWorker.gesture` : connexion, `resume`, `prompt.receipt(admission_id)`, puis :
  - `started` avec une `execution_generation` entière → `session.interrupt {session_id, execution_generation}` (constat 12 : la génération limite l'interruption au tour de notre admission ; c'est ce que fait `prompt.cancel` de Hermes). Refus `stale_generation` → le tour s'est déjà réglé : rien à interrompre.
  - `queued` → **409 `turn_not_started`** (« le tour n'a pas commencé chez Hermes ; attends ou abandonne-le ») : pas d'interruption, car `session.interrupt` arrêterait le tour qui tourne, celui d'une autre surface ou d'un tour abandonné, pas le nôtre ; rien n'est écrit.
  - `terminal` ou `unknown` → rien à interrompre.
  - **Arrêter n'écrit jamais `cancelled` lui-même** (cadrage §4.7) : sur `admitted`, l'attente du travailleur, toujours attachée, lit le reçu `terminal` et fait l'écriture finale (`interrupted`/`cancelled` → `cancelled` `turn_interrupted` avec la réponse partielle rangée ; `completed` → `answered` si la réponse est arrivée avant l'interruption) ; la route rend **202** avec l'état relu. Sur `unknown` `reply_timeout` (aucune attente) : après l'interruption, ou d'emblée sur un reçu `terminal`, le geste relit le reçu toutes les 2 s pendant au plus 10 s (`STOP_FOLLOW_SECONDS`, dans la borne H8) ; `terminal` → même écriture finale que Relire (H7, `current = 'reply_timeout'`, donc recodage `foreign_rows` sur une ambiguïté ou une `IntegrityError`) ; reçu `unknown` → recodage `turn_lost` ; sinon le message reste `unknown` `reply_timeout` et la route rend 202 (« interruption demandée ; relis dans un instant »). Une coupure, la borne ou l'arrêt **après** la trame `session.interrupt` donnent aussi 202 avec l'état connu, jamais 503 (H8).
  - **Course avec une réponse** : si Hermes règle le tour `completed` avant que l'interruption n'arrive, l'interruption reçoit `stale_generation` (ou ne trouve rien) et le message finit `answered` : c'est la vérité, Nexus n'écrit que ce que dit le reçu. Si l'attente passe `unknown` `reply_timeout` entre la lecture de l'état et l'interruption, l'interruption part quand même (sans effet nuisible : c'est notre tour) et la réponse rend l'état relu ; Relire le réglera.
  - `queued`, `submitting` → 409 `wrong_state` (aucune admission en main : aucune génération ne désigne notre tour ; la trame part au plus 30 s après `submitting`). Écarté : un « Annuler l'envoi » d'un `queued` (geste absent du cadrage §7.2 ; à proposer à part).
  - Idempotence : `cancelled` → 200 avec l'état courant sans appel ; tout autre état final → 409 `wrong_state`.
- **H13 — Clore le tour perdu** (`POST …/resolve-lost`, `unknown` `turn_lost` ; point 4). Dans le cadrage, « Clore » est **« Clore le tour perdu »** (§4.7, §9), pas la fermeture d'une discussion : il n'existe aucun geste « clore la discussion » ; `session.close` n'est pas dans la liste blanche et n'y entre pas (Nexus n'efface ni ne ferme rien chez Hermes, cadrage §3.5) ; supprimer une discussion reste `DELETE /api/chats/{ref}`, refusé tant qu'un message est `submitting` ou `admitted` (N18), permis avec un `queued` ou un `unknown`. Par `ChatWorker.gesture` : connexion, `resume`, `prompt.receipt(admission_id)` (la génération n'est jamais stockée, cadrage §4.7), puis :
  - `unknown` avec une génération entière → `prompt.resolve_unknown {session_id, admission_id, execution_generation}` ; son résultat (un `Receipt`) décide de la suite ; un rejeu exact rend le même accusé (idempotent côté Hermes) ; génération nulle → 503 `gateway_protocol`.
  - `terminal` (Hermes l'a déjà réglé : dernier client parti, ou Clore précédent dont l'écriture n'a pas eu lieu) → sans appel.
  - Le reçu relu sans appel doit être `terminal` pour écrire. Après la trame `prompt.resolve_unknown` (effet possible chez Hermes) : un résultat non `terminal`, une coupure, la borne ou l'arrêt → rien n'est écrit et la route rend **202 avec l'état connu** (`unknown` `turn_lost`), jamais 503 (H8) ; refaire Clore relit le reçu, `terminal` désormais, et écrit sans nouvel appel.
  - Écriture finale : **Clore n'écrit que `answered` ou `lost`**, jamais `failed_after_submit`, `cancelled` ni un recodage (la table H4 ne les admet pas depuis `turn_lost`). `completed` avec des réponses attribuées (`turn_read` + `conclude` donne `answered`) → `settle(…, expected="unknown", current="turn_lost")` → `answered` (constat 13 : une réponse produite n'est pas cachée) ; **tout autre cas** (autre issue, ambiguïté, `conclude` qui rend `foreign_rows`, aucune réponse) → `Conclusion("lost", None, None, ())` par la même `settle` → `unknown → lost`, **rien n'est rangé**. Une `IntegrityError` sur l'écriture `answered` (ligne déjà rangée dans la discussion) → `rollback`, puis `unknown → lost`, rien de rangé (H7), jamais `unknown → unknown`. La discussion redevient libre.
  - `queued` ou `started` → 409 `turn_not_lost` (« le tour n'est plus perdu chez Hermes ; abandonne-le ou attends ») : rien n'est écrit. Constat 13 dit que Hermes ne remet jamais en file une entrée perdue ; ce cas ne devrait pas arriver, il est refusé plutôt que deviné.
  - Idempotence : `lost` → 200 sans appel ; `answered` → 200 ; tout autre état ou code → 409 `wrong_state`.

**Abandonner, journaux, concurrence (4a à 4c)**

- **H14 — Abandonner prend la garde des gestes** (point 5 ; remarque de relecture, décision du fil principal du 2026-12-09, qui remplace « aucun verrou de geste ») : `unknown → abandoned`, Nexus seul, aucun appel à Hermes, mais quand le travailleur existe, la route prend `ChatWorker.hold(message_id)` autour de sa transaction : un geste en vol (Relire, Arrêter, Clore) → 409 `gesture_pending`, rien d'écrit ; inversement un geste qui arrive pendant l'Abandonner rend 409 `gesture_pending` sans connexion. Sans cela, Arrêter ou Clore, ayant lu `unknown` mais pas encore envoyé sa trame, enverrait `session.interrupt` ou `prompt.resolve_unknown` après un Abandonner déjà validé. Canal éteint (`chat_worker` nul), aucun geste ne peut tourner : Abandonner marche sans garde, comme avant. Les gardes de l'état restent en place (un Relire ou un Clore validé avant lui le fait répondre 409 `wrong_state`). Seuls changent les gestes servis à côté de lui (H10) et la doc : sur `turn_lost`, l'interface proposera **Clore** d'abord (Abandonner laisse la session suspendue chez Hermes jusqu'à ce que Hermes la règle) ; sur `submit_lost`, `gateway_refused`, `restart_in_flight`, Abandonner est désormais le seul geste.
- **H15 — Journaux** (G27) : une ligne fixe par geste réussi, `chat : message nx-chatmsg-<n> <réessayé|relu|arrêt demandé|tour perdu clos> par <acteur> (<état>)`, et les lignes existantes de `note_state`. Jamais un texte, une réponse, un ticket, une URL, un id de session, d'admission ou de génération, un `reason` de Hermes.
- **H16 — Aucune écriture SQLite sur la boucle** : les lectures de la route et toutes les écritures des gestes passent par un fil (`Db.run` pour les gestes, `asyncio.to_thread` sur une session neuve pour la lecture préalable). Chaque écriture est une transaction courte ouverte par l'`UPDATE` gardé qui porte **toutes** ses préconditions (état, direction, code lu, `admission_id` lu, `admission_id IS NULL`, `NOT EXISTS` du sortant plus récent).

## 4. Gestes, états et transitions

| Geste | Servi sur | Hermes | Écriture | Réponse |
|---|---|---|---|---|
| Réessayer | `failed`, dernier sortant | aucun | `failed → queued`, `submitted_at` = ancre | 200 ; 429 `chat_rate_limited` ; 409 `retry_superseded`, `reply_pending`, `turn_unsettled`, `chat_capacity`, `channel_disabled`, `profile_changed`, `wrong_state` |
| Relire | `unknown` `reply_timeout`, `foreign_rows` | `resume`, `receipt`, `transcript`, `detach` | `→ answered | failed_after_submit | cancelled` (écriture finale), `→ admitted` (attente reprise), `unknown → unknown` (`turn_lost`, `foreign_rows`) | 200 ; 409 `chat_capacity`, `gesture_pending`, `wrong_state`, `channel_disabled` ; 503 |
| Arrêter | `admitted` ; `unknown` `reply_timeout` | `resume`, `receipt`, `interrupt`, (`transcript`), `detach` | aucune sur `admitted` (l'attente règle) ; sur `unknown` : écriture finale ou `turn_lost` | 202 / 200 ; 409 `turn_not_started`, `gesture_pending`, `wrong_state`, `channel_disabled` ; 503 |
| Clore | `unknown` `turn_lost` | `resume`, `receipt`, `resolve_unknown`, `transcript`, `detach` | `unknown → lost` ou `→ answered` | 200 ; 409 `turn_not_lost`, `gesture_pending`, `wrong_state`, `channel_disabled` ; 503 |
| Abandonner | `unknown` (tout code) | aucun | `unknown → abandoned`, sous `ChatWorker.hold` quand le travailleur existe (dès 4b) | 200 ; 409 `wrong_state`, `gesture_pending` |

`actions_for` après la PR 4 : `failed` → `retry` (si dernier sortant) ; `admitted` → `stop` ; `unknown` `reply_timeout` → `readback`, `stop`, `abandon` ; `foreign_rows` → `readback`, `abandon` ; `turn_lost` → `resolve_lost`, `abandon` ; `submit_lost`, `gateway_refused`, `restart_in_flight` → `abandon` ; tout autre état → rien.

Table des transitions de l'état `unknown` après H4 (le reste du §4 du plan de la PR 3 est inchangé) :

| Vers | Codes nouveaux | Depuis les codes |
|---|---|---|
| `admitted` | nul | `reply_timeout`, `foreign_rows` |
| `answered` | nul | `reply_timeout`, `foreign_rows`, `turn_lost` |
| `failed_after_submit` | `turn_failed`, `turn_outcome_unknown` | `reply_timeout`, `foreign_rows` |
| `cancelled` | `turn_interrupted` | `reply_timeout`, `foreign_rows` |
| `unknown` | `turn_lost`, `foreign_rows` | `reply_timeout`, `foreign_rows` |
| `lost` | nul | `turn_lost` |
| `abandoned` | nul (code gardé) | tout code |

## 5. Transactions et concurrence

| Écriture | Garde de l'`UPDATE` (première écriture) | Perdant |
|---|---|---|
| `retry` | `state='failed' AND direction='out' AND admission_id IS NULL AND NOT EXISTS (sortant plus récent)` ; puis index unique, puis `in_flight` | 0 ligne → relecture (404, 200, 409) ; `IntegrityError` → 409 du détenteur ; capacité → `rollback` 409 |
| `resume_wait` (`unknown → admitted`) | `state='unknown' AND state_code=:lu AND admission_id=:aid` ; `admitted_at` inchangé | 0 → réservation rendue, connexion détachée, 200 avec l'état relu |
| `recode` (`unknown → unknown`) | idem | 0 → 200 avec l'état relu |
| écriture finale (Relire, Arrêter, Clore) | `turns.settle(expected='unknown', current=:lu)` : `state='unknown' AND state_code=:lu AND admission_id=:aid` | 0 → rien d'écrit ni rangé ; `IntegrityError` → `rollback`, puis depuis `reply_timeout` ou `foreign_rows` recodage `foreign_rows` (rien si déjà `foreign_rows`), depuis `turn_lost` `unknown → lost` sans rien ranger |
| `abandon` | inchangé (`state='unknown'`) | inchangé |

Courses, toutes testées avec des écritures réellement entrelacées (`threading.Barrier`, deux sessions) ou des tâches entrelacées sur la fausse passerelle, **vues rouges d'abord** (en retirant la garde visée) :

1. Réessayer × Réessayer (double clic) : un 200 `queued`, l'autre 200 `queued` (idempotent) ou 409 `wrong_state` si le message est déjà `submitting` ; une seule trame `prompt.submit` sur toute la fausse passerelle.
2. Réessayer × envoi d'un nouveau message dans la même discussion : l'index partiel laisse passer un seul des deux (l'autre 409 `reply_pending`).
3. Réessayer × `Sender.expire` : l'ancre relue sous le verrou est celle du Réessayer ; un message réessayé deux heures après son `created_at` part ; aucun `queued` ne part après `ancre + 60 s`.
4. Relire (`started`) × tick du travailleur : une seule attente (`_claimed` posé avant l'écriture) ; la fausse passerelle compte une seule connexion attachée pour ce message.
5. Relire, Arrêter, Clore × Abandonner : exclus par `hold` ; geste en vol (retenu par une barrière entre sa relecture de l'état et sa trame) → Abandonner 409 `gesture_pending`, puis le geste finit et envoie sa trame sur un message toujours `unknown` ; Abandonner en cours (retenu dans sa transaction) → geste 409 `gesture_pending`, **zéro** trame `session.interrupt` ou `prompt.resolve_unknown`. Les gardes de l'état couvrent le reste (Abandonner validé avant que le geste ne prenne `hold` → le geste relit `abandoned` sous la garde : 409 `wrong_state`, aucune trame).
6. Relire × Relire, Arrêter × Arrêter, Clore × Clore : le second rend 409 `gesture_pending` sans connexion ; puis, rejoué après le premier, 200 idempotent.
7. Arrêter (`admitted`) × réponse : interruption refusée `stale_generation` → `answered` par l'attente ; interruption acceptée → `cancelled` `turn_interrupted` avec la réponse partielle, écrits par l'attente seule (la route n'écrit rien).
8. Arrêter (`admitted`) × échéance de l'attente : la route relit et rend `unknown` `reply_timeout` ; Relire ensuite règle `cancelled` depuis `reply_timeout`.
9. Clore × Hermes qui règle seul le tour : reçu déjà `terminal` → aucune trame `prompt.resolve_unknown`, `lost` (ou `answered` si `completed` avec réponse).
10. Geste × arrêt du travailleur : arrêt avant toute écriture et toute trame à effet → 503 `chat_stopping`, rien d'écrit ; arrêt pendant l'écriture → l'écriture va à son terme (`shield`) et la route rend l'état validé ; arrêt après le `commit` de `unknown → admitted` → 202 `admitted`, connexion fermée, emplacement rendu, attente reprise au démarrage suivant ; arrêt après une trame `session.interrupt` ou `prompt.resolve_unknown` → 202 avec l'état connu. Aucune écriture après `Db.stop`, `attach` en cours attendu par `_drain`.
11. Geste × suppression de la discussion : l'écriture ne trouve rien (cascade) ; la route rend 404 à la relecture.

## 6. Leçons des relectures de la PR 3 à garder

- **Horloge** : instants en UTC (`Clock.now()`, jamais l'heure murale ni du texte), durées sur l'horloge monotone ; l'ancre de Réessayer et l'échéance d'un Relire sont des instants UTC ; tests à l'heure de recul de Paris (`2026-10-25T02:15:00+01:00` après `02:30:00+02:00`) et à microsecondes (checklist §7), avec `worker_support.FakeClock`.
- **Bornes relues** après **chaque** `await` et une dernière fois **sous le verrou** de `Db` juste avant l'écriture (borne des 60 s avant `take`, échéance d'une attente reprise, borne des gestes pour les échanges seulement).
- **`UPDATE` gardé portant toutes ses préconditions** (état, code lu, `admission_id` lu ou nul, `NOT EXISTS`) ; jamais une décision prise sur une lecture faite avant la transaction ; relecture après un refus pour dire ce qui a gagné.
- **Tests de concurrence réellement entrelacés** (barrière entre deux sessions ou deux tâches), vus rouges en retirant la garde ; jamais une simple succession.
- **Rien de reçu ni d'envoyé n'est journalisé** : ni texte, ni réponse, ni ticket, ni URL, ni id, ni `reason` ; `GatewayError(code)` levée **hors** du bloc `except` (pas de `__context__` qui porte une valeur) ; `caplog` en DEBUG dans les tests des gestes, racine et `websockets` compris.
- **Arrêt** : `Stopping` sous le verrou, `Attaching` fermé avant d'attendre, annulation des tâches de geste comme des attentes, fermeture sans `detach` quand on est annulé, `stop` blindé contre sa propre annulation, aucune écriture après `engine.dispose()`.
- **Exceptions étroites** : seuls `GatewayError`, `RpcRefused` (et `stale_generation` nommé) sont attrapés pour une décision ; un bogue remonte et se journalise par classe.

## 7. Revue de `docs/agents/review-checklist.md`

- **§1 Secrets** : aucune donnée reçue n'est rendue (codes fixes, H8, H11) ; `admission_id`, génération, ids de session jamais servis ni journalisés ; Réessayer ne recopie pas le corps (déjà masqué, immuable).
- **§2 Validation** : routes sans corps (un corps est ignoré, comme Abandonner) ; références strictes (`parse_chat_message_ref`) ; `execution_generation` reçue validée entier non booléen avant usage (H9).
- **§3 Concurrence et idempotence** : chaque geste est idempotent sur l'état qu'il produit ; chaque course du §5 a sa garde et son test ; « réservation avant écriture » pour l'attente reprise ; aucun rejeu d'un geste contre un nouvel état (un perdant relit et rend l'état courant).
- **§4 Invariants** : « un message sans admission n'est jamais réglé par une lecture » tenu par la table (H4) **et** par les gardes ; « aucune trame après `failed` » (constat 8) prouvé par un test qui compte les trames ; « une seule attente par message » (constat 5) ; « au plus 4 attentes » (emplacement exigé par Relire) ; un message n'est jamais `answered` sans réponse rangée (G11 inchangé).
- **§5 Provenance** : réponses `ChatMessageOut` avec `source`, `measured_at` ; un état inconnu reste `unknown` avec son code, jamais deviné (`turn_not_lost`, `turn_not_started` refusent au lieu de deviner).
- **§6 Interface** : sans objet (PR 5), mais `actions` et `pending_actions` ne servent que ce que les routes acceptent (`retry` seulement sur le dernier sortant).
- **§7 Dates** : voir §6.
- **§9 Avant la PR** : chaque test de régression vu rouge ; pas de migration ; `pnpm test`, `pnpm lint`, `pnpm check:size`.

## 8. Cas limites (tests d'abord)

Secrets et marqueurs construits à l'exécution ; aucune trame `prompt.submit` attendue dans **aucun** test de geste (la fausse passerelle compte les méthodes reçues ; `sent_methods()` ne doit jamais contenir `prompt.submit` hors des tests d'envoi). Asynchrone par `asyncio.run` ; horloge `FakeClock`.

**4a — `test_chats_retry.py`**
- R1 `test_retry_requeues_the_same_message` : `failed` (chaque code de `BEFORE_FRAME`, `chat_capacity`, `restart_not_sent`) → 200 `queued`, même id, même `client_key`, `state_code` et `settled_at` nuls, `admission_id` nul, `submitted_at` = instant du geste ; aucun processus lancé par la route.
- R2 `test_retry_states` : second appel → 200 `queued` ; `submitting`, `admitted`, `unknown`, `answered`, `cancelled`, `lost`, `abandoned`, entrant → 409 `wrong_state` ; `nx-chatmsg-0`, inconnu, discussion supprimée → 404 ; agent → 403 avant 404 ; canal éteint → 409 `channel_disabled` ; profil changé → 409 `profile_changed`.
- R3 `test_retry_only_the_latest_outgoing` : `failed` suivi d'un sortant plus récent → 409 `retry_superseded`, rien d'écrit ; `actions` de la place ne sert pas `retry` ; `pending_actions` du fil le sert pour le dernier.
- R4 `test_retry_respects_one_pending_and_capacity` : autre message en cours dans la discussion → 409 `reply_pending` / `turn_unsettled` ; quatre tours en vol ailleurs → 409 `chat_capacity`, le message reste `failed`.
- R5 `test_retry_race` (`Barrier`, deux sessions) : Réessayer × Réessayer → un `queued` ; Réessayer × envoi → exactement un pending.
- R6 `test_retry_counts_in_the_rate_limit` : 29 envois puis un Réessayer → 200 ; le Réessayer suivant (le message a échoué de nouveau sur un code permanent) et l'envoi suivant → 429 `chat_rate_limited` avec `Retry-After`, rien d'écrit ; à l'horloge + 1 h, de nouveau permis. Variante : une boucle de Réessayer sur `gateway_outdated` s'arrête au 30e, et le faux `attach` compte au plus 30 lancements.
- R6 bis `test_retry_and_send_rate_race` (`Barrier`, deux fils) : à 29, un Réessayer et un envoi concurrents → exactement un passe, l'autre 429 (verrou du registre puis transaction).
- R13 `test_restart_clears_the_retry_anchor` : Réessayer, puis redémarrage avant `take` → `failed` `restart_not_sent`, `submitted_at` nul ; Réessayer, puis échec d'avant la trame (`fail_queued`) → `submitted_at` nul ; un `take` revenu après la borne (`submitting → failed`) garde son `submitted_at`.
- R7 `test_transition_table_after_pr4` (mise à jour de C1 de la PR 3) : énumération exhaustive ; `unknown → admitted|answered|failed_after_submit` refusés depuis `submit_lost`, `gateway_refused`, `restart_in_flight` ; `unknown → cancelled` admis depuis `foreign_rows` ; `unknown → unknown` admis seulement vers `turn_lost`, `foreign_rows` depuis `reply_timeout`, `foreign_rows` (refusé depuis `turn_lost`) ; `unknown → failed_after_submit|cancelled` refusés depuis `turn_lost`.
- R8 `test_served_actions_after_pr4a` : `failed` → `["retry"]` (dernier sortant), `unknown` → `["abandon"]` (cas C22 de la PR 3 mis à jour).

**4a — `test_chats_sender_retry.py`**
- R9 `test_retried_message_gets_a_new_bound` : `created_at` deux heures avant, Réessayer à T → tentatives à T, T+10, T+30 (horloge simulée) ; `failed` avant T+60 ; aucune trame après T+60 ; l'heure de recul en ancre.
- R10 `test_retried_message_is_sent_once` : passerelle revenue → `answered`, **une** trame `prompt.submit` avec `submission_id = nexus-nx-chatmsg-<n>` ; Réessayer ensuite → 409 `wrong_state`.
- R11 `test_retry_after_capacity_waits_for_its_own_bound` : un message dans `_refused` puis réessayé n'expire pas sur l'ancienne borne.
- R12 `test_queued_without_retry_keeps_created_at` : un `queued` jamais réessayé garde l'ancre `created_at` (G21 inchangé, tests de 3d-ii verts sans changement).

**4b — `test_chats_gateway_shapes.py`** (ajouts)
- S1 `test_interrupt_params` : clés exactes `{session_id, execution_generation}` ; `True`, `None`, texte → `ValueError` ; `execution_state` hors liste → `gateway_protocol`.
- S2 `test_resolve_unknown_params` : clés exactes `{session_id, admission_id, execution_generation}` ; reçu mal formé → `gateway_protocol`.

**4b — `test_chats_readback.py`**
- K1 `test_readback_terminal_settles` (paramétré `reply_timeout`, `foreign_rows` × `completed`, `failed`, `interrupted`) : `answered` avec ses réponses, `failed_after_submit`, `cancelled` (depuis `foreign_rows` aussi, H4) ; trames vues : `runtime.describe`, `session.resume`, `prompt.receipt`, `session.transcript`, `session.detach`, **jamais** `prompt.submit`.
- K2 `test_readback_unknown_receipt_recodes_turn_lost` : reçu `unknown` → `unknown` `turn_lost`, `resolve_lost` servi.
- K3 `test_readback_ambiguous_recodes_foreign_rows` : depuis `reply_timeout` → `foreign_rows`, rien de rangé ; depuis `foreign_rows` → aucune écriture, 200.
- K4 `test_readback_started_resumes_the_wait` : reçu `started`, emplacement libre → `admitted`, `admitted_at` inchangé, une attente qui garde **la connexion du geste** (aucun second `attach`), échéance = instant du Relire + max ; reçu `terminal` ensuite → réponse rangée depuis le **même** `transcript_cursor` (cas 6 quater).
- K5 `test_readback_without_slot` : quatre attentes en cours → 409 `chat_capacity`, message `unknown` inchangé, connexion fermée (cas 4 bis).
- K6 `test_readback_never_resumes_twice` : tick du travailleur entre la réservation et l'écriture (tâches entrelacées) → une seule attente, une seule connexion attachée.
- K7 `test_readback_codes_without_admission` : `submit_lost`, `gateway_refused`, `restart_in_flight` → 409 `wrong_state`, **aucun** `attach` (compteur du faux à zéro), `actions == ["abandon"]`.
- K8 `test_readback_abandon_race` : Abandonner pendant un Relire en vol (barrière) → 409 `gesture_pending`, Relire finit ; Abandonner validé juste avant que Relire ne prenne `hold` → Relire 409 `wrong_state`, aucune connexion.
- K12 `test_abandon_holds_the_gesture_guard` (4b avec Relire, étendu en 4c à Arrêter et Clore ; entrelacé : barrière entre la relecture d'état du geste et sa trame) : Abandonner → 409 `gesture_pending` ; Abandonner tenu dans sa transaction → Arrêter et Clore 409 `gesture_pending`, la fausse passerelle ne voit ni `session.interrupt` ni `prompt.resolve_unknown` ; canal éteint → Abandonner 200 sans garde. Vu rouge en retirant `hold` d'Abandonner.
- K9 `test_readback_duplicate_row` (paramétré `reply_timeout`, `foreign_rows`) : `hermes_row_id` déjà rangé → `rollback`, aucun entrant, `unknown` `foreign_rows` (aucune écriture depuis `foreign_rows`) ; jamais de `ValueError` ni de 500.
- K10 `test_readback_restart_loses_only_the_extension` : `admitted` repris par Relire, redémarrage simulé → l'attente reprise part de `admitted_at` et finit `reply_timeout` sans aucune trame.
- K11 `test_readback_idempotent_and_states` : `admitted`, `answered`, `cancelled` → 200 sans connexion ; autres → 409 ; canal éteint → 409 `channel_disabled` (aucun processus).

**4b — `test_chats_gestures.py`** (`ChatWorker.gesture`)
- W1 `test_one_gesture_per_message` : second geste pendant le premier → 409 `gesture_pending`, aucune connexion ; cinquième geste en vol → 409.
- W2 `test_gesture_bound` : passerelle muette → 503 `gateway_timeout` après `GESTURE_SECONDS` (réduit), connexion fermée, rien d'écrit.
- W3 `test_gesture_write_outlives_the_bound` : borne atteinte pendant l'écriture retenue à une barrière → l'écriture va à son terme ; la route ne rend pas 503 après un `commit` ; borne atteinte après une trame `session.interrupt` → 202, pas 503.
- W4 `test_gesture_during_stop` (paramétré par le moment de l'arrêt, tâches entrelacées) : pendant `attach` → 503 `chat_stopping`, rien d'écrit, `attach` attendu ; pendant l'écriture retenue à une barrière → l'écriture est validée et la route rend cet état (jamais 503) ; entre le `commit` de `unknown → admitted` et `_spawn` → 202 `admitted`, emplacement rendu, aucune attente ouverte, puis redémarrage simulé : attente reprise, `reply_timeout` sans trame ; après la trame `session.interrupt` → 202. Vu rouge sans `shield` et sans la branche 202.
- W5 `test_gesture_open_failures` : codes d'`attach` 3 à 7, `resume` refusé, `prompt.receipt` refusé → 503 avec le code fixe ; ni `reason`, ni ticket, ni id dans la réponse ou `caplog`.

**4c — `test_chats_stop.py`**
- P1 `test_stop_interrupts_our_generation` : `admitted`, reçu `started` génération 7 → trame `session.interrupt {session_id, execution_generation: 7}` ; 202 `admitted` ; l'attente lit ensuite `terminal` `interrupted` → `cancelled` `turn_interrupted`, réponse partielle rangée.
- P2 `test_stop_not_started` : reçu `queued` → 409 `turn_not_started`, **aucune** trame `session.interrupt`.
- P3 `test_stop_races_the_answer` : la passerelle règle `completed` puis refuse l'interruption `stale_generation` → `answered` ; aucune 503.
- P4 `test_stop_unknown_reply_timeout` : interruption puis reçu `terminal` dans les 10 s → `cancelled` ; reçu toujours `started` → 202, reste `unknown` `reply_timeout` ; reçu `unknown` → `turn_lost`.
- P5 `test_stop_states` : `queued`, `submitting` → 409 `wrong_state` ; `unknown` autre que `reply_timeout` → 409 ; `cancelled` → 200 sans connexion.
- P6 `test_stop_suspended_turn` (cas 8 bis) : question `approval` posée pendant une coupure, échéance → `reply_timeout` ; Arrêter envoie `session.interrupt`, jamais une trame `result`.

**4c — `test_chats_resolve_lost.py`**
- L1 `test_resolve_lost_sends_generation_read_just_before` : reçu `unknown` génération 3 → `prompt.resolve_unknown {session_id, admission_id, execution_generation: 3}` (clés exactes) → `lost`, rien de rangé, discussion libre (un nouvel envoi → 202) (cas 8).
- L2 `test_resolve_lost_already_terminal` : reçu `terminal` → aucune trame `prompt.resolve_unknown` ; `lost`.
- L3 `test_resolve_lost_completed_keeps_the_answer` : résultat `terminal` `completed` avec une réponse attribuée → `answered`, réponse rangée ; `completed` ambigu → `lost` ; `failed`, `interrupted`, issue inconnue → `lost`, aucun entrant ; `completed` dont une ligne a déjà son `hermes_row_id` dans la discussion (`IntegrityError`) → `rollback`, `lost`, aucun entrant, 200 (jamais de `ValueError` ni de 500) ; résultat de `prompt.resolve_unknown` non `terminal`, ou coupure juste après sa trame → 202 `unknown` `turn_lost`, rien d'écrit ; Clore refait sur un reçu devenu `terminal` → `lost` sans seconde trame.
- L4 `test_resolve_lost_not_lost` : reçu `started` → 409 `turn_not_lost`, rien d'écrit.
- L5 `test_resolve_lost_states` : `lost` → 200 sans connexion ; autre code ou état → 409 `wrong_state` ; génération nulle → 503 `gateway_protocol`.

**4c — `test_chats_gestures_served.py`**
- A1 `test_every_state_serves_exactly_its_gestures` : table du §4, sur `pending_actions` et `actions`, `retry` selon `latest` ; un geste servi est toujours accepté par sa route (parcours de chaque état × chaque route : servi ⇒ pas de 409 `wrong_state`).
- A2 `test_gesture_routes_are_human_only` : le test de la PR 2 qui parcourt toutes les routes `/api/chats…` voit les quatre nouvelles (403 avant 404 et 422).
- A4 `test_every_gesture_write_is_in_the_table` : pour chaque geste (Relire, Arrêter, Clore) × chaque code de départ servi × chaque issue (reçu `terminal` par `outcome`, ambiguïté, `IntegrityError`, reçu `unknown`), le passage demandé passe `transitions.check` (table pure, énumération exhaustive).
- A3 `test_no_gesture_ever_submits` : sur tous les scénarios de 4b et 4c, la fausse passerelle ne reçoit aucun `prompt.submit` et aucune méthode hors `ALLOWED`.

## 9. Migration, authentification, ce qui revient à Loïc

- **Migration : aucune.** Deux besoins auraient pu en demander une ; ils sont tenus sans : l'ancre de Réessayer réutilise `submitted_at` tant que le message est `queued` (H2, constat 6), l'échéance d'une attente reprise par Relire vit en mémoire et se perd vers le plus court (H7). **Si le fil principal refuse la réutilisation de `submitted_at`**, l'alternative est une migration `0013` (`chat_messages.queued_at`, nullable, posé par l'envoi et par Réessayer) : elle demanderait une étape à part (`architect` sur la migration, sous-PR 4a-0 avant 4a), et ce plan s'arrêterait là pour elle.
- **Authentification et jetons** : rien ne change (routes humaines par les dépendances existantes, ADR-020) ; aucun jeton émis ni lu.
- **Liste blanche** : inchangée (neuf méthodes, L8). `prompt.cancel` (constat 14) et `session.close` ne sont pas ajoutés ; les ajouter amenderait ADR-027 L8 : décision possible du fil principal sous ADR-024, pas de Loïc, hors de cette PR.
- **Ce qui revient à Loïc** : (1) le jeton `loic` de la preuve réelle (§10), comme pour la PR 3, ou l'accord que le fil principal en émette un dans une base jetable ; (2) produire un vrai `turn_lost` exige un **redémarrage de la passerelle Hermes** pendant un tour, ce que Nexus ne fait jamais (L7) : Loïc seul peut le provoquer ; sans lui, Clore n'est prouvé que contre la fausse passerelle (contrat lu, §1 constat 13).

## 10. Preuve réelle (facultative, fil principal, jamais la CI)

La PR 4 se teste entièrement contre la fausse passerelle. Les contrats de `session.interrupt` et `prompt.resolve_unknown` sont **[contrat]**. S'il y a une preuve, elle suit la PR 3 (§9 de son plan : instance à part, jeton dans une base jetable, aucune commande `hermes` hors `gateway attach --json` lancé par Nexus) et la **suit** : la preuve réelle de la PR 3 d'abord. Budget : **un** tour de Helios, une question longue (« compte lentement jusqu'à 200, sans outil »), Arrêter pendant le tour ; attendu `cancelled` `turn_interrupted` et une seule trame `session.interrupt` ; noter seulement formes et comptes. Clore n'est prouvé réellement que si Loïc redémarre lui-même la passerelle pendant un tour (§9).

## 11. Fichiers

| PR | Fichier | Action | Lignes prévues |
|---|---|---|---|
| 4a | `server/src/nexus/chats/transitions.py` | H4 : `WITH_ADMISSION`, gardes resserrées, `unknown → unknown` | 93 → ~105 |
| 4a | `server/src/nexus/chats/turns.py` | `retry` (H2) | 224 → ~260 |
| 4a | `server/src/nexus/chats/sender.py` | `Queued.anchor` (H2) | 279 → ~285 |
| 4a | `server/src/nexus/chats/states.py` | `served(…, latest)`, `AVAILABLE_ACTIONS` + `retry` | 39 → ~48 |
| 4a | `server/src/nexus/chats/api.py` | `latest` dans `read_message_place` | 193 → ~200 |
| 4a | `server/src/nexus/chats/queries.py` | `is_latest_outgoing` | 126 → ~135 |
| 4a | `server/src/nexus/chats/api_gestures.py` | nouveau : route `retry` | ~90 |
| 4a | `server/src/nexus/chats/retry_ledger.py` | nouveau : `RetryLedger` (H2) | ~50 |
| 4a | `server/src/nexus/chats/store.py` | compte de N10 avec le registre, verrou du registre autour de l'envoi, `submitted_at = NULL` au balayage | 217 → ~240 |
| 4a | `server/src/nexus/app.py` | routeur `api_gestures`, `app.state.chat_retries` | 301 → ~305 |
| 4a | tests | `test_chats_retry.py` (~330), `test_chats_sender_retry.py` (~220), C1/C22 mis à jour dans `test_chats_transitions.py` et `test_chats_abandon.py` | |
| 4b | `server/src/nexus/chats/gateway_shapes.py` | `interrupt`, `resolve_unknown`, `Handle` (H9) | 212 → ~255 |
| 4b | `server/src/nexus/chats/turn_read.py` | nouveau : lecture des lignes d'un tour (extraite de `Waiter._conclude`) | ~80 |
| 4b | `server/src/nexus/chats/waiter.py` | utilise `turn_read`, échéance `max(…)` | 242 → ~225 |
| 4b | `server/src/nexus/chats/turns.py` | `resume_wait`, `recode`, branche `IntegrityError` de `settle` pour `unknown` | ~260 → ~300 |
| 4b | `server/src/nexus/chats/gestures.py` | nouveau : Relire (puis Arrêter, Clore en 4c), échanges avec Hermes | ~200 |
| 4b | `server/src/nexus/chats/loop.py` | `gesture`, `_gesturing`, `_claimed`, `_gestures`, `deadlines`, `stop` | 301 → ~370 |
| 4b | `server/src/nexus/chats/api_gestures.py` | route `readback` | ~90 → ~150 |
| 4b | `server/src/nexus/chats/api_send.py` | Abandonner sous `ChatWorker.hold` (H14) | 184 → ~195 |
| 4b | tests | `test_chats_readback.py` (~480), `test_chats_gestures.py` (~300), ajouts à `test_chats_gateway_shapes.py` (289 → ~340) | |
| 4c | `server/src/nexus/chats/gestures.py` | Arrêter, Clore | ~200 → ~330 |
| 4c | `server/src/nexus/chats/api_gestures.py` | routes `stop`, `resolve-lost` | ~150 → ~230 |
| 4c | `server/src/nexus/chats/states.py` | `AVAILABLE_ACTIONS` = les cinq | |
| 4c | tests | `test_chats_stop.py` (~380), `test_chats_resolve_lost.py` (~300), `test_chats_gestures_served.py` (~200) | |

Si `loop.py` dépasse 380 lignes, les gestes (`gesture`, `_gesturing`, `_claimed`) partent dans `chats/gesture_runner.py`. Aucun fichier au-delà de 400 lignes (600 pour un test).

## 12. Tâches dans l'ordre (TDD : le test d'abord, rouge, puis le code)

**PR 4a — `feat/230-chat-reessayer`**
- [ ] T1 : R7, puis `transitions.py` (H4) ; la suite reste verte.
- [ ] T2 : R1 à R6 bis, R8, R13, puis `RetryLedger` et le compte de N10 dans `store` (envoi compris), `submitted_at = NULL` dans `store.mark_restart` et `turns.fail_queued`, `turns.retry`, `queries.is_latest_outgoing`, `states.served(…, latest)`, `api_gestures.py` (route `retry`), branchement dans `app.py`.
- [ ] T3 : R9 à R12, puis `Queued.anchor` dans `sender.py`.
- [ ] T4 (docs) : cadrage §4.5 (ancre de Réessayer, dernier sortant), §7.2 (Réessayer, codes), §12 « Plan de la PR 4 » (H1 à H16) ; INTEGRATIONS §3 (gestes, aucune trame après `failed`).

**PR 4b — `feat/230-chat-relire`**
- [ ] T1 : S1, S2, puis les enveloppes.
- [ ] T2 : `turn_read.py` extrait de `waiter.py` sans changer un test (`test_chats_waiter*.py` verts tels quels).
- [ ] T3 : W1 à W5, puis `ChatWorker.gesture` et l'arrêt.
- [ ] T4 : K1 à K12, puis `ChatWorker.hold` dans Abandonner (H14), `turns.resume_wait`, `recode`, `settle` (`IntegrityError` sur `unknown`), `gestures.readback`, route `readback`, `READBACK_CODES`, `AVAILABLE_ACTIONS` + `readback`.
- [ ] T5 (docs) : cadrage §4.6 (Relire sans admission : non servi, H6 ; reprise d'attente et échéance en mémoire, H7), §4.8 (gestes par le travailleur, `GESTURES_MAX`).

**PR 4c — `feat/230-chat-arreter-clore`**
- [ ] T1 : P1 à P6, puis `gestures.stop`, route `stop`.
- [ ] T2 : L1 à L5, puis `gestures.resolve_lost`, route `resolve-lost`.
- [ ] T3 : A1 à A3, `AVAILABLE_ACTIONS` = les cinq.
- [ ] T4 (docs) : cadrage §4.7 (Arrêter par génération, `turn_not_started` ; Clore et `completed`), §7.2 complet, §11 (PR 4 livrée) ; INTEGRATIONS §3 ; ROADMAP (statut).
- [ ] T5 : `pnpm test`, `pnpm lint`, `pnpm check:size` ; corps de PR selon la checklist (§3 concurrence : courses du §5 ; §4 invariants : « aucune trame après `failed` », « une attente par message »).

## 13. Écartés (une ligne chacun)

- Une seule PR : ≈ 3 800 lignes (H1).
- Colonne `queued_at` : migration pour une ancre que `submitted_at` porte sans ambiguïté tant que le message est `queued` (H2, §9).
- Ancre de Réessayer en mémoire : couplage route → travailleur et course entre `commit` et note (H2).
- Réessayer un message qui n'est pas le dernier sortant : envoi hors d'ordre (H2).
- Laisser Réessayer hors du débit : un code permanent d'avant la trame permet une boucle de Réessayer sans borne, un `attach` chacun (remarque de relecture, H2).
- Une table des Réessayer pour les compter : migration pour un garde-fou qu'un registre en mémoire tient (H2).
- Laisser `unknown → cancelled` refusé depuis `foreign_rows` : 500 et message bloqué sur un reçu `interrupted` (H4).
- Relire `submit_lost`, `gateway_refused`, `restart_in_flight` par le texte du transcript ou par un `prompt.submit` rejoué : preuve insuffisante ou envoi tardif (H6).
- Réécrire `admitted_at` pour l'attente reprise : audit faux (H7).
- Interrompre sur un reçu `queued`, ou sans génération : arrêterait le tour d'un autre (H12).
- Ajouter `prompt.cancel` ou `session.close` à la liste blanche : amendement de L8, hors de cette PR (H5, H13).
- Écrire `cancelled` dans la route Arrêter : seul le reçu `terminal` le prouve (H12).
- Écrire `lost` sur un tour que `resolve_unknown` règle `completed` avec sa réponse : cacherait une réponse produite (H13).
- Abandonner sans la garde des gestes : un Arrêter ou un Clore en vol enverrait sa trame après un Abandonner validé (remarque de relecture, H14).
- Rendre 503 après une écriture validée ou une trame à effet : la réponse dirait « non fait » d'un changement durable (remarque de relecture, H8).
- Des gestes illimités hors des emplacements : un `attach` par clic sans plafond (H8).

## 14. Incohérences et manques du cadrage relevés pour cette PR

1. **§4.5, machine d'état** : `unknown → cancelled` « Arrêter, `reply_timeout` seulement » mélangeait le geste et l'écriture finale d'une relecture ; tranché en H4.
2. **§4.6, Relire sans `admission_id`** : aucune lecture de la liste blanche ne retrouve l'admission (constat 9 de la PR 3) ; le geste n'est plus servi pour ces codes (H6) ; §7.2 à corriger (`readback` admis depuis `reply_timeout`, `foreign_rows` seulement).
3. **§4.5, Réessayer** : l'ancre de la borne d'un message réessayé n'était pas dite (point 6 du §11 du plan de la PR 3) ; H2.
4. **§4.8, Relire → `admitted`** : l'échéance d'une attente reprise n'était pas dite ; H7.
5. **§4.7, Clore** : Hermes peut régler seul un tour `unknown` (dernier client parti) et `resolve_unknown` peut le régler `completed` avec sa réponse (constat 13) ; H13.
6. **§4.7, Arrêter** : un reçu `queued` (notre admission derrière un autre tour) n'était pas traité ; `session.interrupt` arrêterait l'autre tour ; H12.
7. **§7.2** : les gestes qui parlent à Hermes n'avaient ni borne de durée, ni plafond, ni comportement à l'arrêt ; H8.
8. **§9, interface** : « Issue inconnue » + Relire pour `submit_lost`, `restart_in_flight` devient « Issue inconnue » + Abandonner seul ; « Tour perdu » propose Clore avant Abandonner (PR 5).
