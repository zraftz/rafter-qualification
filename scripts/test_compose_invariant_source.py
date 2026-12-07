#!/usr/bin/env python3
"""Test source projection without network access or synthesizing a commit."""

import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

SCRIPT = Path(__file__).with_name("compose-invariant-source.py")
SPEC = importlib.util.spec_from_file_location("invariant_source", SCRIPT)
COMPOSER = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(COMPOSER)

RECEIPT_SCRIPT = Path(__file__).with_name("write-release-invariant-receipt.py")
RECEIPT_SPEC = importlib.util.spec_from_file_location("invariant_receipt", RECEIPT_SCRIPT)
RECEIPT_WRITER = importlib.util.module_from_spec(RECEIPT_SPEC)
RECEIPT_SPEC.loader.exec_module(RECEIPT_WRITER)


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

    def test_composed_marker_is_tracked_and_accepted_by_the_release_receipt_writer(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            projected = root / "projected"
            lock = root / "Cargo.lock"
            lock.write_text("version = 4\npackage = []\n")
            qualification = COMPOSER.git(COMPOSER.ROOT, "rev-parse", "HEAD").decode().strip()
            qualification_tree = COMPOSER.tree_at(COMPOSER.ROOT, qualification)
            manifest = root / "manifest.json"
            manifest.write_text(json.dumps({
                "schema": 1,
                "wire_format": 1,
                "storage_format": 1,
                "revisions": {name: qualification for name in COMPOSER.RELEASE_REPOS},
            }))

            def materialize_fixture(_repo, _tree, destination):
                destination.mkdir(parents=True, exist_ok=True)
                if destination == projected:
                    (destination / "Cargo.toml").write_text(
                        "[workspace]\nmembers = []\n\n[workspace.dependencies]\n"
                    )
                    (destination / "Cargo.lock").write_bytes(lock.read_bytes())
                    (destination / "components.json").write_text(json.dumps({
                        "rafter-multiraft": {"rev": qualification},
                    }))
                else:
                    (destination / "Cargo.toml").write_text(
                        f'[package]\nname = "{destination.name}"\nversion = "0.1.0"\n'
                    )

            args = SimpleNamespace(
                release_manifest=manifest,
                cargo_lock=lock,
                output=projected,
                source_root=None,
                check_cargo=False,
            )
            with (patch.object(COMPOSER, "source_location", return_value=COMPOSER.ROOT),
                  patch.object(COMPOSER, "tree_at", return_value=qualification_tree),
                  patch.object(COMPOSER, "copy_tree", side_effect=materialize_fixture)):
                tree = COMPOSER.compose(args, root)

            marker = COMPOSER.git(projected, "show", f"{tree}:invariant-source.json")
            self.assertEqual(marker, (projected / "invariant-source.json").read_bytes())
            self.assertEqual(json.loads(marker)["schema"], 1)

            artifact = root / "verified-release-invariants"
            (artifact / "report").mkdir(parents=True)
            (artifact / "report" / "release.json").write_text(json.dumps({
                "profile": "release",
                "source_ref": qualification,
                "summary": {"green": 44, "total": 44},
                "invariants": [{}] * 44,
            }))
            RECEIPT_WRITER.write_receipt({
                "QUALIFICATION_SHA": qualification,
                "RAFTER_INVARIANT_SOURCE_TREE": tree,
                "MANIFEST_SHA": hashlib.sha256(manifest.read_bytes()).hexdigest(),
                "LOCK_SHA": hashlib.sha256(lock.read_bytes()).hexdigest(),
                "STARTER_GRAPH_SHA256": "c" * 64,
                "INVARIANT_PROFILE": "release",
                "EXACT_INVARIANT_SOURCE": str(projected),
                "RUNNER_TEMP": str(root),
                "RELEASE_REPO": "zraftz/releases",
                "RELEASE_SHA": qualification,
                "RELEASE_TAG": "v0.0.1",
                "GITHUB_RUN_ID": "1",
                "GITHUB_RUN_ATTEMPT": "1",
                "GITHUB_OUTPUT": str(root / "outputs"),
            })
            self.assertEqual((artifact / "invariant-source.json").read_bytes(), marker)
            self.assertEqual(
                json.loads((artifact / "invariant-gate-receipt.json").read_bytes())["source_tree"],
                tree,
            )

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


    def test_qualification_test_dependency_requires_identical_pinned_sources(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "Cargo.toml"
            name = "rafter-invariant-test"
            pinned = "a" * 40
            selected = "b" * 40
            line = (
                f'{name} = {{ git = "https://github.com/zraftz/rafter-qualification.git", '
                f'rev = "{pinned}" }}\n'
            )
            path.write_text(line)
            with patch.object(COMPOSER, "tree_at", side_effect=["old", "changed"]):
                with self.assertRaisesRegex(ValueError, "differs from the selected"):
                    COMPOSER.localize_dependencies(path, "../", selected)
            self.assertEqual(path.read_text(), line)
            with patch.object(COMPOSER, "tree_at", return_value="same") as tree:
                COMPOSER.localize_dependencies(path, "../", selected)
            self.assertEqual(path.read_text(), f'{name} = {{ path = "../{name}" }}\n')
            self.assertEqual(
                [call.args[1] for call in tree.call_args_list],
                [f"{pinned}:crates/{name}", f"{selected}:crates/{name}"],
            )


    def test_upstream_workspace_helper_alias_needs_the_exact_git_definition(self):
        name = "rafter-invariant-test"
        package = {"dev-dependencies": {name: {"workspace": True}}}
        pinned = "a" * 40
        selected = "b" * 40
        dependencies = {
            name: {"git": "https://github.com/zraftz/rafter-qualification.git", "rev": pinned}
        }
        with self.assertRaisesRegex(ValueError, "unsupported upstream workspace definition"):
            COMPOSER.inherited_qualification_aliases(package, {}, selected)
        with patch.object(COMPOSER, "tree_at", return_value="same") as tree:
            aliases = COMPOSER.inherited_qualification_aliases(
                package, {"workspace": {"dependencies": dependencies}}, selected,
            )
        self.assertEqual(aliases, {name})
        self.assertEqual(
            [call.args[1] for call in tree.call_args_list],
            [f"{pinned}:crates/{name}", f"{selected}:crates/{name}"],
        )


if __name__ == "__main__":
    unittest.main()
