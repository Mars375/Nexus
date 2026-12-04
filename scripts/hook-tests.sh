# Tests of the pre-commit hook, limited to what the commit touches (Loïc, 2026-12-04: the full
# suites took about 15 minutes and ran the machine out of memory). CI still runs everything on
# each PR, and a PR merges only with CI green. NEXUS_HOOK_FULL=1 runs the full suites here too.
# Tested by scripts/hook-tests.test.mjs.
set -e

# Paths are read raw (core.quotepath=false): git quotes a non-ASCII path by default, and a quoted
# path matches no rule below.
# Every staged path, deletions included: a deleted module breaks what still imports it. A
# rename counts as both paths: its old name is what the tests still import.
staged=$(git -c core.quotepath=false diff --cached --name-only --no-renames)
# Only paths that still exist are handed to a test runner.
present=$(git -c core.quotepath=false diff --cached --name-only --diff-filter=ACMR)

if [ "$NEXUS_HOOK_FULL" = "1" ]; then
  pnpm typecheck
  pnpm test
  exit 0
fi

# Hook scripts: their own tests.
if echo "$staged" | grep -qE '^scripts/(check-file-size|hook-tests)'; then
  node --test scripts/check-file-size.test.mjs scripts/hook-tests.test.mjs
fi

# Web: typecheck, then the tests that import a staged file, on two workers. The shared setup,
# the config and the dependencies change what every test sees: the whole web suite.
if echo "$staged" | grep -qE '^web/(src/|tsconfig|vite\.config|vitest|package\.json|pnpm-lock)'; then
  pnpm typecheck
fi
# A deleted or renamed-away file, or a file that is not code (a test may read `index.css`), has
# no import graph to follow: the whole web suite too.
web_src=$(echo "$present" | grep -E '^web/src/.*\.(ts|tsx)$' || true)
web_gone=$(git -c core.quotepath=false diff --cached --name-only --no-renames --diff-filter=D | grep -E '^web/src/' || true)
web_other=$(echo "$present" | grep -E '^web/src/' | grep -vE '\.(ts|tsx)$' || true)
if echo "$staged" | grep -qE '^web/(src/test-setup\.ts|vite\.config|vitest|package\.json|pnpm-lock)' \
  || [ -n "$web_gone" ] || [ -n "$web_other" ]
then
  (cd web && pnpm exec vitest run --maxWorkers=2)
elif [ -n "$web_src" ]; then
  # One argument per path, spaces included.
  set --
  while IFS= read -r file; do set -- "$@" "${file#web/}"; done <<EOF
$web_src
EOF
  (cd web && pnpm exec vitest related --run --maxWorkers=2 --passWithNoTests "$@")
fi

# Server: a shared fixture, a migration or the dependencies change what every test sees: full
# suite. Otherwise the staged test files, plus the test files that name a staged module.
if echo "$staged" | grep -qE '^server/(tests/conftest\.py|src/nexus/migrations/|pyproject\.toml|uv\.lock)'
then
  uv run --directory server pytest -q
  exit 0
fi
server_py=$(echo "$staged" | grep -E '^server/.*\.py$' || true)
if [ -n "$server_py" ]; then
  tests=""
  for file in $server_py; do
    case "$file" in
      server/tests/test_*) [ -f "$file" ] && tests="$tests $file" ;;
    esac
    stem=$(basename "$file" .py)
    # A package initializer is imported under its package's name.
    [ "$stem" = "__init__" ] && stem=$(basename "$(dirname "$file")")
    for found in $(grep -lw -- "$stem" server/tests/test_*.py 2>/dev/null || true); do
      tests="$tests $found"
    done
  done
  tests=$(echo "$tests" | tr ' ' '\n' | grep . | sort -u | sed 's#^server/##' || true)
  if [ -n "$tests" ]; then
    # shellcheck disable=SC2086
    uv run --directory server pytest -q $tests
  else
    echo "Aucun test serveur ne nomme les fichiers indexés : la CI lancera la suite complète."
  fi
fi
