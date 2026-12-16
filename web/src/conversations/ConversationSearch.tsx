import { type FormEvent, type ReactNode } from 'react'
import { formatDateTime } from '@/format'
import { Button, inputClass } from '@/ui'
import { SourcePill } from './ConversationList'
import { SEARCH_LIMIT, type SearchHit } from './conversationsApi'
import { Highlighted } from './Highlighted'
import { conversationHash } from './route'
import { QUERY_MAX, queryProblem } from './searchRules'
import { authorLabel, plural } from './vocabulary'

type FormProps = {
  text: string
  onText: (text: string) => void
  onSubmit: (q: string) => void
  onClear: (() => void) | null
  windowDays: number | null
  workspaceFiltered: boolean
}

/** Searches on Enter or on the button only (O7): one request per search, never per key. */
export function SearchForm({ text, onText, onSubmit, onClear, windowDays, workspaceFiltered }: FormProps) {
  const problem = text === '' ? null : queryProblem(text)
  const submit = (event: FormEvent) => {
    event.preventDefault()
    if (text !== '' && problem === null) onSubmit(text)
  }
  return (
    <form role="search" aria-label="Chercher dans les conversations" onSubmit={submit} className="grid gap-1">
      <div className="flex gap-1.5">
        <input
          type="search"
          aria-label="Chercher dans les conversations"
          placeholder="Chercher un message…"
          maxLength={QUERY_MAX}
          value={text}
          onChange={(e) => onText(e.target.value)}
          aria-describedby="conversation-search-help"
          className={inputClass}
        />
        <Button type="submit" disabled={text === '' || problem !== null}>Chercher</Button>
      </div>
      {problem && <p className="text-2xs text-attention">{problem}</p>}
      <p id="conversation-search-help" className="text-2xs text-muted">
        Recherche dans les discussions et, sur les {windowDays ?? 31} derniers jours, dans les sessions lues ; texte
        masqué : un secret masqué n'est pas cherchable.
        {workspaceFiltered && ' Le filtre de projet ne s’applique pas à la recherche.'}
      </p>
      {onClear && (
        <Button variant="ghost" className="justify-self-start px-1 text-xs" onClick={onClear}>
          Effacer la recherche
        </Button>
      )}
    </form>
  )
}

type ResultsProps<Hit> = {
  hits: Hit[] | undefined
  pending: boolean
  failed: string | null
  at: number
  onRetry: () => void
  /** Accessible name of the list: each group of results has its own. */
  listLabel: string
  /** One result, as an `li`. */
  row: (hit: Hit) => ReactNode
}

/** One group of results: its own wait, failure, retry and age, so one group never hides another. */
export function SearchResults<Hit>({ hits, pending, failed, at, onRetry, listLabel, row }: ResultsProps<Hit>) {
  const time = at > 0 ? new Intl.DateTimeFormat('fr-FR', { timeStyle: 'short' }).format(at) : null
  return (
    <div className="grid gap-1">
      <div role="status" className="px-3 text-xs">
        {pending && <p className="text-muted">Recherche…</p>}
        {failed && <p className={hits ? 'text-attention' : 'text-danger'}>{hits ? `Résultats non à jour : ${failed}` : failed}</p>}
        {hits && <p className="text-muted">{hits.length === 0 ? 'Aucun message trouvé.' : plural(hits.length, 'résultat', 'résultats')}</p>}
      </div>
      {hits && hits.length >= SEARCH_LIMIT && (
        <p className="px-3 text-2xs text-muted">
          {SEARCH_LIMIT} premiers résultats, les mieux classés : précise la recherche pour voir les autres.
        </p>
      )}
      {(hits || failed) && (
        <p className="flex items-center gap-2 px-3 text-2xs text-muted">
          {time && hits && <span>résultats de {time}</span>}
          <Button variant="ghost" className="px-1 py-0.5 text-2xs" onClick={onRetry}>
            {failed && !hits ? 'Réessayer' : 'Relancer'}
          </Button>
        </p>
      )}
      {hits && hits.length > 0 && <ul aria-label={listLabel}>{hits.map(row)}</ul>}
    </div>
  )
}

export function SessionHit({ hit }: { hit: SearchHit }) {
  return (
    <li className="border-b border-line">
      <a
        href={conversationHash(hit.conversation, { after: hit.thread_cursor, msg: hit.message })}
        className="block px-3 py-2 hover:bg-sunken focus-visible:outline-2 focus-visible:outline-accent"
      >
        <span className="block truncate text-xs font-medium">{hit.conversation_title ?? 'Session sans titre'}</span>
        <span className="mt-0.5 block text-sm wrap-anywhere">
          <Highlighted text={hit.snippet} marks />
        </span>
        <span className="mt-0.5 flex flex-wrap items-center gap-x-2 text-2xs text-muted">
          <span>{authorLabel(hit.author)}</span>
          {!Number.isNaN(Date.parse(hit.at)) && <time dateTime={hit.at}>{formatDateTime(hit.at)}</time>}
          <SourcePill source={hit.source} />
        </span>
      </a>
    </li>
  )
}
