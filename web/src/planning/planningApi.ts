// `GET /api/planning` (VIEWS §5, ADR-028 I7): one key per section, each with its provenance, its state and its window.
import { request } from '@/api'

/** A fixed shape for every section (plan A2a P3). `kind` and `status` may grow: unknown values get a fallback text. */
export type PlanningItem = {
  kind: 'due' | 'follow_up' | 'ask_due' | (string & {})
  /** The instant, ISO-8601 with an offset. */
  at: string
  /** Its Europe/Paris day (`AAAA-MM-JJ`), cut by the server: the view never recomputes it. */
  day: string
  ref: string
  title: string
  status: string
  agent: string | null
}

/** The window the server read: `[start, end[`, `days` Paris days from `from`. */
export type PlanningWindow = { from: string; days: number; start: string; end: string }

export type PlanningSection = {
  source: string
  measured_at: string
  state: 'ok' | 'disabled' | 'unavailable' | 'unknown' | (string & {})
  code: string | null
  window: PlanningWindow
  items: PlanningItem[]
  total: number
  truncated: boolean
}

/** Tasks also carry what is overdue, without a lower bound and whatever the window. */
export type PlanningTasks = PlanningSection & {
  overdue: PlanningItem[]
  overdue_total: number
  overdue_truncated: boolean
}

/** A section absent from the answer is not offered by this server yet. */
export type PlanningPage = { tasks?: PlanningTasks; asks?: PlanningSection }

/** `from` absent: the server's Paris today. */
export function planningPath(from: string | null, days: number): string {
  const query = new URLSearchParams()
  if (from !== null) query.set('from', from)
  query.set('days', String(days))
  return `/api/planning?${query.toString()}`
}

export const planningApi = {
  // `no-store` on the server: the browser keeps no copy either.
  get: (from: string | null, days: number, signal?: AbortSignal) =>
    request<PlanningPage>(planningPath(from, days), { signal, cache: 'no-store' }),
}
