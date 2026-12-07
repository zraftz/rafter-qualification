#!/usr/bin/env python3
"""Test source projection without network access or synthesizing a commit."""

import importlib.util
import json
from pathlib import Path
import subprocess
import tempfile
import unittest

SCRIPT = Path(__file__).with_name("compose-invariant-source.py")
SPEC = importlib.util.spec_from_file_location("invariant_source", SCRIPT)
COMPOSER = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(COMPOSER)


class InvariantSourceTest(unittest.TestCase):
    def test_release_manifest_requires_all_exact_pins_and_v1(self):
        manifest = {
            "schema": 1,
            "wire_format": 1,
            "storage_format": 1,
            "revisions": {name: "a" * 40 for name in COMPOSER.RELEASE_REPOS},
        }
        def validate():
            return COMPOSER.release_manifest(json.dumps(manifest))
        self.assertEqual(validate(), manifest)
        manifest["revisions"]["rafter"] = "main"
        with self.assertRaisesRegex(ValueError, "exact lowercase Git commit"):
            validate()
        manifest["revisions"]["rafter"] = "a" * 40
        manifest["wire_format"] = True
        with self.assertRaisesRegex(ValueError, "format v1"):
            validate()

    def test_tree_preserves_exact_raw_blobs_and_exec_mode(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            COMPOSER.git(root, "init", "--quiet", "--object-format=sha1")

            def git_input(args, data):
                return subprocess.check_output(
                    ["git", "-C", str(root), *args], input=data, env=COMPOSER.GIT_ENV,
                ).strip()
            payload = b"raw bytes\r\n"
            blob = git_input(["hash-object", "-w", "--stdin"], payload)
            tree = git_input(["mktree"], b"100755 blob " + blob + b"\tfixture\n")
            target = root / "copy"
            COMPOSER.copy_tree(root, tree.decode(), target)
            fixture = target / "fixture"
            self.assertEqual(fixture.read_bytes(), payload)
            self.assertEqual(fixture.stat().st_mode & 0o777, 0o755)
            symlink = git_input(["mktree"], b"120000 blob " + blob + b"\tlink\n")
            with self.assertRaisesRegex(ValueError, "unsupported tracked file mode"):
                COMPOSER.copy_tree(root, symlink.decode(), root / "rejected")

    def test_localization_preserves_features_and_rejects_wrong_owner(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "Cargo.toml"
            line = 'rafter = { git = "https://github.com/zraftz/rafter.git", rev = "' + "a" * 40
            path.write_text(line + '", default-features = false }\n')
            COMPOSER.localize_dependencies(path, "../")
            self.assertEqual(path.read_text(), 'rafter = { path = "../rafter", default-features = false }\n')
            path.write_text(line.replace("/rafter.git", "/rafter-app.git") + '" }\n')
            with self.assertRaisesRegex(ValueError, "unexpected Git dependency"):
                COMPOSER.localize_dependencies(path, "../")


if __name__ == "__main__":
    unittest.main()
