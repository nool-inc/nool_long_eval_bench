import tempfile
import unittest
from pathlib import Path
from unittest import mock

import run_experiment
import fleet_run


class IntegrationEvidenceTests(unittest.TestCase):
    def test_opencode_stderr_rate_limit_is_detected(self):
        result = {
            "stderr_tail": (
                '{"error":{"type":"provider.rate-limit",'
                '"message":"Too many requests, please wait before trying again.",'
                '"status":429}}')
        }

        self.assertTrue(fleet_run.adapter_result_rate_limited(result))
        self.assertFalse(fleet_run.adapter_result_rate_limited({
            "stderr_tail": '{"type":"step_finish","status":"allowed"}'
        }))

    def test_fleet_attempt_classification_separates_infrastructure(self):
        base = {
            "execution_ok": True,
            "harness": "opencode",
            "agents": {"t1": {"model_identity_matches": True}},
            "owned_acceptance": {"t1": True},
        }
        self.assertEqual(
            fleet_run.classify_fleet_attempt(base), "valid_agent_success")
        failed = dict(base, owned_acceptance={"t1": False})
        self.assertEqual(
            fleet_run.classify_fleet_attempt(failed), "valid_agent_failure")
        invalid = dict(base, evidence_error="missing transcript")
        self.assertEqual(
            fleet_run.classify_fleet_attempt(invalid), "infrastructure_invalid")
        mismatch = dict(base, agents={
            "t1": {"model_identity_matches": False}})
        self.assertEqual(
            fleet_run.classify_fleet_attempt(mismatch), "infrastructure_invalid")
        carrier_failure = dict(base, integration=[{
            "merge_tail": [
                "Error: Binary (non-UTF-8) files in proposal: .nool/knot.bin"
            ]
        }])
        self.assertEqual(
            fleet_run.classify_fleet_attempt(carrier_failure),
            "infrastructure_invalid")

    def test_scoring_copies_nested_hidden_tests_and_removes_them(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            task_root = root / "task"
            hidden = task_root / "hidden_tests" / "accept" / "t101"
            workspace = root / "workspace"
            hidden.mkdir(parents=True)
            workspace.mkdir()
            test_file = hidden / "t101_test.go"
            test_file.write_text("package t101\n")
            task = {"dir": task_root}
            target = workspace / "accept" / "t101" / "t101_test.go"

            def verify_hidden_tests_are_present(command, cwd, **kwargs):
                self.assertEqual(cwd, workspace)
                self.assertTrue(target.is_file())
                return 0, "ok"

            with mock.patch.object(
                    run_experiment, "sh",
                    side_effect=verify_hidden_tests_are_present) as mocked:
                result = run_experiment.score(task, workspace)

            self.assertEqual(mocked.call_count, 2)
            self.assertTrue(result["build_ok"])
            self.assertTrue(result["tests_ok"])
            self.assertFalse(target.exists())
            self.assertFalse((workspace / "accept" / "t101").exists())

    def test_scoring_refuses_empty_hidden_test_tree(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            task_root = root / "task"
            (task_root / "hidden_tests").mkdir(parents=True)
            workspace = root / "workspace"
            workspace.mkdir()

            with self.assertRaisesRegex(FileNotFoundError, "hidden tests missing"):
                run_experiment.score({"dir": task_root}, workspace)

    def test_integration_classification_covers_each_outcome(self):
        cases = (
            (0, False, "merged", "landed"),
            (1, True, "merge conflict", "conflict"),
            (1, False, "Already up to date.", "no_op"),
            (1, False, "permission denied", "integration_error"),
        )
        for code, conflicted, output, expected in cases:
            with self.subTest(expected=expected):
                self.assertEqual(
                    run_experiment.classify_integration(
                        code, conflicted, output),
                    expected,
                )

    def test_merge_cleanliness_requires_success_and_no_conflict(self):
        self.assertTrue(run_experiment.merge_is_clean(0, False))
        self.assertFalse(run_experiment.merge_is_clean(1, False))
        self.assertFalse(run_experiment.merge_is_clean(0, True))
        self.assertFalse(run_experiment.merge_is_clean(1, True))

    def test_nool_noop_keeps_merge_tail_and_classification(self):
        responses = [
            (1, "Already up to date.\nnothing to commit, working tree clean"),
            (0, ""),
        ]
        with mock.patch.object(run_experiment, "sh", side_effect=responses):
            result = run_experiment.integrate("/tmp/ws", "nool", 1)
        self.assertFalse(result[0]["clean"])
        self.assertEqual(result[0]["classification"], "no_op")
        self.assertIn("nothing to commit", "\n".join(result[0]["merge_tail"]))

    def test_git_conflict_is_classified(self):
        responses = [
            (1, "merge conflict"),
            (0, "UU redux.go"),
            (0, "aborted"),
        ]
        with mock.patch.object(run_experiment, "sh", side_effect=responses):
            result = run_experiment.integrate("/tmp/ws", "git", 1)
        self.assertFalse(result[0]["clean"])
        self.assertEqual(result[0]["classification"], "conflict")

    def test_successful_merge_is_clean_and_landed(self):
        responses = [(0, "merged"), (0, "")]
        with mock.patch.object(run_experiment, "sh", side_effect=responses):
            result = run_experiment.integrate("/tmp/ws", "git", 1)
        self.assertTrue(result[0]["clean"])
        self.assertEqual(result[0]["classification"], "landed")


if __name__ == "__main__":
    unittest.main()
