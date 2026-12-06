// Drafts of the tasks born from messages (PR 7 T14): one per message, dropped with the thread.
import { useState } from 'react'
import type { Priority } from '@/api'
import type { Message } from './conversationsApi'

export type MessageTaskForm = { title: string; objective: string; next_action: string; priority: Priority }
export const EMPTY_FORM: MessageTaskForm = { title: '', objective: '', next_action: '', priority: 'normal' }

/**
 * Drafts of the tasks born from messages, one per message, and the message whose dialog is
 * open. `live` is false while the app is locked or once the thread is gone: then the dialog,
 * the body it shows and every draft are dropped (PR 7 T14).
 */
export function useMessageDrafts(live: boolean) {
  const [target, setTarget] = useState<Message | null>(null)
  const [drafts, setDrafts] = useState<Record<string, MessageTaskForm>>({})
  const [wasLive, setWasLive] = useState(live)
  if (live !== wasLive) {
    // Adjusted during render (not in an effect): the dropped body never paints once more.
    setWasLive(live)
    if (!live) {
      setTarget(null)
      setDrafts({})
    }
  }
  const setDraft = (msg: string, form: MessageTaskForm | null) =>
    setDrafts((all) => {
      const next = { ...all }
      if (form) next[msg] = form
      else delete next[msg]
      return next
    })
  return { target: live ? target : null, open: setTarget, drafts, setDraft }
}
