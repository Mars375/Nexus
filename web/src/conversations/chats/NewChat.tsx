import { useEffect, useId, useRef } from 'react'
import { Button } from '@/ui'
import { explain } from '../conversationsApi'
import { chatHash } from '../route'
import { useCreateChat } from './chatQueries'
import { channelStatus } from './chatStates'
import type { ChatChannel } from './chatsApi'

/** « Nouvelle discussion avec Helios »: disabled, with its reason on screen, while the channel cannot carry one. */
export function NewChat({ channel, failed = false }: { channel: ChatChannel | undefined; failed?: boolean }) {
  const status = channelStatus(channel, failed)
  const create = useCreateChat()
  const why = useId()
  // One request per click run: `isPending` lags a render behind a second click of the same tick.
  const busy = useRef(false)
  // A creation that lands after the screen was left (mode switch, lock) must not move the URL.
  const mounted = useRef(false)
  useEffect(() => {
    mounted.current = true
    return () => { mounted.current = false }
  }, [])

  async function start() {
    if (busy.current) return
    busy.current = true
    try {
      const made = await create.mutateAsync()
      if (mounted.current) window.location.hash = chatHash(made.id)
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
