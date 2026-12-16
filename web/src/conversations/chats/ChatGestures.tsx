import { useState } from 'react'
import { Button, Dialog } from '@/ui'
import { gestureButtons } from './chatStates'
import type { ChatMessage } from './chatsApi'
import type { GestureNote } from './useChatGestures'

type Props = {
  message: ChatMessage
  /** What the server serves for the message as it is now. */
  actions: string[]
  pending: boolean
  note: GestureNote | undefined
  /** Resolves once the answer is in and the thread has been read again. */
  onRun: (action: string) => Promise<boolean>
}

/** The gestures under one of Loïc's messages; Abandonner, irreversible, warns first (spec §4.5). */
export function ChatGestures({ message, actions, pending, note, onRun }: Props) {
  const [abandoning, setAbandoning] = useState(false)
  const offered = gestureButtons(actions)
  const canAbandon = actions.includes('abandon')
  // A gesture that is no longer offered takes its dialog with it, and it does not come back by
  // itself. Not while it is in flight: a read may see `abandoned` before the POST is answered.
  if (abandoning && !canAbandon && !pending) setAbandoning(false)
  const failure = note && 'error' in note ? note.error : null
  const unchanged = note && 'state' in note && note.state === message.state && note.code === message.state_code
  return (
    <div className="mt-1 grid gap-1">
      {offered.length > 0 && (
        <div role="group" aria-label="Gestes sur ce message" className="flex flex-wrap gap-2">
          {offered.map(({ action, label }) => (
            <Button
              key={action}
              className="px-2 py-0.5 text-xs"
              disabled={pending}
              onClick={() => (action === 'abandon' ? setAbandoning(true) : void onRun(action))}
            >
              {label}
            </Button>
          ))}
        </div>
      )}
      {failure && <p role="alert" className="text-xs text-danger">{failure}</p>}
      {unchanged && <p role="status" className="text-xs text-muted">Demande prise en compte : l’état n’a pas changé.</p>}
      <Dialog open={abandoning && (canAbandon || pending)} onOpenChange={(open) => { if (!open && !pending) setAbandoning(false) }} title="Abandonner ce message ?">
        <div className="grid gap-3">
          <p className="text-sm">
            Nexus n’attend plus de réponse et la discussion redevient libre. Helios n’est pas prévenu : un tour encore
            en cours chez Helios peut faire mettre ton prochain message en file.
          </p>
          <div className="flex justify-end gap-2">
            <Button variant="ghost" disabled={pending} onClick={() => setAbandoning(false)}>Annuler</Button>
            <Button variant="primary" disabled={pending} onClick={() => void onRun('abandon').then((ran) => { if (ran) setAbandoning(false) })}>Abandonner le message</Button>
          </div>
        </div>
      </Dialog>
    </div>
  )
}
