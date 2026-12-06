import { expect, test } from 'vitest'
import type { Conversation, Message, MessagePage } from './conversationsApi'
import { INITIAL, reduce, type ThreadState } from './threadModel'

const AT = '2026-11-27T10:00:00+00:00'
const CONV: Conversation = {
  id: 'nx-conv-1', external_ref: 'claude-session:abc', source: 'claude-code', channel: null, title: 'Titre',
  workspace: 'F:\\Projet\\Ex', git_branch: 'master', started_at: AT, last_message_at: AT, message_count: 3,
  missing_since: null, measured_at: AT,
}

const msg = (n: number): Message => ({
  id: `nx-msg-${n}`, conversation: 'nx-conv-1', role: n % 2 ? 'user' : 'assistant', author: 'loic', at: AT,
  body: `corps ${n}`, truncated: false, redacted: false, model: null, cursor: `m1.${AT}.${n}`,
  external_ref: null, source: 'claude-code', measured_at: AT,
})

const page = (ids: number[], extra: Partial<MessagePage> = {}, count = 3): MessagePage => ({
  conversation: { ...CONV, message_count: count }, messages: ids.map(msg), more_before: false,
  more_after: false, ...extra,
})

const ids = (s: ThreadState) => s.messages.map((m) => m.id)
const openedAtEnd = (count = 3) => reduce(INITIAL, { type: 'opened', page: page([1, 2, 3], {}, count), anchor: null })

test('opened at the end: messages, the count known, nothing flagged', () => {
  const s = openedAtEnd()
  expect(s.status).toBe('ready')
  expect(ids(s)).toEqual(['nx-msg-1', 'nx-msg-2', 'nx-msg-3'])
  expect(s.knownCount).toBe(3)
  expect(s.anchorMissing).toBe(false)
})

test('opened empty without a cursor: the conversation is gone (purged between two reads)', () => {
  const s = reduce(INITIAL, { type: 'opened', page: page([]), anchor: null })
  expect(s.status).toBe('gone')
  expect(s.conversation).toBeNull()
})

test('opened on a found message: highlighted when first, missing otherwise, count not judged', () => {
  const found = reduce(INITIAL, { type: 'opened', page: page([5, 6], { more_after: true, more_before: true }), anchor: 'nx-msg-5' })
  expect(found.anchorMissing).toBe(false)
  expect(found.highlight).toBe('nx-msg-5')
  expect(found.knownCount).toBeNull()
  const purged = reduce(INITIAL, { type: 'opened', page: page([6]), anchor: 'nx-msg-5' })
  expect(purged.anchorMissing).toBe(true)
  expect(purged.highlight).toBeNull()
  // An empty page after a cursor proves nothing: the thread stays open, empty.
  const empty = reduce(INITIAL, { type: 'opened', page: page([]), anchor: 'nx-msg-5' })
  expect(empty.status).toBe('ready')
})

test('older messages go first, without duplicates, server order kept', () => {
  const s = reduce(openedAtEnd(), { type: 'prepended', page: page([0, 1], { more_before: true }) })
  expect(ids(s)).toEqual(['nx-msg-0', 'nx-msg-1', 'nx-msg-2', 'nx-msg-3'])
  expect(s.moreBefore).toBe(true)
})

test('the tail adds at the end without duplicates; seen at the bottom, counted above it', () => {
  let s = reduce(openedAtEnd(), { type: 'tail', page: page([3, 4], {}, 4), atBottom: true })
  expect(ids(s)).toEqual(['nx-msg-1', 'nx-msg-2', 'nx-msg-3', 'nx-msg-4'])
  expect(s.unseen).toBe(0)
  s = reduce(s, { type: 'tail', page: page([5, 6], {}, 6), atBottom: false })
  expect(s.unseen).toBe(2)
  expect(s.countChanged).toBe(false)
  expect(reduce(s, { type: 'seen' }).unseen).toBe(0)
})

test('an empty tail page is a quiet thread: nothing changes', () => {
  const s = openedAtEnd()
  expect(reduce(s, { type: 'tail', page: page([]), atBottom: true })).toEqual(s)
})

