// The Hermes cron jobs in the Planning (PR A3b): placed with the other items, honest states.
import { screen, within } from '@testing-library/react'
import { afterEach, expect, test, vi } from 'vitest'
import { asksSection, cronJob, cronOff, cronSection, item, serve, show, tasksSection, window14 } from './testSupport'

afterEach(() => vi.unstubAllGlobals())

const EMPTY = 'Rien de prévu dans cette fenêtre.'
const OFF = 'Lecture des tâches planifiées de Hermes non activée.'
const group = (name: RegExp | string) => screen.getByRole('region', { name })
const job = (id: string, over: Parameters<typeof cronJob>[0] = {}) => cronJob({ ref: `hermes-cron:${id.padEnd(12, '0')}`, ...over })
const page = (cron: Parameters<typeof cronSection>[0] | undefined, tasks = tasksSection()) =>
  ({ tasks, asks: asksSection(), ...(cron === undefined ? {} : { cron: cronSection(cron) }) })

test('jobs de la fenêtre groupés par jour avec les tâches, sans lien, avec leur genre et leur état', async () => {
  serve(page({ items: [job('a', { name: 'Résumé du matin', next_run_at: '2026-12-20T09:00:00+01:00', day: '2026-12-20' })] },
    tasksSection({ items: [item({ title: 'Rendre', at: '2026-12-20T08:00:00+01:00', day: '2026-12-20' })] })))
  show()
  const tomorrow = await screen.findByRole('region', { name: 'Demain · dimanche 20 décembre' })
  const rows = within(tomorrow).getAllByRole('listitem')
  expect(rows.map((r) => r.textContent)).toEqual([expect.stringContaining('Rendre'), expect.stringContaining('Résumé du matin')])
  expect(within(rows[1]).getByText('09:00')).toBeInTheDocument()
  expect(within(rows[1]).getByText('Tâche planifiée Hermes')).toBeInTheDocument()
  expect(within(rows[1]).getByText('Planifiée')).toBeInTheDocument()
  expect(within(rows[1]).getByText(/0 9 \* \* \*/)).toBeInTheDocument()
  expect(within(rows[1]).queryByRole('link')).toBeNull()
  expect(screen.queryByText(EMPTY)).toBeNull()
  expect(screen.getByText(/source : hermes-cron · mesuré/)).toBeInTheDocument()
})

