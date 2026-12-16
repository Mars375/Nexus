// Pure rules of an open native thread: merging pages, which message to follow, how fast to read.

import type { ChatMessage, Served } from './chatsApi'

export const POLL_FAST_MS = 2_000
export const POLL_SLOW_MS = 30_000

/** The states of an outgoing message that wait for Helios (the composer is locked meanwhile). */
const WAITING = new Set(['queued', 'submitting', 'admitted'])
/** The states the server may still change by itself: re-read by `GET /api/chats/messages/{ref}` each pass. */
export const MOVING = new Set([...WAITING, 'unknown'])

const idOf = (m: ChatMessage): number => Number(m.id.slice(m.id.lastIndexOf('-') + 1))

const order = (a: ChatMessage, b: ChatMessage): number => {
  const ta = Date.parse(a.at)
  const tb = Date.parse(b.at)
  return ta === tb || Number.isNaN(ta) || Number.isNaN(tb) ? idOf(a) - idOf(b) : ta - tb
}

/** The union by id, the fresher copy winning, oldest first (a message that changed state is replaced in place). */
export function mergeMessages(held: ChatMessage[], incoming: ChatMessage[]): ChatMessage[] {
  const byId = new Map<string, ChatMessage>()
  for (const m of held) byId.set(m.id, m)
  for (const m of incoming) byId.set(m.id, m)
  return [...byId.values()].sort(order)
}

export function latestOutgoing(messages: ChatMessage[]): ChatMessage | null {
  for (let i = messages.length - 1; i >= 0; i--) if (messages[i].direction === 'out') return messages[i]
  return null
}

/**
 * The outgoing messages a gesture may apply to: only there is it worth asking the server which
 * ones it serves (it alone decides; `retry` is for the latest outgoing message only).
 */
export function mayHaveGestures(m: ChatMessage, latest: ChatMessage | null): boolean {
  return m.direction === 'out' && (m.state === 'admitted' || m.state === 'unknown' || (m === latest && m.state === 'failed'))
}

/** A place read found a message further on than the page did: its state is not applied yet. */
export function servedAhead(messages: ChatMessage[], served: Record<string, Served>): boolean {
  return messages.some((m) => {
    const now = served[m.id]
    return now !== undefined && (now.state !== m.state || now.code !== m.state_code)
  })
}

/** 2 s while the latest outgoing message waits for its reply, then 30 s. */
export function pollInterval(messages: ChatMessage[]): number {
  const last = latestOutgoing(messages)
  return last && WAITING.has(last.state) ? POLL_FAST_MS : POLL_SLOW_MS
}
