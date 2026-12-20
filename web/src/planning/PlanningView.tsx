import clsx from 'clsx'
import { useId, useState, type ReactNode } from 'react'
import { Provenance } from '@/Provenance'
import { Button } from '@/ui'
import { allSectionsRead, cronShown, isCronEntry, placeCron, type CronEntry } from './cronModel'
import { CronFooter, CronRow } from './CronRows'
import { cronSectionText, cronWhen } from './cronVocabulary'
import { addDays, groupByDay, itemHref, parisDay } from './model'
import type { PlanningCron, PlanningItem, PlanningPage, SectionOf } from './planningApi'
import { usePlanning } from './queries'
import { agentLabel, dateTimeOf, dayHeading, kindLabel, sectionStateText, statusLabel, timeOf, windowText } from './vocabulary'

/** The window lengths offered (spec §4.2); the server accepts 1 to 62. */
const DAY_CHOICES = [7, 14, 31] as const
const DEFAULT_DAYS = 14

const WHAT = { tasks: 'les échéances et relances des tâches', asks: 'les échéances des demandes' } as const

/** `late`: the overdue group, in the attention colour; a day is not an alarm. */
function Group({ title, late = false, children }: { title: string; late?: boolean; children: ReactNode }) {
  const id = useId()
  return (
    <section aria-labelledby={id}>
      <h2 id={id} className={clsx('m-0 mb-1 font-orbital-display text-xs font-semibold uppercase tracking-[0.22em]', late ? 'text-attention' : 'text-ink')}>
        {title}
      </h2>
      {children}
    </section>
  )
}

function Row({ item, when }: { item: PlanningItem; when: string }) {
  const href = itemHref(item.ref)
  const agent = agentLabel(item.agent)
  return (
    <li className="grid grid-cols-[6.5rem_8.5rem_minmax(0,1fr)_auto] items-baseline gap-x-3 border-b border-line py-1.5 last:border-b-0">
      <span className="font-data text-xs text-muted">{when}</span>
      <span className="text-xs text-muted">{kindLabel(item.kind)}</span>
      {href ? (
        <a href={href} className="truncate text-ink underline-offset-2 hover:underline focus-visible:underline">{item.title}</a>
      ) : (
        <span className="truncate text-ink">{item.title}</span>
      )}
      <span className="flex gap-2 text-xs text-muted">
        <span>{statusLabel(item.status)}</span>
        {agent !== null && <span>{agent}</span>}
      </span>
    </li>
  )
}

/** « N … de plus » under a list the server cut: the last days shown may lack items (plan A2a P6). */
function Cut({ section, what }: { section: SectionOf<unknown>; what: string }) {
  const more = section.total - section.items.length
  if (!section.truncated || more <= 0) return null
  return (
    <p className="m-0 text-xs text-attention">
      {more} {what} de plus, non affichées : la réponse est coupée à {section.items.length}. Les derniers jours affichés peuvent être incomplets.
    </p>
  )
}

function Notice({ section, what }: { section: SectionOf<unknown> | undefined; what: string }) {
  if (!section) return <p className="m-0 text-xs text-muted">Ce serveur Nexus ne fournit pas encore {what} : mets-le à jour pour les voir ici.</p>
  const text = sectionStateText(section.state, section.code, what)
  return text === null ? null : <p className={clsx('m-0 text-xs', section.state === 'unknown' ? 'text-unknown' : 'text-muted')}>{text}</p>
}

/** The cron section's sentence, in the unknown colour when its jobs are not established. */
function CronNotice({ section, today }: { section: PlanningCron | undefined; today: string }) {
  const text = cronSectionText(section, today)
  if (text === null) return null
  const unknown = section !== undefined && section.state !== 'disabled'
  return <p className={clsx('m-0 text-xs', unknown ? 'text-unknown' : 'text-muted')}>{text}</p>
}

