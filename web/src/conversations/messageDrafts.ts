// Drafts of the tasks born from messages (PR 7 T14): one per message, dropped with the thread.
import { useMutationState, useQueryClient, type Mutation } from '@tanstack/react-query'
import { useState } from 'react'
import { ApiError, type Priority } from '@/api'
import type { MessageTaskDraft, TaskSource } from './conversationsApi'
import { createTaskKey, useCreateTaskFromMessage } from './queries'
import { isChatMessageRef } from './route'

export type MessageTaskForm = { title: string; objective: string; next_action: string; priority: Priority }
export const EMPTY_FORM: MessageTaskForm = { title: '', objective: '', next_action: '', priority: 'normal' }

const GONE = "Ce message n'est plus dans l'index (purgé, ou source désactivée) : la tâche n'a pas été créée."
const CHAT_GONE = 'Ce message n’existe plus (discussion supprimée) : la tâche n’a pas été créée.'
export const LOST = 'La tâche a peut-être été créée : vérifie le tableau avant de renvoyer.'

/** Why the send of `msg` failed. No answer, or a server error (it may have failed after its commit): maybe created. */
export function failure(error: unknown, msg: string): string {
  if (!(error instanceof ApiError)) return LOST
  if (error.status === 404) return isChatMessageRef(msg) ? CHAT_GONE : GONE
  if (error.status >= 500) return `${error.message.replace(/\.?$/, '.')} ${LOST}`
  return error.message
}

const sentMsg = (mutation: Mutation<unknown, Error, unknown, unknown>) => (mutation.state.variables as { msg: string }).msg

/**
 * Drafts of the tasks born from messages, one per message, the message whose dialog is open, and
 * the sends on their way. Held by the thread, not by the dialog: the dialog unmounts whenever the
 * thread reopens, while a send keeps going (PR 7 T7). A message with a send on its way cannot be
 * sent again until that one settles, even from a view opened again meanwhile (the sends are read
 * in the mutation cache), and a success clears its draft even with no dialog shown.
 * `live` is false while the app is locked or once the thread is gone: then the dialog, the body
 * it shows, the drafts and the errors are dropped; the sends on their way stay locked (T14).
 */
export type MessageDrafts = ReturnType<typeof useMessageDrafts>

export function useMessageDrafts(live: boolean) {
  const [target, setTarget] = useState<TaskSource | null>(null)
  const [drafts, setDrafts] = useState<Record<string, MessageTaskForm>>({})
  const [errors, setErrors] = useState<Record<string, string>>({})
  const client = useQueryClient()
  const pending: ReadonlySet<string> = new Set(
    useMutationState({ filters: { mutationKey: createTaskKey, status: 'pending' }, select: sentMsg }),
  )
  const [wasLive, setWasLive] = useState(live)
  if (live !== wasLive) {
    // Adjusted during render (not in an effect): the dropped body never paints once more.
    setWasLive(live)
    if (!live) {
      setTarget(null)
      setDrafts({})
      setErrors({})
    }
  }
  const setDraft = (msg: string, form: MessageTaskForm | null) =>
    setDrafts((all) => {
      const next = { ...all }
      if (form) next[msg] = form
      else delete next[msg]
      return next
    })
  const setError = (msg: string, text: string | null) =>
    setErrors((all) => {
      const next = { ...all }
      if (text) next[msg] = text
      else delete next[msg]
      return next
    })
  const create = useCreateTaskFromMessage({
    onCreated: (msg) => {
      setDraft(msg, null)
      setTarget((open) => (open?.id === msg ? null : open))
    },
    onFailed: (msg, error) => setError(msg, failure(error, msg)),
  })
  /** One request per message at a time (T7); false when one is already on its way. */
  const send = (msg: string, draft: MessageTaskDraft): boolean => {
    // Read at once, not from `pending`: a double submit comes before the next render.
    if (client.isMutating({ mutationKey: createTaskKey, predicate: (m) => sentMsg(m) === msg }) > 0) return false
    setError(msg, null)
    create.mutate({ msg, draft })
    return true
  }
  return {
    target: live ? target : null,
    open: setTarget,
    drafts,
    setDraft,
    errors,
    pending,
    send,
  }
}
