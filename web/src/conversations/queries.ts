import { useInfiniteQuery, useMutation, useQuery } from '@tanstack/react-query'
import { toast } from 'sonner'
import { useRefresh } from '@/tasks/queries'
import {
  conversationsApi,
  retryConversation,
  retryDelay,
  type Conversation,
  type MessageTaskDraft,
  type SourcesPage,
} from './conversationsApi'

/** Every conversation query lives under this key: a lock or a forgotten token removes them all (O6). */
export const conversationsKey = ['conversations'] as const

/** Before the first read of the sources: the server's default pass (60 s). */
export const DEFAULT_POLL_MS = 60_000

/** The server's pass period, bounded to 10–300 s: there is nothing new to read any faster (O1). */
export function pollMs(sources: SourcesPage | undefined): number {
  const seconds = sources?.poll_seconds
  if (typeof seconds !== 'number' || !Number.isFinite(seconds)) return DEFAULT_POLL_MS
  return Math.min(300, Math.max(10, seconds)) * 1000
}

// Local server: always try. Bodies are not kept past a minute once unused (`no-store` on the server).
export const common = { networkMode: 'always', gcTime: 60_000, retry: retryConversation, retryDelay } as const

export function useSources(enabled: boolean) {
  return useQuery({
    queryKey: [...conversationsKey, 'sources'],
    queryFn: ({ signal }) => conversationsApi.sources(signal),
    refetchInterval: (query) => pollMs(query.state.data),
    enabled,
    ...common,
  })
}

export type ListFilters = { source: string; workspace: string }

/**
 * Newest first, one page per cursor, deduplicated by id: a conversation that moves to the top
 * between two pages never comes twice. A refresh reads the loaded pages again from their own
 * cursors, so the list does not shrink.
 */
export function useConversationList(filters: ListFilters, enabled: boolean, interval: number) {
  return useInfiniteQuery({
    queryKey: [...conversationsKey, 'list', filters.source, filters.workspace],
    queryFn: ({ pageParam, signal }) =>
      conversationsApi.list({ source: filters.source, workspace: filters.workspace, before: pageParam }, signal),
    initialPageParam: null as string | null,
    getNextPageParam: (last) => last.next_cursor,
    refetchInterval: interval,
    enabled,
    select: (data) => {
      const seen = new Set<string>()
      const rows: Conversation[] = []
      for (const page of data.pages)
        for (const row of page.conversations)
          if (!seen.has(row.id)) {
            seen.add(row.id)
            rows.push(row)
          }
      return rows
    },
    ...common,
  })
}

export type Submitted = { q: string; source: string }

export const searchKey = (q: string, source: string) => [...conversationsKey, 'search', q, source]

/** Runs only when Loïc submits; never again by itself (O7): no interval, no focus refetch. */
export function useSearch(submitted: Submitted | null, enabled: boolean) {
  return useQuery({
    queryKey: searchKey(submitted?.q ?? '', submitted?.source ?? ''),
    queryFn: ({ signal }) => conversationsApi.search(submitted!.q, submitted!.source || null, signal),
    enabled: enabled && submitted !== null,
    staleTime: Infinity,
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
    ...common,
  })
}

/** Where a message sits (the « Née de » link, PR 7 T16); under `conversationsKey`, so a lock removes it. */
export function useMessagePlace(msg: string, enabled: boolean) {
  return useQuery({
    queryKey: [...conversationsKey, 'place', msg],
    queryFn: ({ signal }) => conversationsApi.locate(msg, signal),
    enabled,
    refetchOnWindowFocus: false,
    ...common,
    // Read once per visit: a place kept in the cache would outlive the message's purge.
    gcTime: 0,
  })
}

/** What the owner of the drafts hears of a send; called even when no dialog is shown any more. */
export type SendCallbacks = {
  onCreated: (msg: string) => void
  onFailed: (msg: string, error: unknown) => void
}

/** The sends of tasks born from messages, in the mutation cache: it outlives the views. */
export const createTaskKey = ['conversations', 'create-task']

/**
 * A task born from a message (PR 7 T7): never retried, by TanStack or by itself — the server is
 * not idempotent, and a lost answer may hide a created task. The callbacks are the hook's own
 * (not `mutate`'s, which TanStack drops once the caller unmounts): they always run.
 */
export function useCreateTaskFromMessage(callbacks: SendCallbacks) {
  const refresh = useRefresh()
  return useMutation({
    mutationKey: createTaskKey,
    mutationFn: ({ msg, draft }: { msg: string; draft: MessageTaskDraft }) => conversationsApi.createTask(msg, draft),
    onSuccess: (task, { msg }) => {
      toast.success(`Tâche créée : ${task.title}`, {
        action: { label: 'Ouvrir', onClick: () => { window.location.hash = `#/travail/${task.id}` } },
      })
      callbacks.onCreated(msg)
    },
    onError: (error, { msg }) => callbacks.onFailed(msg, error),
    onSettled: () => refresh(),
    retry: false,
    networkMode: 'always',
  })
}
