# Phase 4 : Inbox et planning (cadrage et lots)

- Phase 4 (ROADMAP, « Inbox et planning »), ouverte le 2026-12-19 à la demande de Loïc (« Lance la phase 4 »). Issue #260. ADR-028 consigne ce cadrage.
- **Statut des choix (I1 à I20, §12)** : rédigés par un subagent, **confirmés par le fil principal le 2026-12-19** sous la délégation totale de Loïc du 2026-11-25 (ADR-024, qui réserve la délégation au fil principal). Quand un choix touche aux données de Loïc, l'option retenue est la plus restreinte et la plus réversible : lecture seule d'abord, périmètre minimal.
- **Ce qui reste à Loïc (ADR-024)** : l'accès Gmail (compte, scope, client OAuth, emplacement du jeton) et tout usage d'un de ses jetons Google par Nexus, celui de l'agenda compris (§7, §15). Ce document propose des options et une recommandation, il ne les choisit pas.
- `CONTEXT.md` est absent à la racine du dépôt. Les décisions viennent de `DECISIONS.md` (ADR-005, -006, -012, -016, -019, -020, -024, -025, -027).
- Lectures faites pour ce cadrage, **en lecture seule** : la documentation de Nexus et son code (`approvals/`, `now.py`, `tasks/`, `permissions.py`, `web/src/App.tsx`, `web/src/now/`) ; dans `%LOCALAPPDATA%\hermes`, les **noms** du dossier et de `cron\` seulement ; le code et la documentation de Hermes Agent installé (`hermes-agent/cron/jobs.py`, `cron/executions.py`, `apps/docs/content/en/user-guide/features/cron.md`, `hermes_cli/cron.py`) ; l'aide de `gog` (`gog --help`, `gog calendar --help`, `gog gmail --help`, aucune commande qui lise un compte) ; les pages publiques de Google sur les scopes Gmail et l'expiration des jetons OAuth. **Rien d'autre n'a été ouvert ni lancé** : ni `jobs.json`, ni `executions.db`, ni la configuration de `gog`, ni un compte Google. Ce que le code n'établit pas est marqué **non vérifié**, avec la PR qui le relève.
- **Aucun connecteur de la session de l'agent** (Gmail, Google Calendar, Drive) ne sert sur la vraie boîte ni sur le vrai agenda de Loïc, ni pour un relevé, ni pour un test, ni pour une preuve.
- Les exemples de ce document sont inventés.

## 0. Ce que la lecture a appris

**Dans Nexus.**

1. Les demandes d'agents ont déjà leur état : table `approvals` (ADR-019), lecture `GET /api/approvals` (filtres `status`, `task`, `limit` ; `expired` calculé à la lecture), écriture `…/answer` et `…/decision`. `GET /api/approvals` ne filtre pas par destinataire (`needs`) : la vue Maintenant (`now.py`, `_asks`) le fait en Python. Le composant `AskCard` et ses brouillons (`askDrafts.ts`) savent répondre et trancher.
2. Les tâches portent `due_at` et `follow_up_at` (DATA-MODEL §2.4). Les deux se posent à la création et par `PATCH` sur toute tâche (`TaskCreate`, `TaskUpdate`, `UPDATABLE`) ; un changement de statut ne porte `follow_up_at` que vers `blocked` (`STATUS_CHANGE_TARGETS`), où une relance ou un plan est exigé. `GET /api/tasks` filtre `due_before` en Python. Aucun planificateur n'existe : Nexus ne relance rien de lui-même (ADR-012).
3. `now.py` montre le motif à suivre pour un instantané cohérent : `BEGIN` explicite, une seule transaction de lecture, `measured_at` lu à l'horloge du serveur (`nexus.clock.now()`).
4. La navigation (`App.tsx`) connaît trois vues : `maintenant`, `travail`, `conversations`.

**Hermes cron sur cette machine.**

5. La documentation de Hermes parle de `~/.hermes/cron/`. Ce dossier **n'existe pas** ici : les dossiers de `~/.hermes` sont `logs`, `notes`, `patches`, `scripts`, `shared` et `state`. Le magasin réel est `%LOCALAPPDATA%\hermes\cron\` (la racine de Hermes sur cette machine, celle de `state.db`, ADR-025), qui contient entre autres `jobs.json`, `executions.db`, `deliveries.db`, `incidents.db`, `ticker_heartbeat`, `ticker_last_success`, des copies `jobs.json.bak-*` et des sorties de jobs, dont un rapport de triage de mails. D'où un réglage explicite, sans repli (I8).
6. `jobs.json` est réécrit par remplacement atomique (`atomic_replace`, `mkstemp_beside` dans `cron/jobs.py`) : un lecteur voit un fichier entier. Clés d'un job vues dans le code : `id`, `name`, `enabled`, `paused`, `state`, `schedule`, `timezone`, `next_run_at`, `last_run_at`, `last_status`, `last_error`, mais aussi `prompt`, `script`, `deliver`, `skills`, `model`, `origin`, `repeat`. **Le prompt d'un job est une donnée sensible**, d'où une liste blanche de clés (I9).
7. `executions.db` est le registre des tentatives (`cron/executions.py`) : table `executions` (`id`, `job_id`, `source`, `process_id`, `pid`, `process_started_at`, `status`, `handoff_pending`, `handoff_started_at`, `claimed_at`, `started_at`, `finished_at`, `error`, puis `delivery_outcome`, `scheduled_instant`, `progress_at` ajoutées par migration). Statuts `claimed`, `running`, puis un terminal immuable `completed`, `failed` ou `unknown` (élargi par `_widen_status_check` : d'autres valeurs peuvent exister). Ouverture par `hermes_cli.sqlite_util.open_db`, `synchronous_full=True`. **Non vérifié** : le mode de journal (WAL ou non), à relever en PR A3a.
8. La CLI n'offre pas de sortie JSON repérée pour `hermes cron list`, et elle porte des sous-commandes qui agissent (`run`, `tick`, `edit`, `pause`…). `hermes cron status` « sonde le magasin » pour savoir s'il est inscriptible. Nexus ne lance donc aucune commande `hermes cron` (I8).

**`gog` (Google).**

9. `gog` v0.41.0 est installé dans `%LOCALAPPDATA%\hermes\bin\gog.exe` (l'outil de Helios) ; sa configuration est dans `%APPDATA%\gogcli\config.json`, trousseau `auto`. C'est son jeton qui couvre `calendar` et `drive.file` (INTEGRATIONS §5, §6). Le scope `calendar` permet de **lire et d'écrire**.
10. L'aide de `gog` montre des garde-fous utiles : `--readonly` (bloque toute requête qui modifie, et fait demander des scopes en lecture seule à `auth add`), `--gmail-no-send` (bloque l'envoi), `--enable-commands-exact` (liste exacte des commandes permises), `--home` ou `GOG_HOME` (racine de configuration, de données et de jetons à part), `--client` (client OAuth nommé), `--account`, `--json --results-only`, `--no-input`, des codes de sortie (0 succès, 3 vide, 4 authentification, 5 introuvable, 6 refusé, 7 limite de débit, 8 réessayable, 10 configuration). Elle montre aussi `--access-token` et la variable `GOG_ACCESS_TOKEN`, que Nexus ne passe jamais et retire de l'environnement. Commandes de lecture de l'agenda : `calendar calendars`, `calendar events`, `calendar event`, `calendar conflicts` ; de Gmail : `gmail search`, `gmail thread …`, `gmail get`. La connexion (`auth add <compte>`) choisit ses services par `--services` (par défaut `user`, **tous** les services utilisateur : Drive, Contacts, etc.) et le scope Gmail par `--gmail-scope` (`full`, `readonly`, `send`, `read-send`) ; `--client` choisit un client OAuth nommé, `auth credentials` en range les identifiants ; le trousseau se règle par `auth keyring` (`auto`, `keychain`, `file`). **Non vérifié** : les options exactes de fenêtre de temps, la forme du JSON, les chemins pointés de `--enable-commands-exact`, les scopes exacts demandés par `--services calendar --readonly`, et surtout **si `--home` isole le jeton quand le trousseau est celui de Windows** (`keychain`) : avec le trousseau `file`, il vit sous la racine ; avec `keychain`, deux racines pourraient partager une entrée.

**Gmail (pages publiques de Google, lues le 2026-12-19).**

11. `gmail.readonly` (lire), `gmail.metadata` (en-têtes et libellés, sans corps), `gmail.compose` (« gérer les brouillons et envoyer »), `gmail.modify` (lire, écrire, envoyer, sans suppression définitive) et `gmail.insert` sont des scopes **restreints** ; `gmail.send` (envoyer seulement) est **sensible** ; `https://mail.google.com/` donne tout, suppression définitive comprise. **Aucun scope Google ne permet des brouillons sans l'envoi** : `compose` et `modify` envoient. L'interdiction d'envoyer sans validation doit donc être tenue par le code de Nexus (I15), pas par le scope.
12. Un client OAuth « Externe » en statut **« Test »** reçoit des jetons d'actualisation qui **expirent au bout de 7 jours**. C'est la durée du critère de sortie : le client doit être publié (§7, D-G4). **Non vérifié** : que `q` soit refusé sous `gmail.metadata` (la page des scopes ne le dit pas).

