// The two groups of a search (spec lot 2 §9): the bm25 scores of two indexes do not compare, so the
// discussions and the sessions read are never merged, and each waits and fails on its own.
import type { UseQueryResult } from '@tanstack/react-query'
import type { ReactNode } from 'react'
import { formatDateTime } from '@/format'
import { SearchResults, SessionHit } from '../ConversationSearch'
import { explain, type SearchHit } from '../conversationsApi'
import { Highlighted } from '../Highlighted'
import { chatHash } from '../route'
import { authorLabel, sourceLabel } from '../vocabulary'
import type { ChatHit } from './chatsApi'

type Found<Hit> = UseQueryResult<{ hits: Hit[] }, unknown>

type Props = {
  chats: Found<ChatHit>
  sessions: Found<SearchHit>
  /** The source filter the sessions are searched with; '' for all. It never applies to discussions. */
  source: string
}

/** Opens the discussion, not the message: the thread keeps its own paging. */
function DiscussionHit({ hit }: { hit: ChatHit }) {
  return (
    <li className="border-b border-line">
      <a href={chatHash(hit.thread)} className="block px-3 py-2 hover:bg-sunken focus-visible:outline-2 focus-visible:outline-accent">
        <span className="block truncate text-xs font-medium">{hit.thread_title ?? 'Discussion sans titre'}</span>
        <span className="mt-0.5 block text-sm wrap-anywhere">
          <Highlighted text={hit.snippet} marks />
        </span>
        <span className="mt-0.5 flex flex-wrap items-center gap-x-2 text-2xs text-muted">
          <span>{authorLabel(hit.author)}</span>
          {!Number.isNaN(Date.parse(hit.at)) && <time dateTime={hit.at}>{formatDateTime(hit.at)}</time>}
        </span>
      </a>
    </li>
  )
}

const state = <Hit,>(found: Found<Hit>) => ({
  hits: found.data?.hits,
  pending: found.isFetching,
  failed: found.isError ? explain(found.error) : null,
  at: found.dataUpdatedAt,
  onRetry: () => void found.refetch(),
})

const Group = ({ title, children }: { title: string; children: ReactNode }) => (
  <section aria-label={title} className="grid gap-1">
    <h2 className="px-3 font-orbital-display text-xs font-semibold uppercase tracking-[0.12em] text-muted">{title}</h2>
    {children}
  </section>
)

export function SearchGroups({ chats, sessions, source }: Props) {
  return (
    <div className="grid gap-4">
      <Group title="Discussions">
        <SearchResults {...state(chats)} listLabel="Discussions trouvées" row={(hit) => <DiscussionHit key={hit.message} hit={hit} />} />
      </Group>
      <Group title="Sessions lues">
        {source && <p className="px-3 text-2xs text-muted">Filtre de source actif : {sourceLabel(source)}.</p>}
        <SearchResults {...state(sessions)} listLabel="Résultats de la recherche" row={(hit) => <SessionHit key={hit.message} hit={hit} />} />
      </Group>
    </div>
  )
}
