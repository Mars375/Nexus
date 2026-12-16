// What a refused gesture or deletion says (spec lot 2 §7.2): fixed French sentences by code, the
// server's own message is never copied (ADR-006).

import { ApiError } from '@/api'
import { gatewayReason } from './chatStates'
import { fixed as sendFixed, wait } from './chatSendErrors'

const COMMON: Record<string, string> = {
  index_busy: 'La base est occupée : réessaie dans un instant.',
  channel_disabled: 'Le canal du chat est éteint : le geste n’a pas été fait.',
}

const GESTURE: Record<string, string> = {
  ...COMMON,
  wrong_state: 'Ce geste n’est plus permis dans l’état actuel du message.',
  gesture_pending: 'Un geste est déjà en cours sur ce message : réessaie dans un instant.',
  chat_capacity: sendFixed.chat_capacity,
  turn_not_started: 'Le tour n’a pas encore commencé chez Helios : réessaie dans un instant.',
  turn_not_lost: 'Helios traite encore ce tour : il n’est plus perdu.',
  retry_superseded: 'Un message plus récent a été envoyé : écris celui-ci de nouveau.',
  profile_changed: sendFixed.profile_changed,
  reply_pending: 'Helios n’a pas encore répondu à un autre message.',
  turn_unsettled: 'Un autre tour a une issue inconnue : règle-le d’abord.',
  chat_stopping: 'Nexus s’arrête : le geste n’a pas été fait.',
  gateway_refused: 'La passerelle de Helios a refusé. Le geste n’a pas été fait.',
  index_error: 'La base des discussions est illisible : le geste n’a pas été fait.',
}

export function gestureRefusal(error: unknown): string {
  if (!(error instanceof ApiError)) return 'Aucune réponse de Nexus : le geste a peut-être été fait.'
  if (error.code === 'chat_rate_limited') return `Trente envois par heure au plus ; ${wait(error.retryAfter)}.`
  if (Object.hasOwn(GESTURE, error.code)) return GESTURE[error.code]
  const reason = gatewayReason(error.code)
  if (reason) return `${reason} Le geste n’a pas été fait.`
  return error.status === 404 ? 'Ce message n’existe plus.' : 'Le geste a été refusé.'
}

/** The refusals that say something about the channel: its state is read again at once. */
export const concernsChannel = (error: unknown): boolean =>
  error instanceof ApiError && (error.code === 'channel_disabled' || error.code === 'hermes_bin_missing' || error.code.startsWith('gateway_'))

const DELETION: Record<string, string> = {
  ...COMMON,
  reply_pending: 'Un message est en cours d’envoi ou attend sa réponse : supprime la discussion ensuite.',
}

export function deleteRefusal(error: unknown): string {
  if (!(error instanceof ApiError)) return 'Aucune réponse de Nexus : la discussion a peut-être été supprimée.'
  return Object.hasOwn(DELETION, error.code) ? DELETION[error.code] : 'La suppression a été refusée.'
}
