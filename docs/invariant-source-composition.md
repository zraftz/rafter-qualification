# Composing invariant source for a release

The invariant catalog names source files under `crates/<package>`. The
standalone stack builds those packages from separate Git repositories. The
composer materializes the release's exact component commits at the catalog
paths and records the Git identities of the original trees. It includes the
qualification workspace's separately pinned Multi-Raft package for its
integration tests.

Run from a committed qualification checkout. Supply the release JSON and a
reviewed Cargo lockfile for the composed workspace. Use an output directory
that does not exist yet.

```sh
python3 scripts/compose-invariant-source.py \
  --release-manifest /path/to/release.json \
  --cargo-lock /path/to/composed-Cargo.lock \
  --output /path/to/composed-source \
  --check-cargo
```

The composer fetches only the listed commits. For an offline copy, supply
`--source-root` with existing sibling Git repositories containing every pin.
`--check-cargo` checks Cargo resolution offline with `--locked`. Populate
the registry cache for the reviewed lockfile before using that option.

The composed lockfile covers the starter, the qualification tools, and
component test dependencies. Start with the reviewed lockfiles from the
qualification workspace and the exact component commits. Resolve the combined
workspace, then review the local package graph and registry checksums. The
starter's release lockfile covers its build and is insufficient for the
combined test workspace. The composer accepts registry packages only when the
name, version, and checksum appear in a source lockfile, and requires local
paths for owned packages.

The command prints a Git tree ID. The tree binds the composed files and the
`invariant-source.json` receipt, which records the release manifest digest,
qualification commit and tree, component commits and trees, source paths,
and composed lockfile digest. The composer stages the files into an index
without creating a commit. Run independent composition from the same
reviewed inputs when reproducing the tree.

Source composition prepares inputs for verification. The original invariant
profiles still require matching source-bound detectors, including typed
oracle evidence for individual Rust tests. The released kernel suspends
lease reads, and the split Maelstrom proxy lacks lease-isolation support.
The preserved profile's lease-isolation command therefore stops with an
explicit error on this split stack.

## Exact-pin release gate

The reusable `verify-release-pins.yml` workflow in this repository uses the
reviewed `release` profile. The release repository supplies the exact
qualification commit and its own workflow commit, tag, tracked manifest
digest, and tracked composed lockfile digest. The manifest lives at
`releases/<tag>.json`, and its reviewed workspace lockfile lives at
`release-locks/<tag>/Cargo.lock` in the same release-repository commit.

The workflow runs typed Rust evidence first. Once those tests pass, separate
jobs recompose the same tree and run the simulator and TLA+ evidence. A
fresh verifier job checks and reads back all 44 green results. The uploaded
report, source receipt, and gate receipt bind the report SHA-256 to the
release inputs, qualification commit, composed tree, and run attempt.