test('a count that does not match what was added flags the thread, both ways', () => {
  const older = reduce(openedAtEnd(), { type: 'tail', page: page([], {}, 4), atBottom: true })
  expect(older.countChanged).toBe(true)
  const purged = reduce(openedAtEnd(), { type: 'tail', page: page([4], {}, 3), atBottom: true })
  expect(purged.countChanged).toBe(true)
})

test('a thread opened on a result: the count rises without a banner until the end is reached', () => {
  let s = reduce(INITIAL, { type: 'opened', page: page([5], { more_after: true }, 10), anchor: 'nx-msg-5' })
  s = reduce(s, { type: 'appended', page: page([6], { more_after: true }, 12) })
  expect(s.countChanged).toBe(false)
  expect(s.knownCount).toBeNull()
  s = reduce(s, { type: 'appended', page: page([7], { more_after: false }, 13) })
  expect(s.moreAfter).toBe(false)
  expect(s.knownCount).toBe(13)
  s = reduce(s, { type: 'tail', page: page([8], {}, 14), atBottom: true })
  expect(s.countChanged).toBe(false)
})

test('a tail page that says more follows stops judging until the end is reached again', () => {
  const s = reduce(openedAtEnd(), { type: 'tail', page: page([4], { more_after: true }, 300), atBottom: true })
  expect(s.moreAfter).toBe(true)
  expect(s.knownCount).toBeNull()
  expect(s.countChanged).toBe(false)
})

test('gone and reset drop every body', () => {
  const gone = reduce(openedAtEnd(), { type: 'gone' })
  expect(gone.messages).toEqual([])
  expect(gone.conversation).toBeNull()
  expect(gone.status).toBe('gone')
  expect(reduce(openedAtEnd(), { type: 'reset' })).toEqual({ ...INITIAL, openings: 1 })
})

test('a page on its way is told until it lands or fails', () => {
  const loading = reduce(openedAtEnd(), { type: 'loading', direction: 'before' })
  expect(loading.busy).toBe('before')
  expect(reduce(loading, { type: 'prepended', page: page([0]) }).busy).toBeNull()
  expect(reduce(loading, { type: 'failed', message: 'x' }).busy).toBeNull()
})

test('a refused hash cursor is remembered by the reopening at the end', () => {
  const s = reduce(INITIAL, { type: 'opened', page: page([1, 2, 3]), anchor: null, cursorLost: true })
  expect(s.cursorLost).toBe(true)
  expect(s.highlight).toBeNull()
})

test('a failure keeps the data, marked stale; a success clears the mark', () => {
  const failed = reduce(openedAtEnd(), { type: 'failed', message: 'Index des conversations illisible.' })
  expect(failed.status).toBe('ready')
  expect(failed.stale).toBe('Index des conversations illisible.')
  expect(ids(failed)).toHaveLength(3)
  expect(reduce(failed, { type: 'tail', page: page([]), atBottom: true }).stale).toBeNull()
  const first = reduce(INITIAL, { type: 'failed', message: 'x' })
  expect(first.status).toBe('error')
})

test('a quiet tail after an older page that changed the count still flags the thread', () => {
  const older = reduce(openedAtEnd(), { type: 'prepended', page: page([0], {}, 4) })
  const s = reduce(older, { type: 'tail', page: page([], {}, 4), atBottom: true })
  expect(s.countChanged).toBe(true)
})

test('a quiet tail shows what changed in the heading of the conversation', () => {
  const s = openedAtEnd()
  const quiet = page([])
  quiet.conversation = { ...quiet.conversation, missing_since: AT, title: 'Nouveau titre', git_branch: 'dev' }
  const next = reduce(s, { type: 'tail', page: quiet, atBottom: true })
  expect(next.conversation?.missing_since).toBe(AT)
  expect(next.conversation?.title).toBe('Nouveau titre')
  expect(next.conversation?.git_branch).toBe('dev')
  expect(next.countChanged).toBe(false)
  expect(ids(next)).toEqual(ids(s))
})

test('a page that lands after the thread is gone or reset puts no body back', () => {
  const gone = reduce(openedAtEnd(), { type: 'gone' })
  for (const action of [
    { type: 'prepended', page: page([0]) },
    { type: 'appended', page: page([4]) },
    { type: 'tail', page: page([4], {}, 4), atBottom: true },
  ] as const) {
    expect(reduce(gone, action)).toBe(gone)
    expect(reduce(INITIAL, action)).toBe(INITIAL)
  }
})
