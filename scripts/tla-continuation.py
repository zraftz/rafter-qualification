#!/usr/bin/env python3
"""Continue a scheduled TLC search and authenticate the retained checkpoint."""

import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
PROFILE = {
    "nightly": ("RaftNightly.cfg", "2026071102", 195),
    "weekly": ("Raft.cfg", "2026071103", 110),
}


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def files(directory):
    inventory = {}
    for path in sorted(directory.rglob("*")):
        if path.is_symlink() or not (path.is_file() or path.is_dir()):
            raise ValueError(f"invalid checkpoint entry: {path}")
        if path.is_file():
            inventory[path.relative_to(directory).as_posix()] = digest(path)
    return inventory


def complete(directory):
    paths = [path.name for path in directory.rglob("*") if path.is_file()]
    return any(".chkpt" in name for name in paths) and not any(
        ".tmp" in name for name in paths
    )


def recover(cache, record):
    metadata = cache / "checkpoint.json"
    if not metadata.exists():
        if any(cache.iterdir()):
            raise ValueError("checkpoint cache has state without a manifest")
        return None
    if metadata.is_symlink():
        raise ValueError("checkpoint manifest must be a regular file")
    previous = json.loads(metadata.read_text())
    if previous["contract"] != record["contract"]:
        raise ValueError("checkpoint contract differs from the model or tool")
    name = previous["directory"]
    if not name or Path(name).name != name or name in (".", ".."):
        raise ValueError("invalid checkpoint directory name")
    directory = cache / name
    if directory.is_symlink() or not complete(directory) or files(directory) != previous["files"]:
        raise ValueError("checkpoint inventory does not match retained state")
    return directory


def run(args):
    config_name, seed, default_minutes = PROFILE[args.profile]
    minutes = args.minutes or default_minutes
    checkpoint = args.checkpoint_minutes
    if not 1 <= checkpoint < minutes <= default_minutes:
        raise ValueError("checkpoint interval must be shorter than the continuation budget")
    model_dir = ROOT / "specs/tla/raft"
    model = model_dir / "Raft.tla"
    config = model_dir / config_name
    jar = args.jar.resolve(strict=True)
    jar_hash = digest(jar)
    expected = (ROOT / "tools/tla/SHA256SUMS").read_text().splitlines()
    if f"{jar_hash}  tla2tools.jar" not in expected:
        raise ValueError("TLC jar SHA-256 differs from the pinned digest")

    out = args.output.resolve()
    cache = args.cache.resolve()
    out.mkdir()
    cache.mkdir(exist_ok=True)
    record = {"contract": {
        "schema": 1,
        "profile": args.profile,
        "model_sha256": digest(model),
        "config_sha256": digest(config),
        "tlc_sha256": jar_hash,
        "java": subprocess.check_output(["java", "-version"], stderr=subprocess.STDOUT, text=True),
        "seed": seed,
        "fingerprint": 0,
        "checkpoint_minutes": checkpoint,
        "gzip": True,
    }}
    recovery = recover(cache, record)
    before = {path.name for path in cache.iterdir() if path.is_dir()}
    record["recovered"] = recovery is not None
    command = [
        "java", "-Xmx8g", "-XX:+UseParallelGC", "-cp", str(jar),
        "tlc2.TLC", "-workers", "auto", "-seed", seed, "-fp", "0",
        "-fpmem", "0.45", "-gzip", "-metadir", str(cache), "-checkpoint", str(checkpoint),
    ]
    if recovery:
        # TLC updates recovered state in place. Keep the validated generation
        # intact until a complete successor has been published.
        staged = Path(tempfile.mkdtemp(prefix="resume-", dir=cache))
        shutil.copytree(recovery, staged, dirs_exist_ok=True)
        command.extend(["-recover", str(staged)])
    command.extend(["-config", config_name, model.name])
    with tempfile.TemporaryDirectory(dir=out) as working, (out / "tlc.log").open("wb") as log:
        for source in (model, config):
            shutil.copy2(source, working)
        process = subprocess.Popen(command, cwd=working, stdout=log, stderr=subprocess.STDOUT)
        try:
            status = process.wait(timeout=minutes * 60)
            budget_reached = False
        except subprocess.TimeoutExpired:
            budget_reached = True
            process.terminate()
            try:
                status = process.wait(timeout=30)
            except subprocess.TimeoutExpired:
                process.kill()
                status = process.wait()

    capture = (out / "tlc.log").read_text(errors="replace")
    if "Error:" in capture or (status and not budget_reached):
        raise ValueError(f"TLC failed with exit code {status}. See {out / 'tlc.log'}")
    if status == 0 and "0 states left on queue." in capture and "Model checking completed" in capture:
        record["result"] = "exhausted"
    elif budget_reached:
        candidates = [
            path for path in cache.iterdir()
            if path.is_dir() and path.name not in before and not path.is_symlink() and complete(path)
        ]
        if len(candidates) != 1:
            raise ValueError("the budget expired without a complete successor checkpoint")
        successor = candidates[0]
        inventory = files(successor)
        if recovery:
            previous = json.loads((cache / "checkpoint.json").read_text())["files"]
            if all(inventory.get(name) == checksum for name, checksum in previous.items() if ".chkpt" in name):
                raise ValueError("TLC did not update the restored checkpoint")
        record.update(result="checkpointed", directory=successor.name, files=inventory)
        marker = cache / "checkpoint.new"
        marker.write_text(json.dumps(record, indent=2) + "\n")
        marker.replace(cache / "checkpoint.json")
        if recovery:
            shutil.rmtree(recovery)
    else:
        raise ValueError("TLC exited without exhaustion or a retained checkpoint")
    (out / "result.json").write_text(json.dumps(record, indent=2) + "\n")
    print(f"{args.profile}: {record['result']} (recovered: {record['recovered']})")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("profile", choices=PROFILE)
    parser.add_argument("--jar", type=Path, required=True)
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--minutes", type=int, default=0)
    parser.add_argument("--checkpoint-minutes", type=int, default=30)
    try:
        run(parser.parse_args())
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as error:
        sys.exit(f"TLC continuation: {error}")
