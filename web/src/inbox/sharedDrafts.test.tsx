// I6: Maintenant and the Inbox share AskCard and its drafts.
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { useState } from 'react'
import { afterEach, expect, test, vi } from 'vitest'
import type { NowSnapshot } from '@/api'
import { AskDraftsProvider } from '@/now/askDrafts'
import { NowView } from '@/now/NowView'
import { InboxView } from './InboxView'
import { pending, section } from './testSupport'

afterEach(() => vi.unstubAllGlobals())

function Switcher() {
  const [view, setView] = useState<'now' | 'inbox'>('now')
  return (
    <>
      <button type="button" onClick={() => setView(view === 'now' ? 'inbox' : 'now')}>changer de vue</button>
      {view === 'now' ? <NowView /> : <InboxView />}
    </>
  )
}

test('un brouillon commencé dans Maintenant se retrouve dans l\'Inbox, et inversement', async () => {
  const ask = pending(1)
  const now: NowSnapshot = { source: 'nexus.db', measured_at: new Date().toISOString(), operation: null, auxiliaries: [], agents: [], asks: [ask], blocks: [], done: [] }
  vi.stubGlobal('matchMedia', (query: string) => ({ matches: false, media: query, addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {} }))
  vi.stubGlobal('fetch', vi.fn(async (url: string) => {
    if (url === '/api/now') return Response.json(now)
    if (url.startsWith('/api/inbox')) return Response.json({ asks: section({ items: [ask] }) })
    return Response.json([])
  }))
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(<QueryClientProvider client={client}><AskDraftsProvider><Switcher /></AskDraftsProvider></QueryClientProvider>)

  fireEvent.click(await screen.findByRole('button', { name: 'Demande 1' }))
  fireEvent.change(screen.getByRole('textbox', { name: 'Ta réponse' }), { target: { value: 'commencé ici' } })
  fireEvent.click(screen.getByRole('button', { name: 'changer de vue' }))
  fireEvent.click(await screen.findByRole('button', { name: 'Demande 1' }))
  const box = screen.getByRole('textbox', { name: 'Ta réponse' })
  expect(box).toHaveValue('commencé ici')
  fireEvent.change(box, { target: { value: 'fini là' } })
  fireEvent.click(screen.getByRole('button', { name: 'changer de vue' }))
  fireEvent.click(await screen.findByRole('button', { name: 'Demande 1' }))
  expect(screen.getByRole('textbox', { name: 'Ta réponse' })).toHaveValue('fini là')
})

test('C7 : un envoi ancien qui finit n\'efface pas une saisie plus récente faite dans l\'autre vue', async () => {
  const ask = pending(1)
  const now: NowSnapshot = { source: 'nexus.db', measured_at: new Date().toISOString(), operation: null, auxiliaries: [], agents: [], asks: [ask], blocks: [], done: [] }
  let finish: (r: Response) => void = () => {}
  const posts: string[] = []
  vi.stubGlobal('matchMedia', (query: string) => ({ matches: false, media: query, addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {} }))
  vi.stubGlobal('fetch', vi.fn(async (url: string, init?: RequestInit) => {
    if (init?.method === 'POST') {
      posts.push(url)
      return new Promise<Response>((resolve) => { finish = resolve })
    }
    if (url === '/api/now') return Response.json(now)
    if (url.startsWith('/api/inbox')) return Response.json({ asks: section({ items: [ask] }) })
    return Response.json([])
  }))
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(<QueryClientProvider client={client}><AskDraftsProvider><Switcher /></AskDraftsProvider></QueryClientProvider>)

  fireEvent.click(await screen.findByRole('button', { name: 'Demande 1' }))
  fireEvent.change(screen.getByRole('textbox', { name: 'Ta réponse' }), { target: { value: 'envoyé' } })
  fireEvent.click(screen.getByRole('button', { name: 'Répondre' }))
  await waitFor(() => expect(posts).toHaveLength(1))
  fireEvent.click(screen.getByRole('button', { name: 'changer de vue' }))
  fireEvent.click(await screen.findByRole('button', { name: 'Demande 1' }))
  const box = screen.getByRole('textbox', { name: 'Ta réponse' })
  fireEvent.change(box, { target: { value: 'plus récent' } })
  await act(async () => finish(Response.json({ ok: true })))
  await act(() => client.refetchQueries())
  expect(screen.getByRole('textbox', { name: 'Ta réponse' })).toHaveValue('plus récent')
})
