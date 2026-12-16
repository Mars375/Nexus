import { act, fireEvent, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { clearToken, markLocked, markUnlocked, setToken } from '@/auth'
import { ConversationsView } from '../ConversationsView'
import { parseConversationsHash } from '../route'
import { conversation, deferred, json, mount, refusal, serve, sourcesPage } from '../testSupport'
import { chat, chatChannel, chatMessage, chatMessagePage } from './chatTestSupport'
import type { ChatChannel, ChatThread } from './chatsApi'

const TOKEN = ['nxt', 'A'.repeat(43)].join('_')
const CHATS = [chat(1), chat(2, { title: null })]

type Api = {
  chats?: (params: URLSearchParams) => { chats: ChatThread[]; next_cursor: string | null }
  channel?: ChatChannel
  create?: () => Response | Promise<Response>
  /** Overrides the channel answer (a failure, a hang). */
  channelAnswer?: () => Response | Promise<Response>
  list?: () => Response | Promise<Response>
}

function api({ chats = () => ({ chats: CHATS, next_cursor: null }), channel = chatChannel(), create, channelAnswer, list }: Api = {}) {
  return serve((path, params, call) => {
    if (path === '/api/conversation-sources') return json(200, sourcesPage(undefined, 10))
    if (path === '/api/conversations') return json(200, { conversations: [conversation(1)], next_cursor: null })
    if (path === '/api/chat-channels') return channelAnswer ? channelAnswer() : json(200, { channels: [channel] })
    if (path.endsWith('/messages') && path.startsWith('/api/chats/nx-chat-')) return json(200, chatMessagePage([chatMessage(1), chatMessage(2)]))
    if (path === '/api/chats' && call.method === 'POST') return create ? create() : json(201, chat(9, { title: null, message_count: 0 }))
    if (path === '/api/chats') return list ? list() : json(200, chats(params))
    return json(404, {})
  })
}

const view = (hash = '#/conversations') => <ConversationsView route={parseConversationsHash(hash)} />
const chatRows = () => within(screen.getByRole('list', { name: 'Discussions' })).getAllByRole('listitem')
const toggle = (name: 'Discussions' | 'Sessions lues') => screen.getByRole('button', { name })
const newChat = () => screen.getByRole('button', { name: 'Nouvelle discussion avec Helios' })

beforeEach(() => {
  setToken(TOKEN)
  markUnlocked()
  window.location.hash = ''
})
afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
  clearToken()
})

test('« Sessions lues » is the default and never asks for a chat; « Discussions » swaps the list', async () => {
  const calls = api()
  mount(view())
  await screen.findByRole('list', { name: 'Conversations' })
  expect(toggle('Sessions lues')).toHaveAttribute('aria-pressed', 'true')
  expect(toggle('Discussions')).toHaveAttribute('aria-pressed', 'false')
  expect(calls.some((c) => c.path === '/api/chats')).toBe(false)
  fireEvent.click(toggle('Discussions'))
  await waitFor(() => expect(chatRows()).toHaveLength(2))
  expect(toggle('Discussions')).toHaveAttribute('aria-pressed', 'true')
  expect(screen.queryByRole('list', { name: 'Conversations' })).toBeNull()
  expect(screen.queryByRole('combobox', { name: 'Filtrer par source' })).toBeNull()
  fireEvent.click(toggle('Sessions lues'))
  expect(await screen.findByRole('list', { name: 'Conversations' })).toBeInTheDocument()
  expect(screen.queryByRole('list', { name: 'Discussions' })).toBeNull()
})

test('a session route shows the sessions even when « Discussions » was picked', async () => {
  api()
  const { rerenderWith } = mount(view())
  fireEvent.click(await screen.findByRole('button', { name: 'Discussions' }))
  await waitFor(() => expect(chatRows()).toHaveLength(2))
  rerenderWith(view('#/conversations/nx-conv-1'))
  expect(toggle('Sessions lues')).toHaveAttribute('aria-pressed', 'true')
  expect(await screen.findByRole('list', { name: 'Conversations' })).toBeInTheDocument()
})

