import { render, screen, within } from '@testing-library/react'
import { expect, test } from 'vitest'
import type { SourceInfo, SourcesPage } from './conversationsApi'
import { chatChannel } from './chats/chatTestSupport'
import { SourcesPanel } from './SourcesPanel'
import { isLate } from './vocabulary'

const NOW = new Date().toISOString()
const source = (over: Partial<SourceInfo>): SourceInfo => ({
  source: 'claude-code', enabled: true, state: 'ok', code: null, message: null, last_pass_at: NOW, files_read: 2,
  messages_written: 10, bytes_read: 4096, lines_judged: 30, codes: {}, conversations: 12, messages: 300,
  measured_at: NOW, ...over,
})
const page = (sources: SourceInfo[], poll = 60): SourcesPage => ({
  sources, window_days: 31, retention_days: 31, poll_seconds: poll, measured_at: NOW,
})

test.each([
  ['disabled', 'Désactivée'],
  ['pending', 'Première lecture dans moins de 60 s'],
  ['ok', 'À jour'],
  ['partial', 'Lecture partielle : la suite au prochain passage'],
  ['degraded', 'Dégradée : beaucoup de lignes rejetées'],
  ['unavailable', 'Indisponible'],
  ['interrupted', 'Passe interrompue'],
  ['incompatible', 'Format incompatible'],
  ['nouvel-etat', "État non reconnu par cette version de l'interface"],
])('state %s reads « %s »', (state, label) => {
  render(<SourcesPanel page={page([source({ state, enabled: state !== 'disabled' })])} stale={false} />)
  const table = screen.getByRole('table')
  expect(within(table).getByText(label)).toBeInTheDocument()
})

test('a compact line per enabled source, Hermes disabled only in the detail', () => {
  render(
    <SourcesPanel
      page={page([
        source({}),
        source({ source: 'codex', conversations: 1 }),
        source({ source: 'hermes', enabled: false, state: 'disabled', conversations: 0 }),
      ])}
      stale={false}
    />,
  )
  const lines = screen.getAllByRole('listitem')
  expect(lines).toHaveLength(2)
  expect(lines[0]).toHaveTextContent('Claude Code · À jour · passe il y a 0 s · 12 conversations')
  expect(lines[1]).toHaveTextContent('Codex · À jour · passe il y a 0 s · 1 conversation')
  const hermes = screen.getByRole('row', { name: /Hermes/ })
  expect(hermes).toHaveTextContent('Désactivée')
  expect(hermes).toHaveTextContent('NEXUS_CONV_HERMES_DB')
})

test('every source disabled: the empty state says what to set', () => {
  render(<SourcesPanel page={page([source({ enabled: false, state: 'disabled', conversations: 0 })])} stale={false} />)
  expect(screen.getByText(/Aucune source de conversations n'est activée\. Aucun réglage : règle NEXUS_CONV_CLAUDE_ROOT/)).toBeInTheDocument()
})

test('codes stay raw under the technical detail, the settings are shown read-only', () => {
  render(<SourcesPanel page={page([source({ state: 'unavailable', code: 'root_missing', message: 'racine absente', codes: { bad_lines: 3 } })])} stale={false} />)
  expect(screen.getAllByText('racine absente').length).toBeGreaterThan(0)
  expect(screen.getByText('bad_lines')).toHaveProperty('tagName', 'CODE')
  expect(screen.getByText('fenêtre 31 j · rétention 31 j · lecture toutes les 60 s')).toBeInTheDocument()
})

test('a source late by more than three periods says so', () => {
  const old = new Date(Date.now() - 4 * 60_000).toISOString()
  expect(isLate(source({ last_pass_at: old }), 60, Date.now())).toBe(true)
  expect(isLate(source({ last_pass_at: old }), 120, Date.now())).toBe(false)
  expect(isLate(source({ last_pass_at: old, state: 'partial' }), 60, Date.now())).toBe(false)
  render(<SourcesPanel page={page([source({ last_pass_at: old })])} stale={false} />)
  expect(screen.getByRole('listitem')).toHaveTextContent('lecture en retard (dernière il y a 4 min)')
})

test('a failed refresh keeps the panel, marked stale', () => {
  render(<SourcesPanel page={page([source({})])} stale />)
  expect(screen.getByText(/État des sources non à jour/)).toBeInTheDocument()
  expect(screen.getByRole('listitem')).toHaveTextContent('À jour')
})

test('the chat channel line only shows when the channel is given', () => {
  const { rerender } = render(<SourcesPanel page={page([source({})])} stale={false} />)
  expect(screen.queryByLabelText('Canal du chat')).toBeNull()
  rerender(<SourcesPanel page={page([source({})])} stale={false} channel={chatChannel({ state: 'outdated', code: 'gateway_outdated' })} />)
  expect(screen.getByLabelText('Canal du chat')).toHaveTextContent('Canal de Helios')
  expect(screen.getByLabelText('Canal du chat')).toHaveTextContent('trop ancienne')
  // The list of sources keeps its own lines.
  expect(screen.getAllByRole('listitem')).toHaveLength(1)
})

test('the channel line is a status, and tells a failed read with or without a state kept', () => {
  const { rerender } = render(<SourcesPanel page={page([source({})])} stale={false} channelFailed />)
  expect(screen.getByRole('status', { name: 'Canal du chat' })).toHaveTextContent('lecture impossible')
  rerender(<SourcesPanel page={page([source({})])} stale={false} channel={chatChannel()} channelFailed />)
  expect(screen.getByRole('status', { name: 'Canal du chat' })).toHaveTextContent('Canal de Helios : prêt')
  expect(screen.getByRole('status', { name: 'Canal du chat' })).toHaveTextContent('non à jour')
})
