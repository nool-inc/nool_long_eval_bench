import tempfile
import unittest
from pathlib import Path

from study_budget import record_spend, recorded_spend


class StudyBudgetTests(unittest.TestCase):
    def test_sums_only_matching_protocol_and_model(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "spend.jsonl"
            record_spend("protocol-a", "model-a", "run-1", 1.25,
                         "valid_agent_success", path)
            record_spend("protocol-a", "model-b", "run-2", 7.0,
                         "valid_agent_success", path)
            record_spend("protocol-b", "model-a", "run-3", 9.0,
                         "valid_agent_success", path)

            total, unknown = recorded_spend("protocol-a", "model-a", path)

            self.assertEqual(total, 1.25)
            self.assertEqual(unknown, [])

    def test_unknown_cost_is_reported_as_a_blocker(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "spend.jsonl"
            record_spend("protocol-a", "model-a", "run-1", None,
                         "infrastructure_invalid", path)

            total, unknown = recorded_spend("protocol-a", "model-a", path)

            self.assertEqual(total, 0)
            self.assertEqual(unknown, ["run-1"])


if __name__ == "__main__":
    unittest.main()
