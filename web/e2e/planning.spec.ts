import { expect, test, type APIRequestContext, type Page } from '@playwright/test'
import { API, auth } from './api'

// The Planning (VIEWS §5, ADR-028 A2b) on the disposable server: tasks with dates and asks with a deadline, through the API.
const RUN = Date.now() // titles are unique: the database is shared with the other specs
const HOUR = 3_600_000

const parisTime = (iso: string) =>
  new Intl.DateTimeFormat('fr-FR', { timeZone: 'Europe/Paris', hour: '2-digit', minute: '2-digit' }).format(new Date(iso))

async function task(request: APIRequestContext, slug: string, dates: { due_at?: string; follow_up_at?: string }) {
  const title = `${slug} ${RUN}`
  const res = await request.post(`${API}/api/tasks`, {
    headers: auth(),
    data: { title, objective: 'Planning e2e', status: 'todo', next_action: 'x', ...dates },
  })
  expect(res.ok(), await res.text()).toBeTruthy()
  return { ref: (await res.json()).id as string, title }
}

async function ask(request: APIRequestContext, slug: string, expiresAt: string) {
  const subject = `${slug} ${RUN}`
  const res = await request.post(`${API}/api/events`, {
    headers: auth('mnema'),
    data: { id: `evt_planning_${slug}_${RUN}`.replace(/\W/g, '_'), at: new Date().toISOString(), actor: 'mnema', kind: 'question', subject, needs: ['loic'], payload: { expires_at: expiresAt } },
  })
  expect(res.ok(), await res.text()).toBeTruthy()
  return { subject }
}

const main = (page: Page) => page.getByRole('main')
const late = (page: Page) => main(page).getByRole('region', { name: /^En retard/ })

test('échéances, relances et demandes de la fenêtre, et ce qui est en retard', async ({ page, request }) => {
  const dueAt = new Date(Date.now() + 2 * 24 * HOUR).toISOString()
  const due = await task(request, 'planning-echeance', { due_at: dueAt })
  const followUp = await task(request, 'planning-relance', { follow_up_at: new Date(Date.now() + 3 * 24 * HOUR).toISOString() })
  const overdue = await task(request, 'planning-retard', { due_at: new Date(Date.now() - HOUR).toISOString() })
  const asked = await ask(request, 'planning-demande', new Date(Date.now() + 4 * 24 * HOUR).toISOString())

  await page.goto('/#/planning')
  await expect(page.getByRole('heading', { level: 1, name: 'Planning' })).toBeVisible()
  await expect(main(page).getByText(/source : nexus\.db · mesuré/)).toBeVisible()

  const dueLink = main(page).getByRole('link', { name: due.title })
  await expect(dueLink).toHaveAttribute('href', `#/travail/${due.ref}`)
  await expect(late(page).getByRole('link', { name: due.title })).toHaveCount(0)
  await expect(main(page).getByRole('listitem').filter({ hasText: due.title })).toContainText(parisTime(dueAt))
  await expect(main(page).getByRole('listitem').filter({ hasText: followUp.title })).toContainText('Relance prévue')
  await expect(late(page).getByRole('link', { name: overdue.title })).toHaveAttribute('href', `#/travail/${overdue.ref}`)
  await expect(main(page).getByRole('link', { name: asked.subject })).toHaveAttribute('href', '#/inbox')

  // The overdue count is the server's, read from the API, never assumed.
  const body = await (await request.get(`${API}/api/planning`, { headers: auth() })).json()
  await expect(late(page).getByRole('heading', { level: 2 })).toHaveText(`En retard ${body.tasks.overdue_total}`)

  await page.screenshot({ path: 'e2e/screenshots/planning.png', fullPage: true })

  await dueLink.click()
  await expect(page).toHaveURL(new RegExp(`#/travail/${due.ref}$`))
})

test('une tâche datée et une demande publiées pendant la lecture apparaissent sans recharger', async ({ page, request }) => {
  await page.goto('/#/planning')
  await expect(page.getByText('Temps réel : connecté')).toBeVisible()
  await expect(page.getByText(/Rien de prévu|source : nexus\.db/).first()).toBeVisible()
  const created = await task(request, 'planning-direct', { due_at: new Date(Date.now() + 5 * 24 * HOUR).toISOString() })
  await expect(main(page).getByRole('link', { name: created.title })).toBeVisible({ timeout: 5_000 })
  const asked = await ask(request, 'planning-direct-demande', new Date(Date.now() + 6 * 24 * HOUR).toISOString())
  await expect(main(page).getByRole('link', { name: asked.subject })).toBeVisible({ timeout: 5_000 })
})

test('la fenêtre se choisit au clavier, sans perdre le focus', async ({ page, request }) => {
  const far = await task(request, 'planning-loin', { due_at: new Date(Date.now() + 20 * 24 * HOUR).toISOString() })
  await page.goto('/#/planning')
  await expect(main(page).getByRole('link', { name: far.title })).toHaveCount(0)
  const duration = page.getByRole('combobox', { name: 'Durée' })
  await duration.focus()
  await duration.selectOption('31')
  await expect(main(page).getByRole('link', { name: far.title })).toBeVisible()
  await expect(duration).toBeFocused()
  await page.getByRole('button', { name: 'Fenêtre suivante' }).click()
  await expect(main(page).getByRole('link', { name: far.title })).toHaveCount(0)
  await page.getByRole('button', { name: 'Aujourd\'hui' }).click()
  await expect(main(page).getByRole('link', { name: far.title })).toBeVisible()
})

