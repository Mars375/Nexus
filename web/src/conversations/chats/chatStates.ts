// French vocabulary of the native chat (spec lot 2 §9, ADR-009): what each state of an outgoing
// message reads, which gestures the server serves, why the composer is locked, and whether the
// channel lets a discussion begin. Pure: the unknown never shows as raw text in a sentence.

import type { Tone } from '../vocabulary'
import type { ChatChannel } from './chatsApi'

const UNKNOWN_STATE = "État non reconnu par cette version de l'interface"

/** The state of an outgoing message, in clear (§9). `unknown` reads by its code: `turn_lost` is « Tour perdu ». */
export function messageState(state: string, code: string | null): { label: string; tone: Tone } {
  switch (state) {
    case 'queued':
      return { label: 'En file', tone: 'muted' }
    case 'submitting':
      return { label: 'Envoyé à Helios', tone: 'muted' }
    case 'admitted':
      return { label: 'Helios répond…', tone: 'muted' }
    case 'answered':
      return { label: 'Répondu', tone: 'ok' }
    case 'failed':
      return { label: 'Non envoyé : passerelle arrêtée', tone: 'danger' }
    case 'failed_after_submit':
      return { label: "Helios n'a pas pu répondre", tone: 'danger' }
    case 'unknown':
      return code === 'turn_lost' ? { label: 'Tour perdu', tone: 'attention' } : { label: 'Issue inconnue', tone: 'attention' }
    case 'cancelled':
      return { label: 'Arrêté', tone: 'muted' }
    case 'lost':
      return { label: 'Tour clos', tone: 'muted' }
    case 'abandoned':
      return { label: 'Abandonné', tone: 'muted' }
    default:
      return { label: UNKNOWN_STATE, tone: 'unknown' }
  }
}

/** The five gestures, in the order the server lists them (`states.ACTIONS`). */
const GESTURES: ReadonlyArray<{ action: string; label: string }> = [
  { action: 'retry', label: 'Réessayer' },
  { action: 'readback', label: 'Relire' },
  { action: 'stop', label: 'Arrêter' },
  { action: 'resolve_lost', label: 'Clore' },
  { action: 'abandon', label: 'Abandonner' },
]

/** The buttons for the gestures the server serves: its list decides, a gesture of a newer server is dropped. */
export function gestureButtons(actions: readonly string[]): Array<{ action: string; label: string }> {
  return GESTURES.filter((g) => actions.includes(g.action)).map((g) => ({ ...g }))
}

export type ComposerLock = { kind: 'reply_pending' | 'turn_unsettled'; text: string }

/** Why the composer is disabled for the state of the latest outgoing message, or null when it is free. */
export function composerLock(state: string | null): ComposerLock | null {
  if (state === 'queued' || state === 'submitting' || state === 'admitted') {
    return { kind: 'reply_pending', text: 'Helios n’a pas encore répondu au message précédent.' }
  }
  if (state === 'unknown') {
    return {
      kind: 'turn_unsettled',
      text: 'Le tour précédent a une issue inconnue : relis-le, arrête-le ou abandonne-le avant d’écrire.',
    }
  }
  return null
}

const BIN_MISSING = 'Le binaire Hermes est introuvable : règle NEXUS_HERMES_BIN puis redémarre le serveur.'

const CODE_REASON: Record<string, string> = {
  channel_off: 'Le canal du chat est éteint : règle NEXUS_CHAT_HERMES_GATEWAY=1 puis redémarre le serveur.',
  hermes_bin_missing: BIN_MISSING,
  gateway_down: 'La passerelle de Helios ne répond pas.',
  gateway_timeout: 'La vérification de la passerelle de Helios a pris trop longtemps.',
  gateway_draining: "La passerelle de Helios s'arrête : réessaie dans un instant.",
  gateway_inaccessible: "La passerelle de Helios n'est pas accessible.",
  gateway_profile: 'Le profil Hermes configuré ne correspond pas à la passerelle.',
  gateway_not_local: "La passerelle de Helios n'est pas locale : Nexus refuse de lui parler.",
  gateway_protocol: 'La passerelle de Helios a répondu de façon inattendue.',
  gateway_session_id: 'La passerelle de Helios a répondu de façon inattendue.',
  gateway_transcript: 'La passerelle de Helios a répondu de façon inattendue.',
  gateway_outdated: 'La version de la passerelle de Helios est trop ancienne.',
  gateway_incompatible: 'La passerelle de Helios est incompatible avec cette version de Nexus.',
}

/** Why the gateway cannot carry a request, from its fixed code; null for a code of a newer server. */
export const gatewayReason = (code: string): string | null => (Object.hasOwn(CODE_REASON, code) ? CODE_REASON[code] : null)

const STATE_REASON: Record<string, string> = {
  disabled: 'Le canal du chat est éteint.',
  unavailable: 'Le canal de Helios est indisponible.',
  outdated: CODE_REASON.gateway_outdated,
  incompatible: CODE_REASON.gateway_incompatible,
}

const STATE_LABEL: Record<string, { label: string; tone: Tone }> = {
  ok: { label: 'prêt', tone: 'ok' },
  pending: { label: 'première vérification en cours', tone: 'muted' },
  disabled: { label: 'éteint', tone: 'muted' },
  unavailable: { label: 'indisponible', tone: 'danger' },
  outdated: { label: 'version trop ancienne', tone: 'attention' },
  incompatible: { label: 'incompatible', tone: 'danger' },
}

export type ChannelStatus = { label: string; tone: Tone; canCreate: boolean; reason: string | null; stale: boolean }

/** What the channel allows: only `ok` and `pending` let a discussion begin; any other state says why, in words. */
export function channelStatus(channel: ChatChannel | undefined, failed = false): ChannelStatus {
  if (!channel) {
    return failed
      ? { label: 'Canal de Helios : lecture impossible', tone: 'danger', canCreate: false, stale: false, reason: "L'état du canal de Helios n'a pas pu être lu." }
      : { label: 'Canal de Helios : non lu', tone: 'muted', canCreate: false, stale: false, reason: "L'état du canal de Helios n'est pas encore lu." }
  }
  const known = Object.hasOwn(STATE_LABEL, channel.state)
  const shown = known ? STATE_LABEL[channel.state] : { label: 'état non reconnu', tone: 'unknown' as Tone }
  // The last good state is kept on a failed refresh, but a creation is not allowed on what cannot be confirmed fresh.
  const open = channel.state === 'ok' || channel.state === 'pending'
  const canCreate = open && !failed
  const reason = canCreate
    ? null
    : open
      ? 'État du canal non relu : la dernière lecture a échoué.'
    : (channel.code !== null && Object.hasOwn(CODE_REASON, channel.code) ? CODE_REASON[channel.code] : null) ??
      (Object.hasOwn(STATE_REASON, channel.state) ? STATE_REASON[channel.state] : "État du canal non reconnu par cette version de l'interface.")
  return { label: `Canal de Helios : ${shown.label}`, tone: shown.tone, canCreate, reason, stale: failed }
}
