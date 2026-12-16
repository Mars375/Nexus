import { expect, test } from 'vitest'
import type { ChatChannel } from './chatsApi'
import { channelStatus, composerLock, gestureButtons, messageState } from './chatStates'

test.each([
  ['queued', null, 'En file'],
  ['submitting', null, 'Envoyé à Helios'],
  ['admitted', null, 'Helios répond…'],
  ['answered', null, 'Répondu'],
  ['failed', 'gateway_down', 'Non envoyé : passerelle arrêtée'],
  ['failed_after_submit', null, "Helios n'a pas pu répondre"],
  ['unknown', 'reply_timeout', 'Issue inconnue'],
  ['unknown', 'foreign_rows', 'Issue inconnue'],
  ['unknown', 'submit_lost', 'Issue inconnue'],
  ['unknown', 'turn_lost', 'Tour perdu'],
  ['cancelled', null, 'Arrêté'],
  ['lost', null, 'Tour clos'],
  ['abandoned', null, 'Abandonné'],
  ['nouvel-etat', null, "État non reconnu par cette version de l'interface"],
])('state %s (%s) reads « %s »', (state, code, label) => {
  expect(messageState(state, code).label).toBe(label)
})

test('a failed send says why in words, never with the raw code', () => {
  expect(messageState('failed', 'gateway_timeout').label).toBe('Non envoyé : passerelle arrêtée')
  expect(messageState('failed', 'code-inconnu').label).not.toContain('code-inconnu')
})

test('the gestures the server serves keep their fixed order and French labels; an unknown one is dropped', () => {
  expect(gestureButtons(['abandon', 'stop', 'readback'])).toEqual([
    { action: 'readback', label: 'Relire' },
    { action: 'stop', label: 'Arrêter' },
    { action: 'abandon', label: 'Abandonner' },
  ])
  expect(gestureButtons(['abandon', 'resolve_lost']).map((g) => g.label)).toEqual(['Clore', 'Abandonner'])
  expect(gestureButtons(['retry']).map((g) => g.label)).toEqual(['Réessayer'])
  expect(gestureButtons(['teleport', 'retry', 'retry'])).toEqual([{ action: 'retry', label: 'Réessayer' }])
  expect(gestureButtons([])).toEqual([])
})

test('the composer is locked while a message waits for its reply, or its turn is unsettled', () => {
  for (const state of ['queued', 'submitting', 'admitted']) {
    expect(composerLock(state)).toEqual({ kind: 'reply_pending', text: 'Helios n’a pas encore répondu au message précédent.' })
  }
  expect(composerLock('unknown')).toEqual({
    kind: 'turn_unsettled',
    text: 'Le tour précédent a une issue inconnue : relis-le, arrête-le ou abandonne-le avant d’écrire.',
  })
  for (const state of ['answered', 'failed', 'failed_after_submit', 'cancelled', 'lost', 'abandoned', 'received']) {
    expect(composerLock(state)).toBeNull()
  }
  expect(composerLock(null)).toBeNull()
})

const channel = (over: Partial<ChatChannel>): ChatChannel => ({
  channel: 'hermes-gateway', agents: ['helios'], enabled: true, state: 'ok', code: null, last_check_at: null,
  source: 'hermes-gateway', measured_at: '2026-12-16T10:00:00+00:00', ...over,
})

test('a channel in order or still checking lets a discussion start', () => {
  expect(channelStatus(channel({}))).toMatchObject({ label: 'Canal de Helios : prêt', canCreate: true, reason: null })
  expect(channelStatus(channel({ state: 'pending' }))).toMatchObject({ canCreate: true, reason: null })
})

test.each([
  [{ enabled: false, state: 'disabled', code: 'channel_off' }, /éteint.*NEXUS_CHAT_HERMES_GATEWAY/],
  [{ enabled: false, state: 'disabled', code: 'hermes_bin_missing' }, /binaire.*NEXUS_HERMES_BIN/],
  [{ state: 'unavailable', code: 'gateway_down' }, /ne répond pas/],
  [{ state: 'unavailable', code: 'gateway_timeout' }, /trop long/],
  [{ state: 'unavailable', code: 'hermes_bin_missing' }, /binaire.*NEXUS_HERMES_BIN/],
  [{ state: 'unavailable', code: 'code-inconnu' }, /indisponible/],
  [{ state: 'outdated', code: 'gateway_outdated' }, /trop ancienne/],
  [{ state: 'incompatible', code: 'gateway_incompatible' }, /incompatible/],
  [{ state: 'etat-futur', code: null }, /non reconnu/],
])('a channel %j refuses a new discussion and says why', (over, reason) => {
  const status = channelStatus(channel(over as Partial<ChatChannel>))
  expect(status.canCreate).toBe(false)
  expect(status.reason).toMatch(reason)
  expect(status.reason).not.toMatch(/code-inconnu|gateway_down|gateway_timeout/)
})

test('a channel not read yet refuses too, and says it is being read', () => {
  expect(channelStatus(undefined)).toMatchObject({ canCreate: false, reason: "L'état du canal de Helios n'est pas encore lu." })
})

test('a failed read of the channel: no data says it could not be read; kept data is stale and refuses a creation', () => {
  expect(channelStatus(undefined, true)).toMatchObject({
    label: 'Canal de Helios : lecture impossible', canCreate: false, stale: false,
    reason: "L'état du canal de Helios n'a pas pu être lu.",
  })
  expect(channelStatus(channel({}), true)).toMatchObject({
    label: 'Canal de Helios : prêt', canCreate: false, stale: true, reason: 'État du canal non relu : la dernière lecture a échoué.',
  })
  // A refusal the server already explained keeps its own reason.
  expect(channelStatus(channel({ state: 'outdated', code: 'gateway_outdated' }), true).reason).toMatch(/trop ancienne/)
  expect(channelStatus(channel({}), false).stale).toBe(false)
})
