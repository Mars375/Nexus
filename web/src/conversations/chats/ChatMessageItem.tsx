import clsx from 'clsx'
import type { ReactNode } from 'react'
import { formatDateTime } from '@/format'
import { Button } from '@/ui'
import type { TaskSource } from '../conversationsApi'
import { authorLabel } from '../vocabulary'
import { ChatMessageState } from './ChatMessageState'
import type { ChatMessage } from './chatsApi'

const Badge = ({ children }: { children: string }) => (
  <span className="rounded-sm border border-line px-1.5 py-px text-2xs text-muted">{children}</span>
)

type Props = {
  message: ChatMessage
  gestures?: ReactNode
  /** Opens the creation of a task from this message (any side, any state: the server admits all). */
  onCreateTask: (source: TaskSource) => void
}

/** One message, plain text (never markup); Loïc's carry their state (and its gestures), Helios's never do. */
export function ChatMessageItem({ message, gestures, onCreateTask }: Props) {
  const out = message.direction === 'out'
  const readable = !Number.isNaN(Date.parse(message.at))
  return (
    <article
      aria-label={authorLabel(message.author)}
      className={clsx('min-w-0 rounded-sm border border-line px-3 py-2', out ? 'bg-surface' : 'bg-sunken')}
    >
      <header className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5 text-2xs text-muted">
        <span className="font-semibold text-ink">{authorLabel(message.author)}</span>
        {readable && <time dateTime={message.at} className="font-data">{formatDateTime(message.at)}</time>}
        {message.truncated && <Badge>message coupé (16 000 caractères gardés)</Badge>}
        {message.redacted && <Badge>secrets masqués</Badge>}
        <Button
          variant="ghost"
          className="ml-auto px-1.5 py-0.5 text-2xs"
          aria-label={`Créer une tâche depuis ce message (${authorLabel(message.author)}${readable ? `, ${formatDateTime(message.at)}` : ''})`}
          // A native message has no source reference: its id is the stable one.
          onClick={() => onCreateTask({ id: message.id, author: message.author, at: message.at, body: message.body, external_ref: message.id })}
        >
          Créer une tâche
        </Button>
      </header>
      <p className="mt-1 text-sm whitespace-pre-wrap wrap-anywhere">{message.body}</p>
      {out && <div className="mt-1"><ChatMessageState state={message.state} code={message.state_code} /></div>}
      {out && gestures}
    </article>
  )
}
