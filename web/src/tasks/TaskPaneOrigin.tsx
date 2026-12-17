import type { Task } from '@/api'
import { isChatMessageRef, messageHash } from '@/conversations/route'

/**
 * « Née de » (ADR-025 D12): the stable reference of the message the task was born from, linked
 * to its thread while the message is indexed (`#/conversations/nx-msg-N`, resolved by the
 * Conversations view), else the reference alone. A native chat message (`nx-chatmsg-N`, never in
 * the index) is always linked: the view finds its discussion, or says it was deleted.
 */
export function OriginLine({ task }: { task: Task }) {
  const ref = task.origin_message_ref
  if (!ref) return null
  const target = isChatMessageRef(ref) ? ref : task.origin_message
  return (
    <p className="border-b border-line px-5 py-2 text-xs">
      {target ? (
        <a href={messageHash(target)} className="underline decoration-line-strong underline-offset-2 hover:text-accent">
          Née de <span className="font-data break-all">{ref}</span>
        </a>
      ) : (
        <span className="text-muted">
          Née de <span className="font-data break-all">{ref}</span> — message parti de l'index
        </span>
      )}
    </p>
  )
}
