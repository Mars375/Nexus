// A Hermes cron job as a Planning row, and what is said under the jobs (PR A3b). No link: Nexus
// has no route for a job, and observes it only (INTEGRATIONS §4). Every text is plain React text.
import { Provenance } from '@/Provenance'
import type { CronPlacement } from './cronModel'
import { CRON_KIND_LABEL, cronStateLabel, lastRunText, outsideText, skippedText, tickerText } from './cronVocabulary'
import type { CronJob, PlanningCron } from './planningApi'

export function CronRow({ job, when, today }: { job: CronJob; when: string; today: string }) {
  const details = [
    job.schedule.display === null ? null : `Récurrence : ${job.schedule.display}`,
    lastRunText(job, today),
    job.last_error === null ? null : `Dernière erreur : ${job.last_error}`,
  ].filter((d): d is string => d !== null)
  return (
    <li className="grid grid-cols-[6.5rem_8.5rem_minmax(0,1fr)_auto] items-baseline gap-x-3 border-b border-line py-1.5 last:border-b-0">
      <span className="font-data text-xs text-muted">{when}</span>
      <span className="text-xs text-muted">{CRON_KIND_LABEL}</span>
      <span className="truncate text-ink">{job.name ?? 'Tâche planifiée sans nom'}</span>
      <span className="text-xs text-muted">{cronStateLabel(job.state, job.state_raw)}</span>
      {details.length > 0 && (
        <span className="col-start-3 col-span-2 flex flex-col text-xs text-muted">
          {details.map((d) => <span key={d} className="break-words">{d}</span>)}
        </span>
      )}
    </li>
  )
}

/** Provenance, scheduler, and what is not listed: jobs outside the window, skipped, or cut. */
export function CronFooter({ section, placement, today }: { section: PlanningCron; placement: CronPlacement; today: string }) {
  const more = section.total - section.items.length
  return (
    <div className="flex flex-col gap-0.5 text-xs text-muted">
      <Provenance source={section.source} measuredAt={section.measured_at} kind="planning" className="font-data" />
      <p className="m-0">{tickerText(section.ticker, today)}</p>
      {placement.outside > 0 && <p className="m-0">{outsideText(placement.outside)}</p>}
      {section.skipped > 0 && <p className="m-0 text-attention">{skippedText(section.skipped)}</p>}
      {section.truncated && more > 0 && (
        <p className="m-0 text-attention">
          {more} tâches planifiées de Hermes de plus, non affichées : la réponse est coupée à {section.items.length}.
        </p>
      )}
    </div>
  )
}
