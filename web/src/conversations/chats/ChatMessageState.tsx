import clsx from 'clsx'
import { TONE_CLASS } from '../vocabulary'
import { messageState } from './chatStates'

/** The state of one of Loïc's messages, in clear, under the message (spec §9). The gesture buttons come with 5c. */
export function ChatMessageState({ state, code }: { state: string; code: string | null }) {
  const { label, tone } = messageState(state, code)
  return <span className={clsx('text-2xs font-medium', TONE_CLASS[tone])}>{label}</span>
}