test('a chat route opens « Discussions » with the chat current; the thread is read in the right pane', async () => {
  api()
  mount(view('#/conversations/nx-chat-1'))
  await waitFor(() => expect(chatRows()).toHaveLength(2))
  expect(toggle('Discussions')).toHaveAttribute('aria-pressed', 'true')
  expect(within(chatRows()[0]).getByRole('link')).toHaveAttribute('aria-current', 'page')
  expect(await screen.findByRole('heading', { level: 2, name: 'Discussion 1' })).toBeInTheDocument()
})

test('« Sessions lues » from an open chat goes back to #/conversations', async () => {
  api()
  mount(view('#/conversations/nx-chat-1'))
  await waitFor(() => expect(chatRows()).toHaveLength(2))
  window.location.hash = '#/conversations/nx-chat-1'
  fireEvent.click(toggle('Sessions lues'))
  expect(window.location.hash).toBe('#/conversations')
})

test('the list is asked from the server, newest first, and older pages by cursor without duplicates', async () => {
  const calls = api({
    chats: (params) => params.get('before') === 'c1.p2'
      ? { chats: [chat(2), chat(3)], next_cursor: null }
      : { chats: [chat(1), chat(2)], next_cursor: 'c1.p2' },
  })
  mount(view('#/conversations/nx-chat-1'))
  await waitFor(() => expect(chatRows()).toHaveLength(2))
  fireEvent.click(screen.getByRole('button', { name: 'Discussions plus anciennes' }))
  await waitFor(() => expect(chatRows()).toHaveLength(3))
  expect(chatRows().map((r) => within(r).getByRole('link').textContent)).toEqual([
    expect.stringContaining('Discussion 1'), expect.stringContaining('Discussion 2'), expect.stringContaining('Discussion 3'),
  ])
  expect(calls.filter((c) => c.path === '/api/chats' && c.method === 'GET').at(-1)?.params.get('before')).toBe('c1.p2')
})

/** A server that honours `before` (the id of the last row read) over newest-first data. */
const paged = (data: () => ChatThread[], size: number) => (params: URLSearchParams) => {
  const all = data()
  const before = params.get('before')
  const start = before ? all.findIndex((c) => c.id === before) + 1 : 0
  const rows = all.slice(start, start + size)
  return { chats: rows, next_cursor: start + size < all.length ? rows.at(-1)!.id : null }
}

test('a refresh keeps the open chat and every loaded row, and a chat that moves up is not shown twice', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true })
  let data = [chat(1), chat(2), chat(3)]
  api({ chats: paged(() => data, 2) })
  mount(view('#/conversations/nx-chat-1'))
  await waitFor(() => expect(chatRows()).toHaveLength(2))
  fireEvent.click(screen.getByRole('button', { name: 'Discussions plus anciennes' }))
  await waitFor(() => expect(chatRows()).toHaveLength(3))
  // Chat 3 got a message and moved to the top; the loaded pages are read again, each from its cursor.
  data = [chat(3), chat(1), chat(2)]
  await act(() => vi.advanceTimersByTimeAsync(10_000))
  await waitFor(() => expect(chatRows().map((r) => within(r).getByRole('link').textContent)).toEqual([
    expect.stringContaining('Discussion 3'), expect.stringContaining('Discussion 1'), expect.stringContaining('Discussion 2'),
  ]))
  expect(within(chatRows()[1]).getByRole('link')).toHaveAttribute('aria-current', 'page')
})

