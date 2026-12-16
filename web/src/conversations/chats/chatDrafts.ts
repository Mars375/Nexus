import { useState } from 'react'

/** What Loïc typed in one discussion, and the key of the send that text last tried (kept with the text it was made for). */
export type ChatDraft = { text: string; key: { value: string; text: string } | null }

export const EMPTY_DRAFT: ChatDraft = { text: '', key: null }

export type ChatDrafts = {
  get: (chat: string) => ChatDraft
  set: (chat: string, draft: ChatDraft) => void
  /** Changes the draft as it is now, not as it was when a request left. */
  update: (chat: string, change: (draft: ChatDraft) => ChatDraft) => void
}

/**
 * Drafts live above the thread: a lock unmounts the thread (no body stays in the DOM) but not what
 * Loïc was typing, and a send in flight finds its key again.
 */
export function useChatDrafts(): ChatDrafts {
  const [drafts, setDrafts] = useState<Record<string, ChatDraft>>({})
  return {
    get: (chat) => drafts[chat] ?? EMPTY_DRAFT,
    set: (chat, draft) => setDrafts((all) => ({ ...all, [chat]: draft })),
    update: (chat, change) => setDrafts((all) => ({ ...all, [chat]: change(all[chat] ?? EMPTY_DRAFT) })),
  }
}

/**
 * A v4 UUID with dashes (the server takes 8 to 64 of `[A-Za-z0-9_-]`, and refuses a key its masking
 * would change). Built from `getRandomValues`: `randomUUID` only exists in a secure context.
 */
export function newSendKey(): string {
  const bytes = crypto.getRandomValues(new Uint8Array(16))
  bytes[6] = (bytes[6] & 0x0f) | 0x40
  bytes[8] = (bytes[8] & 0x3f) | 0x80
  const hex = [...bytes].map((b) => b.toString(16).padStart(2, '0')).join('')
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`
}
