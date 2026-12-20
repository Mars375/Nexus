// The Planning's arithmetic on what the server sent: Paris days are its own (`day`), never cut here.
import type { PlanningItem } from './planningApi'

const PARIS_DAY = new Intl.DateTimeFormat('en-CA', { timeZone: 'Europe/Paris', year: 'numeric', month: '2-digit', day: '2-digit' })

/** The Paris day (`AAAA-MM-JJ`) of an instant: only to name « Aujourd'hui » from the server's `measured_at`. */
export function parisDay(iso: string): string {
  return PARIS_DAY.format(new Date(iso))
}

/** `AAAA-MM-JJ` plus `n` days, on calendar dates (UTC noon: no clock change in the way). */
export function addDays(day: string, n: number): string {
  const d = new Date(`${day}T12:00:00Z`)
  d.setUTCDate(d.getUTCDate() + n)
  return d.toISOString().slice(0, 10)
}

/** The kind a Hermes cron job takes among the day entries (never sent by the server as an item kind). */
export const CRON_KIND = 'hermes_cron'

const KIND_RANK: Record<string, number> = { due: 0, follow_up: 1, ask_due: 2, [CRON_KIND]: 3 }
const refNumber = (ref: string) => Number(/-(\d+)$/.exec(ref)?.[1] ?? Number.MAX_SAFE_INTEGER)

/** What a day group orders: a task or ask item, or a placed cron job. */
export type Dated = { kind: string; at: string; day: string; ref: string }

/**
 * The server's order: instants (compared as instants, never as text), then the kind, then the
 * number; cron refs (`hermes-cron:<id>`) carry no number and fall back on the reference itself.
 */
export function byInstant(a: Dated, b: Dated): number {
  return (Date.parse(a.at) - Date.parse(b.at))
    || ((KIND_RANK[a.kind] ?? 9) - (KIND_RANK[b.kind] ?? 9))
    || (refNumber(a.ref) - refNumber(b.ref))
    || (a.ref < b.ref ? -1 : a.ref > b.ref ? 1 : 0)
}

export type DayGroup<T extends Dated = PlanningItem> = { day: string; items: T[] }

/** One group per `day` that has items (empty days are not shown), days in order. */
export function groupByDay<T extends Dated>(items: readonly T[]): DayGroup<T>[] {
  const groups = new Map<string, T[]>()
  for (const i of [...items].sort(byInstant)) {
    const list = groups.get(i.day)
    if (list) list.push(i)
    else groups.set(i.day, [i])
  }
  return [...groups.entries()].sort(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0)).map(([day, list]) => ({ day, items: list }))
}

/** A task opens in Travail, an ask in the Inbox; any other reference is not a link. */
export function itemHref(ref: string): string | null {
  if (/^nx-task-\d+$/.test(ref)) return `#/travail/${ref}`
  if (/^nx-appr-\d+$/.test(ref)) return '#/inbox'
  return null
}
