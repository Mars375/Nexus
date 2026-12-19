// Shared builders of the Inbox tests: invented asks, a routed `fetch`, a fresh QueryClient.
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render } from '@testing-library/react'
import { createElement } from 'react'
import { vi } from 'vitest'
import type { NowApproval, NowAsk } from '@/api'
import { approval, ask } from '@/now/fixtures'
import { AskDraftsProvider } from '@/now/askDrafts'
import type { InboxAsks, InboxPage } from './inboxApi'
import { InboxView } from './InboxView'

export { approval, ask }

export const section = (over: Partial<InboxAsks> = {}): InboxAsks => {
  const items = over.items ?? []
  const expired = over.expired ?? []
  return {
    source: 'nexus.db', measured_at: new Date().toISOString(), state: 'ok', code: null,
    items, total: items.length, truncated: false,
    expired, expired_total: expired.length, expired_truncated: false, ...over,
  }
}

/** A pending ask `n` (event nx-evt-n, approval nx-appr-n). */
export const pending = (n: number, over: Partial<NowAsk> = {}): NowAsk =>
  ask({ event: `nx-evt-${n}`, subject: `Demande ${n}`, approval: approval({ ref: `nx-appr-${n}` }), ...over })

export const lapsed = (n: number, over: Partial<NowAsk> = {}): NowAsk =>
  pending(n, { approval: approval({ ref: `nx-appr-${n}`, status: 'expired', expires_at: new Date(Date.now() - 60_000).toISOString() }), ...over })

type Post = { url: string; body: Record<string, unknown> }

export type Server = {
  page: InboxPage | 'fail'
  posts: Post[]
  reads: string[]
  approvals: Record<string, NowApproval>
  reply: (post: Post) => Response | Promise<Response>
}

export const refusal = (code: string, message: string, status = 409) =>
  Response.json({ detail: { code, message } }, { status })

/** `/api/inbox` (with or without `limit`), `/api/approvals/{ref}`, and the POSTs of the cards. */
export function serve(page: InboxPage | 'fail'): Server {
  const srv: Server = { page, posts: [], reads: [], approvals: {}, reply: () => Response.json({ ok: true }) }
  vi.stubGlobal('fetch', vi.fn(async (url: string, init?: RequestInit) => {
    if (init?.method === 'POST') {
      const post = { url, body: JSON.parse(String(init.body)) }
      srv.posts.push(post)
      return srv.reply(post)
    }
    srv.reads.push(url)
    const held = /^\/api\/approvals\/([^/?]+)$/.exec(url)
    if (held) {
      const a = srv.approvals[held[1]]
      return a ? Response.json({ id: a.ref, status: a.status, expires_at: a.expires_at, decided_by: a.decided_by, decided_at: a.decided_at })
        : refusal('not_found', 'introuvable', 404)
    }
    if (url.startsWith('/api/inbox')) return srv.page === 'fail' ? new Response('', { status: 500 }) : Response.json(srv.page)
    return Response.json([])
  }))
  return srv
}

export function show() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(createElement(QueryClientProvider, { client }, createElement(AskDraftsProvider, null, createElement(InboxView))))
  return client
}

export const inboxReads = (srv: Server) => srv.reads.filter((u) => u.startsWith('/api/inbox')).length
