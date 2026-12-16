/*
 * An open native thread (plan PR 5 §4): the last messages, then a poll that reads only what is new
 * by `after=` and, because `after=` never returns a message that changed, the state of the latest
 * outgoing message by its place. TanStack's refetch interval does the pacing (2 s while a message
 * waits, then 30 s) and stays quiet in a hidden tab. Older pages are held apart so a poll never
 * undoes them; the whole thing sits under `conversationsKey`, so a lock removes it.
 */
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useRef, useState } from 'react'
import { chatsKey } from './chatQueries'
import { common } from '../queries'
import { explain, isGone } from '../conversationsApi'
import { latestOutgoing, mergeMessages, MOVING, pollInterval } from './chatThreadModel'
import { chatsApi, type ChatMessage, type ChatThread } from './chatsApi'

type ThreadData = { thread: ChatThread; messages: ChatMessage[]; moreBefore: boolean; stateError: string | null }

/** A `more_after` page is followed, but a runaway thread never loops here for long. */
const MAX_PAGES = 5

export function useChatThread(ref: string, enabled: boolean) {
  const client = useQueryClient()
  const key = [...chatsKey, 'thread', ref]
  // A 404 met on an older page: the discussion is gone, whatever the poll last saw.
  const [goneOlder, setGoneOlder] = useState(false)
  const query = useQuery({
    queryKey: key,
    queryFn: async ({ signal }): Promise<ThreadData> => {
      const held = client.getQueryData<ThreadData>(key)
      if (!held || held.messages.length === 0) {
        const page = await chatsApi.messages(ref, {}, signal)
        return { thread: page.thread, messages: page.messages, moreBefore: page.more_before, stateError: null }
      }
      let { thread, messages } = held
      // States first, `after=` second: a message read as answered has its reply by then. Every held
      // outgoing message still moving is re-read, not only the latest one: another tab may add one.
      // The latest one is also re-read when `failed`: another client may retry it (`failed` → `queued`).
      const last = latestOutgoing(messages)
      let stateError: string | null = null
      for (const moving of messages.filter((m) => m.direction === 'out' && (MOVING.has(m.state) || (m === last && m.state === 'failed')))) {
        try {
          const place = await chatsApi.place(moving.id, signal)
          if (place.state !== null) {
            messages = messages.map((m) => (m.id === moving.id ? { ...m, state: place.state!, state_code: place.state_code } : m))
          }
        } catch (error) {
          // A failed state read keeps the message as it was, says so, and the next pass tries again.
          if (signal.aborted) throw error
          stateError = `état du dernier message non relu (${explain(error)})`
        }
      }
      for (let i = 0; i < MAX_PAGES; i++) {
        const page = await chatsApi.messages(ref, { after: messages.at(-1)!.cursor }, signal)
        messages = mergeMessages(messages, page.messages)
        thread = page.thread
        if (!page.more_after || page.messages.length === 0) break
      }
      return { thread, messages, moreBefore: held.moreBefore, stateError }
    },
    // A discussion that is gone is not read again.
    refetchInterval: (q) => (q.state.data && !goneOlder && !isGone(q.state.error) ? pollInterval(q.state.data.messages) : false),
    enabled,
    refetchOnWindowFocus: false,
    ...common,
  })

  const [older, setOlder] = useState<{ messages: ChatMessage[]; more: boolean } | null>(null)
  const [olderError, setOlderError] = useState<string | null>(null)
  const [loadingOlder, setLoadingOlder] = useState(false)
  const busy = useRef(false)
  const data = query.data
  const messages = data ? mergeMessages(older?.messages ?? [], data.messages) : []

  async function loadOlder() {
    const first = messages[0]
    if (busy.current || !first) return
    busy.current = true
    setLoadingOlder(true)
    setOlderError(null)
    try {
      const page = await chatsApi.messages(ref, { before: first.cursor })
      setOlder({ messages: mergeMessages(older?.messages ?? [], page.messages), more: page.more_before })
    } catch (error) {
      if (isGone(error)) setGoneOlder(true)
      else setOlderError(explain(error))
    } finally {
      busy.current = false
      setLoadingOlder(false)
    }
  }

  return {
    thread: data?.thread ?? null,
    messages,
    moreBefore: older ? older.more : (data?.moreBefore ?? false),
    // Gone wins over the bodies still held: they are no longer shown.
    status: goneOlder || isGone(query.error) ? 'gone' : data ? 'ready' : query.isError ? 'error' : 'loading',
    stale: query.isError && data ? explain(query.error) : (data?.stateError ?? null),
    error: query.isError && !data ? explain(query.error) : null,
    reload: () => void query.refetch(),
    refresh: () => void client.invalidateQueries({ queryKey: key }),
    loadOlder,
    loadingOlder,
    olderError,
  } as const
}