test('tâches planifiées de Hermes : non activées sur le serveur e2e, dit en clair', async ({ page, request }) => {
  const body = await (await request.get(`${API}/api/planning`, { headers: auth() })).json()
  expect(body.cron.state).toBe('disabled')
  await page.goto('/#/planning')
  await expect(main(page).getByText('Lecture des tâches planifiées de Hermes non activée.')).toBeVisible()
  await expect(main(page).getByText(/source : hermes-cron/)).toHaveCount(0)
})

// Stubbed: the shared database keeps the dated tasks of the other specs.
const measured = new Date().toISOString()
const today = new Intl.DateTimeFormat('en-CA', { timeZone: 'Europe/Paris' }).format(new Date())
const base = { source: 'nexus.db', measured_at: measured, code: null, window: { from: today, days: 14, start: measured, end: measured }, items: [] as unknown[], total: 0, truncated: false }
const tasks = { ...base, overdue: [], overdue_total: 0, overdue_truncated: false }
const cron = (over: Record<string, unknown> = {}) => ({
  ...base, source: 'hermes-cron', checked_at: measured, state: 'ok', stale: false, skipped: 0,
  executions: { state: 'disabled', code: 'executions_not_read', covered_since: null, complete: false },
  ticker: { heartbeat_at: measured, last_success_at: measured }, ...over,
})
const job = (id: string, over: Record<string, unknown>) => ({
  ref: `hermes-cron:${id.repeat(12)}`, name: null, state: 'scheduled', state_raw: null, schedule: { kind: 'cron', display: '0 9 * * *' },
  next_run_at: null, day: null, late: false, last_run_at: null, last_status: null, last_status_raw: null, last_error: null, runs: null, ...over,
})

test('tâches planifiées de Hermes simulées : un jour, en retard, en pause, en erreur ; capture', async ({ page }) => {
  const at = (days: number, hour: number) => {
    const d = new Date(`${today}T12:00:00Z`)
    d.setUTCDate(d.getUTCDate() + days)
    const iso = `${d.toISOString().slice(0, 10)}T${String(hour).padStart(2, '0')}:00:00+01:00`
    return { next_run_at: iso, day: iso.slice(0, 10) }
  }
  const items = [
    job('a', { name: 'Veille inventée', late: true, ...at(-1, 7), last_run_at: at(-2, 7).next_run_at, last_status: 'ok' }),
    job('b', { name: 'Résumé inventé', ...at(1, 9), last_run_at: `${today}T09:00:00+01:00`, last_status: 'ok' }),
    job('c', { name: 'Rapport inventé', state: 'error', ...at(2, 18), last_status: 'error', last_error: 'Délai dépassé (inventé)' }),
    job('d', { name: 'Archivage inventé', state: 'paused' }),
  ]
  await page.route('**/api/planning**', (route) => route.fulfill({ json: {
    tasks: { ...tasks, state: 'ok' }, asks: { ...base, state: 'ok' }, cron: cron({ items, total: items.length }),
  } }))
  await page.goto('/#/planning')
  const late = main(page).getByRole('region', { name: 'Tâches planifiées Hermes en retard 1' })
  await expect(late.getByText('Veille inventée')).toBeVisible()
  await expect(main(page).getByRole('region', { name: /^Demain/ }).getByText('Résumé inventé')).toBeVisible()
  await expect(main(page).getByRole('listitem').filter({ hasText: 'Rapport inventé' })).toContainText('Dernière erreur : Délai dépassé (inventé)')
  await expect(main(page).getByRole('region', { name: 'Tâches planifiées Hermes sans passage prévu' }).getByText('En pause')).toBeVisible()
  await expect(main(page).getByRole('link', { name: /inventé/ })).toHaveCount(0)
  await expect(main(page).getByText(/source : hermes-cron · mesuré/)).toBeVisible()
  await page.screenshot({ path: 'e2e/screenshots/planning-cron.png', fullPage: true })
})

test('captures : fenêtre vide et section illisible', async ({ page }) => {
  await page.route('**/api/planning**', (route) => route.fulfill({ json: { tasks: { ...tasks, state: 'ok' }, asks: { ...base, state: 'ok' }, cron: cron({ state: 'disabled' }) } }))
  await page.goto('/#/planning')
  await expect(page.getByText('Rien de prévu dans cette fenêtre.')).toBeVisible()
  await page.screenshot({ path: 'e2e/screenshots/planning-vide.png' })
  await page.unroute('**/api/planning**')
  await page.route('**/api/planning**', (route) => route.fulfill({ json: { tasks: { ...tasks, state: 'unknown', code: 'db_busy' }, asks: { ...base, state: 'ok' }, cron: cron({ state: 'disabled' }) } }))
  await page.reload()
  await expect(page.getByText(/La base de Nexus est occupée/)).toBeVisible()
  await expect(page.getByText('Rien de prévu dans cette fenêtre.')).toHaveCount(0)
  await page.screenshot({ path: 'e2e/screenshots/planning-illisible.png' })
})