test('a creation navigates on the 201 even when the list read that follows hangs or fails', async () => {
  let created = false
  const calls = api({
    create: () => { created = true; return json(201, chat(9)) },
    list: () => (created ? new Promise<Response>(() => {}) : json(200, { chats: CHATS, next_cursor: null })),
  })
  mount(view('#/conversations/nx-chat-1'))
  await waitFor(() => expect(newChat()).toBeEnabled())
  fireEvent.click(newChat())
  await waitFor(() => expect(window.location.hash).toBe('#/conversations/nx-chat-9'))
  expect(calls.filter((c) => c.method === 'POST')).toHaveLength(1)
})

test('the channel unreadable: a line and a reason in both modes, never a silent « non lu »', async () => {
  api({ channelAnswer: () => refusal(404, 'x', 'absent') })
  mount(view())
  const line = await screen.findByLabelText('Canal du chat')
  expect(line).toHaveTextContent('lecture impossible')
  fireEvent.click(toggle('Discussions'))
  await waitFor(() => expect(newChat()).toBeDisabled())
  expect(screen.getByTestId('new-chat-reason')).toHaveTextContent("L'état du canal de Helios n'a pas pu être lu.")
})

test('a good channel read, then a failed refresh: warned and the creation refused until the next success', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true })
  let fail = false
  api({ channelAnswer: () => (fail ? refusal(404, 'x', 'absent') : json(200, { channels: [chatChannel()] })) })
  mount(view('#/conversations/nx-chat-1'))
  await waitFor(() => expect(newChat()).toBeEnabled())
  fail = true
  await act(() => vi.advanceTimersByTimeAsync(61_000))
  await waitFor(() => expect(newChat()).toBeDisabled())
  expect(screen.getByTestId('new-chat-reason')).toHaveTextContent('État du canal non relu : la dernière lecture a échoué.')
  expect(screen.getByLabelText('Canal du chat')).toHaveTextContent('Canal de Helios : prêt')
  fail = false
  await act(() => vi.advanceTimersByTimeAsync(61_000))
  await waitFor(() => expect(newChat()).toBeEnabled())
  expect(screen.queryByTestId('new-chat-reason')).toBeNull()
})

test.each<[string, Partial<ChatChannel>, RegExp]>([
  ['off', { enabled: false, state: 'disabled', code: 'channel_off' }, /éteint/],
  ['no binary', { enabled: false, state: 'disabled', code: 'hermes_bin_missing' }, /NEXUS_HERMES_BIN/],
  ['unavailable', { state: 'unavailable', code: 'gateway_down' }, /ne répond pas/],
  ['outdated', { state: 'outdated', code: 'gateway_outdated' }, /trop ancienne/],
  ['incompatible', { state: 'incompatible', code: 'gateway_incompatible' }, /incompatible/],
])('channel %s: no new discussion, and the reason is on screen (not only in a tooltip)', async (_name, over, reason) => {
  api({ channel: chatChannel(over) })
  mount(view('#/conversations/nx-chat-1'))
  await waitFor(() => expect(chatRows()).toHaveLength(2))
  await waitFor(() => expect(newChat()).toBeDisabled())
  const why = await screen.findByTestId('new-chat-reason')
  expect(why).toHaveTextContent(reason)
  expect(newChat()).toHaveAttribute('aria-describedby', why.id)
})

test('the channel not read yet keeps the button disabled; in order or pending, it is enabled', async () => {
  const held = deferred<Response>()
  serve((path) => {
    if (path === '/api/chat-channels') return held.promise
    if (path === '/api/conversation-sources') return json(200, sourcesPage())
    if (path.endsWith('/messages')) return json(200, chatMessagePage([]))
    return json(200, { chats: CHATS, next_cursor: null })
  })
  mount(view('#/conversations/nx-chat-1'))
  await waitFor(() => expect(chatRows()).toHaveLength(2))
  expect(newChat()).toBeDisabled()
  expect(screen.getByTestId('new-chat-reason')).toHaveTextContent("L'état du canal de Helios n'est pas encore lu.")
  held.resolve(json(200, { channels: [chatChannel({ state: 'pending' })] }))
  await waitFor(() => expect(newChat()).toBeEnabled())
  expect(screen.queryByTestId('new-chat-reason')).toBeNull()
})

