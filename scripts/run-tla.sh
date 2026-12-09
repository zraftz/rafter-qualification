#!/bin/sh
# Run a curated Raft model with the pinned TLC jar and retain the run directory.
set -eu

usage() {
    printf 'Usage: %s TLA2TOOLS_JAR [integration|core|read|snapshot|membership|trace|nightly|weekly] [OUTPUT_PARENT]\n' "$0"
}

case "${1:-}" in
    -h|--help)
        usage
        exit 0
        ;;
esac
if [ "$#" -lt 1 ] || [ "$#" -gt 3 ]; then
    usage >&2
    exit 2
fi

root=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd -P)
specs=$root/specs/tla
jar=$1
case "$jar" in
    /*) ;;
    *) jar=$PWD/$jar ;;
esac
if [ ! -f "$jar" ]; then
    printf 'TLC jar not found: %s\n' "$jar" >&2
    exit 1
fi

profile=${2:-integration}
module=Raft.tla
workers=4
case "$profile" in
    nightly) config=RaftNightly.cfg ;;
    weekly) config=Raft.cfg ;;
    integration) config=RaftIntegrationUnsymmetrized.cfg ;;
    core) config=RaftCoreObligation.cfg ;;
    read) config=RaftReadObligation.cfg ;;
    snapshot) config=RaftSnapshotObligation.cfg ;;
    membership) config=RaftMembershipObligationPair.cfg ;;
    trace)
        config=RaftTraceSample.cfg
        module=RaftTraceSample.tla
        workers=1
        ;;
    *)
        usage >&2
        exit 2
        ;;
esac

if command -v sha256sum >/dev/null 2>&1; then
    checksum=$(sha256sum < "$jar")
else
    checksum=$(shasum -a 256 < "$jar")
fi
expected=$(awk '$2 == "tla2tools.jar" {print $1}' "$specs/SHA256SUMS")
if [ "${checksum%% *}" != "$expected" ]; then
    printf 'TLC jar SHA-256 does not match %s\n' "$specs/SHA256SUMS" >&2
    exit 1
fi

output_parent=${3:-${TMPDIR:-/tmp}}
case "$output_parent" in
    /*) ;;
    *) output_parent=$PWD/$output_parent ;;
esac
mkdir -p "$output_parent"
run_dir=$(mktemp -d "${output_parent%/}/rafter-tla-$profile.XXXXXXXX")
cp "$specs/raft/Raft.tla" "$specs/raft/$config" "$run_dir/"
if [ "$module" != Raft.tla ]; then
    cp "$specs/raft/$module" "$run_dir/"
fi

printf 'TLC configuration %s, run directory %s\n' "$config" "$run_dir"
cd "$run_dir"
exec java -XX:+UseParallelGC -Xmx"${RAFTER_TLA_MAX_HEAP:-8g}" -cp "$jar" tlc2.TLC -workers "$workers" -seed 2026081101 -fp 0 -config "$config" "$module"
