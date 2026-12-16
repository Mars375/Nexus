import { act, fireEvent, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { clearToken, markUnlocked, setToken } from '@/auth'
import { deferred, json, mount, refusal, type Call } from '../testSupport'
import { chatMessage, chatMessagePage, chatThreadApi } from './chatTestSupport'
import { ChatThread } from './ChatThread'

const TOKEN = ['nxt', 'A'.repeat(43)].join('_')
const thread = (enabled = true) => <ChatThread chat="nx-chat-1" enabled={enabled} channel={undefined} />
const bodies = () => within(screen.getByRole('list', { name: 'Messages' })).getAllByRole('listitem')
const reads = (calls: Call[]) => calls.filter((c) => c.path === '/api/chats/nx-chat-1/messages' && c.method === 'GET')

beforeEach(() => {
  setToken(TOKEN)
  markUnlocked()
})
afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
  clearToken()
})

test('opens on the last messages, oldest first: header, authors, bodies, states of Loïc\'s messages', async () => {
  chatThreadApi({
    messages: () => json(200, chatMessagePage([
      chatMessage(1, { state: 'answered' }), chatMessage(2), chatMessage(3, { state: 'failed', state_code: 'gateway_down' }),
    ])),
  })
  mount(thread())
  expect(await screen.findByRole('heading', { name: 'Discussion 1', level: 2 })).toBeInTheDocument()
  const [first, second, third] = bodies()
  expect(first).toHaveTextContent('Loïc')
  expect(first).toHaveTextContent('corps 1')
  expect(first).toHaveTextContent('Répondu')
  expect(second).toHaveTextContent('Helios')
  expect(second).toHaveTextContent('corps 2')
  expect(second).not.toHaveTextContent('Répondu')
  expect(third).toHaveTextContent('Non envoyé : passerelle arrêtée')
})

test('bodies are plain text: markup shows as typed, [REDACTED] and cut messages are badged', async () => {
  chatThreadApi({
    messages: () => json(200, chatMessagePage([
      chatMessage(1, { body: '<img src=x onerror=alert(1)> **gras**', redacted: true }),
      chatMessage(2, { truncated: true }),
    ])),
  })
  mount(thread())
  await screen.findByText('<img src=x onerror=alert(1)> **gras**')
  expect(document.querySelector('img')).toBeNull()
  expect(screen.getByText('secrets masqués')).toBeInTheDocument()
  expect(screen.getByText('message coupé (16 000 caractères gardés)')).toBeInTheDocument()
})

test('an empty discussion invites to write', async () => {
  chatThreadApi({ messages: () => json(200, chatMessagePage([])) })
  mount(thread())
  expect(await screen.findByText('Aucun message : écris le premier à Helios.')).toBeInTheDocument()
})

test('older messages are read before the first one held, without duplicates', async () => {
  const calls = chatThreadApi({
    messages: (params) => params.get('before')
      ? json(200, chatMessagePage([chatMessage(1), chatMessage(2, { body: 'ancien 2' })]))
      : json(200, chatMessagePage([chatMessage(2), chatMessage(3), chatMessage(4)], { more_before: true })),
  })
  mount(thread())
  await screen.findByText('corps 3')
  fireEvent.click(screen.getByRole('button', { name: 'Messages précédents' }))
  await waitFor(() => expect(bodies()).toHaveLength(4))
  expect(calls.find((c) => c.params.get('before'))?.params.get('before')).toBe(chatMessage(2).cursor)
  expect(bodies().map((b) => b.textContent)).toEqual([
    expect.stringContaining('corps 1'), expect.stringContaining('corps 2'), expect.stringContaining('corps 3'), expect.stringContaining('corps 4'),
  ])
  expect(screen.queryByRole('button', { name: 'Messages précédents' })).toBeNull()
})

test('while a message waits, every 2 s: the new messages by after=, and the state of the latest outgoing one in place', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true })
  let answered = false
  const calls = chatThreadApi({
    messages: (params) => params.get('after')
      ? json(200, chatMessagePage(answered ? [chatMessage(2)] : []))
      : json(200, chatMessagePage([chatMessage(1, { state: 'admitted' })])),
    place: () => json(200, { message: 'nx-chatmsg-1', thread: 'nx-chat-1', thread_cursor: 'x', direction: 'out', state: answered ? 'answered' : 'admitted', state_code: null, actions: [], source: 'nexus.db', measured_at: '2026-12-16T10:00:00+00:00' }),
  })
  mount(thread())
  await screen.findByText('Helios répond…')
  answered = true
  await act(() => vi.advanceTimersByTimeAsync(2_100))
  await waitFor(() => expect(bodies()).toHaveLength(2))
  expect(bodies()[0]).toHaveTextContent('Répondu')
  expect(bodies()[0]).toHaveTextContent('corps 1')
  expect(calls.some((c) => c.path === '/api/chats/messages/nx-chatmsg-1')).toBe(true)
  expect(reads(calls).at(-1)?.params.get('after')).toBe(chatMessage(1).cursor)
  // Answered: the pace slows to 30 s and the state is no longer read.
  const before = calls.length
  await act(() => vi.advanceTimersByTimeAsync(20_000))
  expect(calls.length).toBe(before)
  await act(() => vi.advanceTimersByTimeAsync(11_000))
  expect(calls.length).toBeGreaterThan(before)
})

