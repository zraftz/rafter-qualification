#!/usr/bin/env python3
"""Bind an independently verified report to the exact release gate inputs."""

import hashlib
import json
import os
from pathlib import Path
import re
import subprocess


def read_json(path):
    return json.loads(path.read_bytes())


def digest(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def write_receipt(env):
    qualification_sha = env["QUALIFICATION_SHA"]
    tree = env["RAFTER_INVARIANT_SOURCE_TREE"]
    manifest_sha = env["MANIFEST_SHA"]
    lock_sha = env["LOCK_SHA"]
    profile = env["INVARIANT_PROFILE"]
    starter_graph_sha = env["STARTER_GRAPH_SHA256"]
    if not re.fullmatch(r"[0-9a-f]{64}", starter_graph_sha):
        raise ValueError("expected a SHA-256 digest for the starter dependency graph")
    workspace = Path(env["EXACT_INVARIANT_SOURCE"])
    artifact = Path(env["RUNNER_TEMP"]) / "verified-release-invariants"

    observed_tree = subprocess.check_output(
        ["git", "--no-replace-objects", "-C", workspace, "write-tree"], text=True,
    ).strip()
    subprocess.run(
        ["git", "--no-replace-objects", "-C", workspace, "diff-files", "--quiet", "--"],
        check=True,
    )
    source_path = workspace / "invariant-source.json"
    source = read_json(source_path)
    if (observed_tree != tree or source["schema"] != 1
            or source["qualification"]["commit"] != qualification_sha
            or source["release_manifest"]["sha256"] != manifest_sha
            or source["cargo_lock_sha256"] != lock_sha
            or digest(workspace / "Cargo.lock") != lock_sha):
        raise ValueError("verified source identity does not match the reviewed release inputs")

    report_path = artifact / "report" / f"{profile}.json"
    report = read_json(report_path)
    if (profile != "release" or report["profile"] != profile
            or report["source_ref"] != qualification_sha
            or report["summary"]["green"] != 44 or report["summary"]["total"] != 44
            or len(report["invariants"]) != 44):
        raise ValueError("expected the independently verified 44-green exact-release report")
    report_sha = digest(report_path)
    receipt = {
        "schema": 1,
        "qualification_sha": qualification_sha,
        "release_repo": env["RELEASE_REPO"],
        "release_sha": env["RELEASE_SHA"],
        "release_tag": env["RELEASE_TAG"],
        "release_manifest_sha256": manifest_sha,
        "composed_lock_sha256": lock_sha,
        "source_tree": tree,
        "profile": profile,
        "report_sha256": report_sha,
        "starter_graph_sha256": starter_graph_sha,
        "run_id": env["GITHUB_RUN_ID"],
        "run_attempt": env["GITHUB_RUN_ATTEMPT"],
    }
    (artifact / "invariant-source.json").write_bytes(source_path.read_bytes())
    (artifact / "invariant-gate-receipt.json").write_text(
        json.dumps(receipt, indent=2, sort_keys=True) + "\n",
    )
    outputs = (
        "qualification_sha", "release_sha", "release_manifest_sha256",
        "composed_lock_sha256", "source_tree", "report_sha256", "starter_graph_sha256",
    )
    with Path(env["GITHUB_OUTPUT"]).open("a") as output:
        for name in outputs:
            output.write(f"{name}={receipt[name]}\n")


if __name__ == "__main__":
    write_receipt(os.environ)
