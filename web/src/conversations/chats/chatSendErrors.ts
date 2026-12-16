// What a refused send says (spec lot 2 §7.1, §9): fixed French sentences by code; the server's own
// message is never copied (ADR-006), and the text typed stays in the box whatever happens.

import { ApiError } from '@/api'
import { explain } from '../conversationsApi'
import { composerLock } from './chatStates'

export const fixed: Record<string, string> = {
  chat_capacity: 'Helios traite déjà quatre discussions ; réessayez dans un instant.',
  reply_pending: 'Helios n’a pas encore répondu au message précédent.',
  channel_disabled: 'Le canal du chat est éteint : rien n’a été envoyé.',
  profile_changed: 'Le profil Hermes a changé depuis le début de cette discussion : ouvre une nouvelle discussion.',
  text_too_long: 'Le texte dépasse 8 000 caractères, masquage compris : rien n’a été envoyé.',
  text_empty: 'Le message est vide : rien n’a été envoyé.',
  text_invalid: 'Le texte contient un caractère de contrôle non admis : rien n’a été envoyé.',
  client_key_reused: 'Cet envoi a déjà servi pour un autre texte : renvoie le message.',
  secret_in_client_key: 'Cet envoi a été refusé : renvoie le message.',
}

export const wait = (seconds: number | null): string =>
  seconds === null ? 'réessayez plus tard' : seconds < 60 ? `réessayez dans ${Math.max(1, seconds)} s` : `réessayez dans ${Math.ceil(seconds / 60)} min`

export function sendRefusal(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.code === 'chat_rate_limited') return `Trente envois par heure au plus ; ${wait(error.retryAfter)}.`
    if (error.code === 'turn_unsettled') return composerLock('unknown')!.text
    if (Object.hasOwn(fixed, error.code)) return fixed[error.code]
  }
  return explain(error)
}

/** The refusals after which what the screen shows of the thread may have changed. */
export const REFRESH_AFTER = new Set(['reply_pending', 'turn_unsettled', 'chat_capacity', 'channel_disabled'])
