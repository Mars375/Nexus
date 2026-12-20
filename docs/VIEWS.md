# VIEWS — Nexus

**Version :** 0.2 (refonte : la seule app — ADR-016)
**Date :** 2026-09-28

---

## Principe

Chaque vue répond à **une question nommée** et permet d'**agir**. Pas de vue sans question. Toute donnée affichée montre sa **provenance** (source, id, lien vers l'origine) et sa **fraîcheur**. Nexus étant la seule application ouverte, une vue doit suffire sans aller ailleurs — le lien vers la source reste disponible, jamais obligatoire.

| Vue | Question | Phase |
|---|---|---|
| Maintenant | Qu'est-ce qui se passe en ce moment ? | 1 |
| Travail | Où en est tout le travail ? | 1 |
| Conversations | Qu'est-ce qui a été dit, et à qui je réponds ? | 3 |
| Inbox | Qu'est-ce qui attend une action de ma part ? | 4 |
| Planning | Qu'est-ce qui vient ? | 4 |
| Code | Où en sont les chantiers de code ? | 5 |
| Système | Dans quel état sont la mémoire, l'infra, les nœuds, les quotas ? | 5 |
| À ne pas oublier | Qu'est-ce qui risque de passer à la trappe ? | 6 |

---

## 1. Maintenant — « Qu'est-ce qui se passe en ce moment ? »

La page d'accueil. À lire en 5 secondes.

- Opération principale du moment (une seule) + tâches auxiliaires marquées comme telles ;
- Agents actifs : qui, sur quoi, depuis quand (runs en cours) ;
- Blocages actifs : quoi, depuis quand, relance prévue ;
- Ce qui attend Loïc : les demandes (`question`, `needs_human`) adressées à `loic`, en attente (`pending`) de tout âge, plus celles traitées ou expirées ces 7 derniers jours et celles sans approbation reçues ces 7 derniers jours ; la tuile, les balises et la table de l'étage ne comptent que les demandes en attente ;
- Derniers `done` avec preuve ;
- Nœuds : Helios / Cortex / Synapse / Artémis (états honnêtes, `offline-by-design` assumé).

