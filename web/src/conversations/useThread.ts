/*
 * Loading of an open thread (plan PR 5 §2.3, §4): opening at the end or on a found message,
 * « Messages précédents » / « Messages suivants », and a poll of the end at the server's pace. Each
 * load is tied to a generation: an answer that lands after a lock, a 404 or a switch of thread is
 * dropped, so it can never put bodies back. A 404 empties the thread at once, without a retry (O5).
 */
import { useQueryClient } from '@tanstack/react-query'
import { useCallback, useEffect, useReducer, useRef, useState } from 'react'
import { ApiError } from '@/api'
import {
  conversationsApi,
  explain,
  isGone,
  retryConversation,
  retryDelay,
  type MessagePage,
} from './conversationsApi'
import { conversationsKey } from './queries'
import type { Anchor } from './route'
import { INITIAL, reduce } from './threadModel'

function wait(ms: number, signal: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    const timer = setTimeout(resolve, ms)
    signal.addEventListener('abort', () => {
      clearTimeout(timer)
      reject(signal.reason)
    }, { once: true })
  })
}

/** Same policy as the queries: no retry on 401/403/404/422, a 1 s pause for a busy index. */
export async function withRetry<T>(run: (signal: AbortSignal) => Promise<T>, signal: AbortSignal): Promise<T> {
  for (let failures = 0; ; failures++) {
    try {
      return await run(signal)
    } catch (error) {
      if (signal.aborted || !retryConversation(failures, error)) throw error
      await wait(retryDelay(failures, error), signal)
    }
  }
}

type Options = {
  ref: string | null
  anchor: Anchor | null
  enabled: boolean
  pollMs: number
  isAtBottom: () => boolean
}

export function useThread({ ref, anchor, enabled, pollMs, isAtBottom }: Options) {
  const client = useQueryClient()
  const [state, dispatch] = useReducer(reduce, INITIAL)
  const [nonce, setNonce] = useState(0)
  const generation = useRef(0)
  const controller = useRef(new AbortController())
  const latest = useRef(state)
  const atBottom = useRef(isAtBottom)
  useEffect(() => {
    latest.current = state
    atBottom.current = isAtBottom
  })

  const after = anchor?.after ?? null
  const msg = anchor?.msg ?? null
  // A new thread, anchor, reload or lock empties the state in the same render: no body of the
  // previous one is ever drawn under the new heading.
  const key = `${enabled}|${ref}|${after}|${msg}|${nonce}`
  const [seenKey, setSeenKey] = useState(key)
  if (key !== seenKey) {
    setSeenKey(key)
    dispatch({ type: 'reset' })
  }

  const fail = useCallback((error: unknown) => {
    if (isGone(error)) {
      // Every load still on its way (an older page, the poll) is dropped before the bodies go.
      generation.current++
      controller.current.abort()
      dispatch({ type: 'gone' })
      // The list drops the row at once instead of at its next read.
      void client.invalidateQueries({ queryKey: [...conversationsKey, 'list'] })
    } else {
      dispatch({ type: 'failed', message: explain(error) })
    }
  }, [client])

  useEffect(() => {
    const id = ++generation.current
    const ctrl = new AbortController()
    controller.current = ctrl
    if (!enabled || ref === null) return () => ctrl.abort()
    const live = () => generation.current === id && !ctrl.signal.aborted
    const open = async (cursor: string | null, cursorLost = false) => {
      try {
        const page = await withRetry((s) => conversationsApi.messages(ref, cursor ? { after: cursor } : {}, s), ctrl.signal)
        if (live()) dispatch({ type: 'opened', page, anchor: cursor ? msg : null, cursorLost })
      } catch (error) {
        if (!live()) return
        if (cursor && error instanceof ApiError && error.code === 'invalid_cursor') {
          await open(null, true)
        } else fail(error)
      }
    }
    void open(after && msg ? after : null)
    return () => ctrl.abort()
  }, [ref, after, msg, enabled, nonce, fail])

  const polling = enabled && ref !== null && state.status === 'ready' && !state.moreAfter && state.messages.length > 0
  useEffect(() => {
    if (!polling || ref === null) return
    const id = generation.current
    const ctrl = new AbortController()
    let timer: ReturnType<typeof setTimeout>
    const live = () => generation.current === id && !ctrl.signal.aborted
    const tick = async () => {
      // A hidden tab does not read (as TanStack's `refetchIntervalInBackground: false`).
      const last = latest.current.messages.at(-1)
      if (!document.hidden && last) {
        try {
          const page: MessagePage = await withRetry((s) => conversationsApi.messages(ref, { after: last.cursor }, s), ctrl.signal)
          if (!live()) return
          dispatch({ type: 'tail', page, atBottom: atBottom.current() })
        } catch (error) {
          if (!live()) return
          fail(error)
        }
      }
      if (live()) timer = setTimeout(tick, pollMs)
    }
    timer = setTimeout(tick, pollMs)
    return () => {
      clearTimeout(timer)
      ctrl.abort()
    }
  }, [polling, ref, pollMs, fail])

  const page = useCallback(async (direction: 'before' | 'after') => {
    const messages = latest.current.messages
    const edge = direction === 'before' ? messages[0] : messages.at(-1)
    if (!edge || ref === null) return
    const id = generation.current
    const signal = controller.current.signal
    dispatch({ type: 'loading', direction })
    try {
      const result = await withRetry((s) => conversationsApi.messages(ref, { [direction]: edge.cursor }, s), signal)
      if (generation.current !== id || signal.aborted) return
      dispatch({ type: direction === 'before' ? 'prepended' : 'appended', page: result })
    } catch (error) {
      if (generation.current === id && !signal.aborted) fail(error)
    }
  }, [ref, fail])

  return {
    state,
    loadBefore: useCallback(() => page('before'), [page]),
    loadAfter: useCallback(() => page('after'), [page]),
    reload: useCallback(() => setNonce((n) => n + 1), []),
    markSeen: useCallback(() => dispatch({ type: 'seen' }), []),
  }
}
