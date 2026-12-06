import type { Task } from '@/api'
import { messageHash } from '@/conversations/route'

/**
 * « Née de » (ADR-025 D12): the stable reference of the message the task was born from, linked
 * to its thread while the message is indexed (`#/conversations/nx-msg-N`, resolved by the
 * Conversations view), else the reference alone.
 */
export function OriginLine({ task }: { task: Task }) {
  const ref = task.origin_message_ref
  if (!ref) return null
  return (
    <p className="border-b border-line px-5 py-2 text-xs">
      {task.origin_message ? (
        <a href={messageHash(task.origin_message)} className="underline decoration-line-strong underline-offset-2 hover:text-accent">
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
