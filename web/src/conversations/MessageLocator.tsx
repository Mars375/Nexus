import { useEffect } from 'react'
import { Button } from '@/ui'
import { explain, isGone } from './conversationsApi'
import { useMessagePlace } from './queries'
import { conversationHash } from './route'
import { goneText } from './vocabulary'

type Props = { msg: string; enabled: boolean; retentionDays: number }

/**
 * `#/conversations/nx-msg-N` (PR 7 T16, the « Née de » link of a task): asks where the message
 * sits, then replaces the hash, without one more history entry, by its thread opened on it.
 */
export function MessageLocator({ msg, enabled, retentionDays }: Props) {
  const place = useMessagePlace(msg, enabled)
  const found = place.data
  useEffect(() => {
    if (!found) return
    window.location.replace(conversationHash(found.conversation, { after: found.thread_cursor, msg: found.message }))
  }, [found])

  if (!enabled) return null
  if (place.isError && isGone(place.error)) {
    return (
      <div className="grid content-start gap-2 p-5">
        <h2 className="font-orbital-display text-lg font-semibold">Message introuvable</h2>
        <p className="text-sm">{goneText(retentionDays)}</p>
        <a href={conversationHash(null)} className="text-sm text-accent underline">Retour à la liste</a>
      </div>
    )
  }
  if (place.isError) {
    return (
      <div role="status" className="grid content-start gap-2 p-5 text-sm">
        <p className="text-danger">Impossible de retrouver le message : {explain(place.error)}</p>
        <Button className="justify-self-start" onClick={() => void place.refetch()}>Réessayer</Button>
      </div>
    )
  }
  return <p role="status" className="p-5 text-sm text-muted">Recherche du message…</p>
}
