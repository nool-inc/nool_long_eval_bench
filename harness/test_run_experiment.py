import unittest
from unittest import mock

import run_experiment


class IntegrationEvidenceTests(unittest.TestCase):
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
