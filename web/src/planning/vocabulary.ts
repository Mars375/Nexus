// French texts of the Planning (ADR-009). A kind, status, state or code the server may send later gets
// a fallback text, never its raw value in a sentence (VIEWS §9). Dates are Paris dates.
import type { Status } from '@/api'
import { STATUS_LABEL, actorName } from '@/tasks/vocabulary'
import { addDays, parisDay } from './model'
import type { PlanningWindow } from './planningApi'

const KIND_LABEL: Record<string, string> = {
  due: 'Échéance',
  // Nexus follows up on nothing by itself (ADR-012): the follow-up is planned, never « will be done ».
  follow_up: 'Relance prévue',
  ask_due: 'Réponse attendue',
}

export const kindLabel = (kind: string) => (Object.hasOwn(KIND_LABEL, kind) ? KIND_LABEL[kind] : 'Date')

export function statusLabel(status: string): string {
  if (status === 'pending') return 'En attente de ta réponse'
  return Object.hasOwn(STATUS_LABEL, status) ? STATUS_LABEL[status as Status] : 'Statut non reconnu'
}

/** `null` when the item names no agent; « Agent inconnu » for a name this version does not know. */
export const agentLabel = (agent: string | null) => (agent === null ? null : actorName(agent))

const TIME = new Intl.DateTimeFormat('fr-FR', { timeZone: 'Europe/Paris', hour: '2-digit', minute: '2-digit' })
const SHORT = new Intl.DateTimeFormat('fr-FR', { timeZone: 'Europe/Paris', day: 'numeric', month: 'short' })
const SHORT_YEAR = new Intl.DateTimeFormat('fr-FR', { timeZone: 'Europe/Paris', day: 'numeric', month: 'short', year: 'numeric' })
// A calendar date (`AAAA-MM-JJ`) read at UTC noon: the server's day, unchanged.
const LONG = new Intl.DateTimeFormat('fr-FR', { timeZone: 'UTC', weekday: 'long', day: 'numeric', month: 'long' })
const LONG_YEAR = new Intl.DateTimeFormat('fr-FR', { timeZone: 'UTC', weekday: 'long', day: 'numeric', month: 'long', year: 'numeric' })

/** « 14:05 », Paris time. */
export const timeOf = (iso: string) => TIME.format(new Date(iso))

/** « 3 nov. 09:00 » (the year when it is not today's), for what is overdue. */
export function dateTimeOf(iso: string, today: string): string {
  const sameYear = parisDay(iso).slice(0, 4) === today.slice(0, 4)
  return `${(sameYear ? SHORT : SHORT_YEAR).format(new Date(iso))} ${timeOf(iso)}`
}

/** « samedi 19 décembre », with the year when it is not today's. */
export function dayDate(day: string, today: string): string {
  const d = new Date(`${day}T12:00:00Z`)
  return (day.slice(0, 4) === today.slice(0, 4) ? LONG : LONG_YEAR).format(d)
}

export function dayHeading(day: string, today: string): string {
  const date = dayDate(day, today)
  if (day === today) return `Aujourd'hui · ${date}`
  if (day === addDays(today, 1)) return `Demain · ${date}`
  return date
}

/** « Du samedi 19 décembre au vendredi 1 janvier 2027 »: the window's last day is `from + days - 1`. */
export function windowText(w: PlanningWindow, today: string): string {
  if (w.days <= 1) return `Le ${dayDate(w.from, today)}`
  return `Du ${dayDate(w.from, today)} au ${dayDate(addDays(w.from, w.days - 1), today)}`
}

/** Why a section in state `unknown` could not be read, by its code; `what` is plural and feminine. */
const UNKNOWN_CAUSE: Record<string, (what: string) => string> = {
  db_busy: (what) => `La base de Nexus est occupée : ${what} n'ont pas pu être lues. Nouvelle lecture dans un instant.`,
  db_error: (what) => `La base de Nexus n'a pas pu être lue : ${what} sont inconnues, ce qui ne veut pas dire qu'il n'y en a pas.`,
}

/** The sentence shown in place of a section's items when its state is not `ok`; `null` when it is. */
export function sectionStateText(state: string, code: string | null, what: string): string | null {
  switch (state) {
    case 'ok':
      return null
    case 'disabled':
      return `Section désactivée : aucun réglage ne l'active, ${what} ne sont pas lues.`
    case 'unavailable':
      return `Section indisponible sur ce serveur : ${what} ne sont pas lues.`
    case 'unknown':
      return code !== null && Object.hasOwn(UNKNOWN_CAUSE, code)
        ? UNKNOWN_CAUSE[code](what)
        : `${what.charAt(0).toUpperCase()}${what.slice(1)} n'ont pas pu être lues (cause non reconnue par cette version de l'interface) : leur absence n'est pas établie.`
    default:
      return `État de la section non reconnu par cette version de l'interface : ${what} ne sont pas affichées.`
  }
}
