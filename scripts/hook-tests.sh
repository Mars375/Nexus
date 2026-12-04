# Tests of the pre-commit hook, limited to what the commit touches (Loïc, 2026-12-04: the full
# suites took about 15 minutes and ran the machine out of memory). CI still runs everything on
# each PR, and a PR merges only with CI green. NEXUS_HOOK_FULL=1 runs the full suites here too.
set -e

staged=$(git diff --cached --name-only --diff-filter=ACMR)

if [ "$NEXUS_HOOK_FULL" = "1" ]; then
  pnpm typecheck
  pnpm test
  exit 0
fi

# Size-check script: its own tests.
if echo "$staged" | grep -q '^scripts/check-file-size'; then
  node --test scripts/check-file-size.test.mjs
fi

# Web: typecheck, then only the tests that import a staged file, on two workers.
web_src=$(echo "$staged" | grep -E '^web/src/.*\.(ts|tsx)$' || true)
if echo "$staged" | grep -qE '^web/(src/|tsconfig|vite\.config|vitest|package\.json)'; then
  pnpm typecheck
fi
if [ -n "$web_src" ]; then
  # shellcheck disable=SC2086
  (cd web && pnpm exec vitest related --run --maxWorkers=2 --passWithNoTests \
    $(echo "$web_src" | sed 's#^web/##'))
fi

# Server: a shared fixture, a migration or the dependencies change what every test sees: full
# suite. Otherwise the staged test files, plus the test files that name a staged module.
server_py=$(echo "$staged" | grep -E '^server/.*\.py$' || true)
if echo "$staged" | grep -qE '^server/(tests/conftest\.py|src/nexus/migrations/|pyproject\.toml|uv\.lock)'; then
  uv run --directory server pytest -q
  exit 0
fi
if [ -n "$server_py" ]; then
  tests=""
  for file in $server_py; do
    stem=$(basename "$file" .py)
    case "$file" in
      server/tests/test_*) tests="$tests $file" ;;
    esac
    [ "$stem" = "__init__" ] && continue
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