## 1. Ce que la phase livre

1. **La vue Inbox** (VIEWS §4, « Qu'est-ce qui attend une action de ma part ? ») : les questions et validations des agents (lot A), les invitations et conflits d'agenda (lot B), les mails à traiter avec leur tri, leurs brouillons et leur envoi validé (lot C).
2. **La vue Planning** (VIEWS §5, « Qu'est-ce qui vient ? ») : échéances et relances des tâches, échéances des demandes (lot A), jobs cron de Hermes (lot A), événements de l'agenda (lot B), échéances posées sur les mails (lot C).
3. **L'accès Gmail cadré**, sur un scope validé par Loïc (SECURITY §8).

**Critère de sortie (ROADMAP)** : une semaine de mails et d'agenda traitée depuis Nexus. Preuve proposée : sur 7 jours de suite, chaque fil de la requête de Loïc porte un état de tri posé dans Nexus, les réponses sont parties de Nexus (C3), l'agenda est lu dans Planning et les demandes d'agents sont traitées dans l'Inbox. Elle se compte sans contenu (nombre de tris par jour, d'envois, de demandes traitées). Le critère dépend de l'usage réel de Loïc : seul lui produit cette semaine.

Chaque lot est utilisable seul (ROADMAP, règle 2) : le lot A sert dès sa fusion, sans aucun accès externe.

## 2. Hors de la phase

- Les 12 détections d'« À ne pas oublier » (VIEWS §8), dont « mail en attente » et « job cron non vérifié » : Phase 6. La Phase 4 en fournit les données.
- Toute relance automatique : Nexus affiche les relances prévues, il ne les déclenche pas (ADR-012).
- Créer, modifier ou supprimer un job cron de Hermes, ou en lancer un : Nexus observe (INTEGRATIONS §4).
- Créer ou modifier un événement d'agenda ; seul « répondre à une invitation » est envisagé (B2, sous condition).
- Plusieurs comptes Gmail, d'autres messageries (IMAP), les pièces jointes (noms et tailles seulement, jamais téléchargées), le rendu HTML d'un mail.
- Archiver, étiqueter ou marquer lu dans Gmail : seulement si Loïc choisit `gmail.modify` (§7) ; sinon le tri vit dans Nexus.
- Les approbations de Hermes relayées dans Nexus (ADR-027, L9).

## 3. Ordre des lots et règles communes

**Ordre (I1)** : lot A (sans aucun accès externe), puis lot B (agenda en lecture, jeton Google existant ou dédié), puis lot C (Gmail, après la décision de Loïc). Une seule opération principale à la fois (ROADMAP, règle 3) : les PR d'un lot se suivent ; les réserves de la Phase 3 restent des tâches auxiliaires.

**Règles communes à tous les lots :**

1. **Routes réservées aux humains (I2)** : `/api/inbox` et `/api/planning` répondent 403 `human_only` à tout agent, contrôlé avant toute validation (422) et toute lecture, comme les conversations (ADR-025 D11). Elles porteront des mails et un agenda ; elles le sont dès le lot A pour ne jamais changer de règle. Les agents gardent `GET /api/tasks` et `GET /api/approvals`. Chaque réponse réussie porte `Cache-Control: no-store`.
2. **Sections avec leur provenance (I3)** : chaque route renvoie des sections (`asks`, `tasks`, `cron`, `calendar`, `mail`), chacune avec `source`, `measured_at` et un `state` parmi `ok`, `disabled` (réglage absent), `unavailable` (code fixe) et `unknown` (lecture impossible ou illisible). Une section en échec n'empêche jamais les autres de répondre (ARCHITECTURE §4.4). « Aucune donnée », « tout va bien » et `unknown` restent trois états distincts (VIEWS §9).
3. **Rien n'est lu sans réglage explicite (I4)** : chaque source externe (cron, agenda, mail) a son réglage, sans repli sur `~` ni sur le `PATH`, comme ADR-025 D1. Réglage absent : section `disabled`, aucun processus lancé, aucun fichier ouvert.
4. **Minimisation (I5)** : rien du contenu d'une source externe n'est stocké dans `nexus.db`. Lecture à la demande, cache en mémoire seulement (avec `measured_at`), liste blanche de champs, texte masqué par `nexus.secrets.redact` avant toute réponse, coupé à une longueur fixe. Seuls des états de Nexus (tri d'un mail, brouillons) sont stockés (lot C), avec des références et jamais d'adresse ni d'objet.
5. **Aucun secret (ADR-006)** : aucun jeton Google ni ticket n'entre dans `nexus.db`, un journal, une réponse ou une sauvegarde. Les jetons restent dans le magasin de `gog`. Nexus n'en contrôle que la présence, par le code de sortie d'une commande.
6. **Processus externes** : liste d'arguments sans shell, environnement par liste blanche (ni `NEXUS_*`, ni `GOG_ACCESS_TOKEN`, ni jeton), sans fenêtre de console sous Windows (`CREATE_NO_WINDOW`, mémoire « pas de fenêtre au premier plan »), délai borné puis arbre de processus tué, sortie standard plafonnée, erreur standard jetée sans être lue. Les tests n'appellent qu'un faux exécutable.
7. **Envoi (I15)** : aucun envoi sans le clic de Loïc sur le texte exact, au moment de l'envoi (ADR-027, L15) ; une approbation ne déclenche jamais d'envoi. Aucun test n'envoie quoi que ce soit, même vers un faux réseau (§10).
8. **Fuseau** : les instants sont stockés et échangés en ISO-8601 avec fuseau ; les jours de Planning se découpent en Europe/Paris (DATA-MODEL §1), côté serveur, avec `zoneinfo` : un jour fait 23 h ou 25 h aux changements d'heure.
9. **Interface** : les vues ne parlent qu'à l'API (ADR-017) ; elles se relisent sur les messages temps réel existants (`event`, `task_changed`) et toutes les 60 s, pour que « en retard » suive l'horloge ; aucune animation sans changement de donnée.

## 4. Lot A : sans accès externe

### 4.1 A1 : l'Inbox des demandes d'agents

**Ce que c'est.** Ce qui attend Loïc et seulement cela. Maintenant montre aussi les demandes traitées sur 7 jours et celles sans approbation (avant la migration `0004`) ; l'Inbox ne montre que celles sur lesquelles Loïc peut agir. Les deux vues lisent les mêmes approbations et partagent `AskCard` et ses brouillons : un brouillon commencé dans Maintenant se retrouve dans l'Inbox.

**API.** `GET /api/inbox` (I6), section `asks` :

- `items` : les demandes `question` ou `needs_human` dont `needs` contient `loic`, dont l'auteur n'est pas `loic`, et dont l'approbation est `pending` **effective** (non expirée à `measured_at`). Ordre : échéance la plus proche d'abord (sans échéance en dernier), puis réception la plus ancienne, puis id.
- `expired` : les demandes expirées sans réponse depuis moins de 7 jours, en lecture seule (« à redemander par l'agent », ADR-019 D9).
- Champs repris de `now._asks` et d'`ApprovalOut` (sujet, détail, demandeur, tâche, options, `consequence` « annoncée par », échéance, référence d'approbation). Au plus 200 éléments, `truncated` sinon.
- Les demandes sans approbation sont exclues : on ne peut rien y faire.
- Lecture en une transaction (`BEGIN`, comme `now.snapshot`). Aucune migration.

**Interface.** Vue « Inbox » (`#/inbox`), entre Maintenant et Travail dans la navigation, avec le nombre de demandes en attente. Section « Questions et validations » : les cartes `AskCard` (répondre, valider avec l'option, refuser), puis « Expirées » repliée. Après une réponse, la carte part à la relecture suivante. Un 409 (`approval_expired`, conflit de version, déjà tranchée ailleurs) s'explique sur la carte et relit la liste sans perdre le brouillon. Les sections des lots B et C s'ajoutent sous celle-ci.

**Tests d'abord.**

- Échéance égale à `measured_at` : `expired` (bornes comprises, ADR-019 D4) ; échéance une seconde après : `items`.
- Demande adressée à `helios` seul : absente ; demande de `loic` à `loic` : absente ; demande sans approbation : absente.
- Demande tranchée entre deux lectures : absente de la seconde ; réponse depuis l'Inbox à une demande déjà tranchée dans un autre onglet : 409 affiché, brouillon gardé.
- Expirée il y a 7 jours et une seconde : absente.
- Jeton d'agent : 403 `human_only` avant le 422 d'un paramètre invalide ; `no-store` sur 200.
- Ordre stable à échéances égales ; 201 demandes : 200 et `truncated`.
- Vue : état vide (« Rien n'attend de réponse »), chargement, erreur avec la dernière liste signalée périmée, verrouillage (VIEWS §9).

### 4.2 A2 : le Planning des tâches et des demandes

**API.** `GET /api/planning?from=<date>&days=<n>` (I7) : `from` est un jour (AAAA-MM-JJ) en Europe/Paris, aujourd'hui par défaut ; `days` de 1 à 62, 14 par défaut. Le serveur calcule la fenêtre `[from 00:00 Paris, from + days 00:00 Paris[`. Sections `tasks` et `asks` :

- `due` : `due_at` dans la fenêtre, tâches ni `done` ni `dropped`.
- `follow_up` : `follow_up_at` dans la fenêtre, tâches ni `done` ni `dropped`, quel que soit leur statut (il se pose sur toute tâche, §0 point 2) ; l'élément porte le statut de la tâche, pour qu'une relance de blocage se distingue d'une autre.
- `asks_due` : l'échéance des demandes `pending` adressées à `loic`.
- `overdue` : toutes les échéances et relances passées (avant `measured_at`) de tâches ouvertes, sans borne basse.
- Chaque élément : `kind`, instant, référence (`nx-task-<n>` ou `nx-appr-<n>`), titre ou sujet, statut, agent principal. Au plus 500 éléments, `truncated` sinon.
- Une transaction, aucune migration. Nexus ne relance rien : « Relance prévue », jamais « sera relancé ».

**Interface.** Vue « Planning » (`#/planning`) : « En retard », « Aujourd'hui », « Demain », puis un groupe par jour, chacun avec la date en clair. Un élément ouvre sa tâche (`#/travail/nx-task-<n>`) ou l'Inbox. Sélecteur de fenêtre (7, 14 ou 31 jours). Les jours vides de la fenêtre ne s'affichent pas ; une fenêtre vide le dit.

**Tests d'abord.**

- Changements d'heure : fenêtre qui contient le 2027-03-28 (jour de 23 h) et le 2027-10-31 (jour de 25 h) ; une échéance à 02:30 heure de Paris le 2027-10-31 tombe dans ce jour, une seule fois.
- Bornes : échéance à `from` 00:00 Paris incluse, à la fin de la fenêtre exclue ; `due_at` donné avec un autre décalage, normalisé.
- Tâche `done` ou `dropped` avec échéance passée : ni en retard ni dans la fenêtre.
- `follow_up_at` posé par `PATCH` sur une tâche `todo` : présent, avec son statut ; sur une tâche `done` ou `dropped` : absent.
- Échéance passée d'une heure : `overdue`, pas `due`.
- `days=0`, `days=63`, `from` mal formé : 422 sans recopier la valeur.
- Jeton d'agent : 403 `human_only`.

### 4.3 A3 : les jobs cron de Hermes, en lecture

**Réglage (I8).** `NEXUS_CRON_HERMES_DIR`, chemin absolu d'un dossier nommé exactement `cron` (ici `%LOCALAPPDATA%\hermes\cron`). Sans réglage : section `cron` `disabled`. Chemin relatif, mal nommé, lien ou point de jonction (contrôlés avant résolution, comme ADR-025 D1) : refus au démarrage, message fixe qui ne recopie pas le chemin. Seuls `jobs.json` et `executions.db` (et leurs `-wal`/`-shm` pour la vérification de présence) sont touchés, jamais `jobs.json.bak-*`, les sorties de jobs ni les autres bases.

**Lecture de `jobs.json` (I9).** À la lecture de `/api/planning`, au plus une fois par 30 s (cache en mémoire avec `measured_at`). Contrôle `lstat` (fichier ordinaire, sans lien, `st_nlink == 1`), ouverture, `fstat` de même identité, 4 Mio au plus, UTF-8 strict, JSON. Champs gardés par job : `id`, `name` (masqué, coupé à 120), `enabled`, `paused`, `state`, la forme affichable de `schedule` (**non vérifié** : sa forme, relevée en A3a), `timezone`, `next_run_at`, `last_run_at`, `last_status`, `last_error` (masqué, coupé à 300). **Jamais gardés ni journalisés** : `prompt`, `script`, `deliver`, `skills`, `model`, `origin`, `repeat`, ni toute autre clé. Fichier illisible, trop gros ou au JSON invalide : section `unknown`, la dernière lecture réussie reste affichée et signalée périmée.

**Lecture de `executions.db` (I10).** Les règles de `state.db` (ADR-025 D8 et sa note P1) : URI `Path.as_uri()` avec `?mode=ro`, `PRAGMA query_only`, aucun `PRAGMA` d'écriture, colonnes nommées (`job_id`, `status`, `claimed_at`, `started_at`, `finished_at`, `scheduled_instant`, `delivery_outcome`), jamais `error`, `pid`, `process_id`. Si la base est en WAL et que `-wal` ou `-shm` manque, elle n'est pas ouverte (`unavailable`, `hermes_idle`) : une connexion en lecture seule les créerait. Connexion fermée après chaque lecture. Un statut hors de `claimed`, `running`, `completed`, `failed`, `unknown` est montré comme `unknown` avec sa valeur brute (ADR-005).

**Note du 2026-12-20 (PR A3a, addendum d'ADR-028).** Le relevé montre que `executions.db` ne peut pas s'ouvrir en `mode=ro` sans créer `-wal` et `-shm` (base WAL sans compagnons au repos) : la PR A3a lit **`jobs.json` seulement** (condition d'arrêt §13.2, « jobs seulement ») ; `executions.db` n'est ni ouverte ni même `lstat`-ée, et les comptes d'exécutions attendent une PR ultérieure. Le relevé montre aussi deux statuts de plus dans le CHECK d'`executions.status`, `cancelled` (arrêt par l'opérateur) et `missed` (occurrence sautée par le planificateur) : quand les exécutions seront lues, ils seront **comptés à part**, pas comme `unknown`. La liste blanche de `jobs.json` perd `paused` et `timezone` (absents de tous les jobs) et gagne `paused_at`, réduit à sa présence (plan A3a C3).

**Ce qui est affiché.** Par job : nom, actif ou en pause, prochain run (ou « en retard depuis … » si `next_run_at` est passé de plus de 15 minutes, la règle de Hermes), dernier run et son issue, échecs et `unknown` des 7 derniers jours. Jamais de « OK » inventé (INTEGRATIONS §4) : un job sans exécution lue n'a pas d'issue. L'état du planificateur (`ticker_heartbeat`, `ticker_last_success`) n'est affiché que si le relevé A3a en établit la forme ; sinon rien n'est dit sur lui.

**Relevé A3a (formes et comptes seulement, aucune valeur affichée).** Clés présentes au premier niveau et par job, type de chaque clé lue, forme de `schedule`, nombre de jobs, présence de `-wal`/`-shm` (mode de journal), colonnes de `executions` par `PRAGMA table_info` sur une connexion `mode=ro` (seulement si `-wal` et `-shm` existent). Condition d'arrêt : §13.

**Tests d'abord** (fichiers construits à l'exécution, jamais les vrais).

- Un `prompt` qui contient un faux secret construit à l'exécution : absent de la réponse et des journaux ; une clé inconnue : ignorée.
- Lien, point de jonction, lien physique, dossier mal nommé : refus avant toute lecture.
- `jobs.json` de 4 Mio et un octet, JSON tronqué, UTF-8 invalide : `unknown`, dernier état périmé gardé.
- `executions.db` en WAL tenue par un écrivain : octets, `mtime` et taille du `-wal` inchangés après la lecture, aucun `-journal` ; `-wal` absent : non ouverte.
- `next_run_at` passé de 14 min 59 s : à venir ; de 15 min 01 s : en retard.
- Statut inconnu de Hermes : `unknown` avec la valeur brute.
- Aucun processus `hermes` lancé (le test échoue si un sous-processus part).

## 5. Lot B : l'agenda Google, en lecture

**Accès (I11).** Par `gog`, jamais par un client Google dans Nexus : le jeton reste dans le magasin de `gog`, Nexus n'en lit rien (ADR-006). Réglages : `NEXUS_GOG_BIN` (obligatoire, aucun repli sur le `PATH`), `NEXUS_GOG_HOME` (racine de `gog` dédiée à Nexus, si Loïc retient cette option, §7), `NEXUS_GOG_ACCOUNT`, `NEXUS_CALENDAR_IDS` (liste explicite d'agendas, aucun par défaut). Sans `NEXUS_GOG_BIN` ou sans agenda : section `disabled`.

**Quel jeton.** C'est à Loïc de le dire (ADR-024, « tout jeton ») : soit le jeton existant de Helios (scope `calendar`, lecture et écriture, qui ferait de Nexus un nouvel utilisateur d'un jeton de Loïc), soit un jeton dédié à Nexus en lecture seule, obtenu une fois par Loïc dans une racine `gog` à part, avec des services nommés (jamais le `user` par défaut, qui ouvre tous les services) : `gog --home <racine de Nexus> --client <client de Nexus> auth add <compte> --services calendar,gmail --gmail-scope readonly --readonly` (§7, D-G3 ; forme à confirmer au relevé de B1a, avec l'aide seulement). Le code du lot se fait et se teste avec un faux `gog` sans attendre ; seule l'activation sur le vrai agenda attend sa réponse.

**Ligne de commande.** Chaque appel porte `--readonly`, `--no-input`, `--json`, `--results-only`, `--color never`, `--enable-commands-exact` avec les seules commandes de lecture (`calendar.calendars`, `calendar.events` ; **non vérifié** : leur écriture en chemins pointés, relevée en B1a), `--home` et `--account` si réglés ; jamais `--access-token`, `auth`, `login`, `logout`, `-y`, `--force` ni une commande d'écriture. `GOG_ACCESS_TOKEN` et toute variable `GOG_*` autre que `GOG_HOME` sont retirées de l'environnement. Délai de 20 s puis arbre tué ; sortie standard plafonnée à 4 Mio ; codes de sortie traduits en codes fixes (3 → section vide, 4 → `unavailable` `auth`, 7 → `unavailable` `rate_limited`, autres → `unavailable` `gog_error`).

**Ce qui est gardé (I12).** Par événement : référence `gcal:<agenda>/<événement>` (refusée si `redact` la changerait), titre (masqué, coupé à 200), début, fin, journée entière, statut (`confirmed`, `tentative`, `cancelled`), réponse de Loïc (`needsAction`, `accepted`, `tentative`, `declined`), lien vers l'origine. **Jamais** : description, participants, lieu, visioconférence, pièces jointes. Rien n'est stocké : cache en mémoire de 60 s par fenêtre.

**Ce qui est affiché.** Planning : les événements de la fenêtre, à côté des tâches. Inbox, section « Agenda » : les invitations sans réponse à venir (`needsAction`, non annulées) et les conflits (deux événements non annulés qui se chevauchent, hors journées entières et hors événements déclinés). Répondre reste dans Google tant que B2 n'est pas livré : la carte ouvre l'événement à sa source.

**B2, sous condition : répondre à une invitation.** Écriture (`calendar respond`), donc un jeton qui écrit (pas le `--readonly`) et une décision de Loïc. Le go est le clic sur l'action exacte (événement, réponse), relue ensuite par `calendar event` (read-back, ARCHITECTURE §4.5). Rien n'est cadré plus loin tant que Loïc ne l'a pas demandé.

**Tests d'abord** (faux `gog`, comme le faux `hermes` des tests du chat).

- Argv exact : `--readonly` et `--enable-commands-exact` toujours présents, jamais `--access-token` ; environnement sans `GOG_ACCESS_TOKEN` ni `NEXUS_*` même semés.
- Codes de sortie 3, 4, 7, 10, délai dépassé, sortie de 4 Mio et un octet, JSON invalide : sections attendues, aucun texte de `gog` recopié.
- Événement d'une journée entière le 2027-03-28 ; événement qui passe minuit ; événement annulé : absent.
- Conflit : chevauchement d'une minute oui, événements bout à bout non, l'un décliné non.
- Faux secret dans un titre : masqué ; description semée : absente de la réponse.
- Sans `NEXUS_CALENDAR_IDS` : `disabled`, aucun processus.

## 6. Lot C : Gmail

Le lot C attend la décision de Loïc (§7). Le cadrage suppose l'option recommandée (`gog` dans une racine dédiée, `gmail.readonly`, puis `gmail.send`) ; si Loïc en choisit une autre, la PR C0 amende ce paragraphe avant tout code.

**C1, lecture et tri (I13).**

- Liste : `gmail search` sur une requête réglée (`NEXUS_MAIL_QUERY`, `in:inbox` par défaut), 25 fils par page, champs gardés : référence `gmail:<thread>` (DATA-MODEL §1), expéditeur (nom et adresse, masqués), objet (masqué, coupé à 200), date, nombre de messages, non lu. **Aucun extrait** dans la liste.
- Fil ouvert : partie `text/plain` seulement, masquée, coupée à 20 000 caractères ; un mail sans partie texte affiche « Ouvrir dans Gmail ». Jamais de HTML rendu, d'image distante ni de lien cliquable (texte seulement). Pièces jointes : nom et taille.
- Rien du contenu n'est stocké, `no-store` sur chaque réponse, rien sur le WebSocket ni dans le journal d'événements.
- **Tri dans Nexus** : migration `0013_mail_triage` (numéro au moment de la PR, réversible par `drop_table`), table `mail_triage` (`thread_ref` unique, `state` parmi `to_process`, `waiting`, `done`, `due_at`, `follow_up_at`, `updated_at`, `version`). Aucun objet, aucune adresse. Un fil sans ligne est « nouveau ». Gmail n'est pas modifié (pas de `gmail.modify`) : un fil trié reste non lu dans Gmail. Données de vérité, gardées par les sauvegardes (des références seulement).
- **Tâche née d'un mail** : `origin_message_ref = gmail:<thread>/<message>`, titre et objectif saisis par Loïc, rien recopié (ADR-025 D12) ; une règle de plus dans `conversations/refs.py`. Pas de migration de `tasks`.
- Inbox, section « Mails » : les fils nouveaux et `to_process`, puis `waiting` dont la relance est passée. Planning : `due_at` et `follow_up_at` des fils.

**C2, brouillons (I14).** Migration `0014_mail_drafts` (réversible), table `mail_drafts` (`nx-maildraft-<n>`, `thread_ref`, message auquel on répond, `body` masqué, `state`, `client_key`, horodatages, `version`). Aucune adresse stockée : les destinataires se calculent à l'envoi depuis le dernier message du fil. Ce qui est stocké est ce qui sera envoyé, masqué ; quand le masquage change le texte, la confirmation porte l'empreinte SHA-256 du texte masqué (ADR-027, L3). Données de vérité, sensibles, gardées par les sauvegardes comme le chat (SECURITY §2), réservées aux humains. Les brouillons restent dans Nexus : aucun brouillon Gmail (cela exigerait `compose`).

**C3, envoi validé (I15).**

- Exige `gmail.send` (connexion de Loïc). Le go est le clic de Loïc sur le texte exact et les destinataires affichés, au moment de l'envoi ; aucun envoi différé, aucune approbation ne déclenche d'envoi, aucune retentative automatique.
- Machine d'état : `draft` → `sending` (écrit avant l'appel) → `sent`, `failed` (refus prouvé avant envoi) ou `unknown` (réponse perdue). Un brouillon n'est jamais envoyé deux fois.
- Nexus pose son propre `Message-ID` ; la relecture cherche ce message dans les envoyés (`rfc822msgid:`). **Non vérifié** : que `gog gmail send` laisse poser un `Message-ID` (relevé en C0, aide seulement) ; sinon la relecture se fait sur l'identifiant de message que rend l'envoi, et une réponse perdue reste `unknown` jusqu'au geste de Loïc.
- L'envoi demande une seconde connexion de Loïc avec `--gmail-scope read-send`, sans `--readonly` (qui bloque toute requête qui modifie) ; seul le module d'envoi appelle `gog` sans `--readonly`. Elle conclut `sent` ou laisse `unknown` jusqu'à un geste de Loïc. 30 envois par heure au plus.
- Tous les autres appels de `gog` portent `--gmail-no-send` ; un test exige que seul le module d'envoi construise une commande d'envoi.
- Preuve réelle : lancée par le fil principal avec le go de Loïc, une réponse de Loïc à un mail qu'il s'est envoyé à lui-même ; jamais par la CI.

**Tests d'abord (C).** Faux `gog` seulement ; HTML seul → « Ouvrir dans Gmail » sans rendu ; faux secret dans un corps → masqué ; pièce jointe jamais téléchargée (aucune commande `attachment`) ; tri concurrent dans deux onglets → 409 de version ; double clic d'envoi → un seul appel ; réponse perdue → `unknown` puis relecture `sent` ; `--gmail-no-send` sur toute commande hors envoi ; migration montée et descendue à vide et avec des lignes.

## 7. Décision ouverte : l'accès Gmail (à Loïc)

ADR-024 laisse à Loïc ses connexions et ses jetons, l'OAuth Gmail nommément. L'agent propose ; Loïc choisit. Recommandations marquées **(recommandé)**.

**D-G1, quel compte.**

| Option | Pour | Contre |
|---|---|---|
| a. Le compte que Loïc traite chaque jour **(recommandé)** | c'est celui du critère de sortie | données réelles dès la première lecture |
| b. Un compte de test d'abord, puis le principal | relevé et preuve sans la vraie boîte | deux connexions ; le critère ne se prouve que sur le principal |
| c. Plusieurs comptes | — | hors de la phase |

**D-G2, quel scope.**

| Option | Permet | Contre |
|---|---|---|
| a. `gmail.readonly` pour C1 et C2, puis `gmail.send` ajouté pour C3 **(recommandé)** | lire, trier dans Nexus, brouillons dans Nexus, puis envoyer | le tri ne se voit pas dans Gmail ; deux connexions |
| b. `gmail.readonly` + `gmail.send` dès le départ | une seule connexion | le pouvoir d'envoyer existe avant le code qui le borne |
| c. `gmail.compose` | brouillons dans Gmail, envoi | restreint ; envoie aussi ; selon la description de Google (« gérer les brouillons et envoyer »), ne donne pas la lecture de la boîte, il faudrait `readonly` en plus |
| d. `gmail.modify` | lire, archiver, étiqueter, marquer lu, envoyer | le plus large hors suppression ; à prendre seulement si Loïc veut le tri visible dans Gmail |
| e. `gmail.metadata` | en-têtes sans corps | ne permet pas de lire un mail pour y répondre |
| f. `https://mail.google.com/` | tout, suppression définitive comprise | écarté |

Écartée aussi : lire la sortie des triages de mails de Helios (un rapport de triage existe dans `cron\`). Ce serait lire des mails par une porte de côté, sur un texte produit par un modèle, sans action possible par mail.

**D-G3, l'agenda dans la même connexion.**

| Option | Pour | Contre |
|---|---|---|
| a. Une racine `gog` dédiée à Nexus, connectée par Loïc avec l'agenda et Gmail en lecture seule (`auth add <compte> --services calendar,gmail --gmail-scope readonly --readonly`) **(recommandé)** | une seule connexion pour B et C, en lecture seule ; le jeton de Helios n'est ni réutilisé ni élargi | une connexion à faire ; scopes exacts demandés non vérifiés (relus à la connexion, §13) |
| b. L'agenda sur le jeton existant de Helios, Gmail à part | le lot B démarre sans connexion nouvelle | Nexus devient un nouvel utilisateur d'un jeton qui écrit (`calendar`) |
| c. Pas d'agenda dans Nexus | — | la moitié du critère de sortie tombe |

**D-G4, qui crée le client OAuth, et son statut.**

| Option | Pour | Contre |
|---|---|---|
| a. Loïc crée un projet Google Cloud et un client « Application de bureau » pour Nexus, **publié** (pas en « Test ») **(recommandé)** | révocable seul ; quotas séparés | quelques minutes dans la console ; **non vérifié** : qu'un client publié mais non validé par Google, avec des scopes restreints, marche pour son seul propriétaire avec un simple avertissement à la connexion (à lire dans la documentation de Google avant que Loïc le crée) |
| b. Le client que `gog` utilise déjà pour Helios | aucune création | révocation et quotas partagés avec Helios |
| c. L'agent le crée | — | exclu : création d'un accès au nom de Loïc (ADR-024) |

En « Test », un client externe reçoit des jetons qui expirent au bout de 7 jours (§0, point 12) : la semaine du critère se couperait.

**D-G5, où vit le jeton.**

| Option | Pour | Contre |
|---|---|---|
| a. Dans la racine `gog` dédiée à Nexus (`NEXUS_GOG_HOME`), hors de `nexus.db` et des sauvegardes, trousseau `file` sous cette racine ou trousseau de Windows **(recommandé)** | Nexus ne lit jamais le jeton (ADR-006), comme le `CODEX_HOME` de Nexus | dépend de `gog` ; **non vérifié** : qu'avec le trousseau de Windows deux racines ne partagent pas une entrée (sinon Helios verrait le jeton de Nexus) ; relevé en B1a : `gog --home <racine> auth list` ne doit lister que le compte de Nexus |
| b. Dans le magasin existant de `gog` (celui de Helios) | rien à créer | Helios recevrait l'accès Gmail |
| c. Dans le coffre de Windows, lu par le serveur de Nexus | pas de processus externe | Nexus tiendrait un jeton durable en mémoire : exception à ADR-006, à décider explicitement |
| d. Dans `nexus.db` ou un fichier de `NEXUS_DATA_DIR` copié par les sauvegardes | — | exclu (ADR-006) |

## 8. Données et migrations

| Lot | Migration | Ce qui est stocké |
|---|---|---|
| A1, A2 | aucune | rien de nouveau |
| A3 | aucune | rien (cache en mémoire) |
| B1 | aucune | rien (cache en mémoire) |
| C1 | `0013_mail_triage`, réversible | références de fils, état de tri, échéances |
| C2 | `0014_mail_drafts`, réversible | texte des brouillons, masqué |

Chaque migration a son test de montée et de descente (motif des tests de migration existants) ; `tasks` ne change pas. I5 contredit trois passages existants, qui **seront amendés** par la PR qui livre chaque source (A3a pour `CronJob`, B1a pour `CalendarEvent`, C1a pour `MailThread`) : DATA-MODEL §2.12 (« entités externes indexées » : elles seront lues à la demande, pas indexées), DATA-MODEL §6 (« Mails : lit, indexe ») et ARCHITECTURE §3.3 (index des données externes).

## 9. Invariants de sécurité (à tester dans chaque lot)

1. Aucun secret stocké (ADR-006) : aucun jeton Google dans `nexus.db`, un journal, une réponse ou une sauvegarde ; un faux secret semé dans un titre, un corps ou un prompt de job n'apparaît nulle part en clair.
2. Minimisation : liste blanche de champs par source ; le contenu des mails n'est jamais stocké ; les brouillons, seule exception, sont le texte de Loïc.
3. Aucun envoi sans validation : clic sur le texte exact, `--gmail-no-send` partout ailleurs, un seul module d'envoi, aucune retentative automatique.
4. Rien n'est envoyé depuis les tests : faux `gog` seulement, aucun réglage réel dans la configuration des tests.
5. Lecture seule des fichiers de Hermes : aucune commande `hermes cron`, aucune écriture dans `cron\`, base ouverte en `mode=ro`.
6. Routes réservées aux humains, `no-store`, rien sur le WebSocket ni dans le journal d'événements pour les données de mail et d'agenda.
7. Réglage explicite par source, sans repli ; réglage absent : rien de lancé ni d'ouvert.

## 10. Tests : règles communes

- Les cas limites sont écrits avant le code (AGENTS.md), PR par PR, à partir des listes des §4 à §6.
- Faux exécutables (`gog`, aucun `hermes`) construits par les tests ; fichiers de Hermes construits à l'exécution ; faux secrets construits à l'exécution (`"ghp_" + "A" * 36`).
- Un e2e Playwright par vue (Inbox, Planning), sur des données semées et le faux `gog`.
- Horloge figée (`nexus.clock`) pour les bornes et les changements d'heure.

## 11. Découpage en PR

Chaque PR part de `master` à jour, sur sa branche, et ne dépend d'aucune PR ouverte (règle de Loïc du 2026-10-17). Chaque fichier reste sous 400 lignes (600 pour un test).

| PR | Branche | Contenu | `architect` avant `implementer` | Docs mises à jour |
|---|---|---|---|---|
| 0 | `docs/phase4-cadrage` | ce cadrage, ADR-028, ROADMAP | — | DECISIONS, ROADMAP |
| A1a | `feat/260-inbox-api` | `GET /api/inbox` (section `asks`), règle `human_only`, `no-store` | **oui** (permissions, contrat des sections) | SECURITY §3, VIEWS §4 |
| A1b | `feat/260-inbox-vue` | vue Inbox, navigation, `AskCard` réutilisé, e2e | non | VIEWS §4 |
| A2a | `feat/260-planning-api` | `GET /api/planning` (tâches, demandes), fenêtre en Europe/Paris | non | VIEWS §5 |
| A2b | `feat/260-planning-vue` | vue Planning, e2e | non | VIEWS §5 |
| A3a | `feat/260-cron-hermes-lecture` | relevé A3a, réglage, lecteurs de `jobs.json` et `executions.db`, section `cron` | **oui** (base vivante d'un autre outil, données sensibles) | INTEGRATIONS §4, SECURITY §2, ARCHITECTURE §3.2, §3.3, DATA-MODEL §2.12 |
| A3b | `feat/260-planning-cron-vue` | jobs cron dans Planning | non | VIEWS §5 |
| B1a | `feat/260-agenda-lecture` | relevé de `gog` (aide seulement), client `gog`, réglages, sections `calendar` | **oui** (processus externe, jeton) | INTEGRATIONS §6, SECURITY §2, §4, DATA-MODEL §2.12 |
| B1b | `feat/260-agenda-vue` | agenda dans Planning, invitations et conflits dans l'Inbox | non | VIEWS §4, §5 |
| B2 | `feat/260-agenda-reponse` | *sous condition* : répondre à une invitation, validé, relu | **oui** | SECURITY §4 |
| C0 | `docs/260-acces-gmail` | décision de Loïc consignée (addendum à ADR-028), relevé de `gog gmail` après sa connexion | — | DECISIONS, INTEGRATIONS §5 |
| C1a | `feat/260-mail-lecture` | lecture des fils, minimisation | **oui** (données sensibles, jeton) | INTEGRATIONS §5, SECURITY §2, DATA-MODEL §2.12, §6 |
| C1b | `feat/260-mail-tri` | migration `0013_mail_triage`, tri, tâche née d'un mail | **oui** (migration) | DATA-MODEL |
| C1c | `feat/260-mail-vue` | mails dans l'Inbox et le Planning | non | VIEWS §4 |
| C2a | `feat/260-mail-brouillons` | migration `0014_mail_drafts`, API, confirmation de masquage | **oui** (migration, invariant) | DATA-MODEL, SECURITY |
| C2b | `feat/260-mail-brouillons-vue` | saisie et liste des brouillons | non | VIEWS §4 |
| C3a | `feat/260-mail-envoi` | envoi validé, machine d'état, relecture | **oui** (envoi, concurrence) | SECURITY §4, INTEGRATIONS §5 |
| C3b | `feat/260-mail-envoi-vue` | geste d'envoi, états, preuve réelle par le fil principal | non | VIEWS §4 |

Compte : 1 PR de cadrage, 6 pour le lot A, 2 pour le lot B (plus 1 sous condition), 8 pour le lot C. Les lots B et C peuvent ouvrir une issue chacun, liée à #260.

## 12. Choix de l'agent (confirmés par le fil principal le 2026-12-19 sous ADR-024)

- **I1** : ordre A → B → C. Raison : la valeur arrive sans accès externe ; chaque accès s'ajoute après une décision.
- **I2** : `/api/inbox` et `/api/planning` réservées aux humains dès le lot A, `no-store`. Raison : elles porteront mails et agenda ; une règle qui ne change pas.
- **I3** : sections avec provenance et état ; une section en échec ne bloque pas les autres. Raison : VIEWS §9, ARCHITECTURE §4.4.
- **I4** : réglage explicite par source, sans repli. Raison : ADR-025 D1.
- **I5** : aucun contenu externe stocké ; lecture à la demande, cache en mémoire. Raison : minimisation (INTEGRATIONS §5) ; aucun index à purger.
- **I6** : l'Inbox ne montre que ce qui attend une action ; elle partage `AskCard` et ses brouillons avec Maintenant. Raison : une question, une vue (VIEWS, principe).
- **I7** : fenêtre de Planning en jours de Paris, 14 jours par défaut, 62 au plus ; « en retard » sans borne basse. Raison : DATA-MODEL §1 ; rien d'oublié derrière la fenêtre.
- **I8** : cron lu en fichiers, sous `NEXUS_CRON_HERMES_DIR`, jamais par la CLI. Raison : la CLI agit ou sonde en écrivant ; le dossier réel diffère de la documentation.
- **I9** : liste blanche de clés de `jobs.json` ; jamais le prompt. Raison : le prompt d'un job est sensible.
- **I10** : `executions.db` en `mode=ro`, jamais ouverte sans `-wal`/`-shm` en WAL. Raison : leçon P1 du lot 1 (ADR-025).
- **I11** : l'agenda par `gog --readonly` et une liste exacte de commandes ; jeton choisi par Loïc. Raison : pas de jeton dans Nexus ; le scope `calendar` écrit, le garde-fou de `gog` le bride.
- **I12** : champs d'événement minimaux (ni description, ni participants, ni lieu). Raison : minimisation ; à élargir sur demande.
- **I13** : tri des mails dans Nexus, pas dans Gmail ; liste sans extrait ; texte seul. Raison : pas de `gmail.modify` ; pas de HTML rendu.
- **I14** : brouillons dans Nexus, sans adresse stockée. Raison : aucun scope de brouillons sans envoi.
- **I15** : un seul module d'envoi, clic sur le texte exact, `--gmail-no-send` partout ailleurs, `Message-ID` de Nexus pour la relecture. Raison : SECURITY §4, ADR-027 L15.
- **I16** : migrations `0013` et `0014` réversibles, `tasks` inchangée. Raison : ROADMAP, règle 5.
- **I17** : B2 (répondre à une invitation) seulement si Loïc le demande. Raison : écriture dans un agenda partagé (SECURITY §4).
- **I18** : `architect` pour A1a, A3a, B1a, B2, C1a, C1b, C2a, C3a. Raison : permissions, base vivante, jeton, migration, envoi (AGENTS.md).
- **I19** : preuves réelles (lecture d'agenda, lecture de mails, un envoi) lancées par le fil principal avec le go de Loïc, jamais par la CI. Raison : ADR-023 D8, ADR-027 L22.
- **I20** : aucun connecteur de la session de l'agent sur les vraies données de Loïc. Raison : ce n'est pas un accès qu'il a donné à Nexus.

## 13. Conditions d'arrêt

1. **A3a** : si `jobs.json` n'a pas les clés de la liste blanche, si sa forme varie d'un job à l'autre au point de ne pas savoir lire `next_run_at`, ou si `executions.db` n'a pas les colonnes lues : la PR s'arrête, notée dans l'issue, aucune clé n'est ajoutée sans relevé.
2. **A3a** : si la lecture en `mode=ro` change `executions.db` ou son `-wal` (test sous écrivain), le cron se lit sans `executions.db` (jobs seulement) ou le lot s'arrête.
3. **B1a** : si `gog` n'a pas de commande de lecture d'événements en JSON, si `--readonly` ou `--enable-commands-exact` ne bloquent pas une commande d'écriture (vérifié avec le faux `gog` et l'aide seulement, puis à la première lecture réelle), on s'arrête avant l'activation.
4. **B1a** : si le jeton qu'utilisera Nexus a un scope plus large que celui que Loïc a choisi (services autres que l'agenda et Gmail, agenda ou Gmail en écriture alors que la lecture seule était choisie, relus par `gog --home <racine> auth list` à la connexion), Nexus n'est pas branché et Loïc refait la connexion. Si `gog --home <racine> auth list` montre aussi le compte de Helios (trousseau partagé), on s'arrête : D-G5 est rouvert.
5. **C0** : sans réponse de Loïc sur D-G1 à D-G5, aucun code du lot C n'est écrit au-delà de ce cadrage.
6. **C1a** : si le scope obtenu dépasse celui que Loïc a choisi (relu à la connexion), Nexus n'est pas branché et Loïc refait la connexion.
7. **C3a** : si la relecture par `rfc822msgid:` ne retrouve pas un message envoyé lors de la preuve réelle, l'envoi reste désactivé et `unknown` ne se résout que par Loïc.

## 14. Fichiers et tailles

Nouveaux (serveur, chacun visé sous 250 lignes) : `server/src/nexus/inbox/` (`api.py`, `queries.py`), `server/src/nexus/planning/` (`api.py`, `queries.py`, `window.py`), `server/src/nexus/cron_hermes/` (`settings.py`, `jobs_reader.py`, `executions_reader.py`), `server/src/nexus/google/` (`settings.py`, `gog_cli.py`, `calendar.py`, puis `mail_read.py`, `mail_send.py`), `server/src/nexus/mail/` (`models.py`, `triage.py`, `drafts.py`, `api.py`) ; migrations `0013_mail_triage.py`, `0014_mail_drafts.py`.

Modifiés (taille actuelle) : `server/src/nexus/app.py` (305 : routeurs ; rien d'autre), `server/src/nexus/permissions.py` (109), `server/src/nexus/config.py` (351 : un appel par module de réglages, jamais les réglages eux-mêmes), `server/src/nexus/conversations/refs.py` (règle `gmail:`), `web/src/App.tsx` (138 : deux vues).

Interface : `web/src/inbox/`, `web/src/planning/` ; `web/src/now/AskCard.tsx` (233) réutilisé sans changement si possible.

Tests : `server/tests/test_inbox_*.py`, `test_planning_*.py`, `test_cron_hermes_*.py`, `test_gog_*.py`, `test_mail_*.py`, `server/tests/gog_support.py` (faux `gog`) ; tests Vitest des deux vues ; deux e2e.

## 15. Questions pour Loïc (groupées)

Le lot A ne demande rien. Pour la suite, cinq réponses courtes suffisent ; chaque question a une recommandation (§7) :

1. **Compte Gmail** : lequel traite-t-on ? Recommandé : ton compte de tous les jours, un seul.
2. **Scope Gmail** : lecture seule d'abord (`gmail.readonly`), puis l'envoi (`gmail.send`) quand l'envoi validé est prêt ? Ou veux-tu que le tri se voie dans Gmail (`gmail.modify`, plus large) ?
3. **Agenda** : on l'inclut dans la même connexion dédiée à Nexus, en lecture seule (`calendar.readonly`) ? Ou Nexus peut-il lire ton agenda par le jeton `gog` actuel de Helios (qui peut aussi écrire) en attendant ?
4. **Client OAuth** : tu crées un client « Application de bureau » pour Nexus dans ta console Google, publié (pas en « Test », sinon le jeton expire au bout de 7 jours) ? Ou on réutilise celui de `gog` ?
5. **Jeton** : il vit dans une racine `gog` à part, réservée à Nexus, où tu te connectes une fois (`gog --home <racine> --client <client> auth add <compte> --services calendar,gmail --gmail-scope readonly --readonly`, forme exacte donnée au moment voulu) ; Nexus ne le lit jamais. D'accord ?

Et une question annexe : veux-tu pouvoir répondre aux invitations depuis Nexus (B2), ce qui demande un jeton qui écrit dans l'agenda ?
