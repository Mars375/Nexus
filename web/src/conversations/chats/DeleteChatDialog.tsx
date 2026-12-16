/*
 * « Supprimer la discussion » (spec lot 2 §7.1, §9): irreversible, so confirmed. The server
 * refuses it while a message is being sent or awaits its reply; a 404 means it is already done.
 * It is also off while a gesture of this thread is in flight: it needs the message it acts on.
 */
import { useQueryClient } from '@tanstack/react-query'
import { useEffect, useId, useRef, useState } from 'react'
import { Button, Dialog } from '@/ui'
import { isGone } from '../conversationsApi'
import { conversationHash } from '../route'
import { deleteRefusal } from './chatGestureErrors'
import { chatsKey } from './chatQueries'
import { chatsApi } from './chatsApi'

const BUSY = 'Suppression impossible tant qu’un message est en cours d’envoi ou attend sa réponse.'
const GESTURING = 'Suppression impossible tant qu’un geste sur un message est en cours.'

type Props = {
  chat: string
  /** A message is `submitting` or `admitted`. */
  busy: boolean
  /** A gesture on one of the messages is in flight. */
  gesturing: boolean
  /** The request is in flight: the thread must keep this dialog mounted meanwhile. */
  onPending: (pending: boolean) => void
  onGone: () => void
  onFailed: () => unknown
}

export function DeleteChatDialog({ chat, busy, gesturing, onPending, onGone, onFailed }: Props) {
  const client = useQueryClient()
  const why = useId()
  const [open, setOpen] = useState(false)
  const [pending, setPending] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const blocked = gesturing ? GESTURING : busy ? BUSY : null
  const sending = useRef(false)
  const mounted = useRef(false)
  useEffect(() => {
    mounted.current = true
    return () => { mounted.current = false }
  }, [])

  function deleted() {
    client.removeQueries({ queryKey: [...chatsKey, 'thread', chat] })
    void client.invalidateQueries({ queryKey: [...chatsKey, 'list'] })
    // A search on screen must not keep its title and excerpts: dropped, then asked again.
    void client.resetQueries({ queryKey: [...chatsKey, 'search'] })
    // Left meanwhile: the URL belongs to what Loïc is looking at now.
    if (!mounted.current) return
    setOpen(false)
    onGone()
    window.location.hash = conversationHash(null)
  }

  async function remove() {
    if (sending.current) return
    sending.current = true
    setPending(true)
    onPending(true)
    setError(null)
    try {
      await chatsApi.remove(chat)
      deleted()
    } catch (failure) {
      if (isGone(failure)) deleted()
      else {
        if (mounted.current) setError(deleteRefusal(failure))
        void onFailed()
      }
    } finally {
      sending.current = false
      if (mounted.current) {
        setPending(false)
        onPending(false)
      }
    }
  }

  return (
    <div className="grid justify-items-start gap-1">
      <Button
        variant="ghost"
        className="px-1 py-0.5 text-xs"
        disabled={blocked !== null}
        aria-describedby={blocked ? why : undefined}
        onClick={() => { setError(null); setOpen(true) }}
      >
        Supprimer la discussion
      </Button>
      {blocked && <p id={why} className="text-2xs text-muted">{blocked}</p>}
      <Dialog open={open} onOpenChange={(next) => { if (!next && !pending) setOpen(false) }} title="Supprimer la discussion ?">
        <div className="grid gap-3">
          <p className="text-sm">
            La suppression est irréversible : la discussion et ses messages sont effacés de Nexus. Les sauvegardes
            existantes la gardent jusqu’à leur rotation, et la session reste chez Hermes.
          </p>
          {blocked && <p className="text-xs text-attention">{blocked}</p>}
          {error && <p role="alert" className="text-xs text-danger">{error}</p>}
          <div className="flex justify-end gap-2">
            <Button variant="ghost" disabled={pending} onClick={() => setOpen(false)}>Annuler</Button>
            <Button variant="primary" disabled={pending || blocked !== null} onClick={() => void remove()}>Supprimer définitivement</Button>
          </div>
        </div>
      </Dialog>
    </div>
  )
}
