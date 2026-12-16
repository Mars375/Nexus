import { act, fireEvent, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { clearToken, markLocked, markUnlocked, setToken } from '@/auth'
import { deferred, json, mount, refusal, type Call } from '../testSupport'
import { chatChannel, chatMessage, chatMessagePage, chatPlace, chatThreadApi } from './chatTestSupport'
import { ChatThread } from './ChatThread'
import type { ChatChannel, ChatMessage } from './chatsApi'

const TOKEN = ['nxt', 'A'.repeat(43)].join('_')
const thread = (channel?: ChatChannel, enabled = true) => <ChatThread chat="nx-chat-1" enabled={enabled} channel={channel} />
const items = () => within(screen.getByRole('list', { name: 'Messages' })).getAllByRole('listitem')
/** The gesture area only: the message also carries « Créer une tâche », which is not a gesture. */
const gestureArea = (item: HTMLElement) => within(item).queryByRole('group', { name: 'Gestes sur ce message' })
const buttons = (item: HTMLElement) => {
  const area = gestureArea(item)
  return area ? within(area).queryAllByRole('button').map((b) => b.textContent) : []
}
const posts = (calls: Call[]) => calls.filter((c) => c.method === 'POST')
const pageReads = (calls: Call[]) => calls.filter((c) => c.path === '/api/chats/nx-chat-1/messages' && c.method === 'GET')

/** A thread of one outgoing message the server moves from `before` to `after` when a gesture lands. */
type Spot = { state: string; code?: string | null; actions?: readonly string[] }
function one(before: Spot, more: Parameters<typeof chatThreadApi>[0] = {}) {
  let now = before
  const message = () => chatMessage(1, { state: now.state, state_code: now.code ?? null })
  const calls = chatThreadApi({
    messages: (params) => json(200, chatMessagePage(params.get('after') ? [] : [message()])),
    place: (ref) => json(200, chatPlace(ref, now.state, [...(now.actions ?? [])], now.code ?? null)),
    ...more,
  })
  return { calls, move: (next: Spot) => { now = next }, message }
}

const UNKNOWN: Spot = { state: 'unknown', code: 'reply_timeout', actions: ['readback', 'stop', 'abandon'] }
const answer = (over: Partial<ChatMessage>) => json(200, chatMessage(1, over))

beforeEach(() => {
  setToken(TOKEN)
  markUnlocked()
})
afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
  clearToken()
})

test('the buttons are the gestures the server serves, on the first read, in its order; an unknown one is dropped', async () => {
  one({ ...UNKNOWN, actions: ['abandon', 'teleport', 'stop', 'readback'] })
  mount(thread())
  await screen.findByRole('button', { name: 'Relire' })
  expect(buttons(items()[0])).toEqual(['Relire', 'Arrêter', 'Abandonner'])
})

test.each([
  [{ state: 'failed', code: 'gateway_down', actions: ['retry'] }, ['Réessayer']],
  [{ state: 'admitted', actions: ['stop'] }, ['Arrêter']],
  [{ state: 'unknown', code: 'turn_lost', actions: ['resolve_lost', 'abandon'] }, ['Clore', 'Abandonner']],
  [{ state: 'answered', actions: [] }, []],
  [{ state: 'queued', actions: [] }, []],
] as const)('%o offers %o', async (spot, labels) => {
  one(spot)
  mount(thread())
  await screen.findByText('corps 1')
  await waitFor(() => expect(buttons(items()[0])).toEqual(labels))
})

test('an older failed message loses Réessayer as soon as a newer send exists', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true })
  let newer = false
  chatThreadApi({
    messages: (params) => json(200, chatMessagePage(params.get('after')
      ? (newer ? [chatMessage(3, { state: 'answered' })] : [])
      : [chatMessage(1, { state: 'failed', state_code: 'gateway_down' })])),
    place: (ref) => json(200, chatPlace(ref, 'failed', ['retry'], 'gateway_down')),
  })
  mount(thread())
  await screen.findByRole('button', { name: 'Réessayer' })
  newer = true
  await act(() => vi.advanceTimersByTimeAsync(30_100))
  await waitFor(() => expect(items()).toHaveLength(2))
  expect(buttons(items()[0])).toEqual([])
})

test('channel off: only Abandonner is offered, the server refuses the others', async () => {
  one(UNKNOWN)
  mount(thread(chatChannel({ enabled: false, state: 'disabled', code: 'channel_off' })))
  await screen.findByRole('button', { name: 'Abandonner' })
  expect(buttons(items()[0])).toEqual(['Abandonner'])
})

