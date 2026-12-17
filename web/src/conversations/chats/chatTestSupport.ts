// Builders of the native chat tests: invented data shaped like `chats/schemas.py`.
import { AT, json, NOW_ISO, serve, type Call } from '../testSupport'
import type { ChatChannel, ChatHit, ChatMessage, ChatMessagePage, ChatThread } from './chatsApi'

export const chat = (n: number, over: Partial<ChatThread> = {}): ChatThread => ({
  id: `nx-chat-${n}`, channel: 'hermes-gateway', agent: 'helios', title: `Discussion ${n}`, created_by: 'loic',
  created_at: AT, last_message_at: AT, message_count: 2, source: 'nexus.db', measured_at: AT, ...over,
})

export const chatChannel = (over: Partial<ChatChannel> = {}): ChatChannel => ({
  channel: 'hermes-gateway', agents: ['helios'], enabled: true, state: 'ok', code: null, last_check_at: NOW_ISO(),
  source: 'hermes-gateway', measured_at: NOW_ISO(), ...over,
})

export const CHAT_AT = '2026-12-16T10:00:00+00:00'

/** A message of the thread `nx-chat-1`; outgoing odd ids are Loïc's, incoming even ones Helios's. */
export const chatMessage = (n: number, over: Partial<ChatMessage> = {}): ChatMessage => {
  const out = n % 2 === 1
  return {
    id: `nx-chatmsg-${n}`, thread: 'nx-chat-1', direction: out ? 'out' : 'in', author: out ? 'loic' : 'helios',
    at: CHAT_AT, body: `corps ${n}`, redacted: false, truncated: false, state: out ? 'answered' : 'received',
    state_code: null, in_reply_to: out ? null : `nx-chatmsg-${n - 1}`, cursor: `m1.${CHAT_AT}.${n}`,
    source: 'nexus.db', measured_at: CHAT_AT, ...over,
  }
}

export const chatMessagePage = (messages: ChatMessage[], over: Partial<ChatMessagePage> = {}): ChatMessagePage => ({
  thread: chat(1, { message_count: messages.length }), messages, more_before: false, more_after: false, ...over,
})

type ThreadApi = {
  /** The messages route: `after` / `before` are the query's cursors. */
  messages?: (params: URLSearchParams) => Response | Promise<Response>
  place?: (ref: string) => Response | Promise<Response>
  send?: (body: unknown, call: Call) => Response | Promise<Response>
  /** `POST /api/chats/messages/{ref}/<route>`. */
  gesture?: (ref: string, route: string, call: Call) => Response | Promise<Response>
  remove?: (body: unknown) => Response | Promise<Response>
}

/** What `GET /api/chats/messages/{ref}` answers for an outgoing message. */
export const chatPlace = (ref: string, state: string, actions: string[] = [], code: string | null = null) => ({
  message: ref, thread: 'nx-chat-1', thread_cursor: 'x', direction: 'out', state, state_code: code, actions,
  source: 'nexus.db', measured_at: CHAT_AT,
})

/** `fetch` routed for one open thread (`nx-chat-1`): the page, the place of a message, the send. */
export function chatThreadApi({ messages = () => json(200, chatMessagePage([])), place, send, gesture, remove }: ThreadApi = {}) {
  return serve((path, params, call) => {
    if (path === '/api/chats/nx-chat-1/messages' && call.method === 'GET') return messages(params)
    if (path === '/api/chats/nx-chat-1/messages' && call.method === 'POST') return send ? send(call.body, call) : json(202, chatMessage(1, { state: 'queued' }))
    if (path === '/api/chats/nx-chat-1' && call.method === 'DELETE') return remove ? remove(call.body) : new Response(null, { status: 204 })
    const acted = /^\/api\/chats\/messages\/([^/]+)\/([a-z-]+)$/.exec(path)
    if (acted && call.method === 'POST') return gesture ? gesture(acted[1], acted[2], call) : json(404, {})
    if (path.startsWith('/api/chats/messages/')) return place ? place(path.split('/').at(-1)!) : json(404, {})
    return json(404, {})
  })
}

export const chatHit = (n: number, over: Partial<ChatHit> = {}): ChatHit => ({
  message: `nx-chatmsg-${n}`, thread: 'nx-chat-1', thread_title: 'Discussion 1', snippet: 'avant \x02cible\x03 après',
  at: CHAT_AT, author: 'loic', direction: 'out', rank: -1, thread_cursor: `m1.${CHAT_AT}.${n - 1}`,
  source: 'nexus.db', measured_at: CHAT_AT, ...over,
})
