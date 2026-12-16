/*
 * The gestures on Loïc's messages (spec lot 2 §7.2). One request per message at a time (a guard by
 * reference, `disabled` lags a render), and the message stays busy until the thread has been read
 * again. The answer is never written into the cache: it may be older than what the poll saw, or
 * land after a lock removed every body. The thread is read again instead.
 */
import { useQueryClient } from '@tanstack/react-query'
import { useEffect, useRef, useState } from 'react'
import { concernsChannel, gestureRefusal } from './chatGestureErrors'
import { chatsKey } from './chatQueries'
import { chatsApi, type ChatMessage } from './chatsApi'

/** A refusal (`error`), or an answer that left the message as it was (shown while it stays so). */
export type GestureNote = { error: string } | { state: string; code: string | null }

export function useChatGestures({ onChanged }: { onChanged: () => Promise<unknown> }) {
  const client = useQueryClient()
  const [pending, setPending] = useState<Record<string, boolean>>({})
  const [notes, setNotes] = useState<Record<string, GestureNote | undefined>>({})
  const busy = useRef(new Set<string>())
  const mounted = useRef(false)
  useEffect(() => {
    mounted.current = true
    return () => { mounted.current = false }
  }, [])

  /** False when another gesture of this message is in flight: nothing was done. */
  async function run(message: ChatMessage, action: string): Promise<boolean> {
    const { id, state, state_code: code } = message
    if (busy.current.has(id)) return false
    busy.current.add(id)
    setPending((all) => ({ ...all, [id]: true }))
    setNotes((all) => ({ ...all, [id]: undefined }))
    try {
      const answer = await chatsApi.gesture(id, action)
      if (mounted.current && answer.state === state && answer.state_code === code) {
        setNotes((all) => ({ ...all, [id]: { state, code } }))
      }
    } catch (failure) {
      if (concernsChannel(failure)) void client.invalidateQueries({ queryKey: [...chatsKey, 'channel'] })
      if (mounted.current) setNotes((all) => ({ ...all, [id]: { error: gestureRefusal(failure) } }))
    }
    // Left or locked: the thread key may still be cached, marking it stale is all that is safe.
    await onChanged()
    busy.current.delete(id)
    if (mounted.current) setPending((all) => ({ ...all, [id]: false }))
    return true
  }

  return { pending, notes, run }
}
