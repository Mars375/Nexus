// `#/conversations/nx-chatmsg-N` (« Née de » of a task born in the native chat, spec lot 2 §7.4).
import { act, fireEvent, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { clearToken, markUnlocked, setToken } from '@/auth'
import { ConversationsView } from '../ConversationsView'
import { parseConversationsHash } from '../route'
import { deferred, json, mount, refusal, serve, sourcesPage } from '../testSupport'
import { ChatMessageLocator } from './ChatMessageLocator'
import { chat, chatChannel, chatPlace } from './chatTestSupport'

const START = '#/conversations/nx-chatmsg-12'
const PLACE = chatPlace('nx-chatmsg-12', 'answered')

beforeEach(() => {
  clearToken()
  markUnlocked()
  window.location.hash = START
})
afterEach(() => {
  vi.unstubAllGlobals()
  clearToken()
  window.location.hash = ''
})

test('found: the hash is replaced by the discussion, without one more history entry', async () => {
  const calls = serve(() => json(200, PLACE))
  const entries = window.history.length
  mount(<ChatMessageLocator msg="nx-chatmsg-12" enabled />)
  await waitFor(() => expect(window.location.hash).toBe('#/conversations/nx-chat-1'))
  expect(window.history.length).toBe(entries)
  expect(calls.map((c) => c.path)).toEqual(['/api/chats/messages/nx-chatmsg-12'])
})

test('deleted discussion: the reference alone and why, no index wording', async () => {
  const calls = serve(() => refusal(404, 'not_found', 'message introuvable'))
  const { container } = mount(<ChatMessageLocator msg="nx-chatmsg-12" enabled />)
  expect(await screen.findByRole('heading', { name: 'Discussion supprimée' })).toBeInTheDocument()
  expect(screen.getByText('nx-chatmsg-12')).toBeInTheDocument()
  expect(container).toHaveTextContent('La discussion de ce message a été supprimée : il ne reste que cette référence.')
  expect(container).not.toHaveTextContent('index')
  expect(screen.getByRole('link', { name: 'Retour à la liste' })).toHaveAttribute('href', '#/conversations')
  expect(calls).toHaveLength(1)
  expect(window.location.hash).toBe(START)
})

test('another error: told, with a retry', async () => {
  let answer = refusal(403, 'human_only', 'réservé aux humains')
  serve(() => answer)
  mount(<ChatMessageLocator msg="nx-chatmsg-12" enabled />)
  expect(await screen.findByText(/Impossible de retrouver le message : réservé aux humains/)).toBeInTheDocument()
  answer = json(200, PLACE)
  fireEvent.click(screen.getByRole('button', { name: 'Réessayer' }))
  await waitFor(() => expect(window.location.hash).toBe('#/conversations/nx-chat-1'))
})

test('locked: no request, nothing shown', () => {
  const calls = serve(() => json(200, PLACE))
  const { container } = mount(<ChatMessageLocator msg="nx-chatmsg-12" enabled={false} />)
  expect(container).toBeEmptyDOMElement()
  expect(calls).toHaveLength(0)
})

test('the view resolves the route in « Discussions »', async () => {
  setToken(['nxt', 'A'.repeat(43)].join('_'))
  serve((path) => {
    if (path === '/api/conversation-sources') return json(200, sourcesPage())
    if (path === '/api/chat-channels') return json(200, { channels: [chatChannel()] })
    if (path === '/api/chats') return json(200, { chats: [chat(1)], next_cursor: null })
    if (path === '/api/chats/messages/nx-chatmsg-12') return json(200, PLACE)
    return json(404, {})
  })
  mount(<ConversationsView route={parseConversationsHash(START)} />)
  expect(screen.getByRole('button', { name: 'Discussions' })).toHaveAttribute('aria-pressed', 'true')
  await waitFor(() => expect(window.location.hash).toBe('#/conversations/nx-chat-1'))
})

test('the route left before the answer: the hash is not taken back', async () => {
  const gate = deferred<Response>()
  serve(() => gate.promise)
  const { client } = mount(<ChatMessageLocator msg="nx-chatmsg-12" enabled />)
  window.location.hash = '#/conversations'
  await act(async () => gate.resolve(json(200, PLACE)))
  await waitFor(() => expect(client.isFetching()).toBe(0))
  await act(async () => {})
  expect(window.location.hash).toBe('#/conversations')
})
