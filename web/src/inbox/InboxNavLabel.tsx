import { useInboxCount } from './queries'

/**
 * « Inbox » and the number of asks waiting, from `?limit=1` and `total`. Never 0 on a failure:
 * a read that failed or not yet answered, or a section that is not `ok`, shows « ? » (VIEWS §9). No number when
 * nothing waits, or when the server does not offer the section yet.
 */
export function InboxNavLabel({ label }: { label: string }) {
  const count = useInboxCount()
  const asks = count.data?.asks
  // Not read yet (first read under way) is unknown too: never « nothing waits » before the server said so.
  const unknown = count.isError || count.data === undefined || (asks !== undefined && asks.state !== 'ok')
  const total = !unknown && asks ? asks.total : 0
  if (!unknown && total === 0) return <>{label}</>
  const said = unknown ? 'nombre de demandes inconnu' : `${total} en attente`
  return (
    <span className="flex items-baseline justify-between gap-2">
      <span aria-hidden>{label}</span>
      <span className="sr-only">{label}, {said}</span>
      <span aria-hidden title={unknown ? (count.isError ? 'Nombre de demandes en attente inconnu : la lecture a échoué.' : 'Nombre de demandes en attente inconnu : lecture en cours ou section illisible.') : undefined}
        className="min-w-5 rounded-sm bg-attention-soft px-1 text-center font-data text-[11px] font-semibold text-attention">
        {unknown ? '?' : total}
      </span>
    </span>
  )
}
