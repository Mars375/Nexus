import { useQueryClient } from '@tanstack/react-query'
import clsx from 'clsx'
import { useEffect, useState } from 'react'
import { useAuth } from '@/auth'
import { Button, toolbarControlClass } from '@/ui'
import { ChatsScreen } from './chats/ChatsScreen'
import { ModeToggle, type Mode } from './chats/ModeToggle'
import { useChatDrafts } from './chats/chatDrafts'
import { chatSearchKey, useChatChannel, useChatSearch } from './chats/chatQueries'
import { SearchGroups } from './chats/ChatSearchResults'
import { ConversationList } from './ConversationList'
import { SearchForm } from './ConversationSearch'
import { ConversationThread } from './ConversationThread'
import { explain } from './conversationsApi'
import { useMessageDrafts } from './messageDrafts'
import { MessageLocator } from './MessageLocator'
import { conversationsKey, pollMs, searchKey, useConversationList, useSearch, useSources, type ListFilters } from './queries'
import { conversationHash, type ConversationsRoute } from './route'
import { SourcesPanel } from './SourcesPanel'
import { folderName, sourceLabel } from './vocabulary'

const NO_FILTER: ListFilters = { source: '', workspace: '' }

export function ConversationsView({ route }: { route: ConversationsRoute }) {
  const { locked, hasToken } = useAuth()
  const client = useQueryClient()
  // No body is rendered without a usable token; the server drives the lock (O6).
  const hidden = locked || !hasToken
  const [filters, setFilters] = useState<ListFilters>(NO_FILTER)
  const [text, setText] = useState('')
  // The text searched; the source filter is read live, so the results always match the select.
  const [submitted, setSubmitted] = useState<string | null>(null)
  const [known, setKnown] = useState<string[]>([])
  const sources = useSources(!locked)
  const interval = pollMs(sources.data)
  const channel = useChatChannel(!locked)
  const drafts = useChatDrafts()
  const chatTasks = useMessageDrafts(!hidden)
  // « Discussions » (native chat) or « Sessions lues » (the lot 1 index); a chat route forces the first.
  const [picked, setPicked] = useState<Mode>(route.chat || route.chatMessage ? 'chats' : 'sessions')
  // Each route kind that appears sets the pick, so leaving it for #/conversations keeps its mode.
  const routeKind = route.chat || route.chatMessage ? 'chats' : route.conversation || route.message ? 'sessions' : null
  const [seenKind, setSeenKind] = useState(routeKind)
  if (routeKind !== seenKind) {
    setSeenKind(routeKind)
    if (routeKind) setPicked(routeKind)
  }
  const mode: Mode = routeKind ?? picked
  const choose = (next: Mode) => {
    setPicked(next)
    // Leave a route of the other kind: it would keep forcing its own mode.
    if (routeKind && routeKind !== next) window.location.hash = conversationHash(null)
  }
  const toggle = <ModeToggle mode={mode} onChange={choose} />
  const list = useConversationList(filters, !locked && mode === 'sessions', interval)
  const search = useSearch(submitted === null ? null : { q: submitted, source: filters.source }, !locked)
  const chatSearch = useChatSearch(submitted, !locked)

  // Locked or token forgotten: every conversation query goes, results included, and the filters with
  // the projects they were picked from; the typed text stays.
  useEffect(() => {
    if (hidden) client.removeQueries({ queryKey: conversationsKey })
  }, [hidden, client])
  // Projects come from the pages loaded so far (O8): there is no route listing them.
  const [seenRows, setSeenRows] = useState(list.data)
  const [wasHidden, setWasHidden] = useState(hidden)
  if (hidden !== wasHidden) {
    setWasHidden(hidden)
    if (hidden) {
      setSubmitted(null)
      setKnown([])
      setSeenRows(undefined)
      setFilters(NO_FILTER)
    }
  }
  // Never while hidden: a list page landing with the lock must not bring a project path back.
  if (!hidden && list.data !== seenRows) {
    setSeenRows(list.data)
    const found = new Set((list.data ?? []).map((c) => c.workspace))
    const added = [...found].filter((w): w is string => !!w && !known.includes(w))
    if (added.length) setKnown([...known, ...added])
  }

  const page = sources.data
  const enabled = page?.sources.filter((s) => s.enabled) ?? []
  const filtered = filters.source !== '' || filters.workspace !== ''
  const inPages = new Set((list.data ?? []).map((c) => c.workspace))
  const setFilter = (key: keyof ListFilters, value: string) => setFilters((f) => ({ ...f, [key]: value }))
  const empty =
    page && enabled.length === 0
      ? "Aucune source de conversations n'est activée."
      : enabled.length > 0 && enabled.every((s) => s.state === 'pending')
        ? `Première lecture en cours : les conversations arrivent dans moins de ${page!.poll_seconds} s.`
        : filtered
          ? 'Aucune conversation pour ces filtres.'
          : `Aucune conversation dans les ${page?.window_days ?? 31} derniers jours.`

  // One search box for both modes: its results take the place of either list, the open thread stays.
  const searchForm = (
    <SearchForm
      text={text}
      onText={setText}
      onSubmit={(q) => {
        // Every submission asks the server again: a query run earlier (A, then B, then A)
        // would otherwise come back from the cache, never refreshed (staleTime: Infinity).
        if (submitted === q) {
          void search.refetch()
          void chatSearch.refetch()
        } else {
          client.removeQueries({ queryKey: searchKey(q, filters.source), exact: true })
          client.removeQueries({ queryKey: chatSearchKey(q), exact: true })
          setSubmitted(q)
        }
      }}
      onClear={submitted ? () => { setSubmitted(null); setText('') } : null}
      windowDays={page?.window_days ?? null}
      workspaceFiltered={filters.workspace !== ''}
    />
  )
  const results = submitted ? <SearchGroups chats={chatSearch} sessions={search} source={filters.source} /> : null

  if (mode === 'chats') {
    return <ChatsScreen route={route} hidden={hidden} channel={channel.data} channelFailed={channel.isError} interval={interval} drafts={drafts} tasks={chatTasks} toggle={toggle} search={searchForm} results={results} />
  }

  return (
    <div className="orbital flex min-h-0 flex-1 bg-paper font-orbital">
      <section
        aria-label="Liste des conversations"
        className={clsx('w-full min-h-0 flex-col border-line lg:flex lg:w-96 lg:shrink-0 lg:border-r', route.conversation || route.message ? 'max-lg:hidden' : 'flex')}
      >
        <header className="grid gap-2 px-3 pt-5 pb-3">
          <h1 className="font-orbital-display text-2xl font-semibold uppercase tracking-[0.12em]">Conversations</h1>
          {toggle}
          {searchForm}
          {!hidden && page && <SourcesPanel page={page} stale={sources.isError} channel={channel.data} channelFailed={channel.isError} />}
          {!hidden && sources.isError && !page && (
            <p className="text-2xs text-danger">Impossible de lire l'état des sources : {explain(sources.error)}</p>
          )}
          <div className="flex flex-wrap items-center gap-1.5">
            <select
              aria-label="Filtrer par source"
              className={clsx(toolbarControlClass, filters.source && 'border-accent! font-medium')}
              value={filters.source}
              onChange={(e) => setFilter('source', e.target.value)}
            >
              <option value="">Toutes les sources</option>
              {enabled.map((s) => <option key={s.source} value={s.source}>{sourceLabel(s.source)}</option>)}
              {filters.source && !enabled.some((s) => s.source === filters.source) && (
                <option value={filters.source}>{sourceLabel(filters.source)} (désactivée)</option>
              )}
            </select>
            <select
              aria-label="Filtrer par projet"
              title="projets des conversations chargées"
              className={clsx(toolbarControlClass, 'max-w-48', filters.workspace && 'border-accent! font-medium')}
              value={filters.workspace}
              onChange={(e) => setFilter('workspace', e.target.value)}
            >
              <option value="">Tous les projets</option>
              {known.map((w) => (
                <option key={w} value={w}>
                  {folderName(w)}{w === filters.workspace && !inPages.has(w) ? ' (absent des pages chargées)' : ''}
                </option>
              ))}
            </select>
            {filtered && (
              <Button variant="ghost" className="px-1.5 py-0.5 text-xs" onClick={() => setFilters(NO_FILTER)}>
                Retirer les filtres
              </Button>
            )}
          </div>
        </header>
        <div className="min-h-0 flex-1 overflow-y-auto pb-4">
          {hidden ? null : (results ?? (
            <ConversationList
              rows={list.data}
              pending={list.isPending && list.fetchStatus !== 'idle'}
              failed={list.isError ? explain(list.error) : null}
              hasMore={list.hasNextPage}
              loadingMore={list.isFetchingNextPage}
              onMore={() => void list.fetchNextPage()}
              open={route.conversation}
              empty={empty}
              onWorkspace={(w) => setFilter('workspace', w)}
            />
          ))}
        </div>
      </section>
      <section
        aria-label="Fil de la conversation"
        className={clsx('min-h-0 min-w-0 flex-1 flex-col', route.conversation || route.message ? 'flex' : 'max-lg:hidden lg:flex')}
      >
        {route.conversation && (
          <a href={conversationHash(null)} className="px-5 pt-3 text-xs text-accent underline lg:hidden">← Conversations</a>
        )}
        {hidden ? null : route.message ? (
          <MessageLocator key={route.message} msg={route.message} enabled={!hidden} retentionDays={page?.retention_days ?? 31} />
        ) : route.conversation ? (
          <ConversationThread
            key={route.conversation}
            conversation={route.conversation}
            anchor={route.anchor}
            positionLost={route.lost}
            enabled={!hidden}
            pollMs={interval}
            retentionDays={page?.retention_days ?? 31}
          />
        ) : (
          <p className="p-5 text-sm text-muted">Choisis une conversation ou cherche un message.</p>
        )}
      </section>
    </div>
  )
}
