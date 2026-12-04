import clsx from 'clsx'
import type { Ref } from 'react'
import { formatDateTime } from '@/format'
import type { Message } from './conversationsApi'
import { Highlighted } from './Highlighted'
import { authorLabel, roleLabel } from './vocabulary'

const Badge = ({ children }: { children: string }) => (
  <span className="rounded-sm border border-line px-1.5 py-px text-2xs text-muted">{children}</span>
)

type Props = { message: Message; highlighted: boolean; ref?: Ref<HTMLElement> }

/** One message: plain text (no Markdown, no autolink: O11), `[REDACTED]` as badges. */
export function MessageItem({ message, highlighted, ref }: Props) {
  const readable = !Number.isNaN(Date.parse(message.at))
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
      </header>
      <p className="mt-1 text-sm whitespace-pre-wrap wrap-anywhere">
        <Highlighted text={message.body} marks={false} />
      </p>
    </article>
  )
}
