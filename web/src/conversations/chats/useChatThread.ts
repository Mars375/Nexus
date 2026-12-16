/*
 * An open native thread (plan PR 5 §4): the last messages, then a poll that reads only what is new
 * by `after=` and, because `after=` never returns a message that changed, the state of the latest
 * outgoing message by its place. TanStack's refetch interval does the pacing (2 s while a message
 * waits, then 30 s) and stays quiet in a hidden tab. Older pages are held apart so a poll never
 * undoes them; the whole thing sits under `conversationsKey`, so a lock removes it. The gestures
 * of a message come from its place only, and are kept from one pass to the next by rebuilding.
 */
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useRef, useState } from 'react'
import { chatsKey } from './chatQueries'
import { common } from '../queries'
import { explain, isGone } from '../conversationsApi'
import { latestOutgoing, mayHaveGestures, mergeMessages, MOVING, POLL_FAST_MS, pollInterval, servedAhead } from './chatThreadModel'
import { chatsApi, type ChatMessage, type ChatPlace, type ChatThread, type Served } from './chatsApi'

type ThreadData = {
  thread: ChatThread
  messages: ChatMessage[]
  moreBefore: boolean
  stateError: string | null
  /** By message id, as served in this pass. */
  served: Record<string, Served>
}

const servedOf = (place: ChatPlace): Served | null =>
  place.state === null ? null : { state: place.state, code: place.state_code, actions: place.actions ?? [] }

/** A `more_after` page is followed, but a runaway thread never loops here for long. */
const MAX_PAGES = 5

export function useChatThread(ref: string, enabled: boolean) {
  const client = useQueryClient()
  const key = [...chatsKey, 'thread', ref]
  // A 404 met on an older page, or a deletion here: the discussion is gone, whatever the poll last saw.
  const [goneSeen, setGoneSeen] = useState(false)
  const query = useQuery({
    queryKey: key,
    queryFn: async ({ signal }): Promise<ThreadData> => {
      const held = client.getQueryData<ThreadData>(key)
      const served: Record<string, Served> = {}
      const read = new Set<string>()
      let stateError: string | null = null
      // The place of one message; a failed read keeps what was served, says so, and is tried again next pass.
      const placeOf = async (id: string): Promise<ChatPlace | null> => {
        read.add(id)
        try {
          const place = await chatsApi.place(id, signal)
          const now = servedOf(place)
          if (now) served[id] = now
          return place
        } catch (error) {
          if (signal.aborted) throw error
          if (held?.served[id]) served[id] = held.served[id]
          stateError = `état du dernier message non relu (${explain(error)})`
          return null
        }
      }
      // The gestures of the messages not read yet. Their state is left as the page gave it: it is
      // only ever changed by a read made before `after=`.
      const finish = async (data: Omit<ThreadData, 'served' | 'stateError'>): Promise<ThreadData> => {
        const last = latestOutgoing(data.messages)
        const wanted = data.messages.filter((m) => mayHaveGestures(m, last))
        for (const m of wanted) if (!read.has(m.id)) await placeOf(m.id)
        const kept = Object.fromEntries(wanted.flatMap((m) => (served[m.id] ? [[m.id, served[m.id]]] : [])))
        return { ...data, served: kept, stateError }
      }
      if (!held || held.messages.length === 0) {
        const page = await chatsApi.messages(ref, {}, signal)
        return finish({ thread: page.thread, messages: page.messages, moreBefore: page.more_before })
      }
      let { thread, messages } = held
      // States first, `after=` second: a message read as answered has its reply by then. Every held
      // outgoing message still moving is re-read, not only the latest one: another tab may add one.
      // The latest one is also re-read when `failed`: another client may retry it (`failed` → `queued`).
      const last = latestOutgoing(messages)
      for (const moving of messages.filter((m) => m.direction === 'out' && (MOVING.has(m.state) || (m === last && m.state === 'failed')))) {
        const place = await placeOf(moving.id)
        if (place && place.state !== null) {
          messages = messages.map((m) => (m.id === moving.id ? { ...m, state: place.state!, state_code: place.state_code } : m))
        }
      }
      for (let i = 0; i < MAX_PAGES; i++) {
        const page = await chatsApi.messages(ref, { after: messages.at(-1)!.cursor }, signal)
        messages = mergeMessages(messages, page.messages)
        thread = page.thread
        if (!page.more_after || page.messages.length === 0) break
      }
      return finish({ thread, messages, moreBefore: held.moreBefore })
    },
    // A discussion that is gone is not read again. A message the server already moved on is read
    // again at once: the next pass re-reads its place before `after=` and applies it. Not after a
    // failed read, which keeps the usual pace.
    refetchInterval: (q) => {
      const data = q.state.data
      if (!data || goneSeen || isGone(q.state.error)) return false
      const behind = !q.state.error && !data.stateError && servedAhead(data.messages, data.served)
      return behind ? POLL_FAST_MS : pollInterval(data.messages)
    },
    enabled: enabled && !goneSeen,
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
      if (isGone(error)) setGoneSeen(true)
      else setOlderError(explain(error))
    } finally {
      busy.current = false
      setLoadingOlder(false)
    }
  }

  return {
    thread: data?.thread ?? null,
    messages,
    served: data?.served ?? {},
    markGone: () => setGoneSeen(true),
    moreBefore: older ? older.more : (data?.moreBefore ?? false),
    // Gone wins over the bodies still held: they are no longer shown.
    status: goneSeen || isGone(query.error) ? 'gone' : data ? 'ready' : query.isError ? 'error' : 'loading',
    stale: query.isError && data ? explain(query.error) : (data?.stateError ?? null),
    error: query.isError && !data ? explain(query.error) : null,
    reload: () => void query.refetch(),
    /** Resolves once the thread has been read again. */
    refresh: () => client.invalidateQueries({ queryKey: key }),
    loadOlder,
    loadingOlder,
    olderError,
  } as const
}
