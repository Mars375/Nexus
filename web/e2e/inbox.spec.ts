import { expect, test, type APIRequestContext, type Page } from '@playwright/test'
import { API, auth, type Actor } from './api'

// The Inbox (VIEWS §4, ADR-028 A1b) on the disposable server: asks published by agents through the API.
const RUN = Date.now() // subjects are unique: the database is shared with the other specs

type Published = { event: string; approval: string; subject: string }

async function publish(request: APIRequestContext, actor: Actor, kind: 'question' | 'needs_human', slug: string, payload: Record<string, unknown> = {}): Promise<Published> {
  const subject = `${slug} ${RUN}`
  const res = await request.post(`${API}/api/events`, {
    headers: auth(actor),
    data: { id: `evt_inbox_${slug}_${RUN}`.replace(/\W/g, '_'), at: new Date().toISOString(), actor, kind, subject, needs: ['loic'], payload },
  })
  expect(res.ok(), await res.text()).toBeTruthy()
  const body = await res.json()
  const approval = (body.effects as { action: string; approval: string }[]).find((e) => e.action === 'approval')!.approval
  return { event: body.id, approval, subject }
}

const pendingTotal = async (request: APIRequestContext) =>
  (await (await request.get(`${API}/api/inbox?limit=1`, { headers: auth() })).json()).asks.total as number
const card = (page: Page, p: Published) => page.locator(`[data-ask="${p.event}"]`)
const inboxLink = (page: Page) => page.getByRole('navigation', { name: 'Vues' }).getByRole('link', { name: /^Inbox/ })

test('une demande publiée apparaît dans l\'Inbox et dans le compteur, sans recharger', async ({ page, request }) => {
  await page.goto('/#/inbox')
  await expect(page.getByText('Temps réel : connecté')).toBeVisible()
  const ask = await publish(request, 'mnema', 'question', 'inbox-arrivee', { options: ['3.12', '3.13'] })
  await expect(card(page, ask)).toBeVisible({ timeout: 5_000 })
  const total = await pendingTotal(request)
  await expect(inboxLink(page)).toHaveAccessibleName(`Inbox, ${total} en attente`, { timeout: 5_000 })
  await expect(page.getByRole('heading', { level: 1, name: 'Inbox' })).toBeVisible()
  await expect(page.getByRole('main').getByText(/source : nexus\.db · mesuré/)).toBeVisible()
})

test('Loïc répond depuis l\'Inbox au clavier : la carte part, le statut le dit, l\'agent relit la réponse', async ({ page, request }) => {
  const ask = await publish(request, 'mnema', 'question', 'inbox-reponse')
  await page.goto('/#/inbox')
  const header = card(page, ask).getByRole('button', { name: ask.subject })
  await header.focus()
  await page.keyboard.press('Enter')
  await page.keyboard.press('Tab')
  await expect(card(page, ask).getByRole('textbox', { name: 'Ta réponse' })).toBeFocused()
  await page.keyboard.type('Depuis l\'Inbox')
  await page.keyboard.press('Tab')
  await page.keyboard.press('Enter')
  await expect(card(page, ask)).toHaveCount(0)
  const status = page.getByRole('status').filter({ hasText: `Réponse envoyée : « ${ask.subject} ».` })
  await expect(status).toBeFocused()
  const approval = await (await request.get(`${API}/api/approvals/${ask.approval}`, { headers: auth() })).json()
  expect(approval).toMatchObject({ status: 'answered', decided_by: 'loic' })
  expect(approval.response.text).toBe('Depuis l\'Inbox')
})

test('tranchée ailleurs pendant la saisie : la carte reste avec son vrai état et le brouillon', async ({ page, request }) => {
  const ask = await publish(request, 'helios', 'question', 'inbox-ailleurs')
  await page.goto('/#/inbox')
  const c = card(page, ask)
  await c.getByRole('button', { name: ask.subject }).click()
  await c.getByRole('textbox', { name: 'Ta réponse' }).fill('Trop tard')
  const other = await request.post(`${API}/api/approvals/${ask.approval}/answer`, { headers: auth(), data: { text: 'Déjà répondu' } })
  expect(other.ok()).toBeTruthy()
  await expect(c.getByText('Traitée entre-temps par Loïc : ta réponse n\'a pas été envoyée')).toBeVisible({ timeout: 5_000 })
  await expect(c.getByRole('textbox', { name: 'Ta réponse' })).toHaveValue('Trop tard')
  await expect(c.getByRole('button', { name: 'Répondre', exact: true })).toBeDisabled()
  await c.getByRole('button', { name: 'Effacer le brouillon' }).click()
  await expect(c).toHaveCount(0)
})

test('tranchée ailleurs sans brouillon : la carte part et la saisie d\'une autre carte garde son focus', async ({ page, request }) => {
  const gone = await publish(request, 'helios', 'question', 'inbox-part')
  const kept = await publish(request, 'mnema', 'question', 'inbox-reste')
  await page.goto('/#/inbox')
  await card(page, kept).getByRole('button', { name: kept.subject }).click()
  const box = card(page, kept).getByRole('textbox', { name: 'Ta réponse' })
  await box.fill('Je continue')
  await box.focus()
  await request.post(`${API}/api/approvals/${gone.approval}/answer`, { headers: auth(), data: { text: 'Ailleurs' } })
  await expect(card(page, gone)).toHaveCount(0, { timeout: 5_000 })
  await expect(box).toBeFocused()
  await expect(box).toHaveValue('Je continue')
})

test('un brouillon commencé dans Maintenant se retrouve dans l\'Inbox', async ({ page, request }) => {
  const ask = await publish(request, 'mnema', 'question', 'inbox-brouillon')
  await page.goto('/#/maintenant')
  await card(page, ask).getByRole('button', { name: ask.subject }).click()
  await card(page, ask).getByRole('textbox', { name: 'Ta réponse' }).fill('Commencé dans Maintenant')
  await inboxLink(page).click()
  await card(page, ask).getByRole('button', { name: ask.subject }).click()
  await expect(card(page, ask).getByRole('textbox', { name: 'Ta réponse' })).toHaveValue('Commencé dans Maintenant')
})

test('captures : liste, vide et section illisible', async ({ page, request }) => {
  await publish(request, 'helios', 'needs_human', 'inbox-capture', { consequence: 'La v2 part chez les clients.', options: ['Avec la vidéo', 'Sans la vidéo'] })
  await page.goto('/#/inbox')
  await expect(page.locator('[data-ask]').first()).toBeVisible()
  await page.screenshot({ path: 'e2e/screenshots/inbox.png' })

  // Empty and unknown are stubbed: the shared database keeps the asks of the other specs.
  const stub = (asks: Record<string, unknown>) => page.route('**/api/inbox**', (route) => route.fulfill({ json: { asks } }))
  const base = { source: 'nexus.db', measured_at: new Date().toISOString(), items: [], total: 0, truncated: false, expired: [], expired_total: 0, expired_truncated: false }
  await stub({ ...base, state: 'ok', code: null })
  await page.reload()
  await expect(page.getByText('Rien n\'attend de réponse.')).toBeVisible()
  await page.screenshot({ path: 'e2e/screenshots/inbox-vide.png' })
  await page.unroute('**/api/inbox**')
  await stub({ ...base, state: 'unknown', code: 'db_busy' })
  await page.reload()
  await expect(page.getByText(/La base de Nexus est occupée/)).toBeVisible()
  await expect(inboxLink(page)).toHaveAccessibleName('Inbox, nombre de demandes inconnu')
  await page.screenshot({ path: 'e2e/screenshots/inbox-illisible.png' })
})
