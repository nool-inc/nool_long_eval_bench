import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from adapters import opencode
from fleet_run import install_opencode_nool_integration


class OpenCodeSetupTests(unittest.TestCase):
    @staticmethod
    def _write_installed_integration(root):
        opencode_root = (Path(root) / "nool_agent_home" / ".config" /
                         "opencode")
        skill_root = opencode_root / "skills" / "nool-commands"
        skill_root.mkdir(parents=True)
        (opencode_root / "opencode.json").write_text("{}")
        (skill_root / "SKILL.md").write_text("skill")
        (skill_root / "Commands.md").write_text("commands")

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
        with tempfile.TemporaryDirectory() as tmp:
            self._write_installed_integration(tmp)
            with mock.patch(
                    "fleet_run.subprocess.run",
                    return_value=subprocess.CompletedProcess(
                        [], 1, "failed", "")):
                with self.assertRaisesRegex(RuntimeError, "official Nool"):
                    install_opencode_nool_integration(Path(tmp), Path(tmp))

    def test_official_installer_uses_text_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            self._write_installed_integration(tmp)
            with mock.patch(
                    "fleet_run.subprocess.run",
                    return_value=subprocess.CompletedProcess(
                        [], 0, "installed", "")) as called:
                result = install_opencode_nool_integration(
                    Path(tmp), Path(tmp))
            self.assertIs(called.call_args.kwargs["text"], True)
            self.assertTrue(result["operator_config_isolated"])


if __name__ == "__main__":
    unittest.main()
