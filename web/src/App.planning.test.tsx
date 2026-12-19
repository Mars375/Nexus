// The Planning in the navigation: its route and its place, after the Inbox and before Travail.
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, within } from '@testing-library/react'
import { afterEach, expect, test, vi } from 'vitest'
import App from './App'
import { asksSection, tasksSection } from './planning/testSupport'

afterEach(() => {
  vi.unstubAllGlobals()
  window.location.hash = ''
})

const HEALTH = {
  version: 'test',
  db: { status: 'ok', source: 'nexus.db', measured_at: new Date().toISOString() },
  backup: { last_at: null, count: 0, source: 'backups', measured_at: new Date().toISOString() },
}

function renderApp(hash: string) {
  window.location.hash = hash
  vi.stubGlobal('matchMedia', (query: string) => ({ matches: false, media: query, addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {} }))
  vi.stubGlobal('fetch', vi.fn(async (url: string) => {
    if (url === '/api/health') return Response.json(HEALTH)
    if (url.startsWith('/api/planning')) return Response.json({ tasks: tasksSection(), asks: asksSection() })
    if (url.startsWith('/api/inbox')) return Response.json({})
    return Response.json([])
  }))
  render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><App /></QueryClientProvider>)
}

const nav = () => screen.getByRole('navigation', { name: 'Vues' })

test('#/planning ouvre le Planning, placé entre l\'Inbox et Travail', async () => {
  renderApp('#/planning')
  const link = within(nav()).getByRole('link', { name: 'Planning' })
  expect(link).toHaveAttribute('aria-current', 'page')
  expect(link).toHaveAttribute('href', '#/planning')
  const names = within(nav()).getAllByRole('link').map((a) => a.textContent ?? '')
  expect(names.findIndex((n) => n.startsWith('Inbox')) + 1).toBe(names.indexOf('Planning'))
  expect(names.indexOf('Planning') + 1).toBe(names.indexOf('Travail'))
  expect(await screen.findByRole('heading', { level: 1, name: 'Planning' })).toBeInTheDocument()
})

test('une autre vue : le Planning n\'est pas la page courante', () => {
  renderApp('#/travail')
  expect(within(nav()).getByRole('link', { name: 'Planning' })).not.toHaveAttribute('aria-current')
})
