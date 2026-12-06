import { useEffect, useRef, useState, type FormEvent } from 'react'
import { ApiError, type Priority } from '@/api'
import { formatDateTime } from '@/format'
import { Button, Dialog, Field, inputClass } from '@/ui'
import { PRIORITY_LABEL } from '@/tasks/vocabulary'
import type { Message } from './conversationsApi'
import { Highlighted } from './Highlighted'
import { EMPTY_FORM, type MessageTaskForm } from './messageDrafts'
import { useCreateTaskFromMessage } from './queries'
import { authorLabel } from './vocabulary'

const GONE = "Ce message n'est plus dans l'index (purgé, ou source désactivée) : la tâche n'a pas été créée."
const LOST = 'La tâche a peut-être été créée : vérifie le tableau avant de renvoyer.'

function failure(error: unknown): string {
  if (!(error instanceof ApiError)) return LOST
  if (error.status === 404) return GONE
  return error.message
}

type Props = {
  message: Message | null
  draft: MessageTaskForm | undefined
  onDraft: (msg: string, form: MessageTaskForm | null) => void
  onClose: () => void
}

/** Create a task from one message (C12): nothing of the message is copied into the form. */
export function CreateTaskFromMessage({ message, draft, onDraft, onClose }: Props) {
  const create = useCreateTaskFromMessage()
  const sending = useRef(false)
  const [error, setError] = useState<{ msg: string; text: string } | null>(null)
  // What the dialog shows now: an answer only closes the dialog still open on its message.
  const shown = useRef(message?.id ?? null)
  useEffect(() => {
    shown.current = message?.id ?? null
  })
  const form = draft ?? EMPTY_FORM
  const msg = message?.id ?? ''
  const set = <K extends keyof MessageTaskForm>(key: K, value: MessageTaskForm[K]) => onDraft(msg, { ...form, [key]: value })
  const ready = form.title.trim() !== '' && form.objective.trim() !== ''
  const pending = create.isPending

  function submit(event: FormEvent) {
    event.preventDefault()
    if (!ready || sending.current) return // one request per submission (T7)
    sending.current = true
    setError(null)
    const sent = msg
    create.mutate(
      {
        msg: sent,
        draft: {
          title: form.title.trim(),
          objective: form.objective.trim(),
          next_action: form.next_action.trim() || null,
          priority: form.priority,
        },
      },
      {
        onSuccess: () => {
          onDraft(sent, null)
          if (shown.current === sent) onClose()
        },
        onError: (e) => setError({ msg: sent, text: failure(e) }),
        onSettled: () => {
          sending.current = false
        },
      },
    )
  }

  return (
    <Dialog open={message !== null} onOpenChange={(next) => !next && onClose()} title="Tâche depuis un message" wide>
      {message && (
        <div className="grid gap-4 min-[800px]:grid-cols-2">
          <section aria-label="Message source" className="grid min-w-0 content-start gap-1 text-xs">
            <p className="text-muted">
              <span className="font-semibold text-ink">{authorLabel(message.author)}</span>
              {!Number.isNaN(Date.parse(message.at)) && <> · {formatDateTime(message.at)}</>}
            </p>
            <p className="font-data break-all text-muted">{message.external_ref}</p>
            <p className="max-h-48 overflow-y-auto rounded-sm border border-line bg-sunken px-2 py-1.5 text-sm whitespace-pre-wrap wrap-anywhere">
              <Highlighted text={message.body} marks={false} />
            </p>
            <p className="text-attention">
              Rien du message n'est recopié : les agents lisent les tâches. Recopie toi-même ce que tu veux partager.
            </p>
          </section>
          <form onSubmit={submit} className="grid content-start gap-3">
            <Field label="Titre">
              <input className={inputClass} maxLength={200} value={form.title} readOnly={pending} onChange={(e) => set('title', e.target.value)} autoFocus />
            </Field>
            <Field label="Objectif">
              <textarea className={inputClass} rows={2} value={form.objective} readOnly={pending} onChange={(e) => set('objective', e.target.value)} />
            </Field>
            <Field label="Prochaine action (facultatif)">
              <textarea className={inputClass} rows={2} value={form.next_action} readOnly={pending} onChange={(e) => set('next_action', e.target.value)} />
            </Field>
            <Field label="Priorité">
              <select className={inputClass} value={form.priority} disabled={pending} onChange={(e) => set('priority', e.target.value as Priority)}>
                {(Object.keys(PRIORITY_LABEL) as Priority[]).map((p) => (
                  <option key={p} value={p}>{PRIORITY_LABEL[p]}</option>
                ))}
              </select>
            </Field>
            {error && error.msg === msg && !pending && <p role="alert" className="text-xs text-danger">{error.text}</p>}
            <div className="mt-1 flex items-center justify-end gap-2">
              <span role="status" className="mr-auto text-xs text-muted">{pending ? 'Envoi en cours…' : ''}</span>
              <Button variant="ghost" onClick={onClose}>Annuler</Button>
              <Button type="submit" variant="primary" disabled={!ready || pending}>Créer la tâche</Button>
            </div>
          </form>
        </div>
      )}
    </Dialog>
  )
}