**Actions :** ouvrir une tâche, répondre à une question (texte libre, options proposées en raccourci), valider ou refuser une demande de validation (conséquence annoncée par l'agent affichée juste au-dessus des boutons, une option à choisir pour valider quand au moins deux options sont non vides), confier une tâche (Phase 2). Nexus ne lance ni ne réveille l'agent : c'est l'agent qui relit l'approbation (EVENT-PROTOCOL §6 ter).

## 2. Travail — « Où en est tout le travail ? »

Le tableau de tâches de Nexus, lisible par Loïc **et** par les agents.

- Colonnes = statuts Nexus (`backlog`, `todo`, `in_progress`, `blocked`, `review`, `done`) ;
- Cartes enrichies : objectif, propriétaire humain, agent principal, collaborateurs, prochaine action, échéance, blocages, dépendances, preuves attendues, run en cours ;
- Filtres : agent, statut, échéance, priorité, rôle (`main`/`auxiliary`) ;
- Historique d'une carte : événements, commentaires, runs, preuves, messages liés.
- **Une tâche terminée est en lecture seule** (ADR-022). Sa carte s'ouvre mais ne se déplace plus, et n'affiche pas « Ensuite : … » (ni celle d'une tâche abandonnée) ; une tâche de suite porte « Suite de #N ». Son panneau montre ses détails en lecture (sans champ ni « Enregistrer »), ses preuves avec « Joindre une preuve » (ajout seul), ses dépendances sans « Retirer » ni ajout, ses commentaires et son historique, et une section « Terminée » avec **« Ouvrir une tâche de suite »** et « Suivie par » (les tâches de suite, calculées sur la liste complète). Une tâche de suite affiche « Suite de nx-task-N — titre » sous son en-tête. Le lien « Suite de » n'est posé par l'interface qu'à la création.
- **Confier à un agent (ADR-023).** Le panneau d'une tâche non terminée a une section « Runs » avec **« Confier à… »**. Le dialogue propose les exécutants dont un adaptateur est déclaré sur le serveur (`GET /api/executors`), les agents que chacun sert (Hermes : Helios, Mnēma, Aether ; Codex, Claude, Orca : eux-mêmes), le dépôt de travail déclaré, un champ **« Modèle »** (Haiku, Sonnet ou Opus ; Sonnet présélectionné) qui n'apparaît que si l'exécutant choisi en propose (Claude) et que l'on oublie en changeant d'exécutant, et un **brief obligatoire** écrit par Loïc (ni commentaires ni notes d'agents). Il dit en clair, avant la confirmation, que **cela lance un LLM** (quota consommé, fichiers modifiés dans un worktree à part, rien poussé ni fusionné). Chaque confirmation porte une clé : un second clic est la même demande, une demande modifiée en change. Les refus (409) s'expliquent dans le dialogue sans perdre le brief : exécutant non configuré, modèle manquant ou refusé, exécutant occupé, run déjà actif, agent incompatible, tâche terminée, prochaine action ou dépendance manquante. Sans exécutant déclaré, le dialogue le dit et ne propose rien.
- **Runs d'une tâche.** La liste donne pour chaque run son statut (Confié, En cours, Suivi perdu, Bloqué, À vérifier, Terminé, Échoué, Annulé), l'exécutant et l'agent, la branche, la preuve (relue dans les événements du run), et le statut brut de l'exécutant tel quel. Un run actif (Confié, En cours, Suivi perdu) s'annule après confirmation ; la liste montre « Annulation demandée le … » jusqu'à ce que le superviseur ait arrêté l'exécutant. Le message temps réel `run_changed` rafraîchit la liste sans attendre la relecture de 10 s. Chargement, erreur de lecture (avec les derniers runs connus, signalés périmés) et état vide sont dits.
- **Chronologie d'une carte (ADR-023, lot E).** Sous « Runs », la section « Chronologie » raconte la carte dans l'ordre du temps, la plus récente d'abord : les modifications de la tâche (les mêmes libellés qu'« Historique », qui reste affiché), les événements des agents (qui, quoi, le run `nx-run-<n>`, les preuves jointes), le début et la fin de chaque run. Un événement dont l'effet sur la tâche n'a pas été appliqué le dit avec sa raison (« Sans effet sur la tâche (handoff) : … »). Un `failed` ou un `blocked` donne sa cause sous son sujet (« Cause : … », `payload.cause` telle qu'elle a été stockée, donc masquée, coupée à 500 caractères) ; rien de plus quand elle répète le sujet, comme pour les échecs du superviseur (« lancement impossible »). Les `progress` consécutifs d'un même run sont repliés en une ligne « N avancées de nx-run-… » qu'on déplie au clavier ; un groupe déplié le reste quand la chronologie est relue. « Charger plus ancien » lit la page suivante par curseur (`GET /api/tasks/{ref}/timeline`, sans doublon ni trou si un événement arrive entre deux pages). Les événements `event`, `task_changed` et `run_changed` la rafraîchissent sans attendre les 10 s, sans faire sauter la lecture. Chargement, erreur (les entrées déjà lues restent affichées, signalées non à jour), vide et provenance (source, âge, périmée) sont dits.
- **Les liens « Suite de » et « Suivie par » quittent le panneau**, brouillons compris, comme un clic sur une autre carte : brouillon de détails, choix de dépendance, preuve ou commentaire en cours sont perdus sans avertissement. La boîte « Nouvelle tâche » garde un brouillon par cible (tâche simple, ou suite de nx-task-N).
- Données qui changent : une tâche close pendant qu'un brouillon est ouvert garde ce brouillon (envoi désactivé avec son motif, bouton « Abandonner le brouillon ») ; la boîte de déplacement relit la tâche courante et refuse un passage devenu impossible.

**Actions :** créer, déplacer, commenter, assigner — **sans jamais déclencher un agent**. Bouton explicite **« Confier à… »** (Phase 2) : choisir l'agent/exécutant, confirmer, suivre le run sur la carte.

## 3. Conversations — « Qu'est-ce qui a été dit, et à qui je réponds ? »

- **Lecture des chats existants** : Telegram (dont le groupe « Hermes collective »), WhatsApp, gateway Hermes, sessions Hermes, Claude Code et Codex — dans une liste unique, filtrable par agent, contact, canal, date ;
- Fil d'une conversation avec provenance de chaque message ;
- **Discussion** depuis Nexus sur le canal de la conversation (natif, gateway Hermes, Telegram, WhatsApp) ;
- **Contact d'un tiers** (ex. prise de rendez-vous) : message préparé, envoyé sur go de Loïc ;
- Liens conversation ↔ tâche.

**Actions :** répondre (gated selon le canal), créer une tâche depuis un message, lier un message à une tâche, marquer « promesse » ou « décision ».

**Livré par le lot 1 (ADR-025, #204)** : la lecture seule des sessions Claude Code et Codex (Hermes avec la PR 6), réservée aux humains ; la liste filtrable par source et par projet (projets des pages chargées) ; le fil avec la provenance de la conversation (source, référence de session, « indexée il y a … ») et l'auteur de chaque message ; la recherche plein texte sur 31 jours, extraits surlignés et secrets masqués ; l'état de chaque source ; le suivi des messages qui arrivent et la disparition d'une conversation purgée. Restent pour les lots suivants : les filtres par agent, contact, canal et date, un lien ouvrable vers l'origine (fichiers locaux, ADR-017), la discussion, le contact d'un tiers et les autres actions. **PR 7** : chaque message du fil a un bouton « Créer une tâche » (désactivé, avec la raison, quand le message n'a pas de référence stable) ; le dialogue montre le message en texte brut à côté d'un formulaire vide (titre, objectif, prochaine action, priorité) et rappelle que rien n'est recopié ; un brouillon par message, perdu au verrouillage ou quand le fil part. Le panneau de la tâche affiche « Née de <référence> », lien vers le message (`#/conversations/nx-msg-<n>`, résolu en fil ouvert sur le message) tant qu'il est dans l'index, la référence seule ensuite.

**Livré par le lot 2 (ADR-027, #230)** : le chat natif avec Helios par la passerelle Hermes (canal éteint par défaut). Une bascule en tête de la colonne de gauche, « Discussions » (le chat natif) et « Sessions lues » (l'index du lot 1) ; « Nouvelle discussion avec Helios », désactivé avec sa raison quand le canal est éteint ou indisponible. Le fil se relit seul (toutes les 2 s tant qu'un message est en cours) ; Entrée envoie, Maj+Entrée va à la ligne ; l'état de chaque message de Loïc s'affiche en clair (« En file », « Helios répond… », « Répondu », « Non envoyé », « Issue inconnue », « Tour perdu », « Arrêté », « Abandonné »…) avec ses gestes (Réessayer, Relire, Arrêter, Clore, Abandonner) ; un secret dans le texte ouvre un dialogue qui montre le texte masqué complet avant l'envoi ; « Supprimer la discussion » est irréversible et le dit. Une seule boîte de recherche pour les deux modes, en deux groupes, « Discussions » puis « Sessions lues » ; un résultat de discussion ouvre la discussion. « Créer une tâche » sur chaque message ; « Née de » ramène à la discussion, ou dit qu'elle a été supprimée. Reste : la lecture des conversations Telegram de Helios (PR 6).

## 4. Inbox — « Qu'est-ce qui attend une action de ma part ? »

- Mails à traiter (nécessite réponse, échéance) ;
- Questions d'agents et validations en attente ;
- Invitations et conflits d'agenda.

**Actions :** lire, trier, préparer une réponse (brouillon), créer une tâche ; **envoi toujours gated**.

**API (Phase 4, PR A1a, ADR-028)** : `GET /api/inbox`, réservée aux humains (403 `human_only` pour un agent, avant toute validation ou lecture), `Cache-Control: no-store`. Chaque clé de premier niveau est une section, lue dans une même transaction et au même instant ; aujourd'hui seule `asks` existe, `calendar` puis `mail` s'ajouteront à côté (une section absente n'est pas encore offerte). Chaque section porte `source`, `measured_at`, `state` (`ok`, `disabled`, `unavailable`, `unknown`), `code`, `items`, `total` et `truncated` ; une section illisible (erreur de base) devient `unknown` avec `db_busy` ou `db_error` sans empêcher les autres de répondre. `asks` liste les questions et validations adressées au lecteur par un autre acteur, encore en attente à l'instant mesuré : échéance la plus proche d'abord, sans échéance en dernier, puis la plus ancienne reçue ; à côté, `expired` garde 7 jours celles dont l'échéance est passée (la plus récente d'abord), en lecture seule. Un élément a la forme d'une demande de Maintenant. `limit` (1 à 200, 200 par défaut) coupe chaque liste séparément ; `total`, `expired_total` comptent avant la coupe, `truncated`, `expired_truncated` disent qu'elle a eu lieu. Base sans demande : `state: "ok"`, listes vides, `total: 0` (« rien n'attend » n'est pas `unknown`).

**Vue (Phase 4, PR A1b)** : « Inbox » (`#/inbox`), entre Maintenant et Travail dans la navigation. Le lien porte le nombre de demandes en attente (`?limit=1` et `total`) : aucun nombre quand rien n'attend, « ? » tant que la première lecture n'a pas répondu, quand elle échoue ou que la section n'est pas `ok`, jamais 0 à la place d'un inconnu. La section « Questions et validations » montre sa provenance et sa fraîcheur, puis les cartes de Maintenant (`AskCard` : répondre, valider avec l'option, refuser) ; les brouillons sont partagés avec Maintenant (un brouillon commencé dans une vue se retrouve dans l'autre ; un envoi qui aboutit n'efface le brouillon que s'il est encore celui qui est parti). « Rien n'attend de réponse. » seulement sur `ok` sans demande ; `disabled`, `unavailable` et `unknown` sont dits en français avec leur cause (`db_busy`, `db_error`), jamais par leur code brut ; une réponse coupée dit « N de plus ». Les expirées forment un groupe à part, replié, en lecture seule ; il ne compte pas celles retenues dans la liste principale. La vue se relit sur les messages temps réel (`event`) et toutes les 60 s ; après une réponse, la carte part à la relecture suivante, le statut de la vue dit « Réponse envoyée » ou « Décision envoyée » et reçoit le focus. Une demande qui quitte la liste alors que sa carte porte un brouillon ou un envoi refusé (409 : déjà tranchée ailleurs, expirée) reste à sa place avec son état réel (relu par `GET /api/approvals/{ref}` ou pris dans `expired`), le brouillon et l'explication ; Tant que son état n'est pas relu (relecture en cours ou en échec, section illisible), la carte reste en lecture seule et dit pourquoi ; son état est relu toutes les 60 s. Une section illisible garde ces cartes sous son message. « Effacer le brouillon » ou « Retirer de la liste » la laisse partir ; un envoi en cours la retient déjà, pour qu'une relecture arrivée avant la réponse 409 n'emporte pas l'explication. Une carte qui disparaît, ou dont l'envoi échoue, ne prend jamais le focus d'une autre (l'erreur reste annoncée) ; si elle portait le focus, il revient au titre de la section.

## 5. Planning — « Qu'est-ce qui vient ? »

- Échéances et relances des tâches ;
- Événements du calendrier ;
- Jobs cron : dernier run, prochain run, échecs, `unknown` ;
- Rappels : ce qui sera relancé, quand.

**API (Phase 4, PR A2a, ADR-028)** : `GET /api/planning?from=AAAA-MM-JJ&days=n`, réservée aux humains (403 `human_only` pour un agent, avant toute validation ou lecture), `Cache-Control: no-store`. La fenêtre se compte en jours de Paris : `[from 00:00, from + days 00:00[`, `from` par défaut le jour de Paris de l'instant mesuré (entre 2000-01-01 et 2999-12-31), `days` de 1 à 62, 14 par défaut ; un jour fait 23 h ou 25 h aux changements d'heure. Un `from` ou un `days` invalide donne 422 sans recopier la valeur. Comme l'Inbox, chaque clé de premier niveau est une section, lue dans une même transaction et au même instant : `tasks`, `asks` et `cron` (PR A3a) aujourd'hui (`calendar` puis `mail` s'ajouteront). Chaque section porte `source`, `measured_at`, `state`, `code`, `window` (`from`, `days`, `start`, `end`), `items`, `total` et `truncated` ; une erreur de base la rend `unknown` (`db_busy`, `db_error`) sans empêcher les autres de répondre.

- `tasks` : les échéances (`due`) et relances (`follow_up`) des tâches ni `done` ni `dropped`, quel que soit leur statut (une tâche aux deux dates donne deux éléments). Un instant à partir de l'instant mesuré et dans la fenêtre va dans `items` ; un instant passé va dans `overdue` (« En retard »), sans borne basse et quelle que soit la fenêtre, avec `overdue_total` et `overdue_truncated`. Nexus ne relance rien : une relance listée est « prévue ».
- `asks` : l'échéance (`ask_due`) des demandes qui attendent le lecteur (celles de l'Inbox), dans la fenêtre et encore en attente à l'instant mesuré ; une demande sans échéance ou expirée reste dans l'Inbox.
- Élément, de forme fixe : `kind`, `at` (instant avec fuseau), `day` (son jour de Paris), `ref` (`nx-task-<n>` ou `nx-appr-<n>`), `title` (titre de la tâche ou sujet de la demande), `status` (celui de la tâche, `pending` pour une demande), `agent` (agent principal ou auteur de la demande). Rien d'autre (ni objectif, ni prochaine action, ni corps). Ordre des instants, puis du genre, puis du numéro ; au plus 500 éléments par liste, `total` avant la coupe. Fenêtre vide : `state: "ok"`, listes vides, `total: 0`.

**Vue (Phase 4, PR A2b)** : « Planning » (`#/planning`), entre l'Inbox et Travail dans la navigation, sans compteur. En tête, la provenance et la fraîcheur, puis la fenêtre : « ← » et « → » la décalent de sa durée à partir du jour lu par le serveur, « Aujourd'hui » revient au défaut (aucun `from` envoyé : le serveur choisit le jour de Paris), « Durée » propose 7, 14 (par défaut) ou 31 jours ; la fenêtre lue s'écrit en clair (« Du samedi 19 décembre au vendredi 1 janvier 2027 »). Ces contrôles restent en place pendant la lecture d'une nouvelle fenêtre : le focus ne les quitte pas, et les jours de l'ancienne fenêtre ne s'affichent pas sous la nouvelle (« Lecture du planning… »). « En retard » vient d'abord, avec `overdue_total` et « N de plus » quand la liste est coupée ; puis un groupe par jour qui a des éléments, d'après le `day` du serveur (jamais recalculé par le navigateur) : « Aujourd'hui · … », « Demain · … » (comptés depuis le jour de Paris de `measured_at`), puis la date en clair. Chaque élément montre l'heure de Paris (la date en plus dans « En retard »), son genre (« Échéance », « Relance prévue », « Réponse attendue »), son titre, le statut et l'agent ; une tâche ouvre `#/travail/nx-task-<n>`, une demande ouvre l'Inbox. Un genre, un statut, un état ou un code inconnus reçoivent un texte de repli, jamais leur valeur brute. « Rien de prévu dans cette fenêtre. » seulement quand `tasks` et `asks` sont `ok` ; une section absente, `disabled`, `unavailable` ou `unknown` est dite en français, et « En retard » dit alors qu'il est inconnu ; une liste coupée dit combien d'éléments manquent et que les derniers jours affichés peuvent être incomplets. Sans réponse du serveur : une erreur, jamais une fenêtre vide ; une relecture ratée garde la dernière fenêtre, signalée périmée. Aucune copie gardée par le navigateur (`cache: 'no-store'`, une fenêtre quittée sort du cache après une minute). La vue se relit toutes les 60 s et sur les messages temps réel `task_changed` et `event`.

**Tâches planifiées de Hermes (Phase 4, PR A3b)** : la section `cron` (A3a, INTEGRATIONS §4) donne tous les jobs ; la vue les place d'après le `day` du serveur. Un job dont le jour est dans la fenêtre rejoint le groupe de ce jour, trié avec les tâches et les demandes par instant (à instant égal, après la demande, puis par `ref`) ; un job `late` va dans « Tâches planifiées Hermes en retard N », quelle que soit la fenêtre, à part du « En retard » des tâches (les comptes ne se mélangent pas) ; un job sans prochain passage, ou daté hors de la fenêtre sans être `scheduled` (en pause, en erreur, terminé, inconnu), va dans « Tâches planifiées Hermes sans passage prévu », avec sa date s'il en a une ; les jobs `scheduled` qui passent hors de la fenêtre sont comptés (« N autres tâches planifiées de Hermes passent hors de cette fenêtre. »). Chaque job montre l'heure de Paris, « Tâche planifiée Hermes », son nom (ou « Tâche planifiée sans nom »), son état (« Planifiée », « En pause », « Terminée », « En erreur », « État non reconnu »), sa récurrence, son dernier passage et son issue « selon Hermes » (une issue absente est « non indiquée par Hermes », jamais « réussi ») et sa dernière erreur, en texte brut ; aucun lien, jamais de prompt ni de script. Une valeur brute (`state_raw`, `last_status_raw`) n'apparaît que pour un champ que le serveur marque `unknown`, entre « ». Les exécutions ne sont pas lues (ADR-028, addendum du 2026-12-20) : la vue n'en dit rien. Sous les jobs : `source : hermes-cron · mesuré …` (l'âge de la lecture des fichiers), le dernier battement et le dernier tour réussi du planificateur en date et heure (« non lu » s'ils manquent, sans verdict), les jobs illisibles sautés et la coupe. Section `disabled` : « Lecture des tâches planifiées de Hermes non activée. » ; `unavailable` et `unknown` : la cause par code en français ; `stale` : les jobs de la dernière lecture réussie restent affichés avec l'instant de sa mesure. **Choix** : « Rien de prévu dans cette fenêtre. » exige aussi `cron` `ok` (non périmée) ou `disabled` — `disabled` est un réglage, pas un échec ; une section `cron` absente, `unavailable` ou `unknown` le bloque.

## 6. Code — « Où en sont les chantiers de code ? »

- Repos, branches, worktrees (dont Orca) ;
- PR ouvertes, état des checks, diffs ;
- Liens commit ↔ tâche ↔ run (preuves).

## 7. Système — « Dans quel état sont la mémoire, l'infra, les nœuds, les quotas ? »

- **Mémoire** (Mnēma/Hindsight) : souvenirs et rapports utiles, rattachables à une tâche ;
- **Infrastructure** (Synapse) : services, santé, incidents ;
- **Nœuds** : santé, dernier contact ;
- **Quotas / budgets** : Go usage, crédits contenus, pools — état + fraîcheur ;
- **Exécutants** : Hermes, Claude, Codex, Orca — disponibles, sessions actives.

## 8. À ne pas oublier — le détecteur d'oublis

Chaque item = une **règle** visible, pas un jugement vague.

| # | Détection | Seuil par défaut |
|---|---|---|
| 1 | Tâche active **sans prochaine action** | immédiat |
| 2 | Échéance dépassée | temps réel |
| 3 | Tâche **dormante** (aucun événement) | > 7 jours |
| 4 | **Blocage** sans relance planifiée | > 48 h |
| 5 | **Promesse d'agent** non confirmée (claimed sans suite) | > 3 jours |
| 6 | **Engagement de Loïc** capté en conversation et non tracé | immédiat |
| 7 | **Décision** non tranchée (question/needs_human en attente) | > 48 h |
| 8 | **Mail** en attente de réponse (selon règles à définir) | à définir |
| 9 | **Job cron** non vérifié / dernier run en échec | au prochain passage |
| 10 | **Terminé sans preuve** (done sans evidence) ; action proposée : joindre une preuve ou ouvrir une tâche de suite, jamais « rouvrir » (`done` est final, ADR-022) | immédiat |
| 11 | **Tâche d'agent sans propriétaire humain** | immédiat |
| 12 | **Nœud injoignable** avec tâches dépendantes | > 24 h |

**Rendu :** chaque item → cause, âge, action proposée (relancer / vérifier / décider / abandonner explicitement).

## 9. Transversal

- **Recherche globale** : tâches, messages, mails, code — avec retour direct à la source.
- **Provenance partout** : `source: telegram:hermes-collective/8812 · mesuré il y a 32 s · [ouvrir]`.
- **États vides honnêtes** : « aucune donnée » ≠ « tout va bien » ≠ `unknown`.
- **Aucune animation sans état réel** : un élément bouge parce que la donnée a changé.
- **Écran « Nexus verrouillé »** (#16, ADR-020 D4) : quand l'API répond 401 (jeton absent, inconnu ou révoqué), l'écran couvre l'application (plein écran, au-dessus d'elle) et demande le jeton d'accès. L'application reste montée mais inerte et masquée aux lecteurs d'écran : les brouillons en cours (modification d'une tâche, nouvelle tâche, commentaire) ne sont pas perdus et réapparaissent après le déverrouillage. L'écran explique comment obtenir le jeton (`nexus-token issue loic --label navigateur`, affiché comme code), vérifie le format (`nxt_` + 43 caractères) avant d'envoyer quoi que ce soit, puis garde le jeton dans le navigateur et relit toutes les données. C'est le serveur qui verrouille : il exige un jeton sur toute route REST (sauf `GET /api/health`), donc un navigateur sans jeton, ou dont le jeton a été révoqué, retombe sur cet écran. Le jeton n'est jamais affiché, ni recopié dans une erreur ; « Oublier le jeton » (écran verrouillé et bas de la navigation) l'efface du navigateur. Un jeton refusé par le serveur est oublié tout seul. Le temps réel reste connecté pendant le verrouillage ; après le déverrouillage, les vues relisent leurs données sans rechargement. Un jeton enregistré dans un autre onglet déverrouille aussi celui-ci.
- **Utilisable sans LLM** : chaque vue répond même si tous les modèles sont indisponibles.

## 10. Hors périmètre des vues

- Statistiques décoratives sans action possible ;
- Vues qui déclenchent des actions non validées ;
- Toute exécution d'agent sans action explicite.