function Body({ page, today }: { page: PlanningPage; today: string }) {
  const { tasks, asks, cron } = page
  const tasksOk = tasks?.state === 'ok'
  const asksOk = asks?.state === 'ok'
  // A failed cron read still shows the last good one (`stale`), with its notice.
  const placed = cronShown(cron) ? placeCron(cron) : null
  const days = groupByDay<PlanningItem | CronEntry>([
    ...(tasksOk ? tasks.items : []), ...(asksOk ? asks.items : []), ...(placed?.dated ?? []),
  ])
  const overdueLeft = tasksOk ? tasks.overdue_total - tasks.overdue.length : 0
  return (
    <>
      <Notice section={tasks} what={WHAT.tasks} />
      <Notice section={asks} what={WHAT.asks} />
      <CronNotice section={cron} today={today} />
      {tasks && !tasksOk && (
        <Group title="En retard" late>
          <p className="m-0 text-xs text-unknown">Inconnu : les tâches n'ont pas pu être lues, ce qui est en retard n'est pas établi.</p>
        </Group>
      )}
      {tasksOk && tasks.overdue_total > 0 && (
        <Group title={`En retard ${tasks.overdue_total}`} late>
          <ul className="m-0 list-none p-0">
            {tasks.overdue.map((i) => <Row key={`${i.kind}-${i.ref}`} item={i} when={dateTimeOf(i.at, today)} />)}
          </ul>
          {overdueLeft > 0 && (
            <p className="m-0 mt-1 text-xs text-muted">{overdueLeft} de plus, non affichées : la réponse est coupée à {tasks.overdue.length}.</p>
          )}
        </Group>
      )}
      {/* Late cron jobs apart from the overdue tasks: their counts never mix. */}
      {placed && placed.late.length > 0 && (
        <Group title={`Tâches planifiées Hermes en retard ${placed.late.length}`} late>
          <ul className="m-0 list-none p-0">
            {placed.late.map((j) => <CronRow key={j.ref} job={j} when={cronWhen(j, today)} today={today} />)}
          </ul>
        </Group>
      )}
      {days.map((g) => (
        <Group key={g.day} title={dayHeading(g.day, today)}>
          <ul className="m-0 list-none p-0">
            {g.items.map((i) => isCronEntry(i)
              ? <CronRow key={`${i.kind}-${i.ref}`} job={i.job} when={timeOf(i.at)} today={today} />
              : <Row key={`${i.kind}-${i.ref}`} item={i} when={timeOf(i.at)} />)}
          </ul>
        </Group>
      ))}
      {/* « Nothing planned » only when every section was read: an unknown one does not mean nothing. */}
      {days.length === 0 && allSectionsRead(page) && <p className="m-0 text-muted">Rien de prévu dans cette fenêtre.</p>}
      {placed && placed.apart.length > 0 && (
        <Group title="Tâches planifiées Hermes sans passage prévu">
          <ul className="m-0 list-none p-0">
            {placed.apart.map((j) => <CronRow key={j.ref} job={j} when={cronWhen(j, today)} today={today} />)}
          </ul>
        </Group>
      )}
      {tasksOk && <Cut section={tasks} what="échéances de tâches" />}
      {asksOk && <Cut section={asks} what="échéances de demandes" />}
      {placed && cron && <CronFooter section={cron} placement={placed} today={today} />}
    </>
  )
}

/**
 * Planning (VIEWS §5): what comes. Lot A shows the due dates and follow-ups of the tasks and the
 * deadlines of the asks, grouped by the Paris day the server gives; overdue ones apart. The Hermes
 * cron jobs (A3b) join the days of the window; late ones and those with no planned run have their own group.
 */
export function PlanningView() {
  const [from, setFrom] = useState<string | null>(null)
  const [days, setDays] = useState<number>(DEFAULT_DAYS)
  const planning = usePlanning(from, days)
  const page = planning.data
  const head = page?.tasks ?? page?.asks
  // « Aujourd'hui » is the Paris day of the server's reading, not the browser's clock.
  const today = head ? parisDay(head.measured_at) : null
  const shown = head?.window
  const base = from ?? shown?.from ?? null
  const shift = (n: number) => { if (base !== null) setFrom(addDays(base, n * days)) }

  return (
    <div className="orbital h-full min-h-0 overflow-auto bg-paper font-orbital text-[13px]">
      <div className="flex max-w-3xl flex-col gap-4 px-7 pt-5 pb-8">
        <header className="flex flex-wrap items-baseline gap-x-4 gap-y-1">
          <h1 className="m-0 font-orbital-display text-2xl font-semibold uppercase tracking-[0.12em]">Planning</h1>
          {head && <Provenance source={head.source} measuredAt={head.measured_at} kind="planning" className="font-data" />}
          {page && planning.isError && <span className="font-data text-[11px] text-attention">dernière lecture réussie affichée</span>}
        </header>
        {/* Always mounted: changing the window never takes the focus away from these controls. */}
        <div role="group" aria-label="Fenêtre" className="flex flex-wrap items-center gap-2">
          <Button variant="ghost" className="px-2 py-1 text-xs" aria-label="Fenêtre précédente" title="Fenêtre précédente" disabled={base === null} onClick={() => shift(-1)}>←</Button>
          <Button variant="ghost" className="px-2 py-1 text-xs" disabled={from === null} onClick={() => setFrom(null)}>Aujourd'hui</Button>
          <Button variant="ghost" className="px-2 py-1 text-xs" aria-label="Fenêtre suivante" title="Fenêtre suivante" disabled={base === null} onClick={() => shift(1)}>→</Button>
          <label className="flex items-center gap-1.5 text-xs text-muted">
            Durée
            <select value={days} onChange={(e) => setDays(Number(e.target.value))}
              className="rounded-md border border-line bg-surface px-1.5 py-0.5 text-xs text-ink">
              {DAY_CHOICES.map((n) => <option key={n} value={n}>{n} jours</option>)}
            </select>
          </label>
          {shown && today && <span className="text-xs text-ink">{windowText(shown, today)}</span>}
        </div>
        {!page ? (
          <p className="m-0 text-muted">
            {planning.isError ? 'Le planning n\'a pas pu être lu : le serveur Nexus ne répond pas. Nouvelle lecture dans un instant.' : 'Lecture du planning…'}
          </p>
        ) : !head || !today ? (
          <p className="m-0 text-muted">Ce serveur Nexus ne fournit pas encore le Planning : mets-le à jour pour le voir ici.</p>
        ) : (
          <Body page={page} today={today} />
        )}
      </div>
    </div>
  )
}
