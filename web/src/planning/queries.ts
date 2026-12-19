import { useQuery } from '@tanstack/react-query'
import { REFRESH_MS } from '@/freshness'
import { planningApi } from './planningApi'

/** Every Planning read lives under this prefix: one invalidation refreshes every window. */
export const planningKey = ['planning'] as const

/**
 * The window `from` (`null`: the server's Paris today) and `days`. A window not read yet has no data:
 * the view never shows the days of another window under the new selection.
 */
export function usePlanning(from: string | null, days: number) {
  return useQuery({
    queryKey: [...planningKey, from ?? 'today', days],
    queryFn: ({ signal }) => planningApi.get(from, days, signal),
    refetchInterval: REFRESH_MS.planning,
    // Local server: always try. `no-store` on the server: a window left is not kept past a minute.
    networkMode: 'always',
    gcTime: 60_000,
  })
}
