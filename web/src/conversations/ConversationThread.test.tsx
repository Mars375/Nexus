import { act, fireEvent, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { clearToken, markUnlocked } from '@/auth'
import { ConversationThread } from './ConversationThread'
import type { Anchor } from './route'
import { deferred, json, message, messagePage, mount, refusal, serve, type Call } from './testSupport'

const CURSOR = 'm1.2026-11-27T10:00:00+00:00.4'
const ANCHOR: Anchor = { after: CURSOR, msg: 'nx-msg-5' }

const thread = (anchor: Anchor | null = null, over: { enabled?: boolean; positionLost?: boolean } = {}) => (
  <ConversationThread
    conversation="nx-conv-1" anchor={anchor} positionLost={over.positionLost ?? false}
    enabled={over.enabled ?? true} pollMs={10_000} retentionDays={31}
  />
)
const messagesCalls = (calls: Call[]) => calls.filter((c) => c.path === '/api/conversations/nx-conv-1/messages')
const bodies = () => screen.queryAllByRole('article')

beforeEach(() => {
  clearToken()
  markUnlocked()
})
afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

test('a body is plain text: HTML stays text, secrets become badges, flags and authors are told', async () => {
  const html = '<img src=x onerror=alert(1)><script>window.bad = 1</script>'
  serve(() => json(200, messagePage([], {
    messages: [
      message(1, { body: `${html} clé [REDACTED] fin`, redacted: true, truncated: true, author: 'unknown' }),
      message(2, { author: 'pirate' }),
    ],
  }, 2)))
  const { container } = mount(thread())
  const first = (await screen.findAllByRole('article'))[0]
  expect(container.querySelector('img')).toBeNull()
  expect(container.querySelector('script')).toBeNull()
  expect(first).toHaveTextContent(html)
  expect(within(first).getByText('secret masqué')).toBeInTheDocument()
  expect(first).not.toHaveTextContent('[REDACTED]')
  expect(first).toHaveTextContent('message coupé (16 000 caractères gardés)')
  expect(first).toHaveTextContent('secrets masqués')
  expect(first).toHaveTextContent('auteur non vérifié')
  expect(bodies()[1]).toHaveTextContent('auteur non reconnu')
  expect(bodies()[1]).not.toHaveTextContent('pirate')
})

test('the header carries the provenance: source, external reference, indexing age', async () => {
  serve(() => json(200, messagePage([1, 2])))
  mount(thread())
  const heading = await screen.findByRole('heading', { name: 'Session 1' })
  const header = heading.closest('header') as HTMLElement
  expect(header).toHaveTextContent(/source : claude-code · claude-session:[0-9-]+1 · indexée il y a \d+ j/)
  expect(header).toHaveTextContent('F:\\Projet\\Exemple · master')
})

test('opened on a found message: highlighted, focused; older context climbs from its own cursor', async () => {
  const calls = serve((_, params) => params.get('before')
    ? json(200, messagePage([3, 4], { more_before: false }))
    : json(200, messagePage([5, 6], { more_before: true, more_after: true }, 10)))
  mount(thread(ANCHOR))
  const found = await screen.findByRole('article', { current: true })
  expect(found).toHaveTextContent('corps 5')
  expect(found).toHaveFocus()
  expect(messagesCalls(calls)[0].params.get('after')).toBe(CURSOR)
  fireEvent.click(screen.getByRole('button', { name: 'Messages précédents' }))
  await waitFor(() => expect(bodies()).toHaveLength(4))
  expect(messagesCalls(calls)[1].params.get('before')).toBe('m1.2026-11-27T10:00:00+00:00.5')
  expect(bodies()[0]).toHaveTextContent('corps 3')
  expect(screen.getByRole('button', { name: 'Messages suivants' })).toBeInTheDocument()
})

test('the found message purged meanwhile: a note, nothing highlighted', async () => {
  serve(() => json(200, messagePage([6], { more_after: true }, 10)))
  mount(thread(ANCHOR))
  expect(await screen.findByText(/Le message trouvé n'est plus dans l'index/)).toBeInTheDocument()
  expect(screen.queryByRole('article', { current: true })).toBeNull()
})

test('a cursor refused by the server reopens the thread at its end, and says so', async () => {
  const calls = serve((_, params) => params.get('after')
    ? refusal(422, 'invalid_cursor', 'after : curseur invalide (jamais recopié)')
    : json(200, messagePage([1, 2])))
  mount(thread(ANCHOR))
  expect(await screen.findByText('Position du message perdue : fil ouvert à la fin.')).toBeInTheDocument()
  expect(bodies()).toHaveLength(2)
  expect(messagesCalls(calls)).toHaveLength(2)
})

test('a hash cursor already judged invalid opens at the end with the same note', async () => {
  serve(() => json(200, messagePage([1])))
  mount(thread(null, { positionLost: true }))
  expect(await screen.findByText('Position du message perdue : fil ouvert à la fin.')).toBeInTheDocument()
})

test('an empty page at opening without a cursor: the conversation is gone', async () => {
  serve(() => json(200, messagePage([], {}, 0)))
  mount(thread())
  const gone = await screen.findByRole('heading', { name: 'Conversation partie' })
  await waitFor(() => expect(gone).toHaveFocus())
  expect(screen.getByText(/plus vieille que 31 jours/)).toBeInTheDocument()
  expect(screen.getByRole('link', { name: 'Retour à la liste' })).toHaveAttribute('href', '#/conversations')
})

test('the end is polled: new messages added once, an empty page changes nothing', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true })
  let tail = messagePage([], {}, 2)
  const calls = serve((_, params) => params.get('after') ? json(200, tail) : json(200, messagePage([1, 2])))
  mount(thread())
  await screen.findByText('corps 2')
  await act(() => vi.advanceTimersByTimeAsync(10_000))
  expect(messagesCalls(calls)).toHaveLength(2)
  expect(messagesCalls(calls)[1].params.get('after')).toBe('m1.2026-11-27T10:00:00+00:00.2')
  expect(bodies()).toHaveLength(2)
  expect(screen.queryByRole('status')).toBeNull()
  tail = messagePage([2, 3], {}, 3)
  await act(() => vi.advanceTimersByTimeAsync(10_000))
  expect(bodies().map((b) => b.textContent)).toEqual([expect.stringContaining('corps 1'), expect.stringContaining('corps 2'), expect.stringContaining('corps 3')])
  expect(screen.queryByText(/Le fil a changé/)).toBeNull()
})

