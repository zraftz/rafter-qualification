#!/usr/bin/env python3
"""Run a qualification profile and record its source, resolution, and logs."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
BASE = {
    "rafter", "rafter-runtime", "rafter-runtime-api", "rafter-storage",
    "rafter-crc32", "rafter-codec",
}
QUALIFICATION = BASE | {"rafter-app", "rafter-multiraft"}
STARTER = BASE | {"rafter-app", "rafter-service", "rafter-transport-tls"}
PROFILES = ("rust", "explore", "tla", "maelstrom", "starter")
MAELSTROM_PREFIX = "RAFTER_MAELSTROM_"
MAELSTROM_CRASH = MAELSTROM_PREFIX + "CRASH_AFTER_APP_PERSIST_ONCE"
MAELSTROM_RUNTIME_ENV = (
    "HOME", "TMPDIR", "LANG", "LC_ALL", "LC_CTYPE", "TZ",
)


def maelstrom_environment(caller):
    def number(setting, default, minimum=1):
        key = MAELSTROM_PREFIX + setting
        raw = caller.get(key, default)
        if not re.fullmatch(r"\+?[0-9]+", raw):
            raise ValueError(f"{key} must be an integer from {minimum} to {2**64 - 1}")
        digits = raw.removeprefix("+").lstrip("0") or "0"
        if len(digits) > 20 or not minimum <= int(digits) < 2**64:
            raise ValueError(f"{key} must be an integer from {minimum} to {2**64 - 1}")
        return digits

    election = number("ELECTION_TIMEOUT_TICKS", "5")
    membership_key = MAELSTROM_PREFIX + "MEMBERSHIP_PLAN"
    requested_membership = caller.get(membership_key, "")
    if requested_membership in ("", "none", "off", "disabled"):
        membership = "disabled"
    elif requested_membership in ("remove-last-voter", "remove_last_voter"):
        membership = "remove-last-voter"
    else:
        raise ValueError(f"{membership_key} must be disabled or remove-last-voter")

    # Preserve the workload runner's empty-value semantics. The Maelstrom
    # command parses these options, including relative concurrency such as 2n.
    settings = {
        "TIME_LIMIT": caller.get(MAELSTROM_PREFIX + "TIME_LIMIT") or "20",
        "RATE": caller.get(MAELSTROM_PREFIX + "RATE") or "100",
        "CONCURRENCY": caller.get(MAELSTROM_PREFIX + "CONCURRENCY") or "6",
        "ELECTION_TIMEOUT_TICKS": election,
        "HEARTBEAT_INTERVAL_TICKS": number("HEARTBEAT_INTERVAL_TICKS", "2"),
        "ANSWER_DEADLINE_TICKS": number("ANSWER_DEADLINE_TICKS", election),
        "TICK_INTERVAL_MS": number("TICK_INTERVAL_MS", "50", 5),
        "SNAPSHOT_EVERY": number("SNAPSHOT_EVERY", "0", 0),
        "MEMBERSHIP_PLAN": membership,
    }
    recorded = {MAELSTROM_PREFIX + name: value for name, value in settings.items()}
    # The node treats the flag's presence, even an empty value, as enabled.
    recorded[MAELSTROM_CRASH] = "1" if MAELSTROM_CRASH in caller else None
    unsupported = sorted(name for name in caller if name.startswith(MAELSTROM_PREFIX) and name not in recorded)
    if unsupported:
        raise ValueError("unsupported Maelstrom profile settings: " + ", ".join(unsupported))

    # Keep only the infrastructure needed to start the local distribution.
    # The receipt contains Rafter inputs alone, never the caller's environment.
    child = {name: caller[name] for name in MAELSTROM_RUNTIME_ENV if name in caller}
    child["PATH"] = os.pathsep.join(
        os.path.abspath(entry) for entry in caller.get("PATH", os.defpath).split(os.pathsep)
    )
    child.update((name, value) for name, value in recorded.items() if value is not None)
    return recorded, child


def output(command, directory=ROOT, **options):
    return subprocess.check_output(command, cwd=directory, text=True, **options).strip()


def digest(file):
    sha = hashlib.sha256()
    with file.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            sha.update(chunk)
    return sha.hexdigest()


def checked_graph(directory, pins, required):
    metadata = json.loads(output(["cargo", "metadata", "--locked", "--format-version", "1"], directory))
    expected = {
        package: f"git+{pin['url']}?rev={pin['rev']}#{pin['rev']}"
        for pin in pins.values()
        for package in pin["packages"]
    }
    features = {node["id"]: node["features"] for node in metadata["resolve"]["nodes"]}
    found = set()
    resolved = []
    for package in metadata["packages"]:
        name = package["name"]
        source = package["source"]
        if name in expected:
            if name in found or source != expected[name]:
                raise ValueError(f"unexpected resolution for {name}: {source}")
            found.add(name)
        resolved.append({
            "name": name, "version": package["version"], "source": source,
            "features": sorted(features.get(package["id"], [])),
        })
    if missing := required - found:
        raise ValueError("missing pinned packages: " + ", ".join(sorted(missing)))
    return {
        "lock_sha256": digest(directory / "Cargo.lock"),
        "pins_used": sorted(found),
        "packages": sorted(resolved, key=lambda row: (row["name"], row["version"], row["source"] or "")),
    }


def clean_revision(directory, expected=None):
    if output(["git", "status", "--porcelain", "--untracked-files=all"], directory):
        raise ValueError(f"qualification requires a clean checkout: {directory}")
    revision = output(["git", "rev-parse", "HEAD"], directory)
    if expected and revision != expected:
        raise ValueError(f"{directory} is at {revision}; expected {expected}")
    return revision


def rust_tools(directory):
    return {
        "rustc": output(["rustc", "--version", "--verbose"], directory),
        "cargo": output(["cargo", "--version"], directory),
    }


def plan(args, pins, evidence):
    profile = args.profile
    results = args.directory.resolve()
    target = str(results / "build")
    cargo = ["cargo"]
    if profile == "rust":
        test = cargo + ["test", "--locked", "--workspace", "--target-dir", target]
        return [(ROOT, test + ["--", "--list"], None), (ROOT, test, None)]
    if profile == "explore":
        command = cargo + [
            "run", "--release", "--locked", "--target-dir", target, "-p", "rafter-sim",
            "--bin", "rafter-model-check-fast", "--", "--profile", args.explore_profile,
        ]
        if args.seed:
            if args.explore_profile == "fast":
                raise ValueError("--seed requires an exploration profile with soak workloads")
            command.extend(["--seed", args.seed])
        return [(ROOT, command, None)]
    if profile == "tla":
        if args.tla_jar is None:
            raise ValueError("tla requires --tla-jar")
        jar = args.tla_jar.resolve(strict=True)
        evidence["tools"]["java"] = output(["java", "-version"], stderr=subprocess.STDOUT)
        evidence["tools"]["tla_jar_sha256"] = digest(jar)
        return [(ROOT, [str(ROOT / "scripts/run-tla.sh"), str(jar), args.tla_profile, str(results)], None)]
    if profile == "maelstrom":
        if not args.maelstrom:
            raise ValueError("maelstrom requires --maelstrom")
        launcher = shutil.which(args.maelstrom)
        if not launcher:
            raise ValueError(f"cannot find executable {args.maelstrom}")
        launcher = Path(launcher).resolve()
        distribution = launcher.parent / "lib/maelstrom.jar"
        if not distribution.is_file():
            raise ValueError(f"missing Maelstrom distribution jar: {distribution}")
        evidence["environment"], child_environment = maelstrom_environment(os.environ)
        evidence["tools"]["java"] = output(
            ["java", "-version"], stderr=subprocess.STDOUT, env=child_environment,
        )
        evidence["tools"]["maelstrom_launcher_sha256"] = digest(launcher)
        evidence["tools"]["maelstrom_jar_sha256"] = digest(distribution)
        return [
            (ROOT, cargo + ["build", "--locked", "--target-dir", target, "-p", "rafter-maelstrom", "--bin", "rafter-maelstrom"], None),
            (ROOT, [str(ROOT / "scripts/run-maelstrom.sh"), str(launcher),
                    str(results / "build/debug/rafter-maelstrom"), str(results)], child_environment),
        ]

    if args.starter is None:
        raise ValueError("starter requires --starter with a clean pinned checkout")
    if not 1024 <= args.base_port <= 65530:
        raise ValueError("starter base port must be in 1024..=65530")
    starter = args.starter.resolve()
    if results.is_relative_to(starter):
        raise ValueError("evidence must live outside the starter checkout")
    evidence["starter_revision"] = clean_revision(starter, pins["rafter-starter"]["rev"])
    evidence["starter_graph"] = checked_graph(starter, pins, STARTER)
    evidence["starter_tools"] = rust_tools(starter)
    evidence["starter_tools"]["openssl"] = output(["openssl", "version"], starter)
    return [
        (starter, cargo + ["build", "--locked", "--target-dir", target], None),
        (starter, [str(starter / "scripts/demo.sh"), str(results / "build/debug/rafter-starter"),
                   str(results / "cluster"), str(args.base_port)], None),
    ]


def run(args, evidence):
    directory = args.directory.resolve()
    if directory.is_relative_to(ROOT):
        raise ValueError("evidence must live outside the qualification checkout")
    evidence["qualification_revision"] = clean_revision(ROOT)
    commands = plan(args, evidence["pins"], evidence)
    directory.mkdir()
    evidence["commands"] = []
    status = 0
    for index, (cwd, command, environment) in enumerate(commands, start=1):
        log = directory / f"{index:02d}.log"
        print(f"Recording {' '.join(command)} in {log}", flush=True)
        with log.open("wb") as stream:
            try:
                status = subprocess.run(
                    command, cwd=cwd, stdout=stream, stderr=subprocess.STDOUT, env=environment,
                ).returncode
            except OSError as error:
                stream.write(f"{error}\n".encode())
                status = 127
        evidence["commands"].append({
            "cwd": str(cwd), "argv": command, "exit_code": status,
            "log": log.name, "sha256": digest(log),
        })
        if status:
            break
    evidence["exit_code"] = status
    (directory / "result.json").write_text(json.dumps(evidence, indent=2) + "\n", encoding="utf-8")
    return status if status >= 0 else 128 - status


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    subcommands = parser.add_subparsers(dest="command", required=True)
    describe = subcommands.add_parser("describe", help="verify exact Git pins and report locked resolution")
    describe.add_argument("--reference", action="store_true", help="verify the external consumer lockfile")
    runner = subcommands.add_parser("run", help="execute one profile and record its result")
    runner.add_argument("profile", choices=PROFILES)
    runner.add_argument("directory", type=Path, help="new output directory outside the source checkout")
    runner.add_argument(
        "--explore-profile", default="fast",
        choices=("fast", "raft-deep", "raft-soak", "raft-nightly", "raft-weekly"),
    )
    runner.add_argument("--seed", help="replay one or more comma-separated exploration seeds")
    runner.add_argument("--tla-jar", type=Path)
    runner.add_argument("--tla-profile", default="integration", choices=("integration", "core", "read", "snapshot", "membership", "trace", "nightly", "weekly"))
    runner.add_argument("--maelstrom")
    runner.add_argument("--starter", type=Path)
    runner.add_argument("--base-port", default=7100, type=int)
    args = parser.parse_args()
    pins = json.loads((ROOT / "components.json").read_text(encoding="utf-8"))
    reference = args.command == "describe" and args.reference
    workspace = ROOT / "reference" if reference else ROOT
    packages = STARTER | {"rafter-multiraft"} if reference else QUALIFICATION
    evidence = {
        "schema": 1,
        "pins": pins,
        "graph": checked_graph(workspace, pins, packages),
        "tools": rust_tools(workspace),
    }
    if args.command == "describe":
        print(json.dumps(evidence, indent=2))
        return 0
    evidence["profile"] = args.profile
    return run(args, evidence)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        sys.exit(f"qualification: {error}")
