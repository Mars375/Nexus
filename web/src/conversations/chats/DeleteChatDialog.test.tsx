import { act, fireEvent, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { clearToken, markUnlocked, setToken } from '@/auth'
import { deferred, json, mount, refusal, type Call } from '../testSupport'
import { chatMessage, chatMessagePage, chatPlace, chatThreadApi } from './chatTestSupport'
import { chatSearchKey, chatsKey } from './chatQueries'
import { ChatThread } from './ChatThread'

const TOKEN = ['nxt', 'A'.repeat(43)].join('_')
const thread = <ChatThread chat="nx-chat-1" enabled channel={undefined} />
const removals = (calls: Call[]) => calls.filter((c) => c.method === 'DELETE')
const KEY = [...chatsKey, 'thread', 'nx-chat-1']

beforeEach(() => {
  setToken(TOKEN)
  markUnlocked()
  window.location.hash = '#/conversations/nx-chat-1'
})
afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
  clearToken()
  window.location.hash = ''
})

const withState = (state: string, more: Parameters<typeof chatThreadApi>[0] = {}) =>
  chatThreadApi({
    messages: (params) => json(200, chatMessagePage(params.get('after') ? [] : [chatMessage(1, { state })])),
    place: (ref) => json(200, chatPlace(ref, state)),
    ...more,
  })

async function open() {
  fireEvent.click(await screen.findByRole('button', { name: 'Supprimer la discussion' }))
  return screen.findByRole('dialog', { name: 'Supprimer la discussion ?' })
}
const confirmIn = (dialog: HTMLElement) => within(dialog).getByRole('button', { name: 'Supprimer définitivement' })

test('the dialog says what is lost and what is kept; Annuler sends nothing', async () => {
  const calls = withState('answered')
  mount(thread)
  const dialog = await open()
  expect(dialog).toHaveTextContent('irréversible')
  expect(dialog).toHaveTextContent('Les sauvegardes existantes la gardent jusqu’à leur rotation')
  fireEvent.click(within(dialog).getByRole('button', { name: 'Annuler' }))
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  expect(removals(calls)).toHaveLength(0)
})

test.each([
  ['204', () => new Response(null, { status: 204 })],
  ['404, already gone', () => refusal(404, 'chat_not_found', 'discussion introuvable')],
])('%s: one confirmed DELETE, the screen clears, the body leaves the cache, the list is read again', async (_name, respond) => {
  const calls = withState('answered', { remove: respond })
  const { client } = mount(thread)
  const invalidated = vi.spyOn(client, 'invalidateQueries')
  const confirm = confirmIn(await open())
  act(() => {
    confirm.click()
    confirm.click()
  })
  expect(await screen.findByRole('heading', { name: 'Discussion introuvable' })).toBeInTheDocument()
  expect(removals(calls)).toEqual([expect.objectContaining({ path: '/api/chats/nx-chat-1', body: { confirm: true } })])
  expect(screen.queryByText('corps 1')).toBeNull()
  expect(client.getQueryData(KEY)).toBeUndefined()
  expect(window.location.hash).toBe('#/conversations')
  expect(invalidated.mock.calls.some(([f]) => (f?.queryKey as unknown[] | undefined)?.at(-1) === 'list')).toBe(true)
})

test('in flight: the dialog cannot be dismissed', async () => {
  const held = deferred<Response>()
  withState('answered', { remove: () => held.promise })
  mount(thread)
  const dialog = await open()
  fireEvent.click(confirmIn(dialog))
  expect(confirmIn(dialog)).toBeDisabled()
  expect(within(dialog).getByRole('button', { name: 'Annuler' })).toBeDisabled()
  fireEvent.keyDown(dialog, { key: 'Escape' })
  expect(screen.getByRole('dialog')).toBeInTheDocument()
  await act(async () => { held.resolve(new Response(null, { status: 204 })) })
})

test.each([
  [() => refusal(409, 'reply_pending', 'texte du serveur'), 'Un message est en cours d’envoi ou attend sa réponse : supprime la discussion ensuite.'],
  [() => refusal(503, 'index_busy', 'texte du serveur'), 'La base est occupée : réessaie dans un instant.'],
  [() => Promise.reject(new TypeError('network')), 'Aucune réponse de Nexus : la discussion a peut-être été supprimée.'],
])('a refused delete is said in French in the dialog, and the thread is read again', async (respond, sentence) => {
  const calls = withState('answered', { remove: respond })
  mount(thread)
  const dialog = await open()
  const count = calls.filter((c) => c.method === 'GET').length
  fireEvent.click(confirmIn(dialog))
  expect(await within(dialog).findByRole('alert')).toHaveTextContent(sentence)
  expect(within(dialog).queryByText('texte du serveur')).toBeNull()
  await waitFor(() => expect(calls.filter((c) => c.method === 'GET').length).toBeGreaterThan(count))
  expect(window.location.hash).toBe('#/conversations/nx-chat-1')
})

