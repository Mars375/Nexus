/*
 * Invented Claude Code and Codex sessions for the Conversations e2e (ADR-025, plan PR 5 §10). They
 * live in the throwaway data dir only: nothing is ever read from or written to `~/.claude` or
 * `~/.codex`, and no child process is started. Line shapes follow the server's own fixtures
 * (`server/tests/claude_sessions_support.py`, `server/tests/codex_sessions_support.py`); every value
 * is invented, every secret built at runtime. Timestamps are relative to now, so the sessions stay
 * inside the 31-day window whatever the date. Idempotent: the workers read the config again, and a
 * rewrite would undo the lines a spec appends.
 */
import { appendFileSync, existsSync, mkdirSync, realpathSync, utimesSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { dataDirPath } from './e2e-env'

export const SESSIONS = {
  titled: '11111111-1111-4111-8111-111111111111',
  other: '22222222-2222-4222-8222-222222222222',
  html: '33333333-3333-4333-8333-333333333333',
  long: '44444444-4444-4444-8444-444444444444',
  old: '55555555-5555-4555-8555-555555555555',
  codex: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa',
} as const

export const TITLES = {
  titled: 'Session titrée e2e',
  other: 'Session autre projet',
  html: 'Session piégée',
  long: 'Session longue',
  old: 'Session ancienne',
} as const

/** Unique words, never secret: what the spec searches and waits for. */
export const MARKERS = { search: 'zqmarqueur', secret: 'zqsecretmot', codex: 'zqcodexmot', long: 'zqlongmot' } as const

/** Built at runtime: the e2e asserts it never reaches the page. */
export const SECRET = 'ghp_' + 'A'.repeat(36)
export const HTML_BODY = '<img src=x onerror=alert(1)><b>gras</b>'
/** Letters only: a secret-like word could be masked and the overflow test would prove nothing. */
export const LONG_WORD = 'w'.repeat(20_000)
export const LONG_COUNT = 130

const EXAMPLE = { slug: '-F-Projet-Exemple', cwd: 'F:\\Projet\\Exemple', branch: 'master' }
const OTHER = { slug: '-F-Projet-Autre', cwd: 'F:\\Projet\\Autre', branch: 'feat/autre' }
const HOUR = 3_600_000
const DAY = 24 * HOUR

const stamp = (at: number) => new Date(at).toISOString()
let lineCount = 0
const lineId = () => `00000000-0000-4000-8000-${String(++lineCount).padStart(12, '0')}`

type Place = typeof EXAMPLE

/** A Claude `user` line written by Loïc (`origin.kind = human`) or an `assistant` reply. */
export function claudeLine(session: string, place: Place, role: 'user' | 'assistant', text: string, at: number, id = lineId()) {
  const base = {
    type: role, uuid: id, timestamp: stamp(at), sessionId: session, isSidechain: false,
    cwd: place.cwd, gitBranch: place.branch, version: '2.1.0',
  }
  const line = role === 'user'
    ? { ...base, origin: { kind: 'human' }, message: { role, content: text } }
    : { ...base, message: { role, model: 'claude-opus-5-5', content: [{ type: 'text', text }] } }
  return JSON.stringify(line) + '\n'
}

const title = (session: string, value: string) => JSON.stringify({ type: 'custom-title', customTitle: value, sessionId: session }) + '\n'

/**
 * A zstd frame made of raw (stored) blocks: valid zstd that the server's `zstandard` reader decodes,
 * written without `node:zlib`'s zstd (experimental in Node 22, the CI's version) nor any child process.
 */
export function zstdStored(data: Buffer): Buffer {
  const header = Buffer.alloc(9)
  header.writeUInt32LE(0xfd2fb528, 0) // magic number
  header[4] = 0xa0 // frame header: 4-byte content size, single segment (window = content size)
  header.writeUInt32LE(data.length, 5)
  const parts = [header]
  const blockMax = 128 * 1024
  let offset = 0
  do {
    const size = Math.min(blockMax, data.length - offset)
    const last = offset + size >= data.length ? 1 : 0
    const block = (size << 3) | last // block type 0: raw
    parts.push(Buffer.from([block & 0xff, (block >> 8) & 0xff, (block >> 16) & 0xff]), data.subarray(offset, offset + size))
    offset += size
  } while (offset < data.length)
  return Buffer.concat(parts)
}

function codexRollout(root: string, now: number): void {
  const at = now - DAY
  const day = new Date(at)
  const pad = (n: number) => String(n).padStart(2, '0')
  const [y, m, d] = [String(day.getUTCFullYear()), pad(day.getUTCMonth() + 1), pad(day.getUTCDate())]
  const dir = join(root, y, m, d)
  mkdirSync(dir, { recursive: true })
  const time = `${y}-${m}-${d}T${pad(day.getUTCHours())}-${pad(day.getUTCMinutes())}-${pad(day.getUTCSeconds())}`
  const path = join(dir, `rollout-${time}-${SESSIONS.codex}.jsonl.zst`)
  const lines = [
    { type: 'session_meta', ordinal: 0, timestamp: stamp(at), payload: { id: SESSIONS.codex, cwd: 'F:\\Projet\\Codex', timestamp: stamp(at) } },
    { type: 'response_item', ordinal: 1, timestamp: stamp(at + 1000), payload: { type: 'message', role: 'user', content: [{ type: 'input_text', text: `Question Codex ${MARKERS.codex}` }] } },
    { type: 'response_item', ordinal: 2, timestamp: stamp(at + 2000), payload: { type: 'message', role: 'assistant', content: [{ type: 'output_text', text: 'Réponse de Codex.' }] } },
  ]
  writeFileSync(path, zstdStored(Buffer.from(lines.map((l) => JSON.stringify(l) + '\n').join(''))))
  // Older than the 10-minute quiet period of the Codex reader (spec §6.3).
  const old = new Date(now - HOUR)
  utimesSync(path, old, old)
}

function claudeSessions(root: string, now: number): void {
  const write = (place: Place, session: string, text: string, mtime?: number) => {
    const dir = join(root, place.slug)
    mkdirSync(dir, { recursive: true })
    const path = join(dir, `${session}.jsonl`)
    writeFileSync(path, text)
    if (mtime !== undefined) utimesSync(path, new Date(mtime), new Date(mtime))
  }
  const t = now - 2 * HOUR
  write(EXAMPLE, SESSIONS.titled, title(SESSIONS.titled, TITLES.titled) +
    claudeLine(SESSIONS.titled, EXAMPLE, 'user', `Peux-tu relire le plan ${MARKERS.search} ?`, t) +
    claudeLine(SESSIONS.titled, EXAMPLE, 'assistant', 'Oui, le plan tient.', t + 1000))
  const o = now - 3 * DAY
  write(OTHER, SESSIONS.other, title(SESSIONS.other, TITLES.other) +
    claudeLine(SESSIONS.other, OTHER, 'user', 'Une question sur l’autre projet.', o) +
    claudeLine(SESSIONS.other, OTHER, 'assistant', 'Une réponse sur l’autre projet.', o + 1000))
  const h = now - 20 * DAY
  write(EXAMPLE, SESSIONS.html, title(SESSIONS.html, TITLES.html) +
    claudeLine(SESSIONS.html, EXAMPLE, 'user', `Affiche ${HTML_BODY} tel quel.`, h) +
    claudeLine(SESSIONS.html, EXAMPLE, 'user', `Note ${MARKERS.secret} : la clé ${SECRET} ne doit pas sortir.`, h + 1000) +
    claudeLine(SESSIONS.html, EXAMPLE, 'assistant', LONG_WORD, h + 2000))
  const l = now - DAY
  let long = title(SESSIONS.long, TITLES.long)
  for (let i = 0; i < LONG_COUNT; i++) {
    long += claudeLine(SESSIONS.long, EXAMPLE, i % 2 ? 'assistant' : 'user', `${MARKERS.long} numéro ${i}`, l + i * 1000)
  }
  write(EXAMPLE, SESSIONS.long, long)
  const d = now - 40 * DAY
  write(EXAMPLE, SESSIONS.old, title(SESSIONS.old, TITLES.old) +
    claudeLine(SESSIONS.old, EXAMPLE, 'user', 'Trop vieux pour la fenêtre.', d), d)
}

/** The roots the test server reads (`projects` and `sessions`, the names the readers require). */
export function conversationsFixture(): { claudeRoot: string; codexRoot: string } {
  const base = join(dataDirPath(), 'conv-e2e')
  const claudeRoot = join(base, 'claude', 'projects')
  const codexRoot = join(base, 'codex', 'sessions')
  const done = join(base, 'seeded')
  if (!existsSync(done)) {
    mkdirSync(claudeRoot, { recursive: true })
    mkdirSync(codexRoot, { recursive: true })
    const now = Date.now()
    claudeSessions(claudeRoot, now)
    codexRollout(codexRoot, now)
    writeFileSync(done, '')
  }
  // A short (8.3) temp path on Windows could fail the root identity check: resolved first.
  return { claudeRoot: realpathSync.native(claudeRoot), codexRoot: realpathSync.native(codexRoot) }
}

/** Appends a line written by Loïc to a seeded Claude session, as Claude Code would. */
export function appendUserLine(session: keyof typeof SESSIONS, text: string): void {
  const slug = session === 'other' ? OTHER : EXAMPLE
  const path = join(conversationsFixture().claudeRoot, slug.slug, `${SESSIONS[session]}.jsonl`)
  if (!existsSync(path)) throw new Error('session semée introuvable : la fixture n’a pas tourné ?')
  appendFileSync(path, claudeLine(SESSIONS[session], slug, 'user', text, Date.now(), crypto.randomUUID()))
}
