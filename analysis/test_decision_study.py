import hashlib
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from decision_study import analyze_records  # noqa: E402


class DecisionStudyTests(unittest.TestCase):
    @staticmethod
    def _record(root, pair_id, arm, rate, classification="valid_agent_success"):
        evidence = root / f"{pair_id}-{arm}.tar.gz"
        evidence.write_bytes(f"{pair_id}-{arm}".encode())
        owned = {f"t{i}": i < int(rate * 10) for i in range(10)}
        return {
            "protocol": {"id": "test-protocol"},
            "model": "test-model",
            "phase": "confirmatory",
            "pair_id": pair_id,
            "arm": arm,
            "shuffle_seed": int(pair_id[1:]),
            "ticket_order": ["t1", "t2"],
            "attempt_classification": classification,
            "execution_ok": classification != "infrastructure_invalid",
            "owned_acceptance": owned,
            "cost_usd": 2.0,
            "workflow_wall_ms": 1000,
            "evidence_transcript_count": 1,
            "evidence_bundle_path": evidence.name,
            "evidence_bundle_sha256": hashlib.sha256(
                evidence.read_bytes()).hexdigest(),
        }

    def test_analysis_excludes_infrastructure_and_keeps_attempt_counts(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            records = []
            for index in range(20):
                pair_id = f"p{index}"
                records.append(self._record(
                    root, pair_id, "git_speckit", 0.5))
                records.append(self._record(
                    root, pair_id, "nool_tasks_sdd_aram",
                    0.7 if index else 0.9,
                    "infrastructure_invalid" if index == 0
                    else "valid_agent_success"))
            protocol = {
                "protocol_id": "test-protocol",
                "model_contract": {"requested_model": "test-model"},
                "primary_comparisons": [[
                    "git_speckit", "nool_tasks_sdd_aram"]],
                "sample_size_plan": {"confirmatory_pairs": 20},
                "decision_threshold": {
                    "minimum_worthwhile_owned_acceptance_improvement": 0.1,
                    "maximum_acceptable_cost_per_owned_acceptance_ratio": 1.2,
                    "maximum_acceptable_workflow_time_ratio": 1.2,
                },
            }

            report = analyze_records(
                records, protocol, root, seed=5, bootstrap_samples=1000)

            self.assertEqual(report["attempt_counts"]["confirmatory_attempts"], 40)
            self.assertEqual(report["attempt_counts"]["infrastructure_invalid"], 1)
            self.assertEqual(report["valid_paired_count"], 19)
            self.assertEqual(report["decision"], "inconclusive")
            self.assertEqual(len(report["excluded_pairs"]), 1)


if __name__ == "__main__":
    unittest.main()
