#!/usr/bin/env bash
set -euo pipefail

if (( $# < 3 )); then
  echo 'usage: run-maelstrom.sh MAELSTROM BINARY OUTPUT_DIR [maelstrom test args...]' >&2
  exit 2
fi

executable_path() {
  local path
  if ! path="$(type -P -- "$1")" || [[ ! -f "$path" || ! -x "$path" ]]; then
    printf 'executable not found: %s\n' "$1" >&2
    return 1
  fi
  if [[ "$path" != /* ]]; then
    path="$PWD/$path"
  fi
  printf '%s\n' "$path"
}

maelstrom="$(executable_path "$1")"
binary="$(executable_path "$2")"
mkdir -p -- "$3"
cd -- "$3"
shift 3

run_dir="$(mktemp -d "$PWD/lin-kv.XXXXXXXX")"
cd -- "$run_dir"
export RAFTER_MAELSTROM_ROOT="$run_dir/state"
mkdir -- "$RAFTER_MAELSTROM_ROOT"
printf 'Maelstrom run directory: %s\n' "$run_dir" >&2

exec "$maelstrom" test \
  --workload lin-kv \
  --bin "$binary" \
  --node-count 3 \
  --time-limit "${RAFTER_MAELSTROM_TIME_LIMIT:-20}" \
  --rate "${RAFTER_MAELSTROM_RATE:-100}" \
  --concurrency "${RAFTER_MAELSTROM_CONCURRENCY:-6}" \
  --nemesis partition \
  --nemesis-interval 1 \
  "$@"
