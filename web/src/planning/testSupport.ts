// Shared builders of the Planning tests: invented items and sections, a routed `fetch`, a fresh QueryClient.
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render } from '@testing-library/react'
import { createElement } from 'react'
import { vi } from 'vitest'
import type { PlanningItem, PlanningPage, PlanningSection, PlanningTasks, PlanningWindow } from './planningApi'
import { PlanningView } from './PlanningView'

export const item = (over: Partial<PlanningItem> = {}): PlanningItem => ({
  kind: 'due', at: '2026-12-21T10:00:00+01:00', day: '2026-12-21', ref: 'nx-task-1',
  title: 'Tâche', status: 'todo', agent: 'helios', ...over,
})

export const window14 = (from = '2026-12-19', days = 14): PlanningWindow => ({
  from, days, start: `${from}T00:00:00+01:00`, end: `${from}T00:00:00+01:00`,
})

/** `measured_at` is today 12:00 Paris by default, the day of `window14()`. */
export const MEASURED = '2026-12-19T12:00:00+01:00'

export const asksSection = (over: Partial<PlanningSection> = {}): PlanningSection => {
  const items = over.items ?? []
  return {
    source: 'nexus.db', measured_at: MEASURED, state: 'ok', code: null, window: window14(),
    items, total: items.length, truncated: false, ...over,
  }
}

export const tasksSection = (over: Partial<PlanningTasks> = {}): PlanningTasks => {
  const items = over.items ?? []
  const overdue = over.overdue ?? []
  return {
    ...asksSection({ items }), overdue, overdue_total: overdue.length, overdue_truncated: false, ...over,
  }
}

export type Server = {
  /** The answer, from the URL read (the window asked). */
  page: PlanningPage | 'fail' | ((url: string) => PlanningPage | 'fail' | Promise<never>)
  reads: string[]
  inits: (RequestInit | undefined)[]
}

export function serve(page: Server['page']): Server {
  const srv: Server = { page, reads: [], inits: [] }
  vi.stubGlobal('fetch', vi.fn(async (url: string, init?: RequestInit) => {
    srv.reads.push(url)
    srv.inits.push(init)
    if (!url.startsWith('/api/planning')) return Response.json([])
    const answer = typeof srv.page === 'function' ? await srv.page(url) : srv.page
    return answer === 'fail' ? new Response('', { status: 500 }) : Response.json(answer)
  }))
  return srv
}

export function show() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(createElement(QueryClientProvider, { client }, createElement(PlanningView)))
  return client
}

export const planningReads = (srv: Server) => srv.reads.filter((u) => u.startsWith('/api/planning'))
