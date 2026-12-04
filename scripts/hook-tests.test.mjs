// Which tests the pre-commit hook runs for a staged change (scripts/hook-tests.sh). The runners
// are stubs on PATH that only log their arguments, in a throwaway git repository.
import assert from "node:assert/strict";
import { execFileSync, spawnSync } from "node:child_process";
import { copyFileSync, existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { delimiter, dirname, join } from "node:path";
import { test } from "node:test";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));

function findSh() {
  if (process.platform !== "win32") return "sh";
  const candidates = ["C:\\Program Files\\Git\\usr\\bin\\sh.exe", "C:\\Program Files\\Git\\bin\\sh.exe"];
  return candidates.find((path) => existsSync(path)) ?? null;
}
const sh = findSh();

// The GIT_* variables a hook exports (an absolute GIT_INDEX_FILE for `git commit -a`) and the
// developer's global or system git config (commit.gpgsign, global hooks) never reach the
// throwaway repository: neither git here nor the script under test.
function isolated(root) {
  const env = Object.fromEntries(Object.entries(process.env).filter(([name]) => !name.startsWith("GIT_")));
  const config = `${root}.gitconfig`;
  writeFileSync(config, "");
  return { ...env, GIT_CONFIG_GLOBAL: config, GIT_CONFIG_NOSYSTEM: "1" };
}

function repo(files) {
  const root = mkdtempSync(join(tmpdir(), "hook-tests-"));
  const env = isolated(root);
  const git = (...args) => execFileSync("git", args, { cwd: root, env, stdio: "pipe" });
  git("init", "-q");
  git("config", "user.email", "t@example.invalid");
  git("config", "user.name", "t");
  git("config", "core.autocrlf", "false");
  mkdirSync(join(root, "scripts"));
  copyFileSync(join(here, "hook-tests.sh"), join(root, "scripts", "hook-tests.sh"));
  const base = {
    "web/src/a.ts": "export const a = 1\n",
    "web/src/test-setup.ts": "\n",
    "server/src/nexus/clock.py": "x = 1\n",
    "server/src/nexus/unused.py": "y = 1\n",
    "server/tests/conftest.py": "\n",
    "server/tests/test_clock.py": "from nexus import clock\n",
    "server/tests/test_other.py": "\n",
    "docs/x.md": "doc\n",
  };
  for (const [path, body] of Object.entries(base)) {
    mkdirSync(dirname(join(root, path)), { recursive: true });
    writeFileSync(join(root, path), body);
  }
  git("add", ".");
  git("commit", "-q", "-m", "base");
  for (const [path, body] of Object.entries(files)) {
    if (body === null) {
      git("rm", "-q", path);
    } else if (typeof body === "object") {
      git("mv", path, body.mv);
    } else {
      mkdirSync(dirname(join(root, path)), { recursive: true });
      writeFileSync(join(root, path), body);
      git("add", path);
    }
  }
  return { root, env };
}

let lastArgCounts = [];  // how many arguments each stub call received, in order

function run(files, env = {}) {
  const { root, env: clean } = repo(files);
  try {
    const bin = join(root, ".stub-bin");
    const log = join(root, ".runs.log");
    const counts = join(root, ".argc.log");
    mkdirSync(bin);
    for (const name of ["pnpm", "uv", "node"]) {
      const out = (path) => path.replaceAll("\\", "/");
      writeFileSync(join(bin, name),
        `#!/bin/sh\necho "${name} $*" >> "${out(log)}"\necho "$#" >> "${out(counts)}"\n`, { mode: 0o755 });
    }
    const result = spawnSync(sh, ["scripts/hook-tests.sh"], {
      cwd: root,
      env: { ...clean, NEXUS_HOOK_FULL: "", ...env, PATH: `${bin}${delimiter}${process.env.PATH}` },
      encoding: "utf8",
    });
    assert.equal(result.status, 0, result.stderr);
    lastArgCounts = existsSync(counts) ? readFileSync(counts, "utf8").trim().split("\n") : [];
    return existsSync(log) ? readFileSync(log, "utf8").trim().split("\n") : [];
  } finally {
    rmSync(root, { recursive: true, force: true });
    rmSync(clean.GIT_CONFIG_GLOBAL, { force: true });
  }
}

const skip = sh === null ? "no POSIX sh found" : false;

test("a docs-only commit runs no test", { skip }, () => {
  assert.deepEqual(run({ "docs/x.md": "changed\n" }), []);
});

test("a web source runs the typecheck and its related tests on two workers", { skip }, () => {
  assert.deepEqual(run({ "web/src/a.ts": "export const a = 2\n" }), [
    "pnpm typecheck",
    "pnpm exec vitest related --run --maxWorkers=2 --passWithNoTests src/a.ts",
  ]);
});

test("the shared web setup runs the whole web suite", { skip }, () => {
  assert.deepEqual(run({ "web/src/test-setup.ts": "// changed\n" }), [
    "pnpm typecheck",
    "pnpm exec vitest run --maxWorkers=2",
  ]);
});