test('a message that fails with no new message after it shows its new state', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true })
  let failed = false
  chatThreadApi({
    messages: (params) => json(200, chatMessagePage(params.get('after') ? [] : [chatMessage(1, { state: 'queued' })])),
    place: () => json(200, { message: 'nx-chatmsg-1', thread: 'nx-chat-1', thread_cursor: 'x', direction: 'out', state: failed ? 'failed' : 'queued', state_code: failed ? 'gateway_down' : null, actions: failed ? ['retry'] : [], source: 'nexus.db', measured_at: '2026-12-16T10:00:00+00:00' }),
  })
  mount(thread())
  await screen.findByText('En file')
  failed = true
  await act(() => vi.advanceTimersByTimeAsync(2_100))
  expect(await screen.findByText('Non envoyé : passerelle arrêtée')).toBeInTheDocument()
  expect(bodies()).toHaveLength(1)
})

test('a hidden tab does not poll', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true })
  const calls = chatThreadApi({ messages: () => json(200, chatMessagePage([chatMessage(1, { state: 'queued' })])), place: () => json(404, {}) })
  mount(thread())
  await screen.findByText('En file')
  const hidden = vi.spyOn(document, 'visibilityState', 'get').mockReturnValue('hidden')
  document.dispatchEvent(new Event('visibilitychange'))
  const before = reads(calls).length
  await act(() => vi.advanceTimersByTimeAsync(10_000))
  expect(reads(calls).length).toBe(before)
  hidden.mockRestore()
})

test('a failed refresh keeps the messages and says so, with a retry; a gone discussion says so', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true })
  let failing = false
  chatThreadApi({
    messages: () => (failing ? refusal(403, 'human_only', 'refusé') : json(200, chatMessagePage([chatMessage(1, { state: 'queued' })]))),
    place: () => json(404, {}),
  })
  mount(thread())
  await screen.findByText('corps 1')
  failing = true
  await act(() => vi.advanceTimersByTimeAsync(2_100))
  expect(await screen.findByText(/Fil non à jour : refusé/)).toBeInTheDocument()
  expect(screen.getByText('corps 1')).toBeInTheDocument()
})

test('a discussion that is gone (404) empties the thread without a retry', async () => {
  const calls = chatThreadApi({ messages: () => refusal(404, 'chat_not_found', 'discussion introuvable') })
  mount(thread())
  expect(await screen.findByRole('heading', { name: 'Discussion introuvable' })).toBeInTheDocument()
  expect(reads(calls)).toHaveLength(1)
  expect(screen.getByRole('link', { name: 'Retour à la liste' })).toHaveAttribute('href', '#/conversations')
})

test('disabled (locked): nothing drawn, nothing asked', async () => {
  const calls = chatThreadApi({ messages: () => json(200, chatMessagePage([chatMessage(1)])) })
  const { rerenderWith } = mount(thread())
  await screen.findByText('corps 1')
  rerenderWith(thread(false))
  expect(screen.queryByText('corps 1')).toBeNull()
  const before = calls.length
  await new Promise((r) => setTimeout(r, 50))
  expect(calls.length).toBe(before)
})

const placeOf = (id: string, state: string) =>
  json(200, { message: id, thread: 'nx-chat-1', thread_cursor: 'x', direction: 'out', state, state_code: null, actions: [], source: 'nexus.db', measured_at: '2026-12-16T10:00:00+00:00' })

test('the state is read before after=: an answered message never arrives without its reply', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true })
  // The reply lands on the server between the two reads of one pass (not of the first load,
  // whose place read only asks for the gestures).
  let landed = false
  let places = 0
  chatThreadApi({
    messages: (params) => json(200, chatMessagePage(params.get('after') ? (landed ? [chatMessage(2)] : []) : [chatMessage(1, { state: 'admitted' })])),
    place: (ref) => {
      if (++places === 1) return placeOf(ref, 'admitted')
      landed = true
      return placeOf(ref, 'answered')
    },
  })
  mount(thread())
  await screen.findByText('Helios répond…')
  await act(() => vi.advanceTimersByTimeAsync(2_100))
  await screen.findByText('Répondu')
  expect(bodies()).toHaveLength(2)
})

test('a message still moving is re-read even when a newer one arrives in the same pass', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true })
  chatThreadApi({
    messages: (params) => json(200, chatMessagePage(params.get('after')
      ? [chatMessage(2), chatMessage(3, { state: 'queued' })]
      : [chatMessage(1, { state: 'admitted' })])),
    place: (ref) => placeOf(ref, ref === 'nx-chatmsg-1' ? 'answered' : 'queued'),
  })
  mount(thread())
  await screen.findByText('Helios répond…')
  await act(() => vi.advanceTimersByTimeAsync(2_100))
  await waitFor(() => expect(bodies()).toHaveLength(3))
  await waitFor(() => expect(bodies()[0]).toHaveTextContent('Répondu'))
})

