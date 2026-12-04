import { act, fireEvent, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { clearToken, markLocked, markUnlocked, setToken } from '@/auth'
import type { SourcesPage } from './conversationsApi'
import { ConversationsView } from './ConversationsView'
import { parseConversationsHash } from './route'
import { conversation, deferred, json, messagePage, mount, serve, source, sourcesPage, type Call } from './testSupport'

const TOKEN = 'nxt_' + 'A'.repeat(43)
const LIST = { conversations: [conversation(1), conversation(2, { workspace: '/home/loic/autre', source: 'codex', title: null })], next_cursor: null }

type Api = { list?: (params: URLSearchParams) => unknown; sources?: SourcesPage }

function api({ list = () => LIST, sources = sourcesPage() }: Api = {}) {
  return serve((path, params) => {
    if (path === '/api/conversation-sources') return json(200, sources)
    if (path === '/api/conversations') return json(200, list(params))
    if (path.endsWith('/messages')) return json(200, messagePage([1, 2]))
    return json(404, {})
  })
}

const view = (hash = '#/conversations') => <ConversationsView route={parseConversationsHash(hash)} />
const rows = () => within(screen.getByRole('list', { name: 'Conversations' })).getAllByRole('listitem')
const listCalls = (calls: Call[]) => calls.filter((c) => c.path === '/api/conversations')

beforeEach(() => {
  setToken(TOKEN)
  markUnlocked()
})
afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
  clearToken()
})

test('a row: title or « Session sans titre », source, folder, branch, age, count; the open one is current', async () => {
  api()
  mount(view('#/conversations/nx-conv-1'))
  await waitFor(() => expect(rows()).toHaveLength(2))
  const [first, second] = rows()
  expect(within(first).getByRole('link')).toHaveAttribute('aria-current', 'page')
  expect(first).toHaveTextContent('Session 1')
  expect(first).toHaveTextContent('Claude Code')
  expect(first).toHaveTextContent('master')
  expect(first).toHaveTextContent('3 messages')
  expect(within(first).getByRole('button', { name: 'Filtrer sur le projet Exemple' })).toHaveAttribute('title', 'F:\\Projet\\Exemple')
  expect(second).toHaveTextContent('Session sans titre')
  expect(second).toHaveTextContent('Codex')
  expect(within(second).getByRole('link')).not.toHaveAttribute('aria-current')
  expect(await screen.findByRole('heading', { name: 'Session 1', level: 2 })).toBeInTheDocument()
})

test('a missing session says since when', async () => {
  api({ list: () => ({ conversations: [conversation(1, { missing_since: '2026-11-27T10:00:00+00:00' })], next_cursor: null }) })
  mount(view())
  expect(await screen.findByText(/absente de la source depuis 27 nov\. 2026/)).toBeInTheDocument()
})

test('a refresh keeps the selection, the loaded pages, and never shows a row twice', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true })
  let refreshed = false
  const calls = api({
    sources: sourcesPage(undefined, 10),
    list: (params) => {
      if (params.get('before') === 'c1.p2') return { conversations: [conversation(3)], next_cursor: null }
      // On refresh, conversation 3 got a message and moved to the top of page 1.
      return refreshed
        ? { conversations: [conversation(3), conversation(1)], next_cursor: 'c1.p2' }
        : { conversations: [conversation(1), conversation(2)], next_cursor: 'c1.p2' }
    },
  })
  mount(view('#/conversations/nx-conv-1'))
  await waitFor(() => expect(rows()).toHaveLength(2))
  fireEvent.click(screen.getByRole('button', { name: 'Conversations plus anciennes' }))
  await waitFor(() => expect(rows()).toHaveLength(3))
  refreshed = true
  await act(() => vi.advanceTimersByTimeAsync(10_000))
  await waitFor(() => expect(rows().map((r) => within(r).getByRole('link').textContent)).toEqual([
    expect.stringContaining('Session 3'), expect.stringContaining('Session 1'),
  ]))
  expect(within(rows()[1]).getByRole('link')).toHaveAttribute('aria-current', 'page')
  expect(listCalls(calls).filter((c) => c.params.get('before') === 'c1.p2').length).toBeGreaterThanOrEqual(2)
})

test('source filter: only enabled sources are offered, and it reaches the server', async () => {
  const calls = api()
  mount(view())
  await waitFor(() => expect(rows()).toHaveLength(2))
  const select = screen.getByRole('combobox', { name: 'Filtrer par source' })
  expect(within(select).getAllByRole('option').map((o) => o.textContent)).toEqual(['Toutes les sources', 'Claude Code', 'Codex'])
  fireEvent.change(select, { target: { value: 'codex' } })
  await waitFor(() => expect(listCalls(calls).at(-1)?.params.get('source')).toBe('codex'))
  fireEvent.click(screen.getByRole('button', { name: 'Retirer les filtres' }))
  await waitFor(() => expect(listCalls(calls).at(-1)?.params.get('source')).toBeNull())
})

