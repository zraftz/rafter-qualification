# Rafter Qualification

Qualification exercises a pinned set of Rafter repositories. The workspace
contains deterministic simulation and bounded exploration, test oracles, a
Maelstrom linearizable KV node, and a two-group partition and failover test
using the published kernel, runtime, app, Multi-Raft host, and codec. The TLA+
models cover replication, quorum reads, snapshots, membership, and trace replay.

## Check the pinned stack

Use Rust 1.88 and Python 3.11 or newer. Resolve and inspect the pinned Git
sources without compiling with `./scripts/qualify.py describe`. When ready
to compile, run `zcheck` for formatting, architecture, pins, lints, and tests.
GitHub Actions also builds the locked workspace.

## Record a qualification run

Use a clean checkout and a fresh output directory outside it. Each run records
the qualification commit, exact component pins, the Cargo lockfile digest,
resolved packages and features, the toolchain, and command logs.

```sh
./scripts/qualify.py run rust /tmp/rafter-rust
./scripts/qualify.py run explore /tmp/rafter-explore
./scripts/qualify.py run tla /tmp/rafter-tla --tla-jar /path/to/tla2tools.jar
./scripts/qualify.py run maelstrom /tmp/rafter-maelstrom --maelstrom /path/to/maelstrom
./scripts/qualify.py run starter /tmp/rafter-starter-run --starter /path/to/pinned-starter
```

The Rust profile captures the test inventory. Exploration defaults to the
bounded `fast` profile. Replay a soak seed with
`--explore-profile raft-soak --seed 0x1234`. The TLA+ profile checks the jar against the
pinned checksum in `specs/tla/SHA256SUMS`.

The Maelstrom profile runs `lin-kv` with partitions. It needs a local
Maelstrom distribution, Java, and gnuplot. [Maelstrom installation guide](https://github.com/jepsen-io/maelstrom/blob/main/doc/01-getting-ready/index.md)

Its receipt records resolved workload and node settings,
including failure injection and membership changes. The profile creates its
own state directory and accepts only the Rafter environment settings named
in the receipt.

The starter profile uses the exact starter commit listed in `components.json`
and records its three-process crash and snapshot catch-up walkthrough.

## Exercise the reference consumers

The ledger, fenced lock, and sharded counter are separate consumers of the
locked split sources. Run `cargo test --manifest-path reference/Cargo.toml
--locked --workspace` for their deterministic suites. Run
`scripts/reference-process` for the reviewed process suites and
`scripts/reference-archive-check EVIDENCE_DIRECTORY` for an offline
consumer build from a locked source archive. The reference workflow uses
Rust 1.88 for all three checks.

## Verify the invariant catalog

The [44-invariant catalog](docs/raft-invariants.md) and its evidence policy
live under [verification](verification/). The
[`rafter-invariants` verifier](crates/rafter-invariants/) checks evidence
independently and produces one verdict per invariant. Check that the rendered
catalog matches the registry with:

```sh
cargo run --locked -p rafter-invariants -- render-doc --check
```

The [scheduled workflow](.github/workflows/invariant-replay.yml) uses this
repository's split component pins for deterministic exploration and Maelstrom.
It runs deep and soak exploration, the bounded TLC integration model, and
partition, restart, snapshot, membership, and application-persistence trials.
Both scheduled tiers use the reviewed simulator bounds and six source-derived
seeds for their own tier. The standalone `raft-weekly` profile requires a
runner with at least 32 GiB of RAM.
The longer symmetric nightly and unsymmetrized weekly searches run as
continuations. Each run records exhaustion or a complete checkpoint tied
to the model and tool. A checkpoint records an unfinished search. Weekly
runs use three Maelstrom trials per scenario. The release verifier uses
the separate candidate release manifest.

The [release catalog](docs/raft-release-invariants.md) preserves the 44
invariant IDs and specifies the split stack's quorum-only read policy.
The release profile checks that a lease request grants no local read, even
after a prior read completes. Every read requires its own quorum confirmation.
The original lease-enabled catalog and profiles remain available for their
original source.

The reusable [exact-pin verifier workflow](.github/workflows/verify-release-pins.yml)
checks the tracked candidate manifest and composed lockfile from the release
repository. It produces test, simulator, and TLA+ evidence against the
[composed source tree](docs/invariant-source-composition.md), independently
verifies the reports, and emits a receipt only for a complete 44-green result.

[Apache-2.0 license](LICENSE)
