import clsx from 'clsx'
import { age, formatDateTime } from '@/format'
import { useNow } from '@/useNow'
import { Button } from '@/ui'
import type { Conversation } from './conversationsApi'
import { conversationHash } from './route'
import { folderName, plural, sourceLabel } from './vocabulary'

export function SourcePill({ source }: { source: string }) {
  return <span className="rounded-sm border border-line px-1 text-2xs text-muted">{sourceLabel(source)}</span>
}

function Row({ row, open, now, onWorkspace }: { row: Conversation; open: boolean; now: number; onWorkspace: (w: string) => void }) {
  const last = row.last_message_at
  return (
    <li className={clsx('border-b border-line', open && 'bg-sunken')}>
      <a
        href={conversationHash(row.id)}
        aria-current={open ? 'page' : undefined}
        className="block px-3 pt-2 pb-1 hover:bg-sunken focus-visible:outline-2 focus-visible:outline-accent"
      >
        <span className={clsx('block truncate text-sm', open ? 'font-semibold' : 'font-medium')}>
          {row.title ?? 'Session sans titre'}
        </span>
        <span className="mt-0.5 flex flex-wrap items-center gap-x-2 text-2xs text-muted">
          <SourcePill source={row.source} />
          {row.git_branch && <span className="max-w-40 truncate font-data">{row.git_branch}</span>}
          {last && !Number.isNaN(Date.parse(last)) && (
            <time dateTime={last} title={formatDateTime(last)}>{age(last, now)}</time>
          )}
          <span>{plural(row.message_count, 'message', 'messages')}</span>
        </span>
        {row.missing_since && (
          <span className="mt-0.5 block text-2xs text-attention">
            absente de la source depuis {formatDateTime(row.missing_since)}
          </span>
        )}
      </a>
      {row.workspace && (
        <button
          type="button"
          title={row.workspace}
          aria-label={`Filtrer sur le projet ${folderName(row.workspace)}`}
          onClick={() => onWorkspace(row.workspace!)}
          className="mx-3 mb-1.5 max-w-[calc(100%-1.5rem)] truncate rounded-sm px-1 text-left text-2xs text-muted hover:text-ink focus-visible:outline-2 focus-visible:outline-accent"
        >
          {folderName(row.workspace)}
        </button>
      )}
    </li>
  )
}

type Props = {
  rows: Conversation[] | undefined
  pending: boolean
  failed: string | null
  hasMore: boolean
  loadingMore: boolean
  onMore: () => void
  open: string | null
  empty: string
  onWorkspace: (workspace: string) => void
}

export function ConversationList({ rows, pending, failed, hasMore, loadingMore, onMore, open, empty, onWorkspace }: Props) {
  const now = useNow(30_000)
  return (
    <div className="grid gap-1">
      {pending && <p role="status" className="px-3 text-sm text-muted">Chargement des conversations…</p>}
      {failed && (
        <p role="status" className={clsx('px-3 text-xs', rows ? 'text-attention' : 'text-danger')}>
          {rows ? `Liste non à jour : ${failed}` : `Impossible de lire les conversations : ${failed}`}
        </p>
      )}
      {rows && rows.length === 0 && <p className="px-3 py-4 text-sm text-muted">{empty}</p>}
      {rows && rows.length > 0 && (
        <ul aria-label="Conversations">
          {rows.map((row) => (
            <Row key={row.id} row={row} open={row.id === open} now={now} onWorkspace={onWorkspace} />
          ))}
        </ul>
      )}
      {rows && hasMore && (
        <Button variant="ghost" className="mx-3 my-1 text-xs" disabled={loadingMore} onClick={onMore}>
          {loadingMore ? 'Chargement…' : 'Conversations plus anciennes'}
        </Button>
      )}
    </div>
  )
}
