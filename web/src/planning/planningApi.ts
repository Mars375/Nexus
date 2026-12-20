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

/** The fields every section shares, whatever its items. */
export type SectionOf<T> = {
  source: string
  measured_at: string
  state: 'ok' | 'disabled' | 'unavailable' | 'unknown' | (string & {})
  code: string | null
  window: PlanningWindow
  items: T[]
  total: number
  truncated: boolean
}

export type PlanningSection = SectionOf<PlanningItem>

/** Tasks also carry what is overdue, without a lower bound and whatever the window. */
export type PlanningTasks = PlanningSection & {
  overdue: PlanningItem[]
  overdue_total: number
  overdue_truncated: boolean
}

/**
 * A Hermes cron job (plan A3a C4), already filtered and masked by the server: no prompt, script
 * or delivery target ever reaches the browser. `state_raw` and `last_status_raw` are set only
 * when the matching field is `unknown`; `day` is the Paris day of `next_run_at`, cut by the server.
 */
export type CronJob = {
  ref: string
  name: string | null
  state: 'scheduled' | 'paused' | 'completed' | 'error' | 'unknown' | (string & {})
  state_raw: string | null
  schedule: { kind: string; display: string | null }
  next_run_at: string | null
  day: string | null
  /** A `scheduled` job whose `next_run_at` passed more than 15 minutes ago (Hermes' rule). */
  late: boolean
  last_run_at: string | null
  last_status: string | null
  last_status_raw: string | null
  last_error: string | null
  /** Execution counts: always null while `executions.db` is not read (ADR-028, 2026-12-20). */
  runs: unknown
}

/**
 * Every job, not only the window's (plan A3a C11). `stale`: a failed read serves the last good
 * one, with its own `measured_at` (the age of the files read), while `state` says the failure.
 */
export type PlanningCron = SectionOf<CronJob> & {
  checked_at: string
  stale: boolean
  skipped: number
  executions: { state: string; code: string | null; covered_since: string | null; complete: boolean }
  ticker: { heartbeat_at: string | null; last_success_at: string | null }
}

/** A section absent from the answer is not offered by this server yet. */
export type PlanningPage = { tasks?: PlanningTasks; asks?: PlanningSection; cron?: PlanningCron }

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