test('a new discussion: POST {agent: helios}, then the list is read again and the chat opens', async () => {
  const calls = api()
  mount(view('#/conversations/nx-chat-1'))
  await waitFor(() => expect(newChat()).toBeEnabled())
  fireEvent.click(newChat())
  await waitFor(() => expect(window.location.hash).toBe('#/conversations/nx-chat-9'))
  const posts = calls.filter((c) => c.path === '/api/chats' && c.method === 'POST')
  expect(posts).toHaveLength(1)
  expect(posts[0].body).toEqual({ agent: 'helios' })
  await waitFor(() => expect(calls.filter((c) => c.path === '/api/chats' && c.method === 'GET').length).toBeGreaterThanOrEqual(2))
})

test('a double click while the creation is on its way makes one request', async () => {
  const held = deferred<Response>()
  const calls = api({ create: () => held.promise })
  mount(view('#/conversations/nx-chat-1'))
  await waitFor(() => expect(newChat()).toBeEnabled())
  fireEvent.click(newChat())
  fireEvent.click(newChat())
  await waitFor(() => expect(newChat()).toBeDisabled())
  held.resolve(json(201, chat(9)))
  await waitFor(() => expect(window.location.hash).toBe('#/conversations/nx-chat-9'))
  expect(calls.filter((c) => c.path === '/api/chats' && c.method === 'POST')).toHaveLength(1)
})

test('a refused creation says why, opens nothing and can be tried again', async () => {
  let refuse = true
  const calls = api({
    create: () => refuse ? refusal(409, 'channel_disabled', 'canal du chat éteint : ni nouvelle discussion ni envoi') : json(201, chat(9)),
  })
  mount(view('#/conversations/nx-chat-1'))
  await waitFor(() => expect(newChat()).toBeEnabled())
  fireEvent.click(newChat())
  expect(await screen.findByRole('alert')).toHaveTextContent('canal du chat éteint : ni nouvelle discussion ni envoi')
  expect(window.location.hash).toBe('')
  refuse = false
  await waitFor(() => expect(newChat()).toBeEnabled())
  fireEvent.click(newChat())
  await waitFor(() => expect(window.location.hash).toBe('#/conversations/nx-chat-9'))
  expect(screen.queryByRole('alert')).toBeNull()
  expect(calls.filter((c) => c.method === 'POST')).toHaveLength(2)
})

test('the channel line is shown with the sources of the sessions mode', async () => {
  api({ channel: chatChannel({ state: 'unavailable', code: 'gateway_down' }) })
  mount(view())
  const line = await screen.findByLabelText('Canal du chat')
  expect(line).toHaveTextContent('Canal de Helios')
  expect(line).toHaveTextContent(/ne répond pas/)
})

test('locked: no chat title in the DOM and no chat request; unlocked, they are read again', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true })
  const calls = api()
  mount(view('#/conversations/nx-chat-1'))
  await waitFor(() => expect(chatRows()).toHaveLength(2))
  act(() => markLocked('invalid_token'))
  expect(screen.queryByText('Discussion 1')).toBeNull()
  expect(screen.queryByRole('button', { name: 'Nouvelle discussion avec Helios' })).toBeNull()
  const before = calls.length
  await act(() => vi.advanceTimersByTimeAsync(130_000))
  expect(calls.length).toBe(before)
  act(() => markUnlocked())
  await waitFor(() => expect(chatRows()).toHaveLength(2))
})

test('« Discussions » from an open session leaves the session route and shows the chats', async () => {
  api()
  mount(view('#/conversations/nx-conv-1'))
  window.location.hash = '#/conversations/nx-conv-1'
  fireEvent.click(await screen.findByRole('button', { name: 'Discussions' }))
  expect(window.location.hash).toBe('#/conversations')
})

