// The Inbox in the navigation: its route, its place, and the counter of pending asks.
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, expect, test, vi } from 'vitest'
import App from './App'
import { clearToken, markLocked, markUnlocked, setToken } from './auth'
import { pending, section } from './inbox/testSupport'

afterEach(() => {
  vi.unstubAllGlobals()
  window.location.hash = ''
})

const HEALTH = {
  version: 'test',
  db: { status: 'ok', source: 'nexus.db', measured_at: new Date().toISOString() },
  backup: { last_at: null, count: 0, source: 'backups', measured_at: new Date().toISOString() },
}

function renderApp(hash: string, inbox: (url: string) => Response) {
  window.location.hash = hash
  const reads: string[] = []
  vi.stubGlobal('matchMedia', (query: string) => ({ matches: false, media: query, addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {} }))
  vi.stubGlobal('fetch', vi.fn(async (url: string) => {
    reads.push(url)
    if (url === '/api/health') return Response.json(HEALTH)
    if (url.startsWith('/api/inbox')) return inbox(url)
    return Response.json([])
  }))
  render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><App /></QueryClientProvider>)
  return reads
}

const nav = () => screen.getByRole('navigation', { name: 'Vues' })
const inboxLink = () => within(nav()).getByRole('link', { name: /^Inbox/ })

test('#/inbox ouvre l\'Inbox, placée entre Maintenant et Planning', async () => {
  renderApp('#/inbox', () => Response.json({ asks: section() }))
  expect(inboxLink()).toHaveAttribute('aria-current', 'page')
  expect(within(nav()).getAllByRole('link').map((a) => /^(Maintenant|Inbox|Planning|Travail|Conversations)/.exec(a.textContent ?? '')?.[1]))
    .toEqual(['Maintenant', 'Inbox', 'Planning', 'Travail', 'Conversations'])
  expect(await screen.findByRole('heading', { level: 1, name: 'Inbox' })).toBeInTheDocument()
})

test('le compteur lit ?limit=1 et affiche total, depuis n\'importe quelle vue', async () => {
  const reads = renderApp('#/travail', (url) => Response.json({ asks: section({ items: url.includes('limit=1') ? [pending(1)] : [], total: 3, truncated: true }) }))
  await waitFor(() => expect(inboxLink()).toHaveTextContent('3'))
  expect(inboxLink()).toHaveAccessibleName('Inbox, 3 en attente')
  expect(reads).toContain('/api/inbox?limit=1')
})

test('C1 : pendant la première lecture du compteur, « ? » et non rien', async () => {
  renderApp('#/travail', () => new Promise<Response>(() => {}) as unknown as Response)
  expect(inboxLink()).toHaveAccessibleName('Inbox, nombre de demandes inconnu')
  expect(inboxLink()).toHaveTextContent('?')
})

test('rien en attente : aucun nombre', async () => {
  const reads = renderApp('#/travail', () => Response.json({ asks: section() }))
  await waitFor(() => expect(reads).toContain('/api/inbox?limit=1'))
  await waitFor(() => expect(inboxLink()).toHaveAccessibleName('Inbox'))
  expect(inboxLink().textContent).toBe('Inbox')
})

test.each([
  ['section unknown', () => Response.json({ asks: section({ state: 'unknown', code: 'db_busy' }) })],
  ['serveur en erreur', () => new Response('', { status: 500 })],
])('%s : « ? », jamais 0', async (_name, reply) => {
  renderApp('#/travail', reply)
  await waitFor(() => expect(inboxLink()).toHaveTextContent('?'))
  expect(inboxLink()).toHaveAccessibleName('Inbox, nombre de demandes inconnu')
  expect(inboxLink().textContent).not.toMatch(/0/)
})

test('réponse sans section asks : pas de nombre, pas de plantage', async () => {
  const reads = renderApp('#/travail', () => Response.json({}))
  await waitFor(() => expect(reads).toContain('/api/inbox?limit=1'))
  expect(inboxLink().textContent).toBe('Inbox')
})

test('verrouillage depuis l\'Inbox : le brouillon survit, la liste est relue après le déverrouillage', async () => {
  const TOKEN = 'nxt_' + 'B'.repeat(43)
  setToken(TOKEN)
  let refuse = false
  const reads = renderApp('#/inbox', () => refuse
    ? Response.json({ detail: { code: 'invalid_token', message: 'refus' } }, { status: 401 })
    : Response.json({ asks: section({ items: [pending(1)] }) }))
  fireEvent.click(await screen.findByRole('button', { name: 'Demande 1' }))
  fireEvent.change(screen.getByRole('textbox', { name: 'Ta réponse' }), { target: { value: 'gardé sous verrou' } })
  refuse = true
  act(() => markLocked('invalid_token'))
  expect(await screen.findByRole('heading', { name: 'Nexus verrouillé' })).toBeInTheDocument()
  expect(screen.queryByRole('navigation', { name: 'Vues' })).toBeNull()
  refuse = false
  const before = reads.filter((u) => u.startsWith('/api/inbox')).length
  fireEvent.change(screen.getByLabelText('Jeton d’accès'), { target: { value: TOKEN } })
  fireEvent.click(screen.getByRole('button', { name: 'Déverrouiller' }))
  expect(await screen.findByRole('navigation', { name: 'Vues' })).toBeInTheDocument()
  expect(screen.getByRole('textbox', { name: 'Ta réponse' })).toHaveValue('gardé sous verrou')
  await waitFor(() => expect(reads.filter((u) => u.startsWith('/api/inbox')).length).toBeGreaterThan(before))
  clearToken()
  markUnlocked()
})
