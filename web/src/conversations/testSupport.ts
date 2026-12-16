// Shared builders of the Conversations tests: invented data, a routed `fetch`, a fresh QueryClient.
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render } from '@testing-library/react'
import { createElement, type ReactNode } from 'react'
import { vi } from 'vitest'
import type { Conversation, Message, MessagePage, SearchHit, SourceInfo, SourcesPage } from './conversationsApi'

export const AT = '2026-11-27T10:00:00+00:00'
export const NOW_ISO = () => new Date().toISOString()

export const conversation = (n: number, over: Partial<Conversation> = {}): Conversation => ({
  id: `nx-conv-${n}`, external_ref: `claude-session:00000000-0000-4000-8000-${String(n).padStart(12, '0')}`,
  source: 'claude-code', channel: null, title: `Session ${n}`, workspace: 'F:\\Projet\\Exemple', git_branch: 'master',
  started_at: AT, last_message_at: AT, message_count: 3, missing_since: null, measured_at: AT, ...over,
})

export const message = (n: number, over: Partial<Message> = {}): Message => ({
  id: `nx-msg-${n}`, conversation: 'nx-conv-1', role: n % 2 ? 'user' : 'assistant', author: n % 2 ? 'loic' : 'claude',
  at: AT, body: `corps ${n}`, truncated: false, redacted: false, model: n % 2 ? null : 'claude-opus-5-5',
  cursor: `m1.2026-11-27T10:00:00+00:00.${n}`, source: 'claude-code', measured_at: AT,
  external_ref: `claude-session:00000000-0000-4000-8000-000000000001/00000000-0000-4000-8000-${String(n).padStart(12, '0')}`,
  ...over,
})

export const messagePage = (ids: number[], over: Partial<MessagePage> = {}, count?: number): MessagePage => ({
  conversation: conversation(1, { message_count: count ?? ids.length }), messages: ids.map((n) => message(n)),
  more_before: false, more_after: false, ...over,
})

export const hit = (n: number, over: Partial<SearchHit> = {}): SearchHit => ({
  message: `nx-msg-${n}`, conversation: 'nx-conv-1', conversation_title: 'Session 1', snippet: `avant \x02cible\x03 après`,
  at: AT, author: 'loic', role: 'user', rank: -1, thread_cursor: `m1.2026-11-27T10:00:00+00:00.${n - 1}`,
  source: 'claude-code', measured_at: AT, ...over,
})

export const source = (over: Partial<SourceInfo> = {}): SourceInfo => ({
  source: 'claude-code', enabled: true, state: 'ok', code: null, message: null, last_pass_at: NOW_ISO(),
  files_read: 1, messages_written: 3, bytes_read: 100, lines_judged: 3, codes: {}, conversations: 2, messages: 6,
  measured_at: NOW_ISO(), ...over,
})

export const sourcesPage = (sources: SourceInfo[] = [source(), source({ source: 'codex' }),
  source({ source: 'hermes', enabled: false, state: 'disabled' })], poll = 60): SourcesPage => ({
  sources, window_days: 31, retention_days: 31, poll_seconds: poll, measured_at: NOW_ISO(),
})

export const json = (status: number, body: unknown) =>
  new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } })

export const refusal = (status: number, code: string, text: string) => json(status, { detail: { code, message: text } })

export type Call = { path: string; params: URLSearchParams; method: string; body: unknown }

/** `fetch` routed by `handle`; every call is recorded (path and query). */
export function serve(handle: (path: string, params: URLSearchParams, call: Call) => Response | Promise<Response>) {
  const calls: Call[] = []
  vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(String(input), 'http://nexus.test')
    const body = typeof init?.body === 'string' ? JSON.parse(init.body) : undefined
    const call: Call = { path: url.pathname, params: url.searchParams, method: init?.method ?? 'GET', body }
    calls.push(call)
    if (init?.signal?.aborted) throw new DOMException('aborted', 'AbortError')
    return handle(url.pathname, url.searchParams, call)
  }))
  return calls
}

export function mount(ui: ReactNode) {
  const client = new QueryClient()
  const wrap = (node: ReactNode) => createElement(QueryClientProvider, { client }, node)
  const view = render(wrap(ui))
  return { client, ...view, rerenderWith: (next: ReactNode) => view.rerender(wrap(next)) }
}

/** A promise settled from outside: holds an answer while the test acts. */
export function deferred<T>() {
  let resolve!: (value: T) => void
  const promise = new Promise<T>((r) => { resolve = r })
  return { promise, resolve }
}
