# Phase 4, lot A — PR A3b : les jobs cron de Hermes dans la vue Planning — plan d'implémentation

**But :** afficher la section `cron` de `GET /api/planning` (servie par A3a) dans la vue Planning. **Interface seulement** (`web/`) plus la documentation ; aucun changement serveur.

**Spec :** `docs/superpowers/specs/2026-12-19-phase4-inbox-planning-design.md` §4.3 (« Ce qui est affiché ») ; plan A3a (`2026-12-19-phase4-a3a-cron-hermes-lecture.md`, C4 à C6, C10, C11) pour le contrat ; INTEGRATIONS §4 ; ADR-028 (addendum du 2026-12-20 : `executions.db` non lue) ; VIEWS §5.

**Branche :** `feat/260-planning-cron-vue`, depuis `master` 912e97e. Corps de PR `Refs #260`.

## 1. Décisions (choix de l'agent sous ADR-024)

- **W1 — Placement.** La section donne **tous** les jobs (C11). La vue place : les jobs `late` dans un groupe à part, « Tâches planifiées Hermes en retard N », quelle que soit la fenêtre, distinct du « En retard » des tâches (leurs comptes ne se mélangent jamais) ; les autres jobs dont le `day` du serveur est dans la fenêtre (`from` ≤ `day` < `from + days`), fusionnés avec les tâches et les demandes dans les groupes par jour (ordre : instant, puis genre — échéance, relance, demande, tâche planifiée —, puis numéro, puis `ref`) ; les jobs sans `next_run_at` (ou sans `day`), et ceux datés hors de la fenêtre qui ne sont pas `scheduled` (en pause, en erreur, terminés, inconnus : aucun passage n'est prévu), dans un groupe « Tâches planifiées Hermes sans passage prévu », avec leur date s'ils en ont une ; seuls les jobs `scheduled` hors de la fenêtre ne sont pas listés mais comptés (« N autres tâches planifiées de Hermes passent hors de cette fenêtre »). Rien ne disparaît sans être dit.
- **W2 — Élément.** Heure de Paris (date et heure en retard), genre « Tâche planifiée Hermes », nom (ou « Tâche planifiée sans nom »), état (« Planifiée », « En pause », « Terminée », « En erreur », « État non reconnu »), puis une ligne de détail : récurrence (`schedule.display`), dernier passage et son issue selon Hermes (`last_status` ; nul : « issue non indiquée par Hermes », jamais « réussi » ni « jamais passé »), dernière erreur (texte coupé par le serveur, affiché en texte brut). Aucun lien (pas de route), jamais de prompt ni de script (le serveur ne les envoie pas). `state_raw` et `last_status_raw` ne sont montrés que si le serveur marque `unknown`, entre « », en texte échappé par React et borné par le serveur (40 caractères).
- **W3 — Exécutions.** `executions` est toujours `disabled` en A3a et `runs` nul : la vue n'en dit rien (ni compte d'échecs, ni « 7 jours »).
- **W4 — États de section.** `disabled` : « Lecture des tâches planifiées de Hermes non activée. » ; `unavailable` et `unknown` : une phrase par code fixe (`cron_dir_missing`, `cron_dir_refused`, `jobs_missing`, `jobs_refused`, `jobs_too_large`, `jobs_invalid`, `jobs_unreadable`), un repli pour un code ou un état futur, jamais le code brut. `stale` : les éléments de la dernière lecture réussie restent affichés, avec « dernière lecture réussie affichée » et l'instant de sa mesure. Section absente : « ce serveur ne fournit pas encore… ».
- **W5 — « Rien de prévu ».** Seulement quand aucun jour n'a d'élément, que `tasks` et `asks` sont `ok` et que `cron` est `ok` (non périmée) ou `disabled` : `disabled` est un réglage, pas un échec ; une section `cron` absente, `unavailable` ou `unknown` le bloque.
- **W6 — Provenance et planificateur.** Sous les éléments : `source : hermes-cron · mesuré …` (son propre `measured_at`, l'âge de la lecture des fichiers), puis le dernier battement et le dernier tick réussi du planificateur en date et heure de Paris (« non lu » s'il est nul), sans verdict. `skipped` > 0 : « N tâches planifiées illisibles, non affichées ». Liste coupée : « N tâches planifiées de Hermes de plus ».

## 2. Cas limites, tests écrits d'abord (vus rouges)

- `web/src/planning/cronModel.test.ts` : placement (dans la fenêtre, dernier jour inclus, `from + days` exclu, avant la fenêtre, `late` hors fenêtre, `late` dans la fenêtre jamais dans un jour, sans `next_run_at`, `day` nul, job en pause, en erreur ou inconnu daté hors de la fenêtre : à part, jamais compté « hors de la fenêtre ») ; fusion avec tâches et demandes par instant (heure repliée du 2027-10-31), égalité d'instant : la tâche planifiée après la demande, deux jobs par `ref` ; textes d'état, d'issue, de section (chaque code, code et état futurs) sans valeur brute.
- `web/src/planning/PlanningView.cron.test.tsx` : jobs groupés avec les tâches ; groupe en retard distinct, « En retard » des tâches inchangé ; pause et erreur ; état et issue inconnus avec leur valeur bornée entre « » ; nom absent ; dernière erreur en texte brut (balises non interprétées) ; aucun lien ; rien sur les exécutions ; `disabled` (et « Rien de prévu » quand le reste est vide) ; `unavailable` et `unknown` (« Rien de prévu » bloqué) ; `stale` ; section absente ; sans prochain passage ; hors fenêtre compté ; `skipped` ; coupe ; provenance et planificateur.
- Les tests existants qui attendent « Rien de prévu » reçoivent une section `cron` `disabled` (une section absente le bloque désormais).
- `web/e2e/planning.spec.ts` : le serveur e2e a `NEXUS_CRON_HERMES_DIR` vide (épinglé dans `playwright.config.ts`, jamais hérité) : la vue dit « Lecture des tâches planifiées de Hermes non activée. » ; une réponse simulée (interception de route, noms inventés) montre des jobs dans un jour, en retard, en pause, en erreur ; capture regardée.

## 3. Fichiers

Nouveaux : `web/src/planning/cronModel.ts`, `cronVocabulary.ts`, `CronRows.tsx`, `cronModel.test.ts`, `PlanningView.cron.test.tsx`. Modifiés : `planningApi.ts`, `model.ts`, `PlanningView.tsx`, `testSupport.ts`, `PlanningView.test.tsx`, `web/e2e/planning.spec.ts`, `web/playwright.config.ts`, `docs/VIEWS.md` §5.

## 4. Étapes

- [x] Plan écrit.
- [x] Tests écrits, vus rouges.
- [x] Code ; tests verts.
- [x] VIEWS §5.
- [x] Vitest, `pnpm lint`, `tsc`, `pnpm --dir web build`, `pnpm check:size`, Playwright (`planning`, `inbox`, `now`) ; capture regardée.

## 5. Risques et points non vérifiés

- Les libellés français des issues `queued`, `suppressed`, `transferred` et `ambiguous` viennent de leur nom dans le code de Hermes, pas d'une documentation : « selon Hermes » les rattache à la source.
- Un job `paused` peut venir de `enabled: false` aussi : la vue dit « En pause », pas « mis en pause par Loïc ».
- Aucun e2e sur un vrai dossier cron : le réglage vaut pour tout le serveur e2e (il fuirait dans les autres projets) ; la lecture des fichiers est couverte par les tests serveur d'A3a.
