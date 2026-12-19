# ROADMAP — Nexus

**Version :** 0.2 (refonte : application autonome — ADR-011)
**Date :** 2026-09-28
**Mise à jour d'état :** 2026-12-19

---

## Règles de progression

1. **Go explicite à la fin de chaque phase** — rien n'avance par inertie. Depuis le 2026-11-25, l'agent le donne sous la délégation totale de Loïc (ADR-024), sur le critère de sortie et ses preuves.
2. **Chaque phase est utilisable seule** : elle apporte quelque chose qui sert au quotidien, même si la suivante n'arrive jamais.
3. **Une seule opération principale** à la fois ; les tâches auxiliaires sont marquées.
4. **Chaque phase se termine par une preuve** (fichier, log, capture, test), pas une déclaration.
5. **Réversibilité** : sauvegarde avant mutation ; plan de retour explicite.
6. **Aucun secret** ne circule ou ne se stocke, à aucune phase.

---

## Phase 0 — Fondations (terminée le 2026-09-28)

**Objectif :** le socle documentaire et les décisions structurantes.

**Livrables :**

- [x] Dépôt `F:/Projet/Nexus` + documentation (README, PRD, architecture, modèle, protocole, vues, intégrations, sécurité, roadmap, glossaire, inspirations, décisions) ;
- [x] Relevé lecture seule des enums/statuts réels de Hermes Kanban ([note](notes/2026-09-28-releve-enums-hermes-kanban.md)) ;
- [x] Stack tranchée : FastAPI + SQLite + UI web (ADR-014) ;
- [x] Refonte : Nexus application autonome, tâches dans `nexus.db` (ADR-011 à ADR-016) ;
- [x] Framework front : React + TypeScript + Vite ; application Windows via Tauri à terme (ADR-017) ;
- [x] Canaux de messagerie : tous, WhatsApp compris (ADR-018) ;
- [x] Relecture et validation de la refonte par Loïc (2026-09-28 : « tout est relu, on est bon »).

**Critère de sortie :** docs refondues validées par Loïc.

## Phase 1 — Noyau (terminée le 2026-11-01)

**Objectif :** Nexus existe et sert tous les jours, sans aucun LLM.

**Livrables :**

- Serveur FastAPI + `nexus.db` + sauvegarde de la base ;
- Tableau de tâches (vue **Travail**) : créer, déplacer, commenter, assigner, lier ;
- Vue **Maintenant** ;
- API locale d'événements (`POST /api/events`, read-back) ;
- Politiques : une op principale, preuve ou review, scan de secrets ;
- États des nœuds (lecture seule).

**Critère de sortie :** Loïc gère ses tâches dans Nexus au quotidien ; un agent lancé à la main déclare `claimed` → `done` + preuve via l'API ; « retrouver l'état d'une tâche < 30 s ».

### État au 2026-11-05

