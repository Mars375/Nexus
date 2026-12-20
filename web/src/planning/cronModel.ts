// Where the Hermes cron jobs go in the Planning (PR A3b). The section gives every job, not only the
// window's (plan A3a C11): the view places them on the server's `day`, never a day of its own.
import { addDays, CRON_KIND, type Dated } from './model'
import type { CronJob, PlanningCron, PlanningPage, PlanningWindow } from './planningApi'

/** A cron job placed on a day, ordered with the task and ask items. */
export type CronEntry = Dated & { kind: typeof CRON_KIND; job: CronJob }

export const cronEntry = (job: CronJob, at: string, day: string): CronEntry => ({ kind: CRON_KIND, at, day, ref: job.ref, job })

export const isCronEntry = (entry: Dated): entry is CronEntry => entry.kind === CRON_KIND && 'job' in entry

/** `from` ≤ `day` < `from + days`, on calendar dates (`AAAA-MM-JJ` compares as text). */
export const inWindow = (day: string, w: PlanningWindow) => day >= w.from && day < addDays(w.from, w.days)

export type CronPlacement = {
  /** `late` jobs, whatever the window: never also under a day. */
  late: CronJob[]
  dated: CronEntry[]
  /**
   * No `next_run_at` or no `day`, or dated outside the window while not `scheduled` (paused, in
   * error, completed, unknown): no run is planned, so they are shown apart, never lost.
   */
  apart: CronJob[]
  /** `scheduled` jobs dated outside the window and not late: counted, not listed. */
  outside: number
}

export function placeCron(section: PlanningCron): CronPlacement {
  const placed: CronPlacement = { late: [], dated: [], apart: [], outside: 0 }
  for (const job of section.items) {
    if (job.late) placed.late.push(job)
    else if (job.next_run_at === null || job.day === null) placed.apart.push(job)
    else if (inWindow(job.day, section.window)) placed.dated.push(cronEntry(job, job.next_run_at, job.day))
    else if (job.state !== 'scheduled') placed.apart.push(job)
    else placed.outside += 1
  }
  return placed
}

/** The jobs are shown when the read succeeded, or when a failed read serves the last good one. */
export const cronShown = (section: PlanningCron | undefined): section is PlanningCron =>
  section !== undefined && (section.state === 'ok' || (section.stale && (section.state === 'unknown' || section.state === 'unavailable')))

/**
 * « Rien de prévu » needs every section read: tasks and asks `ok`, cron `ok` and fresh, or
 * `disabled` (a setting, not a failure). An absent, unavailable or unknown section blocks it.
 */
export function allSectionsRead({ tasks, asks, cron }: PlanningPage): boolean {
  const cronRead = cron !== undefined && ((cron.state === 'ok' && !cron.stale) || cron.state === 'disabled')
  return tasks?.state === 'ok' && asks?.state === 'ok' && cronRead
}