test.each([
  ['Réessayer', 'retry', { state: 'failed', code: 'gateway_down', actions: ['retry'] }],
  ['Relire', 'readback', UNKNOWN],
  ['Arrêter', 'stop', UNKNOWN],
  ['Clore', 'resolve-lost', { state: 'unknown', code: 'turn_lost', actions: ['resolve_lost', 'abandon'] }],
] as const)('%s: one POST without a body to /%s, then the thread is read again', async (label, route, spot) => {
  const held = deferred<Response>()
  const server = one(spot, { gesture: () => held.promise })
  mount(thread())
  const button = await screen.findByRole('button', { name: label })
  // Two clicks in the same tick, before React has drawn `disabled`.
  act(() => {
    button.click()
    button.click()
  })
  expect(posts(server.calls)).toEqual([expect.objectContaining({ path: `/api/chats/messages/nx-chatmsg-1/${route}`, body: undefined })])
  for (const b of within(gestureArea(items()[0])!).getAllByRole('button')) expect(b).toBeDisabled()
  const before = pageReads(server.calls).length
  server.move({ state: 'answered', actions: [] })
  await act(async () => { held.resolve(answer({ state: 'answered' })) })
  expect(await within(items()[0]).findByText('Répondu')).toBeInTheDocument()
  expect(pageReads(server.calls).length).toBeGreaterThan(before)
  expect(buttons(items()[0])).toEqual([])
  expect(screen.getByRole('textbox', { name: 'Message à Helios' })).toBeEnabled()
})

test('the three gestures that talk to Hermes wait longer than the usual 10 s', async () => {
  const timeout = vi.spyOn(AbortSignal, 'timeout')
  one(UNKNOWN, { gesture: () => answer({ state: 'unknown', state_code: 'reply_timeout' }) })
  mount(thread())
  fireEvent.click(await screen.findByRole('button', { name: 'Relire' }))
  await waitFor(() => expect(timeout).toHaveBeenCalledWith(60_000))
})

test('an answer that leaves the state as it was says so, until the state changes', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true })
  const server = one(UNKNOWN, { gesture: () => answer({ state: 'unknown', state_code: 'reply_timeout' }) })
  mount(thread())
  fireEvent.click(await screen.findByRole('button', { name: 'Relire' }))
  expect(await screen.findByText('Demande prise en compte : l’état n’a pas changé.')).toBeInTheDocument()
  server.move({ state: 'cancelled', actions: [] })
  await act(() => vi.advanceTimersByTimeAsync(30_100))
  await screen.findByText('Arrêté')
  expect(screen.queryByText(/n’a pas changé/)).toBeNull()
})

test.each([
  [409, 'wrong_state', 'Ce geste n’est plus permis dans l’état actuel du message.', false],
  [409, 'channel_disabled', 'Le canal du chat est éteint : le geste n’a pas été fait.', true],
  [409, 'gesture_pending', 'Un geste est déjà en cours sur ce message : réessaie dans un instant.', false],
  [409, 'chat_capacity', 'Helios traite déjà quatre discussions ; réessayez dans un instant.', false],
  [409, 'turn_not_started', 'Le tour n’a pas encore commencé chez Helios : réessaie dans un instant.', false],
  [409, 'turn_not_lost', 'Helios traite encore ce tour : il n’est plus perdu.', false],
  [409, 'retry_superseded', 'Un message plus récent a été envoyé : écris celui-ci de nouveau.', false],
  [409, 'profile_changed', 'Le profil Hermes a changé depuis le début de cette discussion : ouvre une nouvelle discussion.', false],
  [409, 'reply_pending', 'Helios n’a pas encore répondu à un autre message.', false],
  [409, 'turn_unsettled', 'Un autre tour a une issue inconnue : règle-le d’abord.', false],
  [429, 'chat_rate_limited', 'Trente envois par heure au plus ; réessayez plus tard.', false],
  [503, 'gateway_down', 'La passerelle de Helios ne répond pas. Le geste n’a pas été fait.', true],
  [503, 'hermes_bin_missing', 'Le binaire Hermes est introuvable : règle NEXUS_HERMES_BIN puis redémarre le serveur. Le geste n’a pas été fait.', true],
  [503, 'gateway_refused', 'La passerelle de Helios a refusé. Le geste n’a pas été fait.', true],
  [503, 'chat_stopping', 'Nexus s’arrête : le geste n’a pas été fait.', false],
  [503, 'index_busy', 'La base est occupée : réessaie dans un instant.', false],
  [500, 'index_error', 'La base des discussions est illisible : le geste n’a pas été fait.', false],
  [404, 'message_not_found', 'Ce message n’existe plus.', false],
  [418, 'from_the_future', 'Le geste a été refusé.', false],
] as const)('%i %s is said in French and the thread is read again', async (status, code, sentence, rereadsChannel) => {
  const server = one(UNKNOWN, { gesture: () => refusal(status, code, 'texte du serveur') })
  const { client } = mount(thread())
  const invalidated = vi.spyOn(client, 'invalidateQueries')
  const before = () => pageReads(server.calls).length
  const button = await screen.findByRole('button', { name: 'Relire' })
  const count = before()
  fireEvent.click(button)
  expect(await within(items()[0]).findByRole('alert')).toHaveTextContent(sentence)
  expect(screen.queryByText('texte du serveur')).toBeNull()
  await waitFor(() => expect(before()).toBeGreaterThan(count))
  expect(invalidated.mock.calls.some(([f]) => (f?.queryKey as unknown[] | undefined)?.at(-1) === 'channel')).toBe(rereadsChannel)
})

