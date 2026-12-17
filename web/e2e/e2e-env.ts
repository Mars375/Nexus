// Constantes partagées par playwright.config.ts, le setup global et les specs.
import { execFileSync } from 'node:child_process'
import { existsSync, lstatSync, mkdirSync, mkdtempSync, writeFileSync } from 'node:fs'
import { homedir, tmpdir } from 'node:os'
import { basename, dirname, join, resolve } from 'node:path'

export const API_PORT = '8799'
export const WEB_PORT = 5199
export const WEB_ORIGIN = `http://localhost:${WEB_PORT}`
/** Même clé que `TOKEN_KEY` de src/auth.ts (e2e/auth.spec.ts échoue si elles divergent). */
export const TOKEN_KEY = 'nexus.token'

/** A symlink named like ours could still point at a real data dir: refused. */
function isRealDirectory(path: string): boolean {
  try {
    const stat = lstatSync(path)
    return stat.isDirectory() && !stat.isSymbolicLink()
  } catch {
    return false
  }
}

/**
 * Where the throwaway data dirs live. Under POSIX, never under `/tmp`: Nexus refuses a Codex run
 * whose repository or CODEX_HOME lies there, whatever TMPDIR says (spec #186, §2.2). In CI the
 * runner's own temp dir (outside `/tmp`), else `~/.cache`. Under Windows, the OS temp dir: the
 * test server gets its TEMP next to the data dir instead (`childTempPath`).
 */
function e2eRoot(): string {
  if (process.platform === 'win32') return resolve(tmpdir())
  const root = resolve(process.env.RUNNER_TEMP || join(homedir(), '.cache'))
  if (root === '/tmp' || root.startsWith('/tmp/')) throw new Error('dossier des e2e sous /tmp : refusé par Nexus pour Codex')
  mkdirSync(root, { recursive: true })
  return root
}

/**
 * Base jetable : les tests de bout en bout ne touchent jamais la vraie nexus.db. Le processus
 * principal la crée et la publie dans l'environnement ; les workers, qui relisent la config, la
 * retrouvent au lieu d'en créer une autre.
 */
export function dataDirPath(): string {
  // An inherited value is trusted only if it is one of our throwaway directories: directly under
  // the e2e root, named `nexus-e2e-*`. Anything else (a real data dir) is replaced.
  const inherited = process.env.NEXUS_E2E_DATA_DIR
  const ours =
    inherited !== undefined &&
    resolve(dirname(resolve(inherited))) === e2eRoot() &&
    basename(resolve(inherited)).startsWith('nexus-e2e-') &&
    isRealDirectory(resolve(inherited))
  if (!ours) process.env.NEXUS_E2E_DATA_DIR = mkdtempSync(join(e2eRoot(), 'nexus-e2e-'))
  return process.env.NEXUS_E2E_DATA_DIR as string
}

export const storageStatePath = (): string => join(dataDirPath(), 'storage-state.json')

/**
 * TEMP, TMP and TMPDIR of the test server: a sibling of the data dir, never inside it nor a parent
 * of it. Nexus refuses a Codex run whose git directories or CODEX_HOME (all under the data dir) lie
 * in the child's temporary directory (spec #186, §2.2). Idempotent: the workers read the config again.
 */
export function childTempPath(): string {
  const path = `${dataDirPath()}-tmp`
  mkdirSync(path, { recursive: true })
  return path
}

/**
 * Un faux `codex` (e2e/fake-codex.mjs) et un dépôt git jetable, dans la base jetable : le serveur
 * de test les déclare (NEXUS_CODEX_BIN, NEXUS_RUN_WORKDIRS) et peut ainsi confier un run sans
 * jamais lancer un vrai modèle. Idempotent : les workers relisent la config.
 */
export function codexFixture(): { bin: string; repo: string } {
  const root = join(dataDirPath(), 'codex-e2e')
  const repo = join(root, 'repo')
  const script = resolve('e2e/fake-codex.mjs')
  const bin = join(root, process.platform === 'win32' ? 'codex-e2e.cmd' : 'codex-e2e')
  if (!existsSync(bin)) {
    mkdirSync(repo, { recursive: true })
    const env = Object.fromEntries(Object.entries(process.env).filter(([k]) => !k.startsWith('GIT_')))
    const git = (...args: string[]) => execFileSync('git', args, { cwd: repo, env, stdio: 'ignore' })
    git('init', '-q')
    // A repository-local identity: Nexus makes the commit of a Codex or Claude Code run itself and requires it.
    git('config', 'user.name', 'e2e')
    git('config', 'user.email', 'e2e@example.invalid')
    writeFileSync(join(repo, 'LISEZMOI.txt'), 'dépôt de test\n')
    git('add', 'LISEZMOI.txt')
    git('-c', 'user.name=e2e', '-c', 'user.email=e2e@example.invalid', 'commit', '--no-gpg-sign', '-q', '-m', 'départ')
    if (process.platform === 'win32') {
      writeFileSync(bin, `@"${process.execPath}" "${script}" %*\r\n`)
    } else {
      writeFileSync(bin, `#!/bin/sh\nexec "${process.execPath}" "${script}" "$@"\n`, { mode: 0o755 })
    }
  }
  return { bin, repo }
}

/** The port of the fake Hermes gateway (e2e/fake_hermes_gateway.py), on 127.0.0.1 only. */
export const GATEWAY_PORT = 8797

/**
 * The fake `hermes` of the chat e2e: e2e/fake_hermes_gateway.py serves a `hermes-gateway-v1`
 * WebSocket on GATEWAY_PORT and writes, in `folder` (inside the throwaway data dir), the fake
 * `hermes gateway attach --json` of the server tests (`server/tests/gateway_support.py`), whose
 * launcher is `bin`. The test server gets `bin` as NEXUS_HERMES_BIN, never an inherited value.
 */
export function hermesFixture(): { folder: string; bin: string; script: string } {
  const folder = join(dataDirPath(), 'hermes-e2e')
  const bin = join(folder, process.platform === 'win32' ? 'fake-gateway-cli.cmd' : 'fake-gateway-cli')
  return { folder, bin, script: resolve('e2e/fake_hermes_gateway.py') }
}

/**
 * Un faux `claude` (e2e/fake-claude.mjs) dans la base jetable : le serveur de test le déclare
 * (NEXUS_CLAUDE_BIN) et travaille dans le même dépôt jetable que le faux Codex. Idempotent.
 */
export function claudeFixture(): { bin: string } {
  const root = join(dataDirPath(), 'claude-e2e')
  const script = resolve('e2e/fake-claude.mjs')
  const bin = join(root, process.platform === 'win32' ? 'claude-e2e.cmd' : 'claude-e2e')
  if (!existsSync(bin)) {
    mkdirSync(root, { recursive: true })
    if (process.platform === 'win32') {
      writeFileSync(bin, `@"${process.execPath}" "${script}" %*\r\n`)
    } else {
      writeFileSync(bin, `#!/bin/sh\nexec "${process.execPath}" "${script}" "$@"\n`, { mode: 0o755 })
    }
  }
  return { bin }
}