test('jobs en retard : un groupe à part, sans toucher au « En retard » des tâches ni à son compte', async () => {
  serve(page({ items: [
    job('a', { name: 'Sauvegarde', late: true, next_run_at: '2026-12-19T08:00:00+01:00', day: '2026-12-19' }),
    job('b', { name: 'Veille', late: true, next_run_at: '2026-11-03T08:00:00+01:00', day: '2026-11-03' }),
  ] }, tasksSection({ overdue: [item({ title: 'Oubliée', at: '2026-11-01T09:00:00+01:00', day: '2026-11-01' })] })))
  show()
  const cronLate = await screen.findByRole('region', { name: 'Tâches planifiées Hermes en retard 2' })
  expect(within(cronLate).getByText('Sauvegarde')).toBeInTheDocument()
  expect(within(cronLate).getByText(/3 nov\..*08:00/)).toBeInTheDocument()
  const taskLate = group(/^En retard/)
  expect(within(taskLate).getByRole('heading', { level: 2 })).toHaveTextContent('En retard 1')
  expect(within(taskLate).queryByText('Sauvegarde')).toBeNull()
  // A late job is never also listed under its day.
  expect(screen.queryByRole('region', { name: /Aujourd'hui/ })).toBeNull()
})

test('pause, erreur, état et issue inconnus : dits en français, la valeur brute bornée entre « »', async () => {
  serve(page({ items: [
    job('a', { name: 'Dormeuse', state: 'paused' }),
    job('b', { name: 'Cassée', state: 'error', last_run_at: '2026-12-18T09:00:00+01:00', last_status: 'error', last_error: '<b>Délai dépassé</b>' }),
    job('c', { name: 'Étrange', state: 'unknown', state_raw: 'zombie', last_status: 'unknown', last_status_raw: 'fini?' }),
    job('d', { name: null, last_run_at: '2026-12-18T09:00:00+01:00' }),
  ] }))
  show()
  const day = await screen.findByRole('region', { name: /Demain/ })
  const row = (text: string) => within(day).getAllByRole('listitem').find((r) => r.textContent?.includes(text))!
  expect(within(row('Dormeuse')).getByText('En pause')).toBeInTheDocument()
  expect(within(row('Cassée')).getByText('En erreur')).toBeInTheDocument()
  expect(within(row('Cassée')).getByText(/Dernier passage le 18 déc\. 09:00 · selon Hermes : en erreur/)).toBeInTheDocument()
  // Plain text: the markup is shown, never interpreted.
  expect(within(row('Cassée')).getByText(/Dernière erreur : <b>Délai dépassé<\/b>/)).toBeInTheDocument()
  expect(row('Cassée').querySelector('b')).toBeNull()
  expect(within(row('Étrange')).getByText('État non reconnu : « zombie »')).toBeInTheDocument()
  expect(within(row('Étrange')).getByText(/statut non reconnu « fini\? »/)).toBeInTheDocument()
  expect(within(row('Tâche planifiée sans nom')).getByText(/issue non indiquée par Hermes/)).toBeInTheDocument()
  // Executions are not read (ADR-028, 2026-12-20): nothing about them.
  expect(screen.queryByText(/exécution|7 derniers jours|échecs/i)).toBeNull()
  expect(screen.queryByText(/selon Hermes : réussi/)).toBeNull()
})

test('cron non activé : la phrase dite, et « Rien de prévu » reste possible (un réglage n\'est pas un échec)', async () => {
  serve({ tasks: tasksSection(), asks: asksSection(), cron: cronOff() }); show()
  expect(await screen.findByText(OFF)).toBeInTheDocument()
  expect(screen.getByText(EMPTY)).toBeInTheDocument()
  expect(screen.queryByText(/source : hermes-cron/)).toBeNull()
})

test.each([
  ['unavailable', 'cron_dir_missing', /Dossier cron de Hermes introuvable/],
  ['unknown', 'jobs_invalid', /JSON invalide/],
  ['unknown', 'code_futur', /cause non reconnue/],
  ['etat_futur', null, /non reconnu par cette version/],
])('cron %s (%s) : la cause en français, jamais le code, et jamais « Rien de prévu »', async (state, code, text) => {
  serve(page({ state, code })); show()
  expect(await screen.findByText(text)).toBeInTheDocument()
  if (code) expect(screen.queryByText(new RegExp(code))).toBeNull()
  expect(screen.queryByText(/etat_futur/)).toBeNull()
  expect(screen.queryByText(EMPTY)).toBeNull()
})

test('section absente : pas encore fournie par ce serveur, et pas « Rien de prévu »', async () => {
  serve(page(undefined)); show()
  expect(await screen.findByText(/ne fournit pas encore les tâches planifiées de Hermes/)).toBeInTheDocument()
  expect(screen.queryByText(EMPTY)).toBeNull()
})

test('lecture ratée après une réussie : les jobs restent, signalés périmés, avec l\'instant de leur lecture', async () => {
  serve(page({ state: 'unknown', code: 'jobs_invalid', stale: true, measured_at: '2026-12-19T11:30:00+01:00', items: [job('a', { name: 'Gardée' })] }))
  show()
  expect(await screen.findByText('Gardée')).toBeInTheDocument()
  expect(screen.getByText(/Dernière lecture réussie affichée, mesurée le 19 déc\. 11:30/)).toBeInTheDocument()
  expect(screen.queryByText(EMPTY)).toBeNull()
})

test('sans prochain passage : un groupe à part ; hors de la fenêtre : compté', async () => {
  serve(page({ window: window14('2026-12-19', 7), items: [
    job('a', { name: 'Dormante', state: 'paused', next_run_at: null, day: null }),
    job('b', { name: 'Lointaine', next_run_at: '2027-02-01T09:00:00+01:00', day: '2027-02-01' }),
    job('c', { name: 'Lointaine bis', next_run_at: '2027-03-01T09:00:00+01:00', day: '2027-03-01' }),
  ] }))
  show()
  const apart = await screen.findByRole('region', { name: 'Tâches planifiées Hermes sans passage prévu' })
  expect(within(apart).getByText('Dormante')).toBeInTheDocument()
  expect(within(apart).getByText('Sans date')).toBeInTheDocument()
  expect(screen.queryByText('Lointaine')).toBeNull()
  expect(screen.getByText('2 autres tâches planifiées de Hermes passent hors de cette fenêtre.')).toBeInTheDocument()
  // Nothing dated in the window: the empty text is about the window only.
  expect(screen.getByText(EMPTY)).toBeInTheDocument()
})

test('un job en erreur ou en pause daté d\'hier reste visible, avec sa date, jamais dit « hors de cette fenêtre »', async () => {
  serve(page({ items: [
    job('a', { name: 'Cassée hier', state: 'error', next_run_at: '2026-12-18T09:00:00+01:00', day: '2026-12-18' }),
    job('b', { name: 'Arrêtée hier', state: 'paused', next_run_at: '2026-12-18T10:00:00+01:00', day: '2026-12-18' }),
  ] }))
  show()
  const apart = await screen.findByRole('region', { name: 'Tâches planifiées Hermes sans passage prévu' })
  expect(within(apart).getAllByRole('listitem').find((r) => r.textContent?.includes('Cassée hier'))).toHaveTextContent(/18 déc\. 09:00.*En erreur/)
  expect(within(apart).getByText('Arrêtée hier')).toBeInTheDocument()
  expect(screen.queryByText(/hors de cette fenêtre/)).toBeNull()
})

test('jobs sautés, liste coupée et planificateur : dits sous les jobs, sans verdict', async () => {
  serve(page({ items: [job('a')], total: 250, truncated: true, skipped: 1,
    ticker: { heartbeat_at: '2026-12-19T11:59:00+01:00', last_success_at: null } }))
  show()
  expect(await screen.findByText('1 tâche planifiée illisible dans le fichier de Hermes, non affichée.')).toBeInTheDocument()
  expect(screen.getByText(/249 tâches planifiées de Hermes de plus/)).toBeInTheDocument()
  expect(screen.getByText('Planificateur de Hermes : dernier battement le 19 déc. 11:59 · dernier tour réussi non lu')).toBeInTheDocument()
})