test('no answer at all: the outcome is unknown, said so, and the thread is read again', async () => {
  const server = one(UNKNOWN, { gesture: () => Promise.reject(new TypeError('network')) })
  mount(thread())
  const button = await screen.findByRole('button', { name: 'Relire' })
  const count = pageReads(server.calls).length
  fireEvent.click(button)
  expect(await within(items()[0]).findByRole('alert')).toHaveTextContent('Aucune réponse de Nexus : le geste a peut-être été fait.')
  await waitFor(() => expect(pageReads(server.calls).length).toBeGreaterThan(count))
  await waitFor(() => expect(screen.getByRole('button', { name: 'Relire' })).toBeEnabled())
})

test('Abandonner warns that a live turn may delay the next message, and sends only once confirmed', async () => {
  const server = one(UNKNOWN, { gesture: () => answer({ state: 'abandoned' }) })
  mount(thread())
  fireEvent.click(await screen.findByRole('button', { name: 'Abandonner' }))
  const dialog = await screen.findByRole('dialog', { name: 'Abandonner ce message ?' })
  expect(dialog).toHaveTextContent('un tour encore en cours chez Helios peut faire mettre ton prochain message en file')
  expect(posts(server.calls)).toHaveLength(0)
  fireEvent.click(within(dialog).getByRole('button', { name: 'Annuler' }))
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  expect(posts(server.calls)).toHaveLength(0)

  fireEvent.click(screen.getByRole('button', { name: 'Abandonner' }))
  server.move({ state: 'abandoned', actions: [] })
  fireEvent.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Abandonner le message' }))
  expect(await screen.findByText('Abandonné')).toBeInTheDocument()
  expect(posts(server.calls)).toEqual([expect.objectContaining({ path: '/api/chats/messages/nx-chatmsg-1/abandon' })])
  expect(screen.queryByRole('dialog')).toBeNull()
})

test('the Abandonner dialog cannot be dismissed while its request is in flight', async () => {
  const held = deferred<Response>()
  const server = one(UNKNOWN, { gesture: () => held.promise })
  mount(thread())
  fireEvent.click(await screen.findByRole('button', { name: 'Abandonner' }))
  const dialog = await screen.findByRole('dialog')
  const confirm = within(dialog).getByRole('button', { name: 'Abandonner le message' })
  act(() => {
    confirm.click()
    confirm.click()
  })
  // Whatever the refused second click settles must not close the dialog.
  await act(async () => {})
  expect(screen.getByRole('dialog')).toBeInTheDocument()
  expect(posts(server.calls)).toHaveLength(1)
  expect(confirm).toBeDisabled()
  expect(within(dialog).getByRole('button', { name: 'Annuler' })).toBeDisabled()
  fireEvent.keyDown(dialog, { key: 'Escape' })
  expect(screen.getByRole('dialog')).toBeInTheDocument()
  server.move({ state: 'abandoned', actions: [] })
  await act(async () => { held.resolve(answer({ state: 'abandoned' })) })
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
})

test('locked while a gesture is in flight: the late answer writes nothing back', async () => {
  const held = deferred<Response>()
  const server = one(UNKNOWN, { gesture: () => held.promise })
  const view = mount(thread())
  fireEvent.click(await screen.findByRole('button', { name: 'Relire' }))
  act(() => markLocked('auth_required'))
  view.rerenderWith(thread(undefined, false))
  view.client.removeQueries()
  const count = server.calls.length
  await act(async () => { held.resolve(answer({ state: 'answered', body: 'corps tardif' })) })
  await new Promise((r) => setTimeout(r, 20))
  expect(view.client.getQueryCache().getAll()).toEqual([])
  expect(server.calls.length).toBe(count)
})

