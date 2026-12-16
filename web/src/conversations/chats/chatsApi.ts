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
  channels: (signal?: AbortSignal) => request<{ channels: ChatChannel[] }>('/api/chat-channels', { signal }),
}
