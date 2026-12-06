/*
 * A task born from a message, on a real server fed by invented sessions (ADR-025 D12, plan PR 7
 * case 42): nothing prefilled, typed at the keyboard, « Née de » back to the message, and the
 * reference alone once the message left the index (simulated, as the PR 5 gone thread).
 */
import { expect, test, type Page } from '@playwright/test'
import { API, auth } from './api'
import { SESSIONS, TITLES } from './conversations-fixture'

type Source = { source: string; state: string; conversations: number }

test.beforeAll(async ({ request }) => {
  await expect.poll(async () => {
    const res = await request.get(`${API}/api/conversation-sources`, { headers: auth() })
    if (!res.ok()) return 'http'
    const sources: Source[] = (await res.json()).sources
    const claude = sources.find((s) => s.source === 'claude-code')
    return claude?.state === 'ok' && claude.conversations >= 4 ? 'ready' : 'waiting'
  }, { timeout: 60_000, intervals: [1_000] }).toBe('ready')
})

const thread = (page: Page) => page.getByRole('region', { name: 'Fil de la conversation' })

test('du message à la tâche, puis de la tâche au message', async ({ page }) => {
  await page.goto('/#/conversations')
  await page.getByRole('list', { name: 'Conversations' }).getByRole('link', { name: new RegExp(TITLES.other) }).click()
  const first = thread(page).getByRole('article').first()
  await expect(first).toContainText('Une question sur l’autre projet.')
  await first.getByRole('button', { name: /Créer une tâche depuis ce message/ }).click()

  const dialog = page.getByRole('dialog', { name: 'Tâche depuis un message' })
  await expect(dialog).toContainText('Une question sur l’autre projet.')
  await expect(dialog).toContainText(`claude-session:${SESSIONS.other}/`)
  await expect(dialog).toContainText("Rien du message n'est recopié")
  const title = dialog.getByLabel('Titre')
  await expect(title).toHaveValue('')
  await expect(dialog.getByLabel('Objectif')).toHaveValue('')
  await expect(title).toBeFocused()
  await page.keyboard.type('Répondre à la question e2e')
  await page.keyboard.press('Tab')
  await page.keyboard.type('La question a sa réponse')
  await dialog.getByRole('button', { name: 'Créer la tâche' }).click()
  await expect(dialog).toBeHidden()
  await page.screenshot({ path: 'e2e/screenshots/conversations-task-created.png' })

  await page.getByRole('button', { name: 'Ouvrir' }).click()
  const pane = page.getByRole('complementary', { name: 'Détail de Répondre à la question e2e' })
  const origin = pane.getByRole('link', { name: /^Née de claude-session:/ })
  await expect(origin).toContainText(SESSIONS.other)
  await pane.screenshot({ path: 'e2e/screenshots/conversations-task-origin.png' })
  const href = await origin.getAttribute('href')
  expect(href).toMatch(/^#\/conversations\/nx-msg-\d+$/)

  await origin.click()
  const found = thread(page).locator('article[aria-current="true"]')
  await expect(found).toContainText('Une question sur l’autre projet.')
  expect(page.url()).toMatch(/#\/conversations\/nx-conv-\d+\?depuis=/)

  // The message leaves the index (purge simulated): the link now says so.
  await page.route('**/api/conversations/messages/*', (route) =>
    route.request().method() === 'GET'
      ? route.fulfill({ status: 404, contentType: 'application/json', body: JSON.stringify({ detail: { code: 'not_found', message: 'message introuvable' } }) })
      : route.continue())
  await page.goto(`/${href}`)
  await expect(page.getByRole('heading', { name: 'Message introuvable' })).toBeVisible()
})
