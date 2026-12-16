import { expect, test } from 'vitest'
import { chatMessage } from './chatTestSupport'
import { latestOutgoing, mergeMessages, pollInterval, POLL_FAST_MS, POLL_SLOW_MS } from './chatThreadModel'

test('merging keeps the order of the cursors, drops a message already held, and takes the fresher copy', () => {
  const held = [chatMessage(1, { state: 'queued' }), chatMessage(2)]
  const merged = mergeMessages(held, [chatMessage(2, { body: 'neuf' }), chatMessage(3)])
  expect(merged.map((m) => m.id)).toEqual(['nx-chatmsg-1', 'nx-chatmsg-2', 'nx-chatmsg-3'])
  expect(merged[1].body).toBe('neuf')
  expect(mergeMessages([], [])).toEqual([])
})

test('the latest outgoing message is the last one sent by Loïc, whatever follows it', () => {
  expect(latestOutgoing([chatMessage(1), chatMessage(2), chatMessage(3, { state: 'queued' }), chatMessage(4)])?.id).toBe('nx-chatmsg-3')
  expect(latestOutgoing([chatMessage(2)])).toBeNull()
  expect(latestOutgoing([])).toBeNull()
})

test('2 s while the latest message waits for its reply, 30 s otherwise', () => {
  for (const state of ['queued', 'submitting', 'admitted']) {
    expect(pollInterval([chatMessage(1, { state })])).toBe(POLL_FAST_MS)
  }
  for (const state of ['answered', 'failed', 'unknown', 'cancelled', 'lost', 'abandoned', 'failed_after_submit']) {
    expect(pollInterval([chatMessage(1, { state })])).toBe(POLL_SLOW_MS)
  }
  expect([POLL_FAST_MS, POLL_SLOW_MS]).toEqual([2000, 30_000])
  expect(pollInterval([])).toBe(POLL_SLOW_MS)
})
