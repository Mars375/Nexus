// French texts of the Hermes cron jobs (ADR-009). A state, status or code this version does not
// know gets a fallback text, never its raw value in a sentence (VIEWS §9). The masked raw values
// the server sends for an `unknown` field are quoted between « », short (40 characters) and
// rendered by React as plain text. Nothing is said about executions: they are not read
// (ADR-028, addendum of 2026-12-20), so no outcome is ever invented.
import type { CronJob, PlanningCron } from './planningApi'
import { dateTimeOf } from './vocabulary'

export const CRON_KIND_LABEL = 'Tâche planifiée Hermes'
export const CRON_WHAT = 'les tâches planifiées de Hermes'

const STATE_LABEL: Record<string, string> = {
  scheduled: 'Planifiée',
  // Hermes' effective state: also a job turned off (`enabled: false`), not only paused by hand.
  paused: 'En pause',
  completed: 'Terminée',
  error: 'En erreur',
}

/** The job's state; `raw` (masked by the server) only when the server marks it `unknown`. */
export function cronStateLabel(state: string, raw: string | null): string {
  if (Object.hasOwn(STATE_LABEL, state)) return STATE_LABEL[state]
  return state === 'unknown' && raw !== null ? `État non reconnu : « ${raw} »` : 'État non reconnu'
}

// Hermes' own values (plan A3a C5), named after its code: the text says « selon Hermes ».
const LAST_STATUS_LABEL: Record<string, string> = {
  ok: 'réussi',
  error: 'en erreur',
  delivery_failed: 'résultat non livré',
  delivery_queued: 'livraison du résultat en attente',
  cancelled: 'annulé',
  ambiguous: 'issue ambiguë',
  queued: 'en file d\'attente',
  suppressed: 'livraison supprimée',
  transferred: 'transféré',
}

function lastStatusLabel(status: string, raw: string | null): string {
  if (Object.hasOwn(LAST_STATUS_LABEL, status)) return LAST_STATUS_LABEL[status]
  return status === 'unknown' && raw !== null ? `statut non reconnu « ${raw} »` : 'statut non reconnu'
}

/** « Dernier passage le 18 déc. 09:00 · selon Hermes : réussi »; `null` when Hermes says nothing. */
export function lastRunText(job: CronJob, today: string): string | null {
  if (job.last_run_at === null && job.last_status === null) return null
  const when = job.last_run_at === null ? 'à une date non indiquée' : `le ${dateTimeOf(job.last_run_at, today)}`
  // A null status is neither a success nor « never ran »: only that Hermes gave none.
  const outcome = job.last_status === null ? 'issue non indiquée par Hermes' : `selon Hermes : ${lastStatusLabel(job.last_status, job.last_status_raw)}`
  return `Dernier passage ${when} · ${outcome}`
}

/** The date and time of a job shown outside a day group (late or apart); « Sans date » without one. */
export const cronWhen = (job: CronJob, today: string) => (job.next_run_at === null ? 'Sans date' : dateTimeOf(job.next_run_at, today))

const SUBJECT_FILE = 'Fichier des tâches planifiées de Hermes'

/** Why the section is not `ok`, by its fixed code (plan A3a, INTEGRATIONS §4). */
const CAUSE: Record<string, string> = {
  cron_dir_missing: 'Dossier cron de Hermes introuvable.',
  cron_dir_refused: 'Dossier cron de Hermes refusé (lien, point de jonction ou dossier remplacé).',
  jobs_missing: `${SUBJECT_FILE} absent.`,
  jobs_refused: `${SUBJECT_FILE} refusé (pas un fichier ordinaire, ou remplacé pendant la lecture).`,
  jobs_too_large: `${SUBJECT_FILE} trop gros (plus de 4 Mio).`,
  jobs_invalid: `${SUBJECT_FILE} illisible (JSON invalide, peut-être en cours de réécriture par Hermes).`,
  jobs_unreadable: `${SUBJECT_FILE} impossible à lire.`,
}

/** The sentence shown for the section when it is not a fresh `ok`; `null` when it is. */
export function cronSectionText(section: PlanningCron | undefined, today: string): string | null {
  if (section === undefined) return `Ce serveur Nexus ne fournit pas encore ${CRON_WHAT} : mets-le à jour pour les voir ici.`
  const { state, code, stale } = section
  if (state === 'ok') return null
  if (state === 'disabled') return 'Lecture des tâches planifiées de Hermes non activée.'
  if (state !== 'unavailable' && state !== 'unknown') {
    return `État de la lecture des tâches planifiées de Hermes non reconnu par cette version de l'interface : elles ne sont pas affichées.`
  }
  const cause = code !== null && Object.hasOwn(CAUSE, code) ? CAUSE[code]
    : state === 'unavailable' ? 'Tâches planifiées de Hermes indisponibles.'
      : 'Tâches planifiées de Hermes non lues (cause non reconnue par cette version de l\'interface).'
  if (stale) return `${cause} Dernière lecture réussie affichée, mesurée le ${dateTimeOf(section.measured_at, today)}.`
  return state === 'unavailable' ? `${cause} Elles ne sont pas lues.` : `${cause} Elles sont inconnues : leur absence n'est pas établie.`
}

/** The scheduler's two instants, without a verdict (« vivant », « OK »): the reader judges the age. */
export function tickerText(ticker: PlanningCron['ticker'], today: string): string {
  const at = (iso: string | null) => (iso === null ? 'non lu' : `le ${dateTimeOf(iso, today)}`)
  return `Planificateur de Hermes : dernier battement ${at(ticker.heartbeat_at)} · dernier tour réussi ${at(ticker.last_success_at)}`
}

/** « 1 tâche planifiée … » / « 2 tâches planifiées … ». */
const jobs = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`

export const outsideText = (n: number) =>
  `${jobs(n, 'autre tâche planifiée de Hermes passe', 'autres tâches planifiées de Hermes passent')} hors de cette fenêtre.`

export const skippedText = (n: number) =>
  `${jobs(n, 'tâche planifiée illisible', 'tâches planifiées illisibles')} dans le fichier de Hermes, ${n === 1 ? 'non affichée' : 'non affichées'}.`
