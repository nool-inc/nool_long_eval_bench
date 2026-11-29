import hashlib
import json
from pathlib import Path
import unittest

from workspace_metrics import (notice_lifecycle_metrics, outcome_metrics,
                               plan_quality)


TICKETS = [
    {"id": "a", "depends_on": [], "weight": 2},
    {"id": "b", "depends_on": ["a"]},
    {"id": "c", "depends_on": ["a"]},
    {"id": "d", "depends_on": ["b"]},
]
WAVES = [["a"], ["b", "c"], ["d"]]


class WorkspaceMetricsTests(unittest.TestCase):
    def test_evolution_protocol_is_pinned_and_blocks_paid_execution(self):
        root = Path(__file__).resolve().parents[1]
        protocol_path = root / "protocols" / "workspace_evolution_v2.json"
        protocol = json.loads(protocol_path.read_text())
        pinned = (root / "protocols" / "workspace_evolution_v2.sha256").read_text().split()[0]
        self.assertEqual(pinned, hashlib.sha256(protocol_path.read_bytes()).hexdigest())
        self.assertFalse(protocol["admission_gates"]["paid_execution_allowed"])
        self.assertIn("weighted_partial_credit", protocol["primary_endpoints"])
        self.assertIn("downstream_poisoned_tasks", protocol["primary_endpoints"])

    def test_plan_quality_rejects_dependency_in_same_wave(self):
        metric = plan_quality(TICKETS, [["a", "b"], ["c"], ["d"]])
        self.assertFalse(metric["ordering_valid"])
        self.assertEqual(metric["ordering_violations"], 1)

    def test_plan_quality_requires_exact_partition(self):
        with self.assertRaises(ValueError):
            plan_quality(TICKETS, [["a"], ["b", "c"]])

    def test_outcomes_distinguish_poisoning_from_isolated_failure(self):
        acceptance = {"a": False, "b": False, "c": True, "d": False}
        agents = {task_id: {"exit_code": 0, "wall_ms": 10}
                  for task_id in acceptance}
        metric = outcome_metrics(TICKETS, WAVES, acceptance, agents, 35, 4.0)
        self.assertEqual(metric["downstream_poisoned_task_ids"], ["b", "d"])
        self.assertEqual(metric["isolated_failed_task_ids"], ["a"])
        self.assertEqual(metric["weighted_partial_credit"], 0.2)
        self.assertEqual(metric["apparent_agent_success_but_rejected"], 3)
        self.assertEqual(metric["cost_per_accepted_task_usd"], 4.0)

    def test_notice_latencies_use_emission_process_and_done_times(self):
        items = [{"id": "n1", "notice": {"severity": "breaking",
                  "emitted_hlc": "1000"}, "replies": [
                  {"verdict": "done", "created_hlc": "1600"}]}]
        processed = [{"id": "n1", "severity": "breaking",
                      "processed_epoch_ms": 1200}]
        metric = notice_lifecycle_metrics(items, processed)
        self.assertEqual(metric["delivery_to_process_ms_median"], 200)
        self.assertEqual(metric["delivery_to_done_ms_median"], 600)


if __name__ == "__main__":
    unittest.main()
