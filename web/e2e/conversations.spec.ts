/*
 * The Conversations view on a real server fed by invented sessions (e2e/conversations-fixture.ts):
 * list, filters, keyboard search to a message, safe rendering, older messages, data that changes
 * while Loïc reads, a conversation gone, the source states (ADR-025, plan PR 5 §9).
 */
import { expect, test, type Page } from '@playwright/test'
import { API, auth } from './api'
import { appendUserLine, HTML_BODY, LONG_COUNT, MARKERS, SECRET, TITLES } from './conversations-fixture'

type Source = { source: string; state: string; conversations: number }

test.beforeAll(async ({ request }) => {
  // The loop sleeps one period (10 s) before its first pass: wait for both readers, never a fixed delay.
  await expect.poll(async () => {
    const res = await request.get(`${API}/api/conversation-sources`, { headers: auth() })
    if (!res.ok()) return 'http'
    const sources: Source[] = (await res.json()).sources
    const by = Object.fromEntries(sources.map((s) => [s.source, s]))
    return by['claude-code']?.state === 'ok' && by['claude-code'].conversations >= 4 && by.codex?.state === 'ok' &&
      by.codex.conversations >= 1 ? 'ready' : 'waiting'
  }, { timeout: 60_000, intervals: [1_000] }).toBe('ready')
})

const list = (page: Page) => page.getByRole('list', { name: 'Conversations' })
const thread = (page: Page) => page.getByRole('region', { name: 'Fil de la conversation' })
const messages = (page: Page) => thread(page).getByRole('list', { name: 'Messages' })

async function openSession(page: Page, title: string) {
  await page.goto('/#/conversations')
  await list(page).getByRole('link', { name: new RegExp(title) }).click()
  await expect(thread(page).getByRole('heading', { name: title, level: 2 })).toBeVisible()
}

test('la liste montre les sessions de la fenêtre, filtrables par source et par projet', async ({ page }) => {
  await page.goto('/#/conversations')
  for (const title of [TITLES.titled, TITLES.other, TITLES.html, TITLES.long]) {
    await expect(list(page).getByRole('link', { name: new RegExp(title) })).toBeVisible()
  }
  await expect(list(page).getByRole('link', { name: /Session sans titre/ })).toBeVisible() // Codex
  await expect(list(page).getByText(TITLES.old)).toHaveCount(0)

  await page.getByRole('combobox', { name: 'Filtrer par source' }).selectOption('codex')
  await expect(list(page).getByRole('listitem')).toHaveCount(1)
  await expect(list(page)).toContainText('Session sans titre')
  await page.getByRole('button', { name: 'Retirer les filtres' }).click()

  await list(page).getByRole('button', { name: 'Filtrer sur le projet Autre' }).click()
  await expect(list(page).getByRole('listitem')).toHaveCount(1)
  await expect(list(page)).toContainText(TITLES.other)
})

test('de la recherche au message, au clavier seul', async ({ page }) => {
  await page.goto('/#/conversations')
  await expect(list(page)).toBeVisible()
  const started = Date.now()
  const field = page.getByRole('searchbox', { name: 'Chercher dans les conversations' })
  await field.focus()
  await page.keyboard.type(MARKERS.search)
  await page.keyboard.press('Enter')
  const first = page.getByRole('list', { name: 'Résultats de la recherche' }).getByRole('link').first()
  await expect(first).toBeVisible()
  for (let i = 0; i < 8 && !(await first.evaluate((el) => el === document.activeElement)); i++) await page.keyboard.press('Tab')
  await expect(first).toBeFocused()
  await page.keyboard.press('Enter')
  const found = messages(page).locator('article[aria-current="true"]')
  await expect(found).toBeFocused()
  await expect(found).toContainText(MARKERS.search)
  console.log(`recherche → message au clavier : ${Date.now() - started} ms`)
  expect(page.url()).not.toContain(MARKERS.search)
})