test("a deleted web source still typechecks and runs the web suite", { skip }, () => {
  assert.deepEqual(run({ "web/src/a.ts": null }), ["pnpm typecheck", "pnpm exec vitest run --maxWorkers=2"]);
});

test("a non-code web file next to a source runs the whole web suite", { skip }, () => {
  assert.deepEqual(run({ "web/src/index.css": "a {}\n", "web/src/a.ts": "export const a = 2\n" }), [
    "pnpm typecheck",
    "pnpm exec vitest run --maxWorkers=2",
  ]);
});

test("a renamed web source runs the whole web suite", { skip }, () => {
  assert.deepEqual(run({ "web/src/a.ts": { mv: "web/src/b.ts" } }), [
    "pnpm typecheck",
    "pnpm exec vitest run --maxWorkers=2",
  ]);
});

test("a server module runs the test files that name it", { skip }, () => {
  assert.deepEqual(run({ "server/src/nexus/clock.py": "x = 2\n" }), [
    "uv run --directory server pytest -q tests/test_clock.py",
  ]);
});

test("a deleted server module still runs the tests that name it", { skip }, () => {
  assert.deepEqual(run({ "server/src/nexus/clock.py": null }), [
    "uv run --directory server pytest -q tests/test_clock.py",
  ]);
});

test("a renamed server module still runs the tests that name its old name", { skip }, () => {
  assert.deepEqual(run({ "server/src/nexus/clock.py": { mv: "server/src/nexus/clock2.py" } }), [
    "uv run --directory server pytest -q tests/test_clock.py",
  ]);
});

test("a staged server test file runs itself", { skip }, () => {
  assert.deepEqual(run({ "server/tests/test_other.py": "# changed\n" }), [
    "uv run --directory server pytest -q tests/test_other.py",
  ]);
});

test("a deleted server test file is never handed to pytest", { skip }, () => {
  assert.deepEqual(run({ "server/tests/test_other.py": null }), []);
});

test("a package initializer runs the tests that name its package", { skip }, () => {
  assert.deepEqual(run({ "server/src/nexus/clock/__init__.py": "x = 1\n" }), [
    "uv run --directory server pytest -q tests/test_clock.py",
  ]);
});

test("a web path with a space stays one argument", { skip }, () => {
  assert.deepEqual(run({ "web/src/My Panel.tsx": "export const p = 1\n" }), [
    "pnpm typecheck",
    "pnpm exec vitest related --run --maxWorkers=2 --passWithNoTests src/My Panel.tsx",
  ]);
  assert.deepEqual(lastArgCounts, ["1", "7"]);  // `src/My Panel.tsx` is one argument
});

test("a non-ASCII web path is matched, not quoted", { skip }, () => {
  assert.deepEqual(run({ "web/src/Café.tsx": "export const c = 1\n" }), [
    "pnpm typecheck",
    "pnpm exec vitest related --run --maxWorkers=2 --passWithNoTests src/Café.tsx",
  ]);
});

test("a module no test names runs nothing, CI covers it", { skip }, () => {
  assert.deepEqual(run({ "server/src/nexus/unused.py": "y = 2\n" }), []);
});

test("conftest, a migration or the dependencies run the full server suite", { skip }, () => {
  for (const path of ["server/tests/conftest.py", "server/src/nexus/migrations/versions/0099_x.py",
    "server/uv.lock"]) {
    assert.deepEqual(run({ [path]: "# changed\n" }), ["uv run --directory server pytest -q"], path);
  }
});

test("NEXUS_HOOK_FULL=1 runs everything", { skip }, () => {
  assert.deepEqual(run({ "docs/x.md": "changed\n" }, { NEXUS_HOOK_FULL: "1" }), ["pnpm typecheck", "pnpm test"]);
});

test("a change to the hook scripts runs their own tests", { skip }, () => {
  assert.deepEqual(run({ "scripts/hook-tests.test.mjs": "// changed\n" }), [
    "node --test scripts/check-file-size.test.mjs scripts/hook-tests.test.mjs",
  ]);
});

test("a hook's GIT_INDEX_FILE and the developer's git config do not leak in", { skip }, () => {
  const dir = mkdtempSync(join(tmpdir(), "hook-tests-foreign-"));
  const saved = { ...process.env };
  try {
    writeFileSync(join(dir, "gitconfig"), "[commit]\n\tgpgsign = true\n[core]\n\thooksPath = /nonexistent\n");
    process.env.GIT_INDEX_FILE = join(dir, "foreign-index");
    process.env.GIT_CONFIG_GLOBAL = join(dir, "gitconfig");
    assert.deepEqual(run({ "web/src/a.ts": "export const a = 2\n" }), [
      "pnpm typecheck",
      "pnpm exec vitest related --run --maxWorkers=2 --passWithNoTests src/a.ts",
    ]);
    assert.equal(existsSync(join(dir, "foreign-index")), false);
  } finally {
    for (const name of Object.keys(process.env)) if (!(name in saved)) delete process.env[name];
    Object.assign(process.env, saved);
    rmSync(dir, { recursive: true, force: true });
  }
});
