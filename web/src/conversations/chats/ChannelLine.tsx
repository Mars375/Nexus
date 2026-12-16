import clsx from 'clsx'
import { TONE_CLASS } from '../vocabulary'
import { channelStatus } from './chatStates'
import type { ChatChannel } from './chatsApi'

/** The state of the chat channel; shown beside the sources (spec §9), with the reason when it is not ready. */
export function ChannelLine({ channel, withReason = true }: { channel: ChatChannel | undefined; withReason?: boolean }) {
  const status = channelStatus(channel)
  return (
    <p aria-label="Canal du chat" className="text-2xs">
      <span className={clsx('font-medium', TONE_CLASS[status.tone])}>{status.label}</span>
      {withReason && status.reason && channel && <span className="block text-muted">{status.reason}</span>}
    </p>
  )
}
