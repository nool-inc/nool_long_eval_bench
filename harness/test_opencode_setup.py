import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from adapters import opencode
from fleet_run import install_opencode_nool_integration


class OpenCodeSetupTests(unittest.TestCase):
    def test_treatment_config_is_passed_to_opencode(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            transcript = root / "events.jsonl"
            completed = subprocess.CompletedProcess(
                [], 0, json.dumps({
                    "type": "step_finish",
                    "part": {"tokens": {"input": 1, "output": 1},
                             "cost": 0.0},
                }) + "\n", "")
            with mock.patch.object(opencode.subprocess, "run",
                                   return_value=completed) as called:
                opencode.run(root, "test", "provider/model", 1, 1,
                             transcript, {
                                 "PATH": "/bin",
                                 "BENCH_OPENCODE_CONFIG_HOME": "/isolated/nool",
                             })
            self.assertEqual(called.call_args.kwargs["env"]["XDG_CONFIG_HOME"],
                             "/isolated/nool")

    def test_failed_official_installer_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch(
                "fleet_run.subprocess.run",
                return_value=subprocess.CompletedProcess([], 1, "failed", "")):
            with self.assertRaisesRegex(RuntimeError, "official Nool"):
                install_opencode_nool_integration(Path(tmp), Path(tmp))


if __name__ == "__main__":
    unittest.main()
