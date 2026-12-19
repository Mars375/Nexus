import { useQueries, useQuery } from '@tanstack/react-query'
import { REFRESH_MS } from '@/freshness'
import { inboxApi } from './inboxApi'

/** Every Inbox read lives under this prefix: one invalidation refreshes the list, the counter and the held rows. */
export const inboxKey = ['inbox'] as const

// Local server: always try the request, never a paused "offline" state.
const local = { networkMode: 'always' } as const

export function useInbox() {
  return useQuery({
    queryKey: [...inboxKey, 'page'],
    queryFn: ({ signal }) => inboxApi.get(undefined, signal),
    refetchInterval: REFRESH_MS.inbox,
    ...local,
  })
}

/** The navigation counter: `?limit=1` and `total`, so the whole list is not read on every view (plan A1a, A6). */
export function useInboxCount() {
  return useQuery({
    queryKey: [...inboxKey, 'count'],
    queryFn: ({ signal }) => inboxApi.get(1, signal),
    refetchInterval: REFRESH_MS.inbox,
    ...local,
  })
}

/** The real state of asks that left the list while a card still needs them (a draft, a failed send). */
export function useHeldApprovals(refs: readonly string[]) {
  return useQueries({
    queries: refs.map((ref) => ({
      queryKey: [...inboxKey, 'approval', ref],
      queryFn: ({ signal }: { signal: AbortSignal }) => inboxApi.approval(ref, signal),
      // Re-read like the list: a card whose state could not be read mends itself.
      refetchInterval: REFRESH_MS.inbox,
      ...local,
    })),
  })
}
