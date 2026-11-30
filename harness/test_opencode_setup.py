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
            run_call = called.call_args_list[0]
            self.assertEqual(run_call.kwargs["env"]["XDG_CONFIG_HOME"],
                             "/isolated/nool")
            self.assertIn("opencode_bench_data_",
                          run_call.kwargs["env"]["XDG_DATA_HOME"])

    def test_run_uses_supported_cli_flags_and_isolated_working_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            transcript = root / "events.jsonl"
            completed = subprocess.CompletedProcess([], 0, "", "")
            with mock.patch.object(opencode.subprocess, "run",
                                   return_value=completed) as called:
                opencode.run(root, "smoke prompt", "provider/model", 1, 1,
                             transcript, {"PATH": "/bin"})
            run_call = called.call_args_list[0]
            cmd = run_call.args[0]
            self.assertEqual(cmd[:2], ["opencode", "run"])
            self.assertEqual(cmd[-1], "smoke prompt")
            self.assertNotIn("--dir", cmd)
            self.assertEqual(run_call.kwargs["cwd"], str(root))
            self.assertEqual(run_call.kwargs["env"]["PWD"], str(root))

    def test_session_export_attests_actual_provider_model(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            transcript = root / "events.jsonl"
            events = json.dumps({
                "type": "step_finish", "sessionID": "session-1",
                "part": {"tokens": {"input": 1, "output": 1}, "cost": 0.1},
            }) + "\n"
            export = json.dumps({
                "info": {"model": {
                    "id": "us.anthropic.claude-sonnet-4-6",
                    "providerID": "amazon-bedrock",
                }},
                "messages": [{
                    "model": {
                        "id": "us.anthropic.claude-sonnet-4-6",
                        "providerID": "amazon-bedrock",
                    },
                }],
            })
            completed = [
                subprocess.CompletedProcess([], 0, events, ""),
                subprocess.CompletedProcess([], 0, export, ""),
            ]
            with mock.patch.object(opencode.subprocess, "run",
                                   side_effect=completed) as called:
                result = opencode.run(
                    root, "test",
                    "amazon-bedrock/us.anthropic.claude-sonnet-4-6", 1, 1,
                    transcript, {"PATH": "/bin"})
            self.assertEqual(result["session_id"], "session-1")
            self.assertEqual(result["model_reported"],
                             "amazon-bedrock/us.anthropic.claude-sonnet-4-6")
            self.assertTrue(result["model_identity_matches"])
            self.assertIsNone(result["model_attestation_error"])
            self.assertEqual(called.call_args_list[1].args[0],
                             ["opencode", "session", "export", "--sanitize",
                              "session-1"])

    def test_specific_shell_allows_follow_catch_all(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = opencode._permission_config(tmp)
            rules = json.loads(path.read_text())["permission"]["bash"]
        self.assertEqual(next(iter(rules)), "*")
        self.assertEqual(rules["*"], "ask")
        for pattern in opencode.ALLOWED_BASH:
            self.assertEqual(rules[pattern], "allow")

    def test_allow_all_bash_profile_is_explicit(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = opencode._permission_config(tmp, allow_all_bash=True)
            permission = json.loads(path.read_text())["permission"]
        self.assertEqual(permission["bash"], "allow")

    def test_run_selects_allow_all_only_for_explicit_profile(self):
        raw = json.dumps({
            "type": "step_finish",
            "part": {"tokens": {"input": 1, "output": 1}},
        }) + "\n"
        completed = subprocess.CompletedProcess([], 0, raw, "")
        for value, expected in ((None, False), ("1", True)):
            with self.subTest(value=value), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                transcript = root / "events.jsonl"
                env = {"PATH": "/bin"}
                if value is not None:
                    env["BENCH_OPENCODE_ALLOW_ALL_BASH"] = value
                with mock.patch.object(opencode.subprocess, "run",
                                       return_value=completed), \
                     mock.patch.object(opencode, "_permission_config",
                                       wraps=opencode._permission_config) as config:
                    opencode.run(root, "test", "provider/model", 1, 1,
                                 transcript, env)
                config.assert_called_once_with(root, allow_all_bash=expected)

    def test_allow_all_selector_requires_exact_opt_in(self):
        self.assertTrue(opencode._allow_all_bash(
            {"BENCH_OPENCODE_ALLOW_ALL_BASH": "1"}))
        for value in (None, "0", "true", "allow"):
            env = {} if value is None else {
                "BENCH_OPENCODE_ALLOW_ALL_BASH": value}
            self.assertFalse(opencode._allow_all_bash(env))

    def test_each_worker_gets_private_data_with_auth_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data = root / "shared" / "opencode"
            data.mkdir(parents=True)
            (data / "auth.json").write_text('{"provider":"credential"}')
            (data / "opencode.db").write_text("shared database")
            homes = [Path(opencode._isolated_data_home({
                "XDG_DATA_HOME": str(root / "shared")
            })) for _ in range(2)]
            self.assertNotEqual(homes[0], homes[1])
            for home in homes:
                self.assertEqual((home / "opencode" / "auth.json").read_text(),
                                 '{"provider":"credential"}')
                self.assertFalse((home / "opencode" / "opencode.db").exists())

    def test_transcript_digest_is_recorded(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            transcript = root / "events.jsonl"
            raw = json.dumps({
                "type": "step_finish",
                "part": {"tokens": {"input": 1, "output": 1}},
            }) + "\n"
            completed = subprocess.CompletedProcess([], 0, raw, "")
            with mock.patch.object(opencode.subprocess, "run",
                                   return_value=completed):
                result = opencode.run(root, "test", "provider/model", 1, 1,
                                      transcript, {"PATH": "/bin"})
            self.assertEqual(result["transcript_bytes"], len(raw.encode()))
            self.assertEqual(len(result["transcript_sha256"]), 64)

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