test('left before the answer: coming back reads the server, not the late answer', async () => {
  const held = deferred<Response>()
  const server = one(UNKNOWN, { gesture: () => held.promise })
  const view = mount(thread())
  fireEvent.click(await screen.findByRole('button', { name: 'Relire' }))
  view.rerenderWith(<p>ailleurs</p>)
  server.move({ state: 'cancelled', actions: [] })
  await act(async () => { held.resolve(answer({ state: 'admitted' })) })
  view.rerenderWith(thread())
  expect(await screen.findByText('Arrêté')).toBeInTheDocument()
  expect(screen.queryByText('Helios répond…')).toBeNull()
})

test('a refused Abandonner closes the dialog, so the reason is read under the message', async () => {
  one(UNKNOWN, { gesture: () => refusal(409, 'gesture_pending', 'x') })
  mount(thread())
  fireEvent.click(await screen.findByRole('button', { name: 'Abandonner' }))
  fireEvent.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Abandonner le message' }))
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  expect(within(items()[0]).getByRole('alert')).toHaveTextContent('Un geste est déjà en cours')
})

/** The message settles between the page read and its place read: the page says `reply_timeout`. */
function settledInBetween(now: Spot, failingAfterFirst = false) {
  let places = 0
  return chatThreadApi({
    messages: (params) => json(200, chatMessagePage(params.get('after') ? [] : [chatMessage(1, { state: 'unknown', state_code: 'reply_timeout' })])),
    place: (ref) => (++places > 1 && failingAfterFirst
      ? refusal(500, 'index_error', 'x')
      : json(200, chatPlace(ref, now.state, [...(now.actions ?? [])], now.code ?? null))),
  })
}
const placeReads = (calls: Call[]) => calls.filter((c) => c.path === '/api/chats/messages/nx-chatmsg-1')

test.each([
  ['a final state', { state: 'cancelled' }, 'Arrêté', [], true],
  ['another code', { state: 'unknown', code: 'turn_lost', actions: ['resolve_lost', 'abandon'] }, 'Tour perdu', ['Clore', 'Abandonner'], false],
] as const)('%s served ahead of the page: read again after 2 s, then at the usual pace', async (_name, now, label, offered, free) => {
  vi.useFakeTimers({ shouldAdvanceTime: true })
  const calls = settledInBetween(now)
  mount(thread())
  await screen.findByText('Issue inconnue')
  await act(() => vi.advanceTimersByTimeAsync(2_100))
  expect(await screen.findByText(label)).toBeInTheDocument()
  expect(buttons(items()[0])).toEqual(offered)
  const box = screen.getByRole('textbox', { name: 'Message à Helios' })
  if (free) expect(box).toBeEnabled()
  else expect(box).toBeDisabled()
  const [pages, places] = [pageReads(calls).length, placeReads(calls).length]
  await act(() => vi.advanceTimersByTimeAsync(20_000))
  expect([pageReads(calls).length, placeReads(calls).length]).toEqual([pages, places])
})

test('a mismatch whose re-read fails does not keep the fast pace', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true })
  const calls = settledInBetween({ state: 'cancelled' }, true)
  mount(thread())
  await screen.findByText('Issue inconnue')
  await act(() => vi.advanceTimersByTimeAsync(2_100))
  expect(await screen.findByText(/état du dernier message non relu/)).toBeInTheDocument()
  const pages = pageReads(calls).length
  await act(() => vi.advanceTimersByTimeAsync(20_000))
  expect(pageReads(calls).length).toBe(pages)
})

test.each([
  ['accepted', () => answer({ state: 'abandoned' }), false],
  ['refused', () => refusal(409, 'wrong_state', 'x'), true],
])('a read sees `abandoned` before the POST is answered (%s): the dialog stays until the gesture ends', async (_name, reply, refused) => {
  vi.useFakeTimers({ shouldAdvanceTime: true })
  const held = deferred<Response>()
  const server = one(UNKNOWN, { gesture: () => held.promise })
  mount(thread())
  fireEvent.click(await screen.findByRole('button', { name: 'Abandonner' }))
  fireEvent.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Abandonner le message' }))
  server.move({ state: 'abandoned', actions: [] })
  await act(() => vi.advanceTimersByTimeAsync(30_100))
  await screen.findByText('Abandonné')
  const dialog = screen.getByRole('dialog', { name: 'Abandonner ce message ?' })
  expect(within(dialog).getByRole('button', { name: 'Annuler' })).toBeDisabled()
  await act(async () => { held.resolve(reply()) })
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  expect(within(items()[0]).queryByRole('alert') !== null).toBe(refused)
})
