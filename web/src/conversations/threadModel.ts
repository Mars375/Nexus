/*
 * State of an open thread (plan PR 5 §4, O3): a pure reducer, not an infinite query. Pages are
 * merged by message id in server order (never sorted on strings). `message_count` is judged only
 * once the end is reached: until then (a thread opened on a result of an active session) it rises
 * with nothing added here, which is not an inconsistency.
 */
import type { Conversation, Message, MessagePage } from './conversationsApi'

export type ThreadState = {
  status: 'idle' | 'ready' | 'error' | 'gone'
  conversation: Conversation | null
  messages: Message[]
  moreBefore: boolean
  moreAfter: boolean
  /** `message_count` when the end was reached; null while it is not. */
  knownCount: number | null
  /** Messages the tail added since `knownCount` was set. */
  added: number
  highlight: string | null
  anchorMissing: boolean
  countChanged: boolean
  unseen: number
  /** Last failure while data is shown (« non à jour »), else null. */
  stale: string | null
  /** A page asked by « Messages précédents » or « Messages suivants » is on its way. */
  busy: 'before' | 'after' | null
  /** The cursor of the hash was refused (422): the thread was reopened at its end. */
  cursorLost: boolean
  /** Bumped on each opening and each prepend: the view adjusts its scroll once per change. */
  openings: number
  prepends: number
  /** Bumped when the live tail adds messages: only these pull a reader at the bottom down. */
  tails: number
}

export type Action =
  | { type: 'opened'; page: MessagePage; anchor: string | null; cursorLost?: boolean }
  | { type: 'loading'; direction: 'before' | 'after' }
  | { type: 'prepended'; page: MessagePage }
  | { type: 'appended'; page: MessagePage }
  | { type: 'tail'; page: MessagePage; atBottom: boolean }
  | { type: 'failed'; message: string }
  | { type: 'seen' }
  | { type: 'gone' }
  | { type: 'reset' }

export const INITIAL: ThreadState = {
  status: 'idle', conversation: null, messages: [], moreBefore: false, moreAfter: false, knownCount: null,
  added: 0, highlight: null, anchorMissing: false, countChanged: false, unseen: 0, stale: null,
  busy: null, cursorLost: false, openings: 0, prepends: 0, tails: 0,
}

/** A quiet tail that changes a field of the conversation (title, absence, branch…) is not quiet. */
function sameConversation(a: Conversation | null, b: Conversation): boolean {
  return a !== null && (Object.keys(b) as (keyof Conversation)[]).every((k) => a[k] === b[k])
}

/** Pages only land in an open thread: one that comes after a 404, a reset or a lock puts no body back. */
const PAGES: ReadonlySet<Action['type']> = new Set(['prepended', 'appended', 'tail'])

function fresh(known: Message[], incoming: Message[]): Message[] {
  const seen = new Set(known.map((m) => m.id))
  return incoming.filter((m) => !seen.has(m.id))
}

/** At the end of the thread, the count is reset to what the server says. */
function atEnd(state: ThreadState, page: MessagePage): Pick<ThreadState, 'knownCount' | 'added'> {
  return page.more_after
    ? { knownCount: null, added: 0 }
    : { knownCount: state.knownCount ?? page.conversation.message_count, added: state.knownCount === null ? 0 : state.added }
}

export function reduce(state: ThreadState, action: Action): ThreadState {
  if (PAGES.has(action.type) && state.status !== 'ready') return state
  switch (action.type) {
    case 'opened': {
      const { page, anchor } = action
      if (anchor === null && page.messages.length === 0) return { ...INITIAL, status: 'gone' }
      const first = page.messages[0]?.id ?? null
      return {
        ...INITIAL,
        status: 'ready',
        conversation: page.conversation,
        messages: page.messages,
        moreBefore: page.more_before,
        moreAfter: page.more_after,
        knownCount: page.more_after ? null : page.conversation.message_count,
        highlight: anchor !== null && first === anchor ? anchor : null,
        cursorLost: action.cursorLost ?? false,
        anchorMissing: anchor !== null && first !== anchor,
        openings: state.openings + 1,
        prepends: state.prepends,
        tails: state.tails,
      }
    }
    case 'prepended': {
      const older = fresh(state.messages, action.page.messages)
      return {
        ...state, messages: [...older, ...state.messages], moreBefore: action.page.more_before,
        conversation: action.page.conversation, stale: null, busy: null, prepends: state.prepends + 1,
      }
    }
    case 'appended': {
      const newer = fresh(state.messages, action.page.messages)
      return {
        ...state, messages: [...state.messages, ...newer], moreAfter: action.page.more_after,
        conversation: action.page.conversation, stale: null, busy: null, ...atEnd(state, action.page),
      }
    }
    case 'tail': {
      const { page } = action
      const newer = fresh(state.messages, page.messages)
      // Quiet only if the count still matches what was judged: an older page may have shown a new one.
      const counted = state.knownCount === null || page.conversation.message_count === state.knownCount + state.added
      if (newer.length === 0 && !page.more_after && state.stale === null && counted &&
        sameConversation(state.conversation, page.conversation)) return state
      const end = atEnd(state, page)
      const added = end.knownCount === null ? 0 : end.added + (state.knownCount === null ? 0 : newer.length)
      const countChanged = end.knownCount !== null && page.conversation.message_count !== end.knownCount + added
      return {
        ...state, messages: [...state.messages, ...newer], moreAfter: page.more_after,
        conversation: page.conversation, knownCount: end.knownCount, added,
        countChanged: state.countChanged || countChanged,
        unseen: action.atBottom ? state.unseen : state.unseen + newer.length, stale: null,
        tails: newer.length > 0 ? state.tails + 1 : state.tails,
      }
    }
    case 'loading':
      return { ...state, busy: action.direction }
    case 'failed':
      return state.status === 'ready'
        ? { ...state, busy: null, stale: action.message }
        : { ...state, status: 'error', busy: null, stale: action.message }
    case 'seen':
      return state.unseen === 0 ? state : { ...state, unseen: 0 }
    case 'gone':
      return { ...INITIAL, status: 'gone', openings: state.openings, prepends: state.prepends, tails: state.tails }
    case 'reset':
      return { ...INITIAL, openings: state.openings, prepends: state.prepends, tails: state.tails }
  }
}
