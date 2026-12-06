// French labels of the Conversations view (ADR-009). A value the server may send later gets a
// fallback label, never its raw text in a sentence.

import type { SourceInfo } from './conversationsApi'

export const SOURCE_LABEL: Record<string, string> = {
  'claude-code': 'Claude Code',
  codex: 'Codex',
  hermes: 'Hermes',
}

export const sourceLabel = (source: string): string =>
  Object.hasOwn(SOURCE_LABEL, source) ? SOURCE_LABEL[source] : 'source non reconnue'

const AUTHOR_LABEL: Record<string, string> = {
  loic: 'Loïc',
  claude: 'Claude',
  codex: 'Codex',
  helios: 'Helios',
  hermes: 'Hermes',
  // C4: only a source that proves it says « Loïc ».
  unknown: 'auteur non vérifié',
}

export const authorLabel = (author: string): string =>
  Object.hasOwn(AUTHOR_LABEL, author) ? AUTHOR_LABEL[author] : 'auteur non reconnu'

export const roleLabel = (role: string): string =>
  role === 'user' ? 'message' : role === 'assistant' ? 'réponse' : 'rôle non reconnu'

export type Tone = 'muted' | 'ok' | 'attention' | 'danger' | 'unknown'

export const TONE_CLASS: Record<Tone, string> = {
  muted: 'text-muted',
  ok: 'text-ok',
  attention: 'text-attention',
  danger: 'text-danger',
  unknown: 'text-unknown',
}

export function stateLabel(state: string, pollSeconds: number): { label: string; tone: Tone } {
  switch (state) {
    case 'disabled':
      return { label: 'Désactivée', tone: 'muted' }
    case 'pending':
      return { label: `Première lecture dans moins de ${pollSeconds} s`, tone: 'muted' }
    case 'ok':
      return { label: 'À jour', tone: 'ok' }
    case 'partial':
      return { label: 'Lecture partielle : la suite au prochain passage', tone: 'attention' }
    case 'degraded':
      return { label: 'Dégradée : beaucoup de lignes rejetées', tone: 'attention' }
    case 'unavailable':
      return { label: 'Indisponible', tone: 'danger' }
    case 'interrupted':
      return { label: 'Passe interrompue', tone: 'attention' }
    case 'incompatible':
      return { label: 'Format incompatible', tone: 'danger' }
    default:
      return { label: "État non reconnu par cette version de l'interface", tone: 'unknown' }
  }
}

export const DISABLED_HELP =
  'Aucun réglage : règle NEXUS_CONV_CLAUDE_ROOT (ou NEXUS_CONV_CODEX_ROOT, NEXUS_CONV_HERMES_DB) puis redémarre le serveur.'

export const goneText = (retentionDays: number): string =>
  "Cette conversation n'est plus dans l'index : session supprimée à la source, plus vieille que " +
  `${retentionDays} jours, ou source désactivée.`

/** Last segment of a working directory, Windows or POSIX. */
export const folderName = (path: string): string => path.split(/[\\/]+/).filter(Boolean).at(-1) ?? path

/** A source `ok` whose last pass is older than 3 periods is late (O10). */
export function isLate(source: SourceInfo, pollSeconds: number, now: number): boolean {
  if (source.state !== 'ok' || !source.last_pass_at) return false
  const last = Date.parse(source.last_pass_at)
  return !Number.isNaN(last) && now - last > 3 * pollSeconds * 1000
}

/** French takes the singular below 2: « 0 message », « 1 message », « 2 messages ». */
export const plural = (n: number, one: string, many: string): string => `${n} ${n < 2 ? one : many}`
