// Read API of the conversation index (ADR-025, spec §8): human only, every answer `no-store`.

import { ApiError, request, type Priority, type Task } from '@/api'
import { isChatMessageRef } from './route'

export type Conversation = {
  id: string
  external_ref: string
  source: string
  channel: string | null
  title: string | null
  workspace: string | null
  git_branch: string | null
  started_at: string | null
  last_message_at: string | null
  message_count: number
  missing_since: string | null
  measured_at: string
}

export type ConversationPage = { conversations: Conversation[]; next_cursor: string | null }

export type Message = {
  id: string
  conversation: string
  role: string
  author: string
  at: string
  body: string
  truncated: boolean
  redacted: boolean
  model: string | null
  /** `m1.<UTC instant>.<id>`: valid as `before` and as `after`. */
  cursor: string
  /** Stable reference at the source; null when its shape breaks the rule (no task possible). */
  external_ref: string | null
  source: string
  measured_at: string
}

export type MessagePage = {
  conversation: Conversation
  messages: Message[]
  more_before: boolean
  more_after: boolean
}

export type SearchHit = {
  message: string
  conversation: string
  conversation_title: string | null
  snippet: string
  at: string
  author: string
  role: string
  rank: number
  /** `(at, id - 1)`: only valid as `after` (as `before` it would skip a message). */
  thread_cursor: string
  source: string
  measured_at: string
}

/** Where a message sits (PR 7 T9): handles and a cursor, never a body. */
export type MessagePlace = {
  message: string
  conversation: string
  /** `(at, id - 1)`: only valid as `after`. */
  thread_cursor: string
  external_ref: string | null
  source: string
  measured_at: string
}

/** What the task dialog shows of the message, indexed or native; `external_ref` is its stable reference. */
export type TaskSource = Pick<Message, 'id' | 'author' | 'at' | 'body' | 'external_ref'>

/** The four fields of a task born from a message; nothing of the message is sent (C12). */
export type MessageTaskDraft = {
  title: string
  objective: string
  next_action: string | null
  priority: Priority
}

export type SourceInfo = {
  source: string
  enabled: boolean
  state: string
  code: string | null
  message: string | null
  last_pass_at: string | null
  files_read: number
  messages_written: number
  bytes_read: number
  lines_judged: number
  codes: Record<string, number>
  conversations: number
  messages: number
  measured_at: string
}

export type SourcesPage = {
  sources: SourceInfo[]
  window_days: number
  retention_days: number
  poll_seconds: number
  measured_at: string
}

/** The server's default; a full page means there may be more (no pagination, spec §8). */
export const SEARCH_LIMIT = 20

const query = (params: Record<string, string | null | undefined>): string => {
  const kept = Object.entries(params).filter((e): e is [string, string] => !!e[1])
  return kept.length ? `?${new URLSearchParams(kept)}` : ''
}

export const conversationsApi = {
  list: (filters: { source?: string; workspace?: string; before?: string | null }, signal?: AbortSignal) =>
    request<ConversationPage>(`/api/conversations${query(filters)}`, { signal }),
  messages: (ref: string, cursor: { after?: string; before?: string }, signal?: AbortSignal) =>
    request<MessagePage>(`/api/conversations/${encodeURIComponent(ref)}/messages${query(cursor)}`, { signal }),
  search: (q: string, source: string | null, signal?: AbortSignal) =>
    request<{ hits: SearchHit[] }>(`/api/conversations/search${query({ q, source })}`, { signal }),
  sources: (signal?: AbortSignal) => request<SourcesPage>('/api/conversation-sources', { signal }),
  locate: (msg: string, signal?: AbortSignal) =>
    request<MessagePlace>(`/api/conversations/messages/${encodeURIComponent(msg)}`, { signal }),
  createTask: (msg: string, draft: MessageTaskDraft) =>
    request<Task>(`/api/${isChatMessageRef(msg) ? 'chats' : 'conversations'}/messages/${encodeURIComponent(msg)}/tasks`, {
      method: 'POST',
      body: JSON.stringify(draft),
    }),
}

/** No retry when the answer cannot change by itself: refused token, agent, gone, bad cursor or query. */
export function retryConversation(failureCount: number, error: unknown): boolean {
  if (error instanceof ApiError && [401, 403, 404, 422].includes(error.status)) return false
  return failureCount < 3
}

/** A busy index asks for one second (`Retry-After: 1`, not read by `request()`); else TanStack's backoff. */
export function retryDelay(failureCount: number, error: unknown): number {
  if (error instanceof ApiError && error.code === 'index_busy') return 1000
  return Math.min(1000 * 2 ** failureCount, 30_000)
}

export const isGone = (error: unknown): boolean => error instanceof ApiError && error.status === 404

export function explain(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.code === 'index_error') return 'Index des conversations illisible.'
    return error.message
  }
  return 'Le serveur Nexus ne répond pas.'
}
