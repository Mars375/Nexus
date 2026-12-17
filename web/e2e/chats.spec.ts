/*
 * The native chat with Helios on a fake Hermes gateway (spec lot 2 §9, §10.13): the test server
 * runs `e2e/fake_hermes_gateway.py` as its `hermes` (NEXUS_HERMES_BIN, never inherited) and
 * talks to it on 127.0.0.1 only. A message whose text holds « ATTENDRE » keeps its turn running
 * until Arrêter; any other message gets one reply of Helios at once.
 */
import { randomUUID } from 'node:crypto'
import { existsSync, readFileSync } from 'node:fs'
import { join } from 'node:path'
import { expect, test, type APIRequestContext, type Page } from '@playwright/test'
import { API, auth } from './api'
import { MARKERS } from './conversations-fixture'
import { hermesFixture } from './e2e-env'

type Message = { id: string; direction: string; author: string; body: string; state: string }
type Source = { source: string; state: string; conversations: number }

/** The fake's fixed reply (fake_hermes_gateway.py): it never echoes the message. */
const REPLY = 'Réponse de Helios (fausse passerelle).'

test.beforeAll(async ({ request }) => {
  test.setTimeout(90_000)
  // The channel is checked by one `attach` of the fake; the Codex session (search) by the reader.
  await expect.poll(async () => {
    const res = await request.get(`${API}/api/chat-channels`, { headers: auth() })
    if (!res.ok()) return 'http'
    const [channel] = (await res.json()).channels
    return channel?.state
  }, { timeout: 30_000, intervals: [1_000] }).toBe('ok')
  await expect.poll(async () => {
    const res = await request.get(`${API}/api/conversation-sources`, { headers: auth() })
    if (!res.ok()) return 'http'
    const sources: Source[] = (await res.json()).sources
    const codex = sources.find((s) => s.source === 'codex')
    return codex?.state === 'ok' && codex.conversations >= 1 ? 'ready' : 'waiting'
  }, { timeout: 60_000, intervals: [1_000] }).toBe('ready')
})

const thread = (page: Page) => page.getByRole('region', { name: 'Fil de la discussion' })
const messages = (page: Page) => thread(page).getByRole('list', { name: 'Messages' })
const composer = (page: Page) => page.getByRole('textbox', { name: 'Message à Helios' })
const chatOf = (url: string) => /#\/conversations\/(nx-chat-\d+)$/.exec(url)?.[1] ?? null

/** A discussion with one answered message, made through the API (the UI path has its own test). */
async function answeredChat(request: APIRequestContext, text: string): Promise<{ chat: string; reply: Message }> {
  const made = await request.post(`${API}/api/chats`, { headers: auth(), data: { agent: 'helios' } })
  expect(made.status()).toBe(201)
  const chat: string = (await made.json()).id
  const sent = await request.post(`${API}/api/chats/${chat}/messages`, { headers: auth(), data: { text, client_key: randomUUID() } })
  expect(sent.status()).toBe(202)
  let reply: Message | undefined
  await expect.poll(async () => {
    const res = await request.get(`${API}/api/chats/${chat}/messages`, { headers: auth() })
    const page: Message[] = (await res.json()).messages
    reply = page.find((m) => m.direction === 'in')
    return page.find((m) => m.direction === 'out')?.state
  }, { timeout: 30_000, intervals: [1_000] }).toBe('answered')
  return { chat, reply: reply! }
}

