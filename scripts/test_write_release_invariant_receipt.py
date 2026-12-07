#!/usr/bin/env python3
"""Check that release receipt publication fails closed on identity drift."""

import importlib.util
import json
from pathlib import Path
import subprocess
import tempfile
import unittest

SCRIPT = Path(__file__).with_name("write-release-invariant-receipt.py")
SPEC = importlib.util.spec_from_file_location("release_invariant_receipt", SCRIPT)
RECEIPT = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(RECEIPT)


class ReleaseInvariantReceiptTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.source = self.root / "source"
        self.artifact = self.root / "verified-release-invariants"
        self.report = self.artifact / "report" / "release.json"
        self.source.mkdir()
        self.report.parent.mkdir(parents=True)
        self.git("init", "-q")
        self.source.joinpath("Cargo.lock").write_text("reviewed lock\n")
        lock_sha = RECEIPT.digest(self.source / "Cargo.lock")
        self.manifest_sha = "a" * 64
        self.qualification_sha = "b" * 40
        self.source.joinpath("invariant-source.json").write_text(json.dumps({
            "schema": 1,
            "qualification": {"commit": self.qualification_sha},
            "release_manifest": {"sha256": self.manifest_sha},
            "cargo_lock_sha256": lock_sha,
        }))
        self.git("add", "--", ".")
        self.env = {
            "QUALIFICATION_SHA": self.qualification_sha,
            "RAFTER_INVARIANT_SOURCE_TREE": self.git("write-tree").strip(),
            "MANIFEST_SHA": self.manifest_sha,
            "LOCK_SHA": lock_sha,
            "STARTER_GRAPH_SHA256": "e" * 64,
            "INVARIANT_PROFILE": "release",
            "EXACT_INVARIANT_SOURCE": str(self.source),
            "RUNNER_TEMP": str(self.root),
            "RELEASE_REPO": "zraftz/releases",
            "RELEASE_SHA": "c" * 40,
            "RELEASE_TAG": "v0.0.2-alpha.4",
            "GITHUB_RUN_ID": "123",
            "GITHUB_RUN_ATTEMPT": "1",
            "GITHUB_OUTPUT": str(self.root / "outputs"),
        }

    def git(self, *args):
        return subprocess.check_output(["git", "-C", self.source, *args], text=True)

    def report_with_green_count(self, count):
        self.report.write_text(json.dumps({
            "profile": "release",
            "source_ref": self.qualification_sha,
            "summary": {"green": count, "total": 44},
            "invariants": [None] * 44,
        }))

    def test_writes_a_receipt_only_for_full_matching_evidence(self):
        self.report_with_green_count(44)
        RECEIPT.write_receipt(self.env)
        result = RECEIPT.read_json(self.artifact / "invariant-gate-receipt.json")
        self.assertEqual(result["source_tree"], self.env["RAFTER_INVARIANT_SOURCE_TREE"])
        self.assertEqual(result["report_sha256"], RECEIPT.digest(self.report))
        self.assertEqual(result["composed_lock_sha256"], self.env["LOCK_SHA"])
        graph_sha = self.env["STARTER_GRAPH_SHA256"]
        self.assertEqual(result["starter_graph_sha256"], graph_sha)
        outputs = Path(self.env["GITHUB_OUTPUT"]).read_text().splitlines()
        self.assertIn(f"starter_graph_sha256={graph_sha}", outputs)

    def test_rejects_a_malformed_graph_digest(self):
        self.report_with_green_count(44)
        with self.assertRaisesRegex(ValueError, "starter dependency graph"):
            RECEIPT.write_receipt({**self.env, "STARTER_GRAPH_SHA256": "g" * 64})
        self.assertFalse((self.artifact / "invariant-gate-receipt.json").exists())

    def test_rejects_a_report_without_all_invariants_green(self):
        self.report_with_green_count(43)
        with self.assertRaisesRegex(ValueError, "44-green"):
            RECEIPT.write_receipt(self.env)
        self.assertFalse((self.artifact / "invariant-gate-receipt.json").exists())

    def test_rejects_a_different_manifest_identity(self):
        self.report_with_green_count(44)
        with self.assertRaisesRegex(ValueError, "reviewed release inputs"):
            RECEIPT.write_receipt({**self.env, "MANIFEST_SHA": "d" * 64})
        self.assertFalse((self.artifact / "invariant-gate-receipt.json").exists())


if __name__ == "__main__":
    unittest.main()
