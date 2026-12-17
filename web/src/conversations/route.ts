/*
 * Hash routes of the Conversations view (plan PR 5 §2.1, O4). The handle, the found message and its
 * `thread_cursor` live in the hash, so a result reopens after a reload; the search text never
 * does (it would stay in the browser history). Formats mirror the server (`queries._REF`,
 * `queries._CURSOR`): anything else is ignored, never repaired.
 */

export type Anchor = { after: string; msg: string }
export type ConversationsRoute = {
  conversation: string | null
  anchor: Anchor | null
  lost: boolean
  /** `#/conversations/nx-msg-N` (« Née de », PR 7 T16): a message to locate; set only on that route. */
  message?: string
  /** `#/conversations/nx-chat-N`: a native discussion (lot 2); set only on that route. */
  chat?: string
  /** `#/conversations/nx-chatmsg-N` (« Née de »): a native message whose discussion to find. */
  chatMessage?: string
}

const BASE = '#/conversations'
const REF = /^nx-conv-\d{1,12}$/
const MSG = /^nx-msg-\d{1,12}$/
const CHAT = /^nx-chat-\d{1,12}$/
const CHAT_MSG = /^nx-chatmsg-[1-9]\d{0,11}$/
const CURSOR = /^m1\.[0-9TZ:+.-]{20,40}\.\d{1,12}$/

/** The stable reference of a native message, as the server writes it (`refs._CHAT_MESSAGE`). */
export const isChatMessageRef = (ref: string): boolean => CHAT_MSG.test(ref)

export const isConversationsHash = (hash: string): boolean =>
  hash === BASE || hash.startsWith(`${BASE}/`) || hash.startsWith(`${BASE}?`)

export function parseConversationsHash(hash: string): ConversationsRoute {
  const rest = hash.startsWith(`${BASE}/`) ? hash.slice(BASE.length + 1) : ''
  const cut = rest.indexOf('?')
  const ref = cut < 0 ? rest : rest.slice(0, cut)
  if (cut < 0 && CHAT.test(ref)) return { conversation: null, anchor: null, lost: false, chat: ref }
  if (cut < 0 && isChatMessageRef(ref)) return { conversation: null, anchor: null, lost: false, chatMessage: ref }
  if (cut < 0 && MSG.test(ref)) return { conversation: null, anchor: null, lost: false, message: ref }
  const conversation = REF.test(ref) ? ref : null
  if (conversation === null || cut < 0) return { conversation, anchor: null, lost: false }
  const query = new URLSearchParams(rest.slice(cut + 1))
  const after = query.get('depuis')
  const msg = query.get('msg')
  if (after !== null && msg !== null && CURSOR.test(after) && MSG.test(msg)) {
    return { conversation, anchor: { after, msg }, lost: false }
  }
  return { conversation, anchor: null, lost: after !== null || msg !== null }
}

/** The « Née de » link of a task: resolved by the view into the thread opened on the message. */
export const messageHash = (msg: string): string => `${BASE}/${msg}`

export const chatHash = (ref: string): string => `${BASE}/${ref}`

export function conversationHash(ref: string | null, anchor?: Anchor | null): string {
  if (ref === null) return BASE
  if (!anchor) return `${BASE}/${ref}`
  return `${BASE}/${ref}?depuis=${encodeURIComponent(anchor.after)}&msg=${encodeURIComponent(anchor.msg)}`
}