async function newChat(page: Page): Promise<string> {
  await page.goto('/#/conversations')
  await page.getByRole('group', { name: 'Type de conversations' }).getByRole('button', { name: 'Discussions' }).click()
  await page.getByRole('button', { name: 'Nouvelle discussion avec Helios' }).click()
  await expect(page).toHaveURL(/#\/conversations\/nx-chat-\d+$/)
  await expect(thread(page).getByText('Aucun message : écris le premier à Helios.')).toBeVisible()
  return chatOf(page.url())!
}

test('nouvelle discussion, envoi, « Helios répond… » puis la réponse sans recharger', async ({ page }) => {
  test.setTimeout(60_000)
  const chat = await newChat(page)
  await expect(page.getByRole('list', { name: 'Discussions' }).locator(`a[href="#/conversations/${chat}"]`)).toBeVisible()
  await page.screenshot({ path: 'e2e/screenshots/chat-vide.png' })

  const text = `Bonjour Helios, premier message e2e ${Date.now()}`
  await composer(page).fill(text)
  await composer(page).press('Enter')
  const mine = messages(page).getByRole('article', { name: 'Loïc' })
  await expect(mine).toContainText(text)
  // The waiter listens 5 s before its first receipt: the turn shows as running meanwhile.
  await expect(mine.getByText('Helios répond…')).toBeVisible({ timeout: 15_000 })
  await expect(composer(page)).toBeDisabled()
  await expect(thread(page).getByRole('button', { name: 'Supprimer la discussion' })).toBeDisabled()

  await expect(messages(page).getByRole('article', { name: 'Helios' })).toContainText(REPLY, { timeout: 30_000 })
  await expect(mine.getByText('Répondu')).toBeVisible()
  await expect(composer(page)).toBeEnabled()
  expect(chatOf(page.url())).toBe(chat)
  await page.screenshot({ path: 'e2e/screenshots/chat-reponse.png' })

  // The server ran the fake, never another `hermes`: the fake logged the one call it serves.
  const log = join(hermesFixture().folder, 'calls.jsonl')
  expect(existsSync(log)).toBe(true)
  const calls = readFileSync(log, 'utf8').trim().split('\n').map((line) => JSON.parse(line).argv)
  expect(calls).toContainEqual(['gateway', 'attach', '--json'])
})

test('Arrêter un tour en cours, puis supprimer la discussion', async ({ page }) => {
  test.setTimeout(90_000)
  const chat = await newChat(page)
  await composer(page).fill('Une longue recherche, ATTENDRE la fin')
  await composer(page).press('Enter')
  const mine = messages(page).getByRole('article', { name: 'Loïc' })
  await expect(mine.getByText('Helios répond…')).toBeVisible({ timeout: 15_000 })

  await mine.getByRole('group', { name: 'Gestes sur ce message' }).getByRole('button', { name: 'Arrêter' }).click()
  // The wait, still attached, reads the terminal receipt and writes the end (spec §4.7).
  await expect(mine.getByText('Arrêté')).toBeVisible({ timeout: 30_000 })
  await expect(messages(page).getByRole('article', { name: 'Helios' })).toHaveCount(0)
  await expect(composer(page)).toBeEnabled()

  await thread(page).getByRole('button', { name: 'Supprimer la discussion' }).click()
  const dialog = page.getByRole('dialog', { name: 'Supprimer la discussion ?' })
  await expect(dialog).toContainText('irréversible')
  await dialog.getByRole('button', { name: 'Supprimer définitivement' }).click()
  await expect(page).toHaveURL(/#\/conversations$/)
  await expect(page.locator(`a[href="#/conversations/${chat}"]`)).toHaveCount(0)
})

test('la recherche montre « Discussions » puis « Sessions lues », parcourue au clavier', async ({ page, request }) => {
  test.setTimeout(60_000)
  const { chat } = await answeredChat(request, `Que dit la session ${MARKERS.codex} ?`)
  await page.goto('/#/conversations')
  const field = page.getByRole('searchbox', { name: 'Chercher dans les conversations' })
  await field.focus()
  await page.keyboard.type(MARKERS.codex)
  await page.keyboard.press('Enter')

  const discussions = page.getByRole('region', { name: 'Discussions' })
  const sessions = page.getByRole('region', { name: 'Sessions lues' })
  const found = discussions.getByRole('list', { name: 'Discussions trouvées' }).getByRole('link')
  const read = sessions.getByRole('list', { name: 'Résultats de la recherche' }).getByRole('link')
  await expect(found).toHaveCount(1)
  await expect(read.first()).toBeVisible()
  expect((await discussions.boundingBox())!.y).toBeLessThan((await sessions.boundingBox())!.y)
  await page.screenshot({ path: 'e2e/screenshots/chat-recherche.png' })

  // From the field, the first result is the discussion, within the 8 tabs the sessions alone
  // take (conversations.spec); the sessions read come after it, past the « Relancer » of each group.
  const focused = (link: typeof found) => link.evaluate((el) => el === document.activeElement)
  let tabs = 0
  while (tabs < 8 && !(await focused(found.first()))) {
    await page.keyboard.press('Tab')
    tabs++
  }
  await expect(found.first()).toBeFocused()
  let more = 0
  while (more < 4 && !(await focused(read.first()))) {
    await page.keyboard.press('Tab')
    more++
  }
  await expect(read.first()).toBeFocused()
  console.log(`du champ à la première discussion : ${tabs} tabulations, à la première session : ${tabs + more}`)

  // A discussion hit opens the discussion, not a place in it.
  for (let i = 0; i < more; i++) await page.keyboard.press('Shift+Tab')
  await expect(found.first()).toBeFocused()
  await page.keyboard.press('Enter')
  await expect(page).toHaveURL(new RegExp(`#/conversations/${chat}$`))
  await expect(messages(page)).toContainText(MARKERS.codex)
})

test('« Créer une tâche » depuis une réponse de Helios, puis « Née de » ramène à la discussion', async ({ page, request }) => {
  test.setTimeout(60_000)
  const { chat, reply } = await answeredChat(request, 'Une question qui deviendra une tâche')
  await page.goto(`/#/conversations/${chat}`)
  const answer = messages(page).getByRole('article', { name: 'Helios' })
  await expect(answer).toContainText(REPLY)
  await answer.getByRole('button', { name: /^Créer une tâche depuis ce message \(Helios/ }).click()

  const dialog = page.getByRole('dialog', { name: 'Tâche depuis un message' })
  await expect(dialog).toContainText(REPLY)
  await expect(dialog).toContainText(reply.id)
  await expect(dialog.getByLabel('Titre')).toHaveValue('')
  await dialog.getByLabel('Titre').fill('Suivre la réponse de Helios e2e')
  await dialog.getByLabel('Objectif').fill('La réponse a une suite')
  await dialog.getByRole('button', { name: 'Créer la tâche' }).click()
  await expect(dialog).toBeHidden()

  await page.getByRole('button', { name: 'Ouvrir' }).click()
  const pane = page.getByRole('complementary', { name: 'Détail de Suivre la réponse de Helios e2e' })
  const origin = pane.getByRole('link', { name: `Née de ${reply.id}` })
  await expect(origin).toHaveAttribute('href', `#/conversations/${reply.id}`)
  await origin.click()
  // The locator resolves the message into its discussion, without one more history entry.
  await expect(page).toHaveURL(new RegExp(`#/conversations/${chat}$`))
  await expect(messages(page).getByRole('article', { name: 'Helios' })).toContainText(REPLY)

  // The discussion deleted, the link stays and says so.
  const gone = await request.delete(`${API}/api/chats/${chat}`, { headers: auth(), data: { confirm: true } })
  expect(gone.status()).toBe(204)
  await page.goto(`/#/conversations/${reply.id}`)
  await expect(page.getByRole('heading', { name: 'Discussion supprimée' })).toBeVisible()
})
