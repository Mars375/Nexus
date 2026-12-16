// API of the native chat (ADR-027, spec lot 2 §7): human only, every answer `no-store`. Shapes
// follow `server/src/nexus/chats/schemas.py`: never a Hermes session, admission or client key.

import { request } from '@/api'

export type ChatThread = {
  /** `nx-chat-N`. */
  id: string
  channel: string
  agent: string
  title: string | null
  created_by: string
  created_at: string
  last_message_at: string
  message_count: number
  source: string
  measured_at: string
}

export type ChatPage = { chats: ChatThread[]; next_cursor: string | null }

/** `disabled`, `pending`, `ok`, `unavailable`, `outdated`, `incompatible`; a newer server may add more. */
export type ChatChannel = {
  channel: string
  agents: string[]
  enabled: boolean
  state: string
  code: string | null
  last_check_at: string | null
  source: string
  measured_at: string
}

export type ChatMessage = {
  /** `nx-chatmsg-N`. */
  id: string
  thread: string
  direction: 'out' | 'in' | string
  author: string
  at: string
  body: string
  redacted: boolean
  truncated: boolean
  state: string
  state_code: string | null
  in_reply_to: string | null
  /** `m1.<UTC instant>.<id>`: valid as `before` and as `after`. */
  cursor: string
  source: string
  measured_at: string
}

export type ChatMessagePage = { thread: ChatThread; messages: ChatMessage[]; more_before: boolean; more_after: boolean }

/** `GET /api/chats/messages/{ref}`: where a message sits and, for an outgoing one, its state. */
export type ChatPlace = {
  message: string
  thread: string
  thread_cursor: string
  direction: string
  state: string | null
  state_code: string | null
  actions: string[] | null
  source: string
  measured_at: string
}

export type ChatHit = {
  message: string
  thread: string
  thread_title: string | null
  snippet: string
  at: string
  author: string
  direction: string
  rank: number
  thread_cursor: string
  source: string
  measured_at: string
}

/** What `GET /api/chats/messages/{ref}` served for a message, in the state it was read. */
export type Served = { state: string; code: string | null; actions: string[] }

/** The gestures that talk to Hermes are bounded at 45 s by the server: never cut them at 10 s. */
export const GESTURE_TIMEOUT_MS = 60_000
const GESTURE_ROUTES: Record<string, string> = { retry: 'retry', readback: 'readback', stop: 'stop', resolve_lost: 'resolve-lost', abandon: 'abandon' }
const REMOTE_GESTURES = new Set(['readback', 'stop', 'resolve_lost'])

export type SendBody = { text: string; client_key: string; confirm_redacted_sha256?: string }

export const GATEWAY = 'hermes-gateway'

const query = (params: Record<string, string | null | undefined>): string => {
  const kept = Object.entries(params).filter((e): e is [string, string] => !!e[1])
  return kept.length ? `?${new URLSearchParams(kept)}` : ''
}

export const chatsApi = {
  list: (before: string | null, signal?: AbortSignal) =>
    request<ChatPage>(`/api/chats${query({ before })}`, { signal }),
  /** Not idempotent: two requests make two empty discussions. */
  /** Same rules of `q` and same default limit as the sessions search; no filter. */
  search: (q: string, signal?: AbortSignal) =>
    request<{ hits: ChatHit[] }>(`/api/chats/search${query({ q })}`, { signal }),
  create: (title?: string) =>
    request<ChatThread>('/api/chats', { method: 'POST', body: JSON.stringify(title ? { agent: 'helios', title } : { agent: 'helios' }) }),
  messages: (ref: string, cursor: { after?: string; before?: string }, signal?: AbortSignal) =>
    request<ChatMessagePage>(`/api/chats/${encodeURIComponent(ref)}/messages${query(cursor)}`, { signal }),
  place: (msg: string, signal?: AbortSignal) =>
    request<ChatPlace>(`/api/chats/messages/${encodeURIComponent(msg)}`, { signal }),
  /** 202 a new message, 200 the one an identical earlier send already made (same key and masked text). */
  send: (ref: string, body: SendBody) =>
    request<ChatMessage>(`/api/chats/${encodeURIComponent(ref)}/messages`, { method: 'POST', body: JSON.stringify(body) }),
  /** No body; 200 or 202, the message as the server leaves it (idempotent). */
  gesture: (msg: string, action: string) =>
    request<ChatMessage>(
      `/api/chats/messages/${encodeURIComponent(msg)}/${GESTURE_ROUTES[action]}`,
      { method: 'POST' },
      REMOTE_GESTURES.has(action) ? GESTURE_TIMEOUT_MS : undefined,
    ),
  /** Irreversible; 204, then 404. */
  remove: (ref: string) =>
    request<void>(`/api/chats/${encodeURIComponent(ref)}`, { method: 'DELETE', body: JSON.stringify({ confirm: true }) }),
  channels: (signal?: AbortSignal) => request<{ channels: ChatChannel[] }>('/api/chat-channels', { signal }),
}
