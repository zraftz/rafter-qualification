# rafter-maelstrom

The Maelstrom JSON protocol adapter runs real Rafter processes under the
linearizable key/value workload. Build both binaries before running the harness.

```sh
cargo build --locked -p rafter-maelstrom --bins
scripts/run-maelstrom.sh maelstrom target/debug/rafter-maelstrom .qualification/maelstrom
scripts/run-maelstrom.sh maelstrom target/debug/rafter-maelstrom-leader-restart-proxy .qualification/maelstrom
```

The restart proxy runs its sibling node binary and restarts the observed leader.
Each invocation writes a fresh Maelstrom run directory with the node state and
Maelstrom's history and checker output. Pass additional Maelstrom test arguments
after the output directory.
