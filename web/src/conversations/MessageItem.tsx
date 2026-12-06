import clsx from 'clsx'
import type { Ref } from 'react'
import { formatDateTime } from '@/format'
import { Button } from '@/ui'
import type { Message } from './conversationsApi'
import { Highlighted } from './Highlighted'
import { authorLabel, roleLabel } from './vocabulary'

const Badge = ({ children }: { children: string }) => (
  <span className="rounded-sm border border-line px-1.5 py-px text-2xs text-muted">{children}</span>
)

const NO_REF = 'Message sans référence stable : aucune tâche possible'

type Props = {
  message: Message
  highlighted: boolean
  ref?: Ref<HTMLElement>
  /** Opens the creation of a task from this message (PR 7); without it, no button. */
  onCreateTask?: (message: Message) => void
}

/** One message: plain text (no Markdown, no autolink: O11), `[REDACTED]` as badges. */
export function MessageItem({ message, highlighted, ref, onCreateTask }: Props) {
  const readable = !Number.isNaN(Date.parse(message.at))
  const stable = message.external_ref !== null
  return (
    <article
      ref={ref}
      tabIndex={highlighted ? -1 : undefined}
      aria-current={highlighted ? 'true' : undefined}
      aria-label={`${authorLabel(message.author)}, ${roleLabel(message.role)}`}
      className={clsx(
        'min-w-0 rounded-sm border border-line px-3 py-2',
        message.role === 'user' ? 'bg-surface' : 'bg-sunken',
        highlighted && 'outline-2 outline-offset-1 outline-accent',
      )}
    >
      <header className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5 text-2xs text-muted">
        <span className="font-semibold text-ink">{authorLabel(message.author)}</span>
        <span>{roleLabel(message.role)}</span>
        {message.role === 'assistant' && message.model && <span className="font-data">{message.model}</span>}
        {readable && (
          <time dateTime={message.at} className="font-data">
            {formatDateTime(message.at)}
          </time>
        )}
        {message.truncated && <Badge>message coupé (16 000 caractères gardés)</Badge>}
        {message.redacted && <Badge>secrets masqués</Badge>}
        {onCreateTask && (
          <span className="ml-auto flex items-baseline gap-2">
            {!stable && <span>{NO_REF}</span>}
            <Button
              variant="ghost"
              className="px-1.5 py-0.5 text-2xs"
              disabled={!stable}
              title={stable ? undefined : NO_REF}
              aria-label={`Créer une tâche depuis ce message (${authorLabel(message.author)}${readable ? `, ${formatDateTime(message.at)}` : ''})`}
              onClick={() => onCreateTask(message)}
            >
              Créer une tâche
            </Button>
          </span>
        )}
      </header>
      <p className="mt-1 text-sm whitespace-pre-wrap wrap-anywhere">
        <Highlighted text={message.body} marks={false} />
      </p>
    </article>
  )
}
