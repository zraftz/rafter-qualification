"""Check the profile planner and evidence without building or running Maelstrom."""

import argparse
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import qualify


class MaelstromEnvironmentTest(unittest.TestCase):
    def test_defaults_are_passed_and_recorded_without_ambient_settings(self):
        evidence, child = qualify.maelstrom_environment({
            "PATH": "/usr/bin",
            "JAVA_TOOL_OPTIONS": "ambient",
            "UNRELATED_TOKEN": "unrelated",
        })

        self.assertEqual(evidence, {
            "RAFTER_MAELSTROM_TIME_LIMIT": "20",
            "RAFTER_MAELSTROM_RATE": "100",
            "RAFTER_MAELSTROM_CONCURRENCY": "6",
            "RAFTER_MAELSTROM_ELECTION_TIMEOUT_TICKS": "5",
            "RAFTER_MAELSTROM_HEARTBEAT_INTERVAL_TICKS": "2",
            "RAFTER_MAELSTROM_ANSWER_DEADLINE_TICKS": "5",
            "RAFTER_MAELSTROM_TICK_INTERVAL_MS": "50",
            "RAFTER_MAELSTROM_SNAPSHOT_EVERY": "0",
            "RAFTER_MAELSTROM_MEMBERSHIP_PLAN": "disabled",
            "RAFTER_MAELSTROM_CRASH_AFTER_APP_PERSIST_ONCE": None,
        })
        self.assertEqual(child, {
            "PATH": "/usr/bin",
            **{name: value for name, value in evidence.items() if value is not None},
        })

    def test_node_overrides_get_canonical_values(self):
        inputs = {
            "RAFTER_MAELSTROM_ELECTION_TIMEOUT_TICKS": "+007",
            "RAFTER_MAELSTROM_MEMBERSHIP_PLAN": "remove_last_voter",
            "RAFTER_MAELSTROM_CRASH_AFTER_APP_PERSIST_ONCE": "",
        }
        first, _ = qualify.maelstrom_environment(inputs)
        second, child = qualify.maelstrom_environment({
            **inputs, "RAFTER_MAELSTROM_SNAPSHOT_EVERY": "1",
        })

        self.assertNotEqual(first, second)
        self.assertEqual(second["RAFTER_MAELSTROM_SNAPSHOT_EVERY"], "1")
        self.assertEqual(second["RAFTER_MAELSTROM_ANSWER_DEADLINE_TICKS"], "7")
        self.assertEqual(second["RAFTER_MAELSTROM_MEMBERSHIP_PLAN"], "remove-last-voter")
        self.assertEqual(second["RAFTER_MAELSTROM_CRASH_AFTER_APP_PERSIST_ONCE"], "1")
        self.assertTrue(all(child[name] == value for name, value in second.items()))

    def test_rejects_a_caller_state_directory_without_disclosing_it(self):
        with self.assertRaisesRegex(ValueError, "RAFTER_MAELSTROM_ROOT") as caught:
            qualify.maelstrom_environment({"RAFTER_MAELSTROM_ROOT": "/private-value"})
        self.assertNotIn("/private-value", str(caught.exception))

    def test_receipt_matches_sanitized_java_probe_and_test_command(self):
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            launcher = directory / "maelstrom"
            launcher.touch()
            launcher.chmod(0o755)
            (directory / "lib").mkdir()
            (directory / "lib" / "maelstrom.jar").touch()
            args = argparse.Namespace(
                profile="maelstrom", directory=directory / "evidence", maelstrom=str(launcher),
            )
            with (
                patch.dict(os.environ, {
                    "PATH": "/usr/bin",
                    "RAFTER_MAELSTROM_SNAPSHOT_EVERY": "1",
                    "UNRELATED_TOKEN": "unrelated",
                    "JAVA_TOOL_OPTIONS": "ambient",
                }, clear=True),
                patch.object(qualify, "clean_revision", return_value="revision"),
                patch.object(qualify, "output", return_value="openjdk 21") as version,
                patch.object(
                    qualify.subprocess, "run", return_value=subprocess.CompletedProcess([], 0),
                ) as command,
            ):
                self.assertEqual(qualify.run(args, {"pins": {}, "tools": {}}), 0)

            result = json.loads((args.directory / "result.json").read_text(encoding="utf-8"))
            java_env = version.call_args.kwargs["env"]
            self.assertIsNone(command.call_args_list[0].kwargs["env"])
            self.assertEqual(command.call_args_list[1].kwargs["env"], java_env)
            self.assertEqual(java_env["RAFTER_MAELSTROM_SNAPSHOT_EVERY"], "1")
            self.assertNotIn("UNRELATED_TOKEN", java_env)
            self.assertNotIn("JAVA_TOOL_OPTIONS", java_env)
            self.assertEqual(result["environment"]["RAFTER_MAELSTROM_SNAPSHOT_EVERY"], "1")
            self.assertNotIn("PATH", result["environment"])


if __name__ == "__main__":
    unittest.main()