test('a count that no longer matches: « Recharger le fil » reopens it', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true })
  let count = 2
  const calls = serve((_, params) => json(200, params.get('after') ? messagePage([], {}, count) : messagePage([1, 2], {}, count)))
  mount(thread())
  await screen.findByText('corps 2')
  count = 3 // an older message ingested after the fact: `after` cannot see it
  await act(() => vi.advanceTimersByTimeAsync(10_000))
  fireEvent.click(await screen.findByRole('button', { name: 'Recharger le fil' }))
  await waitFor(() => expect(messagesCalls(calls).at(-1)?.params.get('after')).toBeNull())
  await waitFor(() => expect(screen.queryByText(/Le fil a changé/)).toBeNull())
})

test('a thread opened on a result does not poll while more follows', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true })
  const calls = serve(() => json(200, messagePage([5, 6], { more_after: true }, 10)))
  mount(thread(ANCHOR))
  await screen.findByText('corps 6')
  await act(() => vi.advanceTimersByTimeAsync(60_000))
  expect(messagesCalls(calls)).toHaveLength(1)
})

test('a 404 while polling: bodies leave the DOM at once, one call, no retry', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true })
  const calls = serve((_, params) => params.get('after')
    ? refusal(404, 'not_found', 'conversation introuvable')
    : json(200, messagePage([1, 2])))
  mount(thread())
  await screen.findByText('corps 2')
  await act(() => vi.advanceTimersByTimeAsync(10_000))
  expect(await screen.findByRole('heading', { name: 'Conversation partie' })).toBeInTheDocument()
  expect(bodies()).toHaveLength(0)
  expect(screen.queryByText('corps 1')).toBeNull()
  await act(() => vi.advanceTimersByTimeAsync(60_000))
  expect(messagesCalls(calls)).toHaveLength(2)
})

test('a busy index is retried after a second', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true })
  let busy = true
  const calls = serve(() => {
    if (!busy) return json(200, messagePage([1]))
    busy = false
    return refusal(503, 'index_busy', 'index des conversations occupé : réessaie dans un instant')
  })
  mount(thread())
  await act(() => vi.advanceTimersByTimeAsync(1_000))
  expect(await screen.findByText('corps 1')).toBeInTheDocument()
  expect(messagesCalls(calls)).toHaveLength(2)
})

test('a failed poll keeps the thread, marked stale', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true })
  const calls = serve((_, params) => params.get('after')
    ? refusal(500, 'index_error', 'index des conversations illisible')
    : json(200, messagePage([1, 2])))
  mount(thread())
  await screen.findByText('corps 2')
  await act(() => vi.advanceTimersByTimeAsync(10_000 + 1_000 + 2_000 + 4_000))
  expect(await screen.findByText(/Fil non à jour : Index des conversations illisible/)).toBeInTheDocument()
  expect(bodies()).toHaveLength(2)
  expect(messagesCalls(calls)).toHaveLength(5) // the open, then the poll and its 3 retries
})

test('an answer that lands after the anchor changed never shows its bodies', async () => {
  const held = deferred<Response>()
  const calls = serve((_, params) => (params.get('after') ? json(200, messagePage([5, 6], { more_after: true }, 9)) : held.promise))
  const { rerenderWith } = mount(thread())
  await waitFor(() => expect(messagesCalls(calls)).toHaveLength(1))
  rerenderWith(thread(ANCHOR))
  await screen.findByText('corps 5')
  held.resolve(json(200, messagePage([1, 2])))
  await act(async () => { await new Promise((r) => setTimeout(r, 20)) })
  expect(screen.queryByText('corps 1')).toBeNull()
  expect(bodies()).toHaveLength(2)
})

test('a disabled thread sends nothing; enabled again, it reads from the start', async () => {
  const calls = serve(() => json(200, messagePage([1])))
  const { rerenderWith } = mount(thread(null, { enabled: false }))
  await act(async () => {})
  expect(calls).toHaveLength(0)
  rerenderWith(thread())
  expect(await screen.findByText('corps 1')).toBeInTheDocument()
})

test('new messages below the reading position: a pill counts them and leads to the end', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true })
  let tail = messagePage([], {}, 2)
  serve((_, params) => json(200, params.get('after') ? tail : messagePage([1, 2])))
  mount(thread())
  await screen.findByText('corps 2')
  const scroller = screen.getByRole('list', { name: 'Messages' }).parentElement as HTMLElement
  Object.defineProperty(scroller, 'scrollHeight', { configurable: true, value: 2000 })
  Object.defineProperty(scroller, 'clientHeight', { configurable: true, value: 500 })
  scroller.scrollTop = 0
  fireEvent.scroll(scroller)
  tail = messagePage([3, 4], {}, 4)
  await act(() => vi.advanceTimersByTimeAsync(10_000))
  const pill = await screen.findByRole('button', { name: '2 nouveaux messages' })
  fireEvent.click(pill)
  expect(scroller.scrollTop).toBe(2000)
  expect(screen.queryByRole('button', { name: /nouveaux? messages?/ })).toBeNull()
})
