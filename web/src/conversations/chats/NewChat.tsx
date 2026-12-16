import { useId, useRef } from 'react'
import { Button } from '@/ui'
import { explain } from '../conversationsApi'
import { chatHash } from '../route'
import { useCreateChat } from './chatQueries'
import { channelStatus } from './chatStates'
import type { ChatChannel } from './chatsApi'

/** « Nouvelle discussion avec Helios »: disabled, with its reason on screen, while the channel cannot carry one. */
export function NewChat({ channel }: { channel: ChatChannel | undefined }) {
  const status = channelStatus(channel)
  const create = useCreateChat()
  const why = useId()
  // One request per click run: `isPending` lags a render behind a second click of the same tick.
  const busy = useRef(false)

  async function start() {
    if (busy.current) return
    busy.current = true
    try {
      const made = await create.mutateAsync()
      window.location.hash = chatHash(made.id)
    } catch {
      // Shown below from the mutation's error.
    } finally {
      busy.current = false
    }
  }

  return (
    <div className="grid gap-1">
      <Button
        variant="primary"
        disabled={!status.canCreate || create.isPending}
        aria-describedby={status.reason ? why : undefined}
        onClick={() => void start()}
      >
        Nouvelle discussion avec Helios
      </Button>
      {status.reason && <p id={why} data-testid="new-chat-reason" className="text-2xs text-muted">{status.reason}</p>}
      {create.isError && <p role="alert" className="text-2xs text-danger">{explain(create.error)}</p>}
    </div>
  )
}