test('project filter: set by a row, offered from the loaded pages, kept and marked when absent', async () => {
  const calls = api({ list: (params) => (params.get('workspace') ? { conversations: [], next_cursor: null } : LIST) })
  mount(view())
  await waitFor(() => expect(rows()).toHaveLength(2))
  fireEvent.click(screen.getByRole('button', { name: 'Filtrer sur le projet autre' }))
  await waitFor(() => expect(listCalls(calls).at(-1)?.params.get('workspace')).toBe('/home/loic/autre'))
  const select = screen.getByRole('combobox', { name: 'Filtrer par projet' })
  expect(select).toHaveValue('/home/loic/autre')
  expect(await within(select).findByRole('option', { name: 'autre (absent des pages chargées)' })).toBeInTheDocument()
  expect(within(select).getByRole('option', { name: 'Exemple' })).toBeInTheDocument()
  expect(screen.getByText('Aucune conversation pour ces filtres.')).toBeInTheDocument()
})

test.each([
  ['every source disabled', sourcesPage([source({ enabled: false, state: 'disabled' })]), "Aucune source de conversations n'est activée."],
  ['first pass pending', sourcesPage([source({ state: 'pending' })], 60), 'Première lecture en cours : les conversations arrivent dans moins de 60 s.'],
  ['nothing in the window', sourcesPage(), 'Aucune conversation dans les 31 derniers jours.'],
])('empty list, %s', async (_, sources, text) => {
  api({ sources, list: () => ({ conversations: [], next_cursor: null }) })
  mount(view())
  expect(await screen.findByText(text)).toBeInTheDocument()
})

test('a failed refresh keeps the rows, marked stale', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true })
  let failing = false
  serve((path) => {
    if (path === '/api/conversation-sources') return json(200, sourcesPage(undefined, 10))
    if (failing) return json(500, { detail: { code: 'index_error', message: 'index des conversations illisible' } })
    return json(200, LIST)
  })
  mount(view())
  await waitFor(() => expect(rows()).toHaveLength(2))
  failing = true
  await act(() => vi.advanceTimersByTimeAsync(10_000 + 1_000 + 2_000 + 4_000))
  expect(await screen.findByText('Liste non à jour : Index des conversations illisible.')).toBeInTheDocument()
  expect(rows()).toHaveLength(2)
})

test('locked: no title nor body in the DOM, no conversation request; unlocked, everything is read again', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true })
  const calls = api({ sources: sourcesPage(undefined, 10) })
  mount(view('#/conversations/nx-conv-1'))
  await screen.findByText('corps 2')
  act(() => markLocked('invalid_token'))
  expect(screen.queryByText('corps 2')).toBeNull()
  expect(screen.queryByText('Session 1')).toBeNull()
  const before = calls.length
  // Past several periods of the sources, the list and the thread: nothing is read under the lock.
  await act(() => vi.advanceTimersByTimeAsync(35_000))
  expect(calls.length).toBe(before)
  act(() => markUnlocked())
  expect(await screen.findByText('corps 2')).toBeInTheDocument()
  expect(rows()).toHaveLength(2)
})

test('a lock clears the filters: unlocked, the project select and the query are unfiltered', async () => {
  const calls = api()
  mount(view())
  await waitFor(() => expect(rows()).toHaveLength(2))
  fireEvent.click(screen.getByRole('button', { name: 'Filtrer sur le projet autre' }))
  await waitFor(() => expect(listCalls(calls).at(-1)?.params.get('workspace')).toBe('/home/loic/autre'))
  act(() => markLocked('invalid_token'))
  const before = listCalls(calls).length
  act(() => markUnlocked())
  await waitFor(() => expect(listCalls(calls).length).toBeGreaterThan(before))
  expect(listCalls(calls).slice(before).every((c) => c.params.get('workspace') === null)).toBe(true)
  const select = screen.getByRole('combobox', { name: 'Filtrer par projet' })
  expect(select).toHaveValue('')
  expect(within(select).getByRole('option', { selected: true })).toHaveTextContent('Tous les projets')
  expect(screen.queryByRole('button', { name: 'Retirer les filtres' })).toBeNull()
})

test('a list page landing after the token is forgotten brings no project path back', async () => {
  const held = deferred<Response>()
  serve((path) => {
    if (path === '/api/conversation-sources') return json(200, sourcesPage())
    if (path === '/api/conversations') return held.promise
    return json(404, {})
  })
  mount(view())
  await waitFor(() => expect(screen.getByRole('combobox', { name: 'Filtrer par projet' })).toBeInTheDocument())
  act(() => clearToken())
  await act(async () => { held.resolve(json(200, LIST)) })
  const select = screen.getByRole('combobox', { name: 'Filtrer par projet' })
  expect(within(select).queryByRole('option', { name: /autre/ })).toBeNull()
  expect(select.innerHTML).not.toContain('/home/loic/autre')
})

test('the token forgotten: bodies leave the DOM and the cache at once', async () => {
  api()
  const { client } = mount(view('#/conversations/nx-conv-1'))
  await screen.findByText('corps 2')
  act(() => clearToken())
  expect(screen.queryByText('corps 2')).toBeNull()
  expect(screen.queryByText('Session 1')).toBeNull()
  expect(client.getQueryCache().findAll({ queryKey: ['conversations', 'list'] }).every((q) => q.state.data === undefined)).toBe(true)
})

test('no thread open: the right panel invites to choose', async () => {
  api()
  mount(view())
  expect(await screen.findByText('Choisis une conversation ou cherche un message.')).toBeInTheDocument()
})