test('extraits surlignés, secret masqué en badge, HTML affiché en texte, mot géant sans débordement', async ({ page }) => {
  await page.goto('/#/conversations')
  await page.getByRole('searchbox', { name: 'Chercher dans les conversations' }).fill(MARKERS.secret)
  await page.getByRole('button', { name: 'Chercher' }).click()
  const result = page.getByRole('list', { name: 'Résultats de la recherche' }).getByRole('listitem').first()
  await expect(result.locator('mark', { hasText: MARKERS.secret })).toBeVisible()
  await expect(result.getByText('secret masqué')).toBeVisible()
  await result.getByRole('link').click()
  await expect(messages(page).locator('article[aria-current="true"]')).toContainText('secret masqué')

  // The HTML message comes before the found one: climb back to it. It is text, nothing was injected.
  await thread(page).getByRole('button', { name: 'Messages précédents' }).click()
  await expect(messages(page)).toContainText(HTML_BODY)
  await expect(messages(page).locator('img, b')).toHaveCount(0)
  // The long word is really there (cut at 16 000 characters), and the page does not scroll sideways.
  const longRun = 'w'.repeat(15_000)
  expect(await messages(page).evaluate((el, run) => (el.textContent ?? '').includes(run), longRun)).toBe(true)
  await expect(messages(page)).toContainText('message coupé (16 000 caractères gardés)')
  // The thread scrolls inside its own box: an overflow would widen it, not the page.
  const fits = (el: Element) => el.scrollWidth <= el.clientWidth
  expect(await messages(page).locator('..').evaluate(fits)).toBe(true)
  expect(await result.evaluate(fits)).toBe(true)
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true)
  expect(await page.locator('body').innerText()).not.toContain(SECRET)

  await page.screenshot({ path: 'e2e/screenshots/conversations.png' })
})

test('en une colonne (800 px), le fil remplace la liste et « ← Conversations » y ramène', async ({ page }) => {
  await page.setViewportSize({ width: 800, height: 900 })
  await openSession(page, TITLES.titled)
  await expect(list(page)).toBeHidden()
  await page.screenshot({ path: 'e2e/screenshots/conversations-800.png' })
  await page.getByRole('link', { name: '← Conversations' }).click()
  await expect(list(page)).toBeVisible()
  await expect(thread(page)).toBeHidden()
})

test('« Messages précédents » garde la position de lecture', async ({ page }) => {
  await openSession(page, TITLES.long)
  await expect(messages(page).getByRole('article')).toHaveCount(100)
  const scroller = messages(page).locator('..')
  await scroller.evaluate((el) => { el.scrollTop = 0 })
  const anchor = messages(page).getByRole('article').filter({ hasText: `${MARKERS.long} numéro ${LONG_COUNT - 100}` })
  const before = (await anchor.boundingBox())!.y
  await thread(page).getByRole('button', { name: 'Messages précédents' }).click()
  await expect(messages(page).getByRole('article')).toHaveCount(LONG_COUNT)
  const after = (await anchor.boundingBox())!.y
  expect(Math.abs(after - before)).toBeLessThan(2)
})

test('un message ajouté à la source arrive dans le fil ouvert ; plus haut, une pastille le signale', async ({ page }) => {
  test.setTimeout(120_000)
  await openSession(page, TITLES.long)
  const fresh = `${MARKERS.long} vivant ${Date.now()}`
  appendUserLine('long', fresh)
  // One pass of the server (10 s) then one read of the end (10 s).
  await expect(messages(page).getByText(fresh)).toBeVisible({ timeout: 45_000 })

  await messages(page).locator('..').evaluate((el) => { el.scrollTop = 0 })
  const later = `${MARKERS.long} plus tard ${Date.now()}`
  appendUserLine('long', later)
  const pill = thread(page).getByRole('button', { name: '1 nouveau message' })
  await expect(pill).toBeVisible({ timeout: 45_000 })
  await pill.click()
  await expect(messages(page).getByText(later)).toBeInViewport()
  await expect(thread(page).getByText(/Le fil a changé/)).toHaveCount(0)
})

test('une conversation partie de l’index : les corps quittent la page', async ({ page }) => {
  test.setTimeout(60_000)
  await openSession(page, TITLES.titled)
  await expect(messages(page)).toContainText(MARKERS.search)
  // A real purge takes 24 h; the 404 of the next read of the end is simulated (plan O15).
  await page.route('**/api/conversations/nx-conv-*/messages*', (route) =>
    route.fulfill({ status: 404, contentType: 'application/json', body: JSON.stringify({ detail: { code: 'not_found', message: 'conversation introuvable' } }) }))
  await expect(thread(page).getByRole('heading', { name: 'Conversation partie' })).toBeVisible({ timeout: 30_000 })
  await expect(page.getByText(MARKERS.search)).toHaveCount(0)
})

test('le bandeau des sources : Claude Code et Codex à jour, Hermes désactivé dans le détail', async ({ page }) => {
  await page.goto('/#/conversations')
  const panel = page.getByRole('region', { name: 'Sources des conversations' })
  await expect(panel.getByRole('listitem').filter({ hasText: 'Claude Code' })).toContainText('À jour')
  await expect(panel.getByRole('listitem').filter({ hasText: 'Codex' })).toContainText('À jour')
  await panel.getByText('Détail des sources').click()
  await expect(panel.getByRole('row', { name: /Hermes/ })).toContainText('Désactivée')
})
