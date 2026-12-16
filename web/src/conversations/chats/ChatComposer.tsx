import { useId, type KeyboardEvent } from 'react'
import { Button, inputClass } from '@/ui'
import type { ChatDraft } from './chatDrafts'
import { RedactionDialog } from './RedactionDialog'
import type { useChatSend } from './useChatSend'

type Props = {
  draft: ChatDraft
  onText: (text: string) => void
  /** Why the composer is off (reply awaited, unsettled turn, channel off), or null. */
  lock: string | null
  send: ReturnType<typeof useChatSend>
}

/** Enter sends, Shift+Enter is a new line; off, with its reason, while Helios has not settled the previous turn. */
export function ChatComposer({ draft, onText, lock, send }: Props) {
  const why = useId()
  const blank = draft.text.trim() === ''
  const off = lock !== null
  const submit = () => { if (!off) void send.submit() }
  const onKey = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key !== 'Enter' || event.shiftKey || event.nativeEvent.isComposing) return
    event.preventDefault()
    submit()
  }
  return (
    <form
      aria-label="Écrire à Helios"
      className="grid gap-1.5 border-t border-line px-5 py-3"
      onSubmit={(event) => { event.preventDefault(); submit() }}
    >
      <textarea
        aria-label="Message à Helios"
        aria-describedby={lock ? why : undefined}
        className={`${inputClass} min-h-16 resize-y`}
        rows={3}
        value={draft.text}
        disabled={off}
        readOnly={send.pending}
        onChange={(event) => onText(event.target.value)}
        onKeyDown={onKey}
      />
      {lock && <p id={why} role="status" className="text-xs text-attention">{lock}</p>}
      {send.error && <p role="alert" className="text-xs text-danger">{send.error}</p>}
      <div className="flex items-center justify-between gap-2">
        <span className="text-2xs text-muted">Entrée envoie · Maj+Entrée va à la ligne</span>
        <Button type="submit" variant="primary" disabled={off || blank || send.pending}>Envoyer</Button>
      </div>
      <RedactionDialog confirmation={send.confirm} pending={send.pending} onConfirm={(sha) => void send.submit(sha)} onCancel={send.dismiss} />
    </form>
  )
}
