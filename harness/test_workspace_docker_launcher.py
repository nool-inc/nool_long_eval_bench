import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "run_workspace_v1_docker.py"
SPEC = importlib.util.spec_from_file_location("workspace_docker_launcher", SCRIPT)
launcher = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(launcher)


class WorkspaceDockerLauncherTests(unittest.TestCase):
    @mock.patch.object(launcher.subprocess, "run")
    def test_credentials_fail_closed_when_lifetime_is_below_one_arm(self, run):
        run.return_value.stdout = json.dumps({
            "AccessKeyId": "key", "SecretAccessKey": "secret",
            "SessionToken": "token", "Expiration": "2000-01-01T00:00:00+00:00",
        })
        with self.assertRaisesRegex(RuntimeError, "remaining"):
            launcher.credentials()

    def test_recorded_cost_honours_offset_and_unknown_cost(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "runs.jsonl"
            first = json.dumps({"cost_usd": 99}) + "\n"
            path.write_text(first + json.dumps({"cost_usd": 1.25}) + "\n"
                            + json.dumps({"cost_usd": None}) + "\n")
            with mock.patch.object(launcher, "RUNS", path):
                self.assertEqual(launcher.recorded_cost(len(first)), 1.25)

    @mock.patch.object(launcher, "credentials")
    @mock.patch.object(launcher.subprocess, "run")
    def test_docker_receives_credential_names_not_values(self, run, credentials):
        credentials.return_value = {
            "AWS_ACCESS_KEY_ID": "private-key", "AWS_SECRET_ACCESS_KEY": "private-secret",
            "AWS_SESSION_TOKEN": "private-token", "AWS_REGION": "us-east-1",
            "AWS_DEFAULT_REGION": "us-east-1",
        }
        run.return_value.returncode = 0
        execution = {"requested_model": "model", "agent_timeout_seconds": 600}
        self.assertEqual(launcher.run_arm("git_home_repo", 1, 101, execution), 0)
        command = run.call_args.args[0]
        rendered = " ".join(command)
        self.assertNotIn("private-key", rendered)
        self.assertNotIn("private-secret", rendered)
        self.assertIn("AWS_ACCESS_KEY_ID", command)
        self.assertEqual(run.call_args.kwargs["env"]["AWS_SESSION_TOKEN"], "private-token")


if __name__ == "__main__":
    unittest.main()