test('a direct load on a chat keeps « Discussions » once the route goes back to #/conversations', async () => {
  api()
  const { rerenderWith } = mount(view('#/conversations/nx-chat-1'))
  await waitFor(() => expect(chatRows()).toHaveLength(2))
  rerenderWith(view('#/conversations'))
  expect(toggle('Discussions')).toHaveAttribute('aria-pressed', 'true')
  expect(screen.getByRole('list', { name: 'Discussions' })).toBeInTheDocument()
})

test('« Sessions lues » stays picked when the route leaves an open session', async () => {
  api()
  const { rerenderWith } = mount(view())
  fireEvent.click(await screen.findByRole('button', { name: 'Discussions' }))
  await waitFor(() => expect(chatRows()).toHaveLength(2))
  rerenderWith(view('#/conversations/nx-conv-1'))
  rerenderWith(view('#/conversations'))
  expect(toggle('Sessions lues')).toHaveAttribute('aria-pressed', 'true')
})

test('a creation that lands after the screen was left does not move the URL', async () => {
  const held = deferred<Response>()
  api({ create: () => held.promise })
  const { rerenderWith } = mount(view('#/conversations/nx-chat-1'))
  await waitFor(() => expect(newChat()).toBeEnabled())
  fireEvent.click(newChat())
  await waitFor(() => expect(newChat()).toBeDisabled())
  fireEvent.click(toggle('Sessions lues'))
  rerenderWith(view('#/conversations'))
  expect(screen.queryByRole('button', { name: 'Nouvelle discussion avec Helios' })).toBeNull()
  held.resolve(json(201, chat(9)))
  await act(async () => { await new Promise((r) => setTimeout(r, 50)) })
  expect(window.location.hash).toBe('#/conversations')
})

test('the text typed in a discussion survives a trip to « Sessions lues » and back', async () => {
  api()
  const { rerenderWith } = mount(view('#/conversations/nx-chat-1'))
  fireEvent.change(await screen.findByRole('textbox', { name: 'Message à Helios' }), { target: { value: 'brouillon' } })
  fireEvent.click(toggle('Sessions lues'))
  rerenderWith(view('#/conversations'))
  expect(screen.queryByRole('textbox', { name: 'Message à Helios' })).toBeNull()
  fireEvent.click(toggle('Discussions'))
  rerenderWith(view('#/conversations/nx-chat-1'))
  expect(await screen.findByRole('textbox', { name: 'Message à Helios' })).toHaveValue('brouillon')
})

test('a send refused because the channel was switched off re-reads the channel: locked and said at once', async () => {
  let off = false
  serve((path, _params, call) => {
    if (path === '/api/conversation-sources') return json(200, sourcesPage())
    if (path === '/api/chat-channels') return json(200, { channels: [off ? chatChannel({ enabled: false, state: 'disabled', code: 'channel_off' }) : chatChannel()] })
    if (path === '/api/chats/nx-chat-1/messages' && call.method === 'POST') {
      off = true
      return refusal(409, 'channel_disabled', 'x')
    }
    if (path === '/api/chats/nx-chat-1/messages') return json(200, chatMessagePage([chatMessage(1), chatMessage(2)]))
    return json(200, { chats: CHATS, next_cursor: null })
  })
  mount(view('#/conversations/nx-chat-1'))
  const box = await screen.findByRole('textbox', { name: 'Message à Helios' })
  await waitFor(() => expect(screen.getByLabelText('Canal du chat')).toHaveTextContent('prêt'))
  fireEvent.change(box, { target: { value: 'salut' } })
  fireEvent.click(screen.getByRole('button', { name: 'Envoyer' }))
  await waitFor(() => expect(screen.getByLabelText('Canal du chat')).toHaveTextContent('éteint'))
  expect(box).toBeDisabled()
  expect(box).toHaveValue('salut')
})
