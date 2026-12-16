// Search in two groups (spec lot 2 §9): one submission asks both routes, the groups never merge.
import { act, fireEvent, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { clearToken, markLocked, markUnlocked, setToken } from '@/auth'
import { ConversationsView } from '../ConversationsView'
import { parseConversationsHash } from '../route'
import { conversation, hit, json, mount, refusal, serve, sourcesPage, type Call } from '../testSupport'
import { chat, chatChannel, chatHit, chatMessage, chatMessagePage } from './chatTestSupport'

const TOKEN = ['nxt', 'A'.repeat(43)].join('_')

type Answer = () => Response | Promise<Response>
type Api = { chats?: Answer; sessions?: Answer }

function api({ chats = () => json(200, { hits: [chatHit(7)] }), sessions = () => json(200, { hits: [hit(5)] }) }: Api = {}) {
  return serve((path) => {
    if (path === '/api/conversation-sources') return json(200, sourcesPage())
    if (path === '/api/conversations/search') return sessions()
    if (path === '/api/chats/search') return chats()
    if (path === '/api/chat-channels') return json(200, { channels: [chatChannel()] })
    if (path === '/api/chats/nx-chat-1/messages') return json(200, chatMessagePage([chatMessage(1), chatMessage(2)]))
    if (path === '/api/chats') return json(200, { chats: [chat(1)], next_cursor: null })
    if (path === '/api/conversations') return json(200, { conversations: [conversation(1)], next_cursor: null })
    return json(404, {})
  })
}

const view = (hash = '#/conversations') => <ConversationsView route={parseConversationsHash(hash)} />
const paths = (calls: Call[], path: string) => calls.filter((c) => c.path === path)
const field = () => screen.getByRole('searchbox', { name: 'Chercher dans les conversations' })
const submit = (q: string) => {
  fireEvent.change(field(), { target: { value: q } })
  fireEvent.submit(field().closest('form') as HTMLFormElement)
}
const group = (name: 'Discussions' | 'Sessions lues') => within(screen.getByRole('region', { name }))
const toggle = (name: 'Discussions' | 'Sessions lues') => screen.getByRole('button', { name })

beforeEach(() => {
  setToken(TOKEN)
  markUnlocked()
  window.location.hash = ''
})
afterEach(() => {
  vi.unstubAllGlobals()
  clearToken()
})

test('one submission asks both routes, never per key; two groups, « Discussions » first', async () => {
  const calls = api()
  mount(view())
  fireEvent.change(field(), { target: { value: 'cib' } })
  fireEvent.change(field(), { target: { value: 'cible' } })
  expect(paths(calls, '/api/chats/search')).toHaveLength(0)
  submit('cible')
  await screen.findByRole('list', { name: 'Discussions trouvées' })
  await screen.findByRole('list', { name: 'Résultats de la recherche' })
  expect(paths(calls, '/api/chats/search')).toHaveLength(1)
  expect(paths(calls, '/api/conversations/search')).toHaveLength(1)
  expect(paths(calls, '/api/chats/search')[0].params.toString()).toBe('q=cible')
  const groups = screen.getAllByRole('region').map((r) => r.getAttribute('aria-label'))
  expect(groups.indexOf('Discussions')).toBeLessThan(groups.indexOf('Sessions lues'))
  expect(group('Discussions').getAllByRole('listitem')).toHaveLength(1)
  expect(group('Sessions lues').getAllByRole('listitem')).toHaveLength(1)
})

test('a discussion hit: title, highlighted snippet as text, author, a link to the discussion only', async () => {
  api({ chats: () => json(200, { hits: [chatHit(7, { thread_title: null, snippet: '<b>x</b> \x02cible\x03' })] }) })
  const { container } = mount(view())
  submit('cible')
  const list = await screen.findByRole('list', { name: 'Discussions trouvées' })
  expect(within(list).getByRole('link')).toHaveAttribute('href', '#/conversations/nx-chat-1')
  expect(list).toHaveTextContent('Discussion sans titre')
  expect(list).toHaveTextContent('<b>x</b>')
  expect(container.querySelector('b')).toBeNull()
  expect(within(list).getByText('cible').tagName).toBe('MARK')
  expect(list).toHaveTextContent('Loïc')
})

test.each([
  ['Discussions', 'Sessions lues', { chats: () => refusal(422, 'x', 'recherche des discussions refusée') }],
  ['Sessions lues', 'Discussions', { sessions: () => refusal(422, 'x', 'recherche des sessions refusée') }],
] as const)('« %s » failing does not hide « %s », and retries alone', async (failed, other, over) => {
  const calls = api(over)
  mount(view())
  submit('cible')
  await waitFor(() => expect(group(other).getAllByRole('listitem')).toHaveLength(1))
  expect(await group(failed).findByText(/refusée/)).toBeInTheDocument()
  const [chats, sessions] = [paths(calls, '/api/chats/search').length, paths(calls, '/api/conversations/search').length]
  fireEvent.click(group(failed).getByRole('button', { name: 'Réessayer' }))
  await waitFor(() => expect(paths(calls, '/api/chats/search')).toHaveLength(failed === 'Discussions' ? chats + 1 : chats))
  expect(paths(calls, '/api/conversations/search')).toHaveLength(failed === 'Sessions lues' ? sessions + 1 : sessions)
})

test('no discussion found is said in its own group', async () => {
  api({ chats: () => json(200, { hits: [] }) })
  mount(view())
  submit('cible')
  expect(await group('Discussions').findByText('Aucun message trouvé.')).toBeInTheDocument()
  expect(await group('Sessions lues').findByText('1 résultat')).toBeInTheDocument()
})

test('the same search box in both modes: results and text survive the toggle, the open chat too', async () => {
  const calls = api()
  const { rerenderWith } = mount(view('#/conversations/nx-chat-1'))
  const box = await screen.findByRole('textbox', { name: 'Message à Helios' })
  fireEvent.change(box, { target: { value: 'brouillon' } })
  submit('cible')
  await screen.findByRole('list', { name: 'Discussions trouvées' })
  // The list gives way to the results; the open discussion and what was typed stay.
  expect(screen.queryByRole('list', { name: 'Discussions' })).toBeNull()
  expect(screen.getByRole('textbox', { name: 'Message à Helios' })).toHaveValue('brouillon')
  fireEvent.click(toggle('Sessions lues'))
  rerenderWith(view('#/conversations'))
  expect(field()).toHaveValue('cible')
  expect(screen.getByRole('list', { name: 'Discussions trouvées' })).toBeInTheDocument()
  expect(paths(calls, '/api/chats/search')).toHaveLength(1)
  fireEvent.click(screen.getByRole('button', { name: 'Effacer la recherche' }))
  expect(await screen.findByRole('list', { name: 'Conversations' })).toBeInTheDocument()
  expect(screen.queryByRole('region', { name: 'Discussions' })).toBeNull()
})

test('submitting a query run earlier asks the discussions again (A, then B, then A)', async () => {
  const calls = api()
  mount(view())
  submit('alpha')
  await waitFor(() => expect(paths(calls, '/api/chats/search')).toHaveLength(1))
  submit('beta')
  await waitFor(() => expect(paths(calls, '/api/chats/search')).toHaveLength(2))
  submit('alpha')
  await waitFor(() => expect(paths(calls, '/api/chats/search')).toHaveLength(3))
  submit('alpha')
  await waitFor(() => expect(paths(calls, '/api/chats/search')).toHaveLength(4))
})

test('a source filter picked in « Sessions lues » is named above the sessions found, in both modes', async () => {
  api()
  mount(view())
  await screen.findByRole('option', { name: 'Codex' })
  fireEvent.change(screen.getByRole('combobox', { name: 'Filtrer par source' }), { target: { value: 'codex' } })
  fireEvent.click(toggle('Discussions'))
  submit('cible')
  await screen.findByRole('list', { name: 'Discussions trouvées' })
  expect(group('Sessions lues').getByText('Filtre de source actif : Codex.')).toBeInTheDocument()
  expect(group('Discussions').queryByText(/Filtre de source/)).toBeNull()
})

test('locked: the discussions found leave the DOM and the cache, the typed text stays', async () => {
  api()
  const { client } = mount(view())
  submit('cible')
  await screen.findByRole('list', { name: 'Discussions trouvées' })
  act(() => markLocked('invalid_token'))
  await waitFor(() => expect(screen.queryByRole('list', { name: 'Discussions trouvées' })).toBeNull())
  expect(client.getQueryCache().findAll({ queryKey: ['conversations', 'chats', 'search'] }).every((q) => q.state.data === undefined)).toBe(true)
  expect(field()).toHaveValue('cible')
  act(() => markUnlocked())
  expect(screen.queryByRole('list', { name: 'Discussions trouvées' })).toBeNull()
})
