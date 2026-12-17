import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { common, conversationsKey } from '../queries'
import { chatsApi, GATEWAY, type ChatThread } from './chatsApi'

/** Under `conversationsKey`: a lock or a forgotten token removes every chat body with the rest (O6). */
export const chatsKey = [...conversationsKey, 'chats'] as const

/** The server checks the channel at most once a minute: reading faster only repeats its last answer. */
export const CHANNEL_POLL_MS = 60_000

/**
 * Newest first, one page per cursor, deduplicated by id: a chat that moves to the top between
 * two pages never comes twice. A refresh reads the loaded pages again in order, each from the
 * cursor the refreshed page before it gives (TanStack's refetch), so the pages stay contiguous.
 * The tab in the background does not poll (TanStack's default).
 */
export function useChatList(enabled: boolean, interval: number) {
  return useInfiniteQuery({
    queryKey: [...chatsKey, 'list'],
    queryFn: ({ pageParam, signal }) => chatsApi.list(pageParam, signal),
    initialPageParam: null as string | null,
    getNextPageParam: (last) => last.next_cursor,
    refetchInterval: interval,
    enabled,
    select: (data) => {
      const seen = new Set<string>()
      const rows: ChatThread[] = []
      for (const page of data.pages)
        for (const row of page.chats)
          if (!seen.has(row.id)) {
            seen.add(row.id)
            rows.push(row)
          }
      return rows
    },
    ...common,
  })
}

/** The `hermes-gateway` channel (the only one of this lot); undefined until read, or if absent. */
export function useChatChannel(enabled: boolean) {
  return useQuery({
    queryKey: [...chatsKey, 'channel'],
    queryFn: ({ signal }) => chatsApi.channels(signal),
    select: (page) => page.channels.find((c) => c.channel === GATEWAY),
    refetchInterval: CHANNEL_POLL_MS,
    enabled,
    ...common,
  })
}

export const chatSearchKey = (q: string) => [...chatsKey, 'search', q]

/** Beside the sessions search and like it (O7): on submit only, never again by itself. */
export function useChatSearch(q: string | null, enabled: boolean) {
  return useQuery({
    queryKey: chatSearchKey(q ?? ''),
    queryFn: ({ signal }) => chatsApi.search(q!, signal),
    enabled: enabled && q !== null,
    staleTime: Infinity,
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
    ...common,
  })
}

/** Where a native message sits (« Née de »); read once per visit, never kept. */
export function useChatMessagePlace(msg: string, enabled: boolean) {
  return useQuery({
    queryKey: [...chatsKey, 'place', msg],
    queryFn: ({ signal }) => chatsApi.place(msg, signal),
    enabled,
    refetchOnWindowFocus: false,
    ...common,
    gcTime: 0,
  })
}

/**
 * A new empty discussion. Never retried, by TanStack or by itself: the server is not idempotent,
 * and a lost answer may hide a created discussion (the list shows it on its next read).
 */
export function useCreateChat() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: () => chatsApi.create(),
    // Not awaited: the caller opens the new chat on the 201, whatever the list read that follows does.
    onSettled: () => { void client.invalidateQueries({ queryKey: [...chatsKey, 'list'] }) },
    retry: false,
    networkMode: 'always',
  })
}
