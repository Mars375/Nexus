import { useInboxCount } from './queries'

/**
 * « Inbox » and the number of asks waiting, from `?limit=1` and `total`. Never 0 on a failure:
 * a read that failed, or a section that is not `ok`, shows « ? » (VIEWS §9). No number when
 * nothing waits, or when the server does not offer the section yet.
 */
export function InboxNavLabel({ label }: { label: string }) {
  const count = useInboxCount()
  const asks = count.data?.asks
  const unknown = count.isError || (asks !== undefined && asks.state !== 'ok')
  const total = !unknown && asks ? asks.total : 0
  if (!unknown && total === 0) return <>{label}</>
  const said = unknown ? 'nombre de demandes inconnu' : `${total} en attente`
  return (
    <span aria-label={`${label}, ${said}`} className="flex items-baseline justify-between gap-2">
      {label}
      <span aria-hidden title={unknown ? 'Nombre de demandes en attente inconnu : la lecture a échoué.' : undefined}
        className="min-w-5 rounded-sm bg-attention-soft px-1 text-center font-data text-[11px] font-semibold text-attention">
        {unknown ? '?' : total}
      </span>
    </span>
  )
}