Le noyau est déjà utilisé au quotidien ; les dernières fusions dessinent un ensemble cohérent : découpage de `iso.ts` (#105) et de `TaskPane.tsx` (#103), cinq rondes tailnet confirmées sans rebind (#98), origine de la WebView autorisée côté serveur pour Tauri, REST et WebSocket (#112, qui ferme #47), seuil indicatif de taille des fichiers inscrit dans `AGENTS.md` (#108, qui ferme #39), puis les corrections du scanner de secrets (mots de passe d'URL #104 par #114, guillemets dans les valeurs #106 par #116), du ticket WebSocket lié à l'empreinte du jeton (#107 par #115), la stabilisation du test e2e qui lisait le rôle d'opération avant sa résolution (#125 par #129), les ajouts de détection du scanner (#101 par #135), la stabilisation du test de course des approbations (#138, #141) le test sur `last_used_at` après un 403 (#124), le masquage du scanner jusqu'au point fixe (#126 par #140), les bornes de temps relatives du scanner (#134 par #142), la consigne d'id d'événement court et lisible (#101 par #139), la CI GitHub Actions qui vérifie chaque PR (#130), CodeRabbit exigé seulement quand il est disponible (#143) les limites connues du scanner de secrets (#145) la clé à barres obliques écrite entre des mots de chemin (#144 par #146), le garde-fou automatique de taille de fichier (#149) et le découpage des derniers gros fichiers (#150 à #159).

- **Tableau (Travail) :** thème « Salle orbitale » de bout en bout, focus de la première carte, fin du saut à l'ouverture des dialogues, police des toasts, agent principal affiché sur la carte, tâche terminée non modifiable + preuves jointes + tâche « suite » (PR #50, #51, #70, #71).
- **Vue Maintenant :** vue complète (PR #29) puis paysage d'étages/baies de 4 nœuds par étage, rotation, finitions, et trois temps de demandes reçues (modèle → réponses → répondre/valider/refuser depuis Maintenant) (PR #33, #35, #37, #52, #53, #54).
- **Temps réel (WebSocket) :** rafales, premier hello, validation par type, journal des requêtes sans valeur reçue, identifiant d'instance pour une base restaurée, URL de base de l'API côté front, handoff réel testé + refus 403, ticket avant tout flux, casse de l'en-tête Origin (PR #31, #38, #46, #48, #64, #68, #72, #75).
- **Service / API et sécurité :** durcissement des appels directs (types, longueurs), authentification par jeton d'acteur exigée partout + écran « Nexus verrouillé » + matrice de permissions (ADR-020) (PR #41, #43, #44, #55, #56, #60, #62).
- **Process agents :** conventions de branches/PR/langue, fusion automatique quand les relectures sont OK, routage de modèles (sonnet principal, architect/reviewer en Opus) (PR #34, #45, #73, #96, #120).
- **Découpage (#39) :** tests de l'API des événements (#89) et de `Floor` (#91) scindés par thème, `TaskPane.tsx` (#103) et `iso.ts` (#105) séparés par sous-modules, sans changer un test ni l'API publique ; puis `secrets.py` (#150), `serving.py` (#157), `events/service.py` (#158) et `tasks/service.py` (#159) en modules frères et les gros fichiers de tests (`test_secrets` #151, `test_serving` #152, `test_approvals_answer` #153, `test_demo_agent` #155, `live.test.ts` #156), tous en déplacements purs prouvés (AST identique, aucune ligne perdue, mêmes identifiants de tests) ; seuil de 400 lignes de code et 600 de test inscrit dans `AGENTS.md` (#108) et appliqué par `pnpm check:size` (hook, CI et `pnpm test`, #149) avec une référence qui ne fait que baisser ; seule exception, `demo_agent.py` (419 lignes), qui doit rester copiable seul. Hors cette exception, plus aucun fichier de code au-dessus du seuil.

**Sortie de Phase 1 :** Loïc clôt la Phase 1 le 2026-11-01. #101 (les identifiants générés restent refusés, décision du 2026-10-29 ; ajouts de détection #135 et consigne d'id #139), #126 (PR #140), #134 (PR #142) et #138 (PR #141) sont fermés ; la CI GitHub Actions (#130) est fusionnée. Le suivi P3 de #95 est soldé : #121, #122, #114, #123, #124 et #133 ; le point de #88 sur `touch_sessionmaker` a été écarté le 2026-10-22 ; le sur-masquage d'un chemin entier est accepté et documenté dans `docs/SECURITY.md` (#145). #144 (clé à barres obliques laissée en clair entre des mots de chemin) est corrigé par la PR #146, avec un résidu accepté d'environ 2 à 3 % de clés entières (2,2 à 2,8 % mesurés), au niveau d'une clé seule, documenté dans `docs/SECURITY.md`. Les résidus de cette règle (#147 : clés faites de segments de 1 à 2 caractères, tête de clé lisible quand la queue d'un chemin est avalée) sont des limites connues, documentées dans `docs/SECURITY.md` et acceptées par Loïc le 2026-11-04 ; #147 est fermée. #154 (test e2e `work.spec.ts:31` : le toast « Modifications enregistrées » n'était pas visible après 5 s dans 2 exécutions de CI sur environ 40) est fermée sans cause démontrée, le 2026-11-05 : le délai de l'assertion est porté à 15 s (#161), et l'issue se rouvre avec le journal de CI si l'échec revient. Sont faits : #15, #17, #57, #58 et #59 (PR #80, #85, #74, #88 et #76), #39 (seuil de taille dans `AGENTS.md`, PR #108), #47 (origine de la WebView, PR #112), #86 (P3 de #74 : point 1 couvert par #98, point 2 conservé sous dérogation ADR-021, point 3 vérifié sur Helios), #104 et #106 (fuites du scanner de secrets, PR #114 et #116), #107 (ticket WebSocket qui survivait à la suppression de son jeton, PR #115) et #125 (test e2e qui lisait le rôle d'opération avant sa résolution, PR #129).

## Phase 2 — Exécution (terminée le 2026-11-26)

**Objectif :** confier du travail aux agents depuis Nexus et le suivre.

**Livrables :**

- « Confier à » sur une carte ;
- Adaptateurs `hermes` (Helios, Mnēma, Aether), `claude-code`, `codex`, `orca` ;
- Suivi des runs (événements traduits, preuves rapatriées) ;
- Historique par carte : événements + runs + preuves.

**Avancement :** adaptateur `hermes` (lot G, #179) : Helios seul, via le tableau `nexus` ; cadrage dans `docs/superpowers/specs/2026-11-11-adaptateur-hermes-design.md` ; runs réels faits, constats dans `docs/INTEGRATIONS.md` (#182). Adaptateur `claude-code` (lot H, #183) : modèle choisi à chaque run (H1, #184), sans Bash, commit fait par Nexus et neutre envers l'exécutant (H2a, #188), adaptateur et faux exécutant des tests (H2b, #185) ; cadrage dans `docs/superpowers/specs/2026-11-11-adaptateur-claude-code-design.md` ; douze runs réels par Nexus faits (spec, §12.1 ; #190) ; choix du cadrage confirmés sous la délégation (ADR-024, #183). Adaptateur Codex (#186, PR A à D) : cause d'un échec dans la chronologie, *job object* autour de l'arbre de processus, configuration de Loïc tenue à l'écart (`CODEX_HOME` propre à Nexus, bac à sable `unelevated`), commit fait par Nexus ; cadrage dans `docs/superpowers/specs/2026-11-13-codex-commit-par-nexus-design.md` ; entrée de confiance de Codex acceptée (#196) ; run réel fait après la connexion Codex de Loïc : étapes 0a à 0c et scénarios A à I faits, sans condition d'arrêt (spec, §10 ; constats dans `docs/INTEGRATIONS.md`). Deux réserves : en F, les outils MCP intégrés de codex-cli font échouer le run, alors que le cadrage n'attendait aucun appel (#201) ; en E, quatre écritures sur cinq ne sont refusées que sous `codex sandbox`, le modèle ne les tentant pas sous `exec`. Recherche web coupée (#202, #206). Le bac à sable `unelevated` ne coupe pas le réseau : une connexion TCP directe sort, constaté sous `exec` (#207) ; Nexus passe au bac à sable MXC strict, sondé avant chaque run, coupure constatée sous `exec` par un run réel le 2026-11-27 (#207). Suites ouvertes : #200, #201.

**Critère de sortie :** une tâche confiée à Helios (via Hermes) et une à Codex racontent leur histoire complète dans Nexus, vérifiable de bout en bout, sans copie manuelle.

**Sortie de Phase 2 :** l'agent clôt la Phase 2 le 2026-11-26, sous la délégation de Loïc (ADR-024) ; preuves dans la PR de clôture. Critère tenu : une tâche confiée à Helios par l'adaptateur `hermes` raconte son histoire dans Nexus (runs réels du 2026-11-11, `docs/INTEGRATIONS.md`, #182) ; une tâche confiée à Codex aussi (scénario A du 2026-11-26 : `claimed`, `working`, commandes, messages, `done` avec la preuve `commit:<12>` d'un commit fait par Nexus, #203), de même que `claude-code` (douze runs réels, #190). Livrables reportés (ADR-026) : les profils Mnēma et Aether de l'adaptateur `hermes`, et l'adaptateur `orca`. Réserves ouvertes : #200 (avertissement répété à l'annulation d'un run `unknown`) ; #201 (outils MCP intégrés de Codex qui font échouer un run) ; #207 (le bac à sable `unelevated` ne coupe pas le réseau : une connexion TCP directe sort, constaté sous `exec` ; une commande de l'agent peut envoyer hors du poste tout ce qu'elle lit, donc aucun run Codex sur un contenu que Loïc ne maîtrise pas, ni sur un vrai dépôt, tant qu'il n'est pas tranché) ; au scénario E, quatre écritures sur cinq ne sont vérifiées que sous `codex sandbox`. #202 (recherche web de Codex) est corrigé par #206, vérifié par un run réel.

## Phase 3 — Conversations

**Objectif :** voir et mener les discussions dans Nexus.

**Livrables :**

- Vue **Conversations** : lecture des chats (Telegram, WhatsApp, gateway Hermes, sessions Hermes, Claude Code, Codex) ;
- Recherche dans les chats ;
- Envoi sur tous les canaux (natif, gateway Hermes, Telegram, puis WhatsApp une fois son mode d'accès tranché) ;
- Contact de tiers (ex. prise de rendez-vous), gated ;
- Créer une tâche depuis un message.

**Critère de sortie :** Loïc n'ouvre plus Telegram ni WhatsApp pour suivre ou relancer ses agents ; un rendez-vous réel pris depuis Nexus.

**Réserves au 2026-12-19 (Phase 3 toujours ouverte) :** (1) la preuve réelle du chat natif sur Helios (cadrage du lot 2, §4.9 et §14.6), à lancer avec un jeton de Loïc avant d'allumer le canal (`NEXUS_CHAT_HERMES_GATEWAY`, éteint par défaut) ; (2) la PR 6 du lot 2 : lecture des conversations Telegram `dm` de Helios. Le contact d'un tiers (lot 3, « un rendez-vous réel pris depuis Nexus ») attend le choix du canal par Loïc (cadrage du lot 2, §13). La Phase 3 n'est pas close.

## Jalon transversal — Application Windows

**Quand :** dès que le noyau (Phase 1) est stable, au moment choisi par Loïc ; ne bloque aucune phase.

**Livrables :** Tauri 2 encapsulant l'UI existante ; serveur FastAPI en sidecar ; origine de la WebView autorisée côté serveur (CORS REST + WebSocket, faite en phase 1, #112) ; icône de barre des tâches, notifications Windows, démarrage automatique ; installeur.

**Critère de sortie :** Nexus s'ouvre comme une application Windows, sans navigateur, avec les mêmes vues.

## Jalon transversal — Application mobile

**Quand :** plus tard, au moment choisi par Loïc ; ne bloque aucune phase. Pas d'issue ni de cadrage pour l'instant.

**Point de départ :** l'UI parle déjà uniquement à l'API (ADR-017) et le serveur sait écouter sur le tailnet (ADR-021). Le serveur ne sert pas l'interface : un téléphone atteint l'API, mais ne charge pas l'UI. À décider au cadrage : service de l'interface sur le tailnet, application installable (PWA ou Tauri mobile), notifications, vues prioritaires sur petit écran.

## Phase 4 — Inbox et planning (ouverte le 2026-12-19 à la demande de Loïc)

**Objectif :** mails et agenda traités dans Nexus.

**Livrables :**

- Vue **Inbox** : mails à traiter, questions et validations ; brouillons (envoi gated) ;
- Vue **Planning** : échéances, calendrier, cron ;
- Accès Gmail cadré (scope validé).

**Critère de sortie :** une semaine de mails et d'agenda traitée depuis Nexus.

**Avancement :** cadrage `docs/superpowers/specs/2026-12-19-phase4-inbox-planning-design.md` et ADR-028 (accepté par le fil principal le 2026-12-19 ; l'accès Gmail reste à Loïc), issue #260. Trois lots, dans cet ordre : A sans accès externe (Inbox des questions et validations d'agents, Planning des échéances et relances, jobs cron de Hermes en lecture ; 6 PR) ; B l'agenda Google en lecture par `gog` (2 PR, plus une sous condition pour répondre aux invitations) ; C Gmail (lecture et tri, brouillons, envoi validé ; 8 PR). L'accès Gmail (compte, scope, agenda dans la même connexion, client OAuth, emplacement du jeton) revient à Loïc (ADR-024) : questions groupées au §15 du cadrage. Le lot A n'attend rien.

## Phase 5 — Code et système

**Objectif :** le reste de l'écosystème visible dans Nexus.

**Livrables :**

- Vue **Code** : repos, branches, worktrees, PR, checks, diffs ;
- Vue **Système** : mémoire Mnēma/Hindsight, services Synapse, nœuds, quotas, exécutants.

**Critère de sortie :** Loïc n'ouvre plus les dashboards Mnēma et Synapse pour le suivi courant.

## Phase 6 — Anti-oubli et consolidation

**Objectif :** Nexus protège activement du risque d'oubli.

**Livrables :**

- Vue **À ne pas oublier** : 12 détections (VIEWS §8) sur données réelles ;
- Rapports périodiques et alertes Telegram (bruit réduit à zéro) ;
- Artémis : état et productions (quand rallumé), sans serveur permanent ;
- Revue d'hygiène : secrets, données périmées, dérives de sources.

**Critère de sortie :** sur 2 semaines, tout oubli significatif a été détecté par une règle nommée avant d'avoir un impact — avec comptage des faux positifs. Revue périodique passant par Nexus uniquement ; les 300 onglets ne reviennent pas.

---

## Prochaine action immédiate

**Phase 1 :** close le 2026-11-01. **Phase 2 (Exécution) :** close le 2026-11-26 par l'agent (ADR-024). **Phase 3 (Conversations) :** ouverte ; lot 1 (#204, ADR-025) clos (#204 : PR 0 à 7 fusionnées, sessions Claude Code, Codex et Hermes lues, tâche née d'un message) ; lot 2 (chat natif et passerelle Hermes, ADR-027) : PR 1 à 5 fusionnées (modèle, API, `attach`, client de la passerelle, tours, envoyeur, attente, travailleur branché dans le lifespan avec le canal éteint par défaut, gestes côté serveur, vue du chat et son test de bout en bout sur une fausse passerelle Hermes). Deux réserves restent, en tâches auxiliaires : **la preuve réelle sur Helios (§4.9, §14.6), à lancer avec un jeton de Loïc** avant d'activer le canal, et la PR 6 (lecture des conversations Telegram de Helios). **Phase 4 (Inbox et planning) :** ouverte le 2026-12-19 à la demande de Loïc (#260, ADR-028). Opération principale : le lot A, sans accès externe, en commençant par la PR A1a (`GET /api/inbox`, `architect` d'abord). En parallèle, Loïc répond aux questions groupées du cadrage (§15) pour débloquer les lots B et C.

---

## Risques de calendrier

- Le périmètre est large : chaque phase doit rester utilisable seule pour éviter l'effet tunnel.
- Les phases 2 et 6 dépendent de la disponibilité des nœuds (Artémis éteint).
- Aucun engagement de date : les critères de sortie commandent, pas le calendrier.
