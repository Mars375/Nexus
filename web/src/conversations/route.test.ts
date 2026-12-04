import { expect, test } from 'vitest'
import { conversationHash, isConversationsHash, parseConversationsHash } from './route'

const CURSOR = 'm1.2026-11-27T10:00:00.123456+00:00.344'

test('the view is #/conversations, with or without a thread', () => {
  expect(isConversationsHash('#/conversations')).toBe(true)
  expect(isConversationsHash('#/conversations/nx-conv-12')).toBe(true)
  expect(isConversationsHash('#/conversationsX')).toBe(false)
  expect(isConversationsHash('#/travail')).toBe(false)
})

test('no thread, or a thread opened at its end', () => {
  expect(parseConversationsHash('#/conversations')).toEqual({ conversation: null, anchor: null, lost: false })
  expect(parseConversationsHash('#/conversations/nx-conv-12')).toEqual({ conversation: 'nx-conv-12', anchor: null, lost: false })
})

test('a thread opened on a found message round-trips through the hash', () => {
  const hash = conversationHash('nx-conv-12', { after: CURSOR, msg: 'nx-msg-345' })
  expect(hash).not.toContain('+')
  expect(parseConversationsHash(hash)).toEqual({
    conversation: 'nx-conv-12', anchor: { after: CURSOR, msg: 'nx-msg-345' }, lost: false,
  })
})

test('an invalid handle opens no thread', () => {
  expect(parseConversationsHash('#/conversations/nx-conv-abc').conversation).toBeNull()
  expect(parseConversationsHash('#/conversations/nx-conv-1234567890123').conversation).toBeNull()
  expect(parseConversationsHash('#/conversations/search').conversation).toBeNull()
})

test('an invalid cursor or message is ignored: the thread opens at its end, the loss is told', () => {
  const bad = [
    `#/conversations/nx-conv-1?depuis=c1.2026-11-27T10:00:00%2B00:00.3&msg=nx-msg-3`,
    `#/conversations/nx-conv-1?depuis=${encodeURIComponent(CURSOR)}&msg=nx-conv-3`,
    `#/conversations/nx-conv-1?depuis=${encodeURIComponent(CURSOR)}`,
    `#/conversations/nx-conv-1?msg=nx-msg-3`,
    // An unencoded `+` turns into a space: refused, never repaired.
    `#/conversations/nx-conv-1?depuis=${CURSOR}&msg=nx-msg-3`,
  ]
  for (const hash of bad) {
    expect(parseConversationsHash(hash)).toEqual({ conversation: 'nx-conv-1', anchor: null, lost: true })
  }
})

test('the hash never carries a search query', () => {
  expect(conversationHash('nx-conv-1', { after: CURSOR, msg: 'nx-msg-2' })).not.toMatch(/[?&]q=/)
  expect(conversationHash(null)).toBe('#/conversations')
})
