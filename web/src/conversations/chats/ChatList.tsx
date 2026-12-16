import clsx from 'clsx'
import { age, formatDateTime } from '@/format'
import { useNow } from '@/useNow'
import { Button } from '@/ui'
import { chatHash } from '../route'
import { authorLabel, plural } from '../vocabulary'
import type { ChatThread } from './chatsApi'

function Row({ row, open, now }: { row: ChatThread; open: boolean; now: number }) {
  const last = row.last_message_at
  return (
    <li className={clsx('border-b border-line', open && 'bg-sunken')}>
      <a
        href={chatHash(row.id)}
        aria-current={open ? 'page' : undefined}
        className="block px-3 pt-2 pb-2 hover:bg-sunken focus-visible:outline-2 focus-visible:outline-accent"
      >
        <span className={clsx('block truncate text-sm', open ? 'font-semibold' : 'font-medium')}>
          {row.title ?? 'Discussion sans titre'}
        </span>
        <span className="mt-0.5 flex flex-wrap items-center gap-x-2 text-2xs text-muted">
          <span className="rounded-sm border border-line px-1">{authorLabel(row.agent)}</span>
          {!Number.isNaN(Date.parse(last)) && <time dateTime={last} title={formatDateTime(last)}>{age(last, now)}</time>}
          <span>{plural(row.message_count, 'message', 'messages')}</span>
        </span>
      </a>
    </li>
  )
}

type Props = {
  rows: ChatThread[] | undefined
  pending: boolean
  failed: string | null
  hasMore: boolean
  loadingMore: boolean
  onMore: () => void
  open: string | null
}

export function ChatList({ rows, pending, failed, hasMore, loadingMore, onMore, open }: Props) {
  const now = useNow(30_000)
  return (
    <div className="grid gap-1">
      {pending && <p role="status" className="px-3 text-sm text-muted">Chargement des discussions…</p>}
      {failed && (
        <p role="status" className={clsx('px-3 text-xs', rows ? 'text-attention' : 'text-danger')}>
          {rows ? `Liste non à jour : ${failed}` : `Impossible de lire les discussions : ${failed}`}
        </p>
      )}
      {rows && rows.length === 0 && <p className="px-3 py-4 text-sm text-muted">Aucune discussion. Commence-en une avec Helios.</p>}
      {rows && rows.length > 0 && (
        <ul aria-label="Discussions">
          {rows.map((row) => <Row key={row.id} row={row} open={row.id === open} now={now} />)}
        </ul>
      )}
      {rows && hasMore && (
        <Button variant="ghost" className="mx-3 my-1 text-xs" disabled={loadingMore} onClick={onMore}>
          {loadingMore ? 'Chargement…' : 'Discussions plus anciennes'}
        </Button>
      )}
    </div>
  )
}
