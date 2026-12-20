import { defineConfig } from '@playwright/test'
import { conversationsFixture } from './e2e/conversations-fixture'
import { API_PORT, GATEWAY_PORT, WEB_PORT, childTempPath, claudeFixture, codexFixture, dataDirPath, hermesFixture, storageStatePath } from './e2e/e2e-env'

const dataDir = dataDirPath()
const hermes = hermesFixture()
const codex = codexFixture()
const claude = claudeFixture()
const childTemp = childTempPath()
const conversations = conversationsFixture()

export default defineConfig({
  testDir: './e2e',
  fullyParallel: false,
  workers: 1,
  reporter: 'list',
  // Après le démarrage du serveur : émet un jeton par acteur dans la base jetable ; celui de `loic` va dans le storageState (e2e/global-setup.ts).
  globalSetup: './e2e/global-setup.ts',
  use: {
    baseURL: `http://localhost:${WEB_PORT}`,
    locale: 'fr-FR',
    timezoneId: 'Europe/Paris',
    viewport: { width: 1440, height: 900 },
    trace: 'retain-on-failure',
    // Le jeton `loic` est déjà dans le localStorage : les requêtes de l'interface portent Authorization.
    storageState: storageStatePath(),
  },
  // work.spec attend une base vide ; now.spec y crée des données : il passe donc après.
  projects: [
    { name: 'work', testMatch: /work.spec.ts/ },
    { name: 'now', testMatch: /now.spec.ts/, dependencies: ['work'] },
    // approvals.spec crée ses propres demandes (sujets uniques) : il ne dépend d'aucune donnée des autres.
    { name: 'approvals', testMatch: /approvals.spec.ts/, dependencies: ['work'] },
    // inbox.spec publishes its own asks (unique subjects); counts are read from the API, never assumed.
    { name: 'inbox', testMatch: /inbox\.spec\.ts/, dependencies: ['work'] },
    // planning.spec creates its own dated tasks and asks (unique titles); counts are read from the API.
    { name: 'planning', testMatch: /planning\.spec\.ts/, dependencies: ['work'] },
    { name: 'visuals', testMatch: /visuals.spec.ts/, dependencies: ['now'] },
    // auth.spec joue les 401 du vrai serveur (deux tests seulement les simulent) ; il émet puis révoque un jeton et crée une tâche (« Brouillon sous verrou »), sans effet sur les autres projets.
    // runs.spec confie des tâches au faux Codex du serveur de test ; il crée ses propres tâches.
    { name: 'runs', testMatch: /runs.spec.ts/, dependencies: ['work'] },
    // runs-claude.spec confie des tâches au faux Claude Code du serveur de test (Nexus fait le commit) ; il crée ses propres tâches.
    { name: 'runs-claude', testMatch: /runs-claude.spec.ts/, dependencies: ['work'] },
    { name: 'auth', testMatch: /auth.spec.ts/, dependencies: ['work'] },
    // conversations.spec reads invented sessions from the disposable data dir (e2e/conversations-fixture.ts); its tables are its own.
    { name: 'conversations', testMatch: /conversations.spec.ts/, dependencies: ['work'] },
    // conversations-task.spec creates tasks from the same invented sessions (PR 7); it only reads them.
    { name: 'conversations-task', testMatch: /conversations-task\.spec\.ts/, dependencies: ['work'] },
    // chats.spec talks to Helios through the fake gateway (e2e/fake_hermes_gateway.py); it makes its own discussions and tasks.
    { name: 'chats', testMatch: /chats\.spec\.ts/, dependencies: ['work'] },
  ],
  webServer: [
    {
      // The fake Hermes gateway first: when its port answers, the fake `hermes` it writes exists.
      command: `uv run --directory ../server python "${hermes.script}" "${hermes.folder}" ${GATEWAY_PORT}`,
      port: GATEWAY_PORT,
      reuseExistingServer: false,
      timeout: 60_000,
    },
    {
      command: 'uv run --directory ../server nexus',
      // Un faux Codex et un dépôt jetable : « Confier à » marche de bout en bout sans modèle.
      env: {
        NEXUS_DATA_DIR: dataDir,
        NEXUS_PORT: API_PORT,
        NEXUS_CODEX_BIN: codex.bin,
        NEXUS_CLAUDE_BIN: claude.bin,
        NEXUS_RUN_WORKDIRS: codex.repo,
        NEXUS_RUN_MAX_MINUTES: '5',
        // Invented Claude Code and Codex sessions, never ~/.claude nor ~/.codex; 10 s is the shortest pass.
        NEXUS_CONV_CLAUDE_ROOT: conversations.claudeRoot,
        NEXUS_CONV_CODEX_ROOT: conversations.codexRoot,
        NEXUS_CONV_POLL_SECONDS: '10',
        // The native chat on, through the fake `hermes` only: set here, never inherited, so a
        // local run cannot reach Loïc's Hermes (its binary or another profile).
        NEXUS_CHAT_HERMES_GATEWAY: '1',
        NEXUS_HERMES_BIN: hermes.bin,
        NEXUS_HERMES_PROFILE: 'default',
        // Blank: the Hermes cron reading stays off (`disabled`), never inherited from the machine,
        // so no run reads Loïc's real cron folder; planning.spec simulates jobs by route instead.
        NEXUS_CRON_HERMES_DIR: '',
        // Outside Windows, Nexus registers `codex` only with this setting (process stop not guaranteed,
        // spec #186 §4.3): Linux CI sets it for the fake Codex; on Windows it stays unset (job object).
        ...(process.platform === 'win32' ? {} : { NEXUS_RUN_WEAK_CONTAINMENT: '1' }),
        // Here, not in global-setup.ts: Playwright starts webServer before globalSetup.
        TEMP: childTemp,
        TMP: childTemp,
        TMPDIR: childTemp,
      },
      url: `http://127.0.0.1:${API_PORT}/api/health`,
      reuseExistingServer: false,
      timeout: 60_000,
    },
    {
      command: `pnpm exec vite --port ${WEB_PORT} --strictPort`,
      env: { NEXUS_PORT: API_PORT },
      url: `http://localhost:${WEB_PORT}`,
      reuseExistingServer: false,
      timeout: 60_000,
    },
  ],
})
