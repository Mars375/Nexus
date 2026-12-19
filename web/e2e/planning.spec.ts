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

test('captures : fenêtre vide et section illisible', async ({ page }) => {
  // Stubbed: the shared database keeps the dated tasks of the other specs.
  const measured = new Date().toISOString()
  const day = new Intl.DateTimeFormat('en-CA', { timeZone: 'Europe/Paris' }).format(new Date())
  const base = { source: 'nexus.db', measured_at: measured, code: null, window: { from: day, days: 14, start: measured, end: measured }, items: [], total: 0, truncated: false }
  const tasks = { ...base, overdue: [], overdue_total: 0, overdue_truncated: false }
  await page.route('**/api/planning**', (route) => route.fulfill({ json: { tasks: { ...tasks, state: 'ok' }, asks: { ...base, state: 'ok' } } }))
  await page.goto('/#/planning')
  await expect(page.getByText('Rien de prévu dans cette fenêtre.')).toBeVisible()
  await page.screenshot({ path: 'e2e/screenshots/planning-vide.png' })
  await page.unroute('**/api/planning**')
  await page.route('**/api/planning**', (route) => route.fulfill({ json: { tasks: { ...tasks, state: 'unknown', code: 'db_busy' }, asks: { ...base, state: 'ok' } } }))
  await page.reload()
  await expect(page.getByText(/La base de Nexus est occupée/)).toBeVisible()
  await expect(page.getByText('Rien de prévu dans cette fenêtre.')).toHaveCount(0)
  await page.screenshot({ path: 'e2e/screenshots/planning-illisible.png' })
})
