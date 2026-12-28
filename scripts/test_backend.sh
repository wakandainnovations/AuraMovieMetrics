#!/usr/bin/env bash
# Backend tests in parallel parts, split by file. Each part makes its own database schema.
#   scripts/test_backend.sh            # 3 parts, or AMM_TEST_PARTS
set -uo pipefail
cd "$(dirname "$0")/../backend"
parts=${AMM_TEST_PARTS:-3}
logs=$(mktemp -d)
trap 'rm -rf "$logs"' EXIT

uv run python tests/fixtures/make_clips.py >/dev/null || exit 1 # once, before the parts start
files=()
while IFS= read -r f; do files+=("$f"); done < <(ls -S tests/test_*.py) # biggest first
pids=()
for ((i = 0; i < parts; i++)); do
  mine=()
  for ((k = i; k < ${#files[@]}; k += parts)); do mine+=("${files[$k]}"); done
  uv run pytest -p no:cacheprovider "${mine[@]}" >"$logs/$i" 2>&1 &
  pids+=($!)
done
status=0
for ((i = 0; i < parts; i++)); do
  if wait "${pids[$i]}"; then grep -E "[0-9]+ passed" "$logs/$i" | tail -1; else
    status=1
    cat "$logs/$i"
  fi
done
exit $status