test.each(['submitting', 'admitted'])('a %s message: deletion is off and says why', async (state) => {
  withState(state)
  mount(thread)
  const button = await screen.findByRole('button', { name: 'Supprimer la discussion' })
  expect(button).toBeDisabled()
  expect(button).toHaveAccessibleDescription('Suppression impossible tant qu’un message est en cours d’envoi ou attend sa réponse.')
})

test.each(['queued', 'unknown', 'failed'])('a %s message does not prevent deletion', async (state) => {
  withState(state)
  mount(thread)
  expect(await screen.findByRole('button', { name: 'Supprimer la discussion' })).toBeEnabled()
})

test('left before the answer: the URL is not moved, the deleted body still leaves the cache', async () => {
  const held = deferred<Response>()
  withState('answered', { remove: () => held.promise })
  const view = mount(thread)
  fireEvent.click(confirmIn(await open()))
  view.rerenderWith(<p>ailleurs</p>)
  window.location.hash = '#/conversations/nx-chat-2'
  await act(async () => { held.resolve(new Response(null, { status: 204 })) })
  expect(window.location.hash).toBe('#/conversations/nx-chat-2')
  expect(view.client.getQueryData(KEY)).toBeUndefined()
})

test.each([
  ['204', () => new Response(null, { status: 204 }), '#/conversations'],
  ['no answer', () => Promise.reject(new TypeError('network')), '#/conversations/nx-chat-1'],
])('a read sees the 404 before the DELETE is answered (%s): the dialog stays until the request ends', async (_name, reply, hash) => {
  vi.useFakeTimers({ shouldAdvanceTime: true })
  const held = deferred<void>()
  let gone = false
  withState('answered', {
    messages: (params) => (gone
      ? refusal(404, 'chat_not_found', 'discussion introuvable')
      : json(200, chatMessagePage(params.get('after') ? [] : [chatMessage(1)]))),
    remove: () => held.promise.then(reply),
  })
  mount(thread)
  fireEvent.click(confirmIn(await open()))
  gone = true
  await act(() => vi.advanceTimersByTimeAsync(30_100))
  const dialog = screen.getByRole('dialog', { name: 'Supprimer la discussion ?' })
  expect(confirmIn(dialog)).toBeDisabled()
  await act(async () => { held.resolve() })
  expect(await screen.findByRole('heading', { name: 'Discussion introuvable' })).toBeInTheDocument()
  expect(screen.queryByRole('dialog')).toBeNull()
  expect(window.location.hash).toBe(hash)
})

const GESTURING = 'Suppression impossible tant qu’un geste sur un message est en cours.'
const lostTurn = (held: Promise<Response>) =>
  chatThreadApi({
    messages: (params) => json(200, chatMessagePage(params.get('after') ? [] : [chatMessage(1, { state: 'unknown', state_code: 'turn_lost' })])),
    place: (ref) => json(200, chatPlace(ref, 'unknown', ['resolve_lost', 'abandon'], 'turn_lost')),
    gesture: () => held,
  })

test('a gesture in flight: deletion is off and says why, until the gesture ends', async () => {
  const held = deferred<Response>()
  lostTurn(held.promise)
  mount(thread)
  fireEvent.click(await screen.findByRole('button', { name: 'Clore' }))
  const button = screen.getByRole('button', { name: 'Supprimer la discussion' })
  expect(button).toBeDisabled()
  expect(button).toHaveAccessibleDescription(GESTURING)
  await act(async () => { held.resolve(refusal(409, 'turn_not_lost', 'x')) })
  await waitFor(() => expect(button).toBeEnabled())
  expect(screen.queryByText(GESTURING)).toBeNull()
})

test('a gesture that starts with the dialog already open turns its confirmation off', async () => {
  const held = deferred<Response>()
  const calls = lostTurn(held.promise)
  mount(thread)
  await screen.findByRole('button', { name: 'Clore' })
  const dialog = await open()
  // Behind the modal dialog: hidden from the roles, still clickable by a script.
  fireEvent.click(screen.getByRole('button', { name: 'Clore', hidden: true }))
  expect(confirmIn(dialog)).toBeDisabled()
  expect(dialog).toHaveTextContent(GESTURING)
  fireEvent.click(confirmIn(dialog))
  expect(removals(calls)).toHaveLength(0)
  await act(async () => { held.resolve(refusal(409, 'turn_not_lost', 'x')) })
  await waitFor(() => expect(confirmIn(dialog)).toBeEnabled())
})

test('deleted: no excerpt of a search stays in the cache', async () => {
  withState('answered', { remove: () => new Response(null, { status: 204 }) })
  const { client } = mount(thread)
  client.setQueryData(chatSearchKey('corps'), { hits: [{ snippet: 'corps 1' }] })
  fireEvent.click(confirmIn(await open()))
  await waitFor(() => expect(client.getQueryData(chatSearchKey('corps'))).toBeUndefined())
})
