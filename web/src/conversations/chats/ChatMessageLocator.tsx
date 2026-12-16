import { useEffect } from 'react'
import { Button } from '@/ui'
import { explain, isGone } from '../conversationsApi'
import { chatHash, conversationHash, parseConversationsHash } from '../route'
import { useChatMessagePlace } from './chatQueries'

type Props = { msg: string; enabled: boolean }

/**
 * `#/conversations/nx-chatmsg-N` (the « Née de » link of a task born in the native chat, spec lot 2
 * §7.4): asks where the message sits, then replaces the hash, without one more history entry, by
 * its discussion. A deleted discussion leaves the reference alone.
 */
export function ChatMessageLocator({ msg, enabled }: Props) {
  const place = useChatMessagePlace(msg, enabled)
  const thread = place.data?.thread
  useEffect(() => {
    // The hash may have moved before `hashchange` unmounts this: the newer choice stays.
    if (thread && parseConversationsHash(window.location.hash).chatMessage === msg) window.location.replace(chatHash(thread))
  }, [msg, thread])

  if (!enabled) return null
  if (place.isError && isGone(place.error)) {
    return (
      <div className="grid content-start gap-2 p-5">
        <h2 className="font-orbital-display text-lg font-semibold">Discussion supprimée</h2>
        <p className="text-sm">La discussion de ce message a été supprimée : il ne reste que cette référence.</p>
        <p className="font-data text-xs break-all text-muted">{msg}</p>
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
