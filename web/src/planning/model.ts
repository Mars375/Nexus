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

const KIND_RANK: Record<string, number> = { due: 0, follow_up: 1, ask_due: 2 }
const refNumber = (ref: string) => Number(/-(\d+)$/.exec(ref)?.[1] ?? Number.MAX_SAFE_INTEGER)

/** The server's order: instants (compared as instants, never as text), then the kind, then the number. */
export function byInstant(a: PlanningItem, b: PlanningItem): number {
  return (Date.parse(a.at) - Date.parse(b.at))
    || ((KIND_RANK[a.kind] ?? 9) - (KIND_RANK[b.kind] ?? 9))
    || (refNumber(a.ref) - refNumber(b.ref))
}

export type DayGroup = { day: string; items: PlanningItem[] }

/** One group per `day` that has items (empty days are not shown), days in order. */
export function groupByDay(items: readonly PlanningItem[]): DayGroup[] {
  const groups = new Map<string, PlanningItem[]>()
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
