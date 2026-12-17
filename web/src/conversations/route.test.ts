import { expect, test } from 'vitest'
import { chatHash, conversationHash, isConversationsHash, messageHash, parseConversationsHash } from './route'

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

test('a message route: the « Née de » link of a task, to locate', () => {
  expect(parseConversationsHash('#/conversations/nx-msg-12')).toEqual({
    conversation: null, anchor: null, lost: false, message: 'nx-msg-12',
  })
  expect(isConversationsHash(messageHash('nx-msg-12'))).toBe(true)
  expect(messageHash('nx-msg-12')).toBe('#/conversations/nx-msg-12')
})

test('a malformed message route is ignored', () => {
  for (const hash of ['#/conversations/nx-msg-', '#/conversations/nx-msg-x', '#/conversations/nx-msg-1234567890123',
    '#/conversations/nx-msg-12?depuis=x', '#/conversations/NX-MSG-1', '#/conversations/nx-msg-1/x']) {
    const route = parseConversationsHash(hash)
    expect(route.message).toBeUndefined()
    expect(route.conversation).toBeNull()
  }
})

test('a native chat route: #/conversations/nx-chat-N, round-trips, and is part of the view', () => {
  expect(parseConversationsHash('#/conversations/nx-chat-3')).toEqual({
    conversation: null, anchor: null, lost: false, chat: 'nx-chat-3',
  })
  expect(chatHash('nx-chat-3')).toBe('#/conversations/nx-chat-3')
  expect(parseConversationsHash(chatHash('nx-chat-3')).chat).toBe('nx-chat-3')
  expect(isConversationsHash(chatHash('nx-chat-3'))).toBe(true)
})

test('a malformed chat route is ignored', () => {
  for (const hash of ['#/conversations/nx-chat-', '#/conversations/nx-chat-x', '#/conversations/nx-chat-1234567890123',
    '#/conversations/nx-chat-3?depuis=x', '#/conversations/NX-CHAT-1', '#/conversations/nx-chat-1/x', '#/conversations/nx-chatmsg-1']) {
    const route = parseConversationsHash(hash)
    expect(route.chat).toBeUndefined()
    expect(route.conversation).toBeNull()
  }
})

test('a chat message route: its own field; a malformed reference is ignored', () => {
  expect(parseConversationsHash('#/conversations/nx-chatmsg-3')).toEqual({ conversation: null, anchor: null, lost: false, chatMessage: 'nx-chatmsg-3' })
  for (const bad of ['nx-chatmsg-', 'nx-chatmsg-0', 'nx-chatmsg-03', `nx-chatmsg-${'1'.repeat(13)}`, 'nx-chatmsg-3?x=1'])
    expect(parseConversationsHash(`#/conversations/${bad}`).chatMessage).toBeUndefined()
})
