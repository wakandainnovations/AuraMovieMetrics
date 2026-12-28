#!/usr/bin/env bash
# `make ci`: every check, in two waves (static checks and frontend tests, then the backend suite
# and the browser), each step's output kept apart. Prints failures in full and a summary.
# Needs `make setup`. Database tests are skipped when there is no database.
set -uo pipefail
cd "$(dirname "$0")/.."
logs=$(mktemp -d)
trap 'rm -rf "$logs"' EXIT
export CI=1
failed=0
names=() pids=()

step() { # name command...
  local name=$1
  shift
  (
    t=$SECONDS
    "$@" >"$logs/$name" 2>&1
    code=$?
    echo $((SECONDS - t)) >"$logs/$name.s"
    exit $code
  ) &
  names+=("$name") pids+=($!)
}
finish() { # wait for the current wave
  local i
  for i in "${!pids[@]}"; do
    if wait "${pids[$i]}"; then
      printf '\033[32m✓\033[0m %-14s %4ss\n' "${names[$i]}" "$(cat "$logs/${names[$i]}.s")"
      grep -hE '[0-9]+ passed' "$logs/${names[$i]}" | sed 's/^/    /'
    else
      failed=1
      printf '\033[31m✗\033[0m %-14s\n' "${names[$i]}"
      sed 's/^/    /' "$logs/${names[$i]}"
    fi
  done
  names=() pids=()
}
backend() { uv --directory backend run "$@"; }
frontend() { (cd frontend && "$@"); }
ruff_all() { backend ruff check amm tests && backend ruff format --check amm tests; }

uv --directory backend sync -q --locked || { echo "✗ backend/uv.lock is out of date: run uv lock"; exit 1; }
[[ -d frontend/node_modules ]] || (cd frontend && npm ci)

step ruff ruff_all
step mypy backend mypy amm tests
step eslint frontend npx eslint .
step types frontend npx tsc -b --noEmit
step prettier frontend npx prettier --check .
step contract backend pytest -q -p no:cacheprovider tests/test_api_contract.py
step unit-frontend frontend npx vitest run
finish
step unit-backend scripts/test_backend.sh
step browser frontend npx playwright test smoke.spec.ts phone.spec.ts --workers=2
finish

if ((failed)); then
  echo "✗ CI failed (${SECONDS}s)"
  exit 1
fi
echo "✓ CI passed (${SECONDS}s)"