test('a discussion deleted while open empties the thread and stops reading it', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true })
  let gone = false
  const calls = chatThreadApi({
    messages: () => (gone ? refusal(404, 'chat_not_found', 'discussion introuvable') : json(200, chatMessagePage([chatMessage(1, { state: 'queued' })]))),
    place: () => json(404, {}),
  })
  mount(thread())
  await screen.findByText('corps 1')
  gone = true
  await act(() => vi.advanceTimersByTimeAsync(2_100))
  expect(await screen.findByRole('heading', { name: 'Discussion introuvable' })).toBeInTheDocument()
  expect(screen.queryByText('corps 1')).toBeNull()
  const before = reads(calls).length
  await act(() => vi.advanceTimersByTimeAsync(65_000))
  expect(reads(calls).length).toBe(before)
})

test('a 404 on older messages is a gone discussion too: emptied at once, not read again', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true })
  const calls = chatThreadApi({
    messages: (params) => (params.get('before')
      ? refusal(404, 'chat_not_found', 'discussion introuvable')
      : json(200, chatMessagePage([chatMessage(2), chatMessage(3)], { more_before: true }))),
  })
  mount(thread())
  await screen.findByText('corps 3')
  fireEvent.click(screen.getByRole('button', { name: 'Messages précédents' }))
  expect(await screen.findByRole('heading', { name: 'Discussion introuvable' })).toBeInTheDocument()
  expect(screen.queryByText('corps 3')).toBeNull()
  const before = reads(calls).length
  await act(() => vi.advanceTimersByTimeAsync(65_000))
  expect(reads(calls).length).toBe(before)
})

test('the last failed message is read again: another client may retry it, and the composer locks again', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true })
  let retried = false
  chatThreadApi({
    messages: (params) => json(200, chatMessagePage(params.get('after') ? [] : [chatMessage(1, { state: 'failed', state_code: 'gateway_down' })])),
    place: (ref) => placeOf(ref, retried ? 'queued' : 'failed'),
  })
  mount(thread())
  await screen.findByText('Non envoyé : passerelle arrêtée')
  expect(screen.getByRole('textbox', { name: 'Message à Helios' })).toBeEnabled()
  retried = true
  await act(() => vi.advanceTimersByTimeAsync(30_100))
  expect(await screen.findByText('En file')).toBeInTheDocument()
  expect(screen.getByRole('textbox', { name: 'Message à Helios' })).toBeDisabled()
})

test('a state read that fails is said, the messages stay, and the next good read clears it', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true })
  let failing = true
  chatThreadApi({
    messages: (params) => json(200, chatMessagePage(params.get('after') ? [] : [chatMessage(1, { state: 'queued' })])),
    place: (ref) => (failing ? refusal(500, 'index_error', 'x') : placeOf(ref, 'queued')),
  })
  mount(thread())
  await screen.findByText('corps 1')
  expect(screen.queryByText(/Fil non à jour/)).toBeNull()
  await act(() => vi.advanceTimersByTimeAsync(2_100))
  expect(await screen.findByText(/Fil non à jour : état du dernier message non relu/)).toBeInTheDocument()
  expect(screen.getByText('En file')).toBeInTheDocument()
  failing = false
  await act(() => vi.advanceTimersByTimeAsync(2_100))
  await waitFor(() => expect(screen.queryByText(/Fil non à jour/)).toBeNull())
})

test('scrolling while older messages are on their way is kept when they land', async () => {
  // jsdom has no layout: each message is 100 px high, the scroller's position is a plain value.
  Object.defineProperty(HTMLElement.prototype, 'offsetTop', {
    configurable: true,
    get(this: HTMLElement) {
      return this.tagName === 'LI' ? [...this.parentElement!.children].indexOf(this) * 100 : 0
    },
  })
  try {
    const held = deferred<Response>()
    chatThreadApi({
      messages: (params) => (params.get('before')
        ? held.promise
        : json(200, chatMessagePage([chatMessage(3), chatMessage(4)], { more_before: true }))),
    })
    mount(thread())
    await screen.findByText('corps 3')
    const scroller = screen.getByRole('list', { name: 'Messages' }).parentElement!
    let top = 0
    Object.defineProperties(scroller, {
      scrollTop: { configurable: true, get: () => top, set: (v: number) => { top = v } },
      scrollHeight: { configurable: true, get: () => 2000 },
      clientHeight: { configurable: true, get: () => 500 },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Messages précédents' }))
    top = 400
    fireEvent.scroll(scroller)
    await act(async () => { held.resolve(json(200, chatMessagePage([chatMessage(1), chatMessage(2)]))) })
    await waitFor(() => expect(bodies()).toHaveLength(4))
    // The reader stays on the same message: their 400 px, plus the 200 px added above.
    expect(top).toBe(600)
  } finally {
    delete (HTMLElement.prototype as unknown as { offsetTop?: number }).offsetTop
  }
})
