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
  create: (title?: string) =>
    request<ChatThread>('/api/chats', { method: 'POST', body: JSON.stringify(title ? { agent: 'helios', title } : { agent: 'helios' }) }),
  messages: (ref: string, cursor: { after?: string; before?: string }, signal?: AbortSignal) =>
    request<ChatMessagePage>(`/api/chats/${encodeURIComponent(ref)}/messages${query(cursor)}`, { signal }),
  place: (msg: string, signal?: AbortSignal) =>
    request<ChatPlace>(`/api/chats/messages/${encodeURIComponent(msg)}`, { signal }),
  /** 202 a new message, 200 the one an identical earlier send already made (same key and masked text). */
  send: (ref: string, body: SendBody) =>
    request<ChatMessage>(`/api/chats/${encodeURIComponent(ref)}/messages`, { method: 'POST', body: JSON.stringify(body) }),
  channels: (signal?: AbortSignal) => request<{ channels: ChatChannel[] }>('/api/chat-channels', { signal }),
}
