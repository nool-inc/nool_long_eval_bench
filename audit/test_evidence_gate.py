import copy
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from evidence_gate import audit


def write_protocol(root: Path, minimum=2):
    protocol = {
        "protocol_id": "test-v1", "status": "frozen", "primary_unit": "run",
        "minimum_repetitions_per_arm_cell": minimum,
        "primary_comparisons": [["git", "nool"]],
        "required_metrics": ["acceptance", "acceptance_conditional", "wall_ms",
                             "cost_usd", "throughput_accepted_per_min",
                             "final_health", "integration", "owned_acceptance",
                             "workflow_wall_ms", "throughput_owned_per_min",
                             "workflow_throughput_owned_per_min",
                             "cost_per_owned_acceptance_usd", "task_ledger_metrics",
                             "policy_metrics", "dependency_metrics",
                             "pair_id", "ticket_order"],
        "analysis_rules": {
            "exclude_scripted_adapter_from_evidence": True,
            "require_pair_id_match_for_primary_comparisons": True,
            "stratify_by": ["repository", "language", "corpus", "n_workers",
                            "model", "harness", "ticket_tier", "footprint_source",
                            "footprint_noise"],
        },
    }
    path = root / "protocol.json"
    path.write_text(json.dumps(protocol, sort_keys=True))
    path.with_suffix(".sha256").write_text(hashlib.sha256(path.read_bytes()).hexdigest() + "\n")
    return path, protocol


def record(arm="git", run_id="g1", protocol=None, digest=""):
    return {
        "evidence_schema": "fleet-run/v2",
        "run_id": run_id, "arm": arm, "repository": "buyer/repo", "language": "go",
        "source_kind": "brownfield", "corpus": "v1", "starter_sha": "abc123",
        "model": "pinned-model", "harness": "claude", "n_workers": 2,
        "nool_version": "nool 8.0.2", "git_version": "git 2.50",
        "preflight": {"adapter": "claude", "cli_version": "1.0",
                      "user_config_isolated": True},
        "commands": {"build": ["go", "build", "./..."],
                     "test": ["go", "test", "./..."],
                     "accept": ["go", "test", "./accept/{ticket}"]},
        "protocol": {"id": protocol["protocol_id"], "sha256": digest,
                     "status": "frozen", "primary_unit": "run"},
        "started_utc": "2026-01-01T00:00:00+00:00",
        "finished_utc": "2026-01-01T00:01:00+00:00",
        "ticket_tier": "ambiguous", "footprint_source": "issue-derived",
        "corpus_sha256": "c" * 64, "task_artifacts_sha256": "a" * 64,
        "acceptance": {"t1": True}, "acceptance_conditional": {"t1": True},
        "owned_acceptance": {"t1": True},
        "agents": {"t1": {"model_reported": "pinned-model", "cost_usd": 1.0}},
        "integration": [{"ticket": "t1", "clean": True,
                         "landed_commit": "abc123", "queue_rejected": False}],
        "final_health": {"build_ok": True, "smoke_ok": True},
        "wall_ms": 60000, "workflow_wall_ms": 65000,
        "throughput_accepted_per_min": 1.0, "throughput_owned_per_min": 1.0,
        "workflow_throughput_owned_per_min": 0.923,
        "cost_usd": 1.0, "cost_per_owned_acceptance_usd": 1.0,
        "pair_id": "pair-0", "shuffle_seed": 0, "ticket_order": ["t1"],
        "task_ledger_metrics": {"applicable": False},
        "policy_metrics": {"applicable": False},
        "dependency_metrics": {"applicable": False},
    }


class EvidenceGateTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.protocol_path, self.protocol = write_protocol(self.root)
        self.digest = hashlib.sha256(self.protocol_path.read_bytes()).hexdigest()

    def tearDown(self):
        self.temp.cleanup()

    def run_audit(self, rows, **kwargs):
        results = self.root / "runs.jsonl"
        results.write_text("".join(json.dumps(row) + "\n" for row in rows))
        ledger = self.root / "attempts.jsonl"
        events = []
        for row in rows:
            if row.get("evidence_schema") != "fleet-run/v2":
                continue
            common = {"schema": "nool.benchmark.attempt/v1", "run_id": row.get("run_id"),
                      "recorded_utc": "2026-01-01T00:00:00+00:00"}
            events.extend([dict(common, event="attempt_started"),
                           dict(common, event="attempt_finished", outcome="record_ready")])
        ledger.write_text("".join(json.dumps(event) + "\n" for event in events))
        return audit(results, self.protocol_path, attempt_ledger=ledger, **kwargs)

    def paired_rows(self):
        rows = [record("git", f"g{i}", self.protocol, self.digest) for i in range(2)] + [
            record("nool", f"n{i}", self.protocol, self.digest) for i in range(2)]
        for i, row in enumerate(rows[:2]):
            row.update(pair_id=f"pair-{i}", shuffle_seed=i)
        for i, row in enumerate(rows[2:]):
            row.update(pair_id=f"pair-{i}", shuffle_seed=i)
        return rows

    def test_complete_paired_cell_is_admissible(self):
        report = self.run_audit(self.paired_rows())
        self.assertEqual(report["status"], "admissible_for_cell_level_inference")
        self.assertEqual(report["summary"]["admissible_comparisons"], 1)
        self.assertEqual(report["comparisons"][0]["paired_count"], 2)
        effects = {item["estimand"]: item
                   for item in report["comparisons"][0]["paired_effects"]}
        self.assertEqual(set(effects), {
            "owned_acceptance_rate", "workflow_throughput_owned_per_min",
            "cost_per_owned_acceptance_usd",
        })
        for effect in effects.values():
            self.assertEqual(effect["n_pairs"], 2)
            self.assertEqual(effect["mean_difference"], 0.0)
            self.assertEqual(effect["interval_95pct"], [0.0, 0.0])
        self.assertIn("cell-level", report["claim_limit"])
        self.assertTrue(any("product-superiority" in item for item in report["limitations"]))

    def test_dependency_metrics_fail_closed(self):
        rows = self.paired_rows()
        rows[0]["dependency_metrics"] = {
            "applicable": True, "graph_present": True, "enforced": True,
            "edge_count": 1, "waves": [["t1"]],
            "dependency_wait_ms": {"t1": 0.0},
            "predecessor_landed_commits": {"t1": {}},
            "ordering_violations": 1, "blocked_tickets": [],
        }
        report = self.run_audit(rows)
        self.assertEqual(report["status"], "invalid")
        self.assertIn("DEPENDENCY_METRICS_MISMATCH",
                      {item["code"] for item in report["issues"]})

    def test_dependency_metric_primitives_are_independently_enforced(self):
        valid = {
            "applicable": True, "graph_present": True, "enforced": True,
            "edge_count": 1, "waves": [["t1"]],
            "dependency_wait_ms": {"t1": 0.0},
            "predecessor_landed_commits": {"t1": {}},
            "ordering_violations": 0, "blocked_tickets": [],
        }
        mutations = (
            lambda metric: metric.update(applicable="yes"),
            lambda metric: metric.update(graph_present=False),
            lambda metric: metric.update(edge_count=0),
        )
        expected = ("DEPENDENCY_METRICS_INVALID",
                    "DEPENDENCY_METRICS_MISMATCH",
                    "DEPENDENCY_METRICS_MISMATCH")
        for mutate, code in zip(mutations, expected):
            rows = self.paired_rows()
            metric = copy.deepcopy(valid)
            mutate(metric)
            rows[0]["dependency_metrics"] = metric
            with self.subTest(code=code):
                report = self.run_audit(rows)
                self.assertEqual(report["status"], "invalid")
                self.assertIn(code, {item["code"] for item in report["issues"]})

    def test_nool_dependency_arm_requires_semantic_plan_evidence(self):
        rows = self.paired_rows()
        rows[0]["arm"] = "nool_tasks_sdd_aram"
        rows[0]["dependency_metrics"] = {
            "applicable": True, "graph_present": True, "enforced": True,
            "edge_count": 1, "waves": [["t1"]],
            "dependency_wait_ms": {"t1": 0.0},
            "predecessor_landed_commits": {"t1": {}},
            "ordering_violations": 0, "blocked_tickets": [],
            "planner": "nool fleet plan --thread --semantic",
        }
        report = self.run_audit(rows)
        self.assertEqual(report["status"], "invalid")
        self.assertIn("DEPENDENCY_METRICS_MISMATCH",
                      {item["code"] for item in report["issues"]})

    def test_unmatched_runs_do_not_count_as_paired_replicates(self):
        rows = self.paired_rows()
        rows[2]["pair_id"] = "different-0"
        rows[3]["pair_id"] = "different-1"
        report = self.run_audit(rows)
        self.assertEqual(report["status"], "insufficient_evidence")
        self.assertEqual(report["comparisons"][0]["paired_count"], 0)

    def test_owned_success_and_workflow_metrics_must_reconcile(self):
        mutations = (
            ("owned_acceptance", lambda row:
             row["owned_acceptance"].update(t1=False)),
            ("workflow_wall_ms", lambda row:
             row.update(workflow_wall_ms=1)),
            ("workflow_throughput", lambda row:
             row.update(workflow_throughput_owned_per_min=999)),
            ("cost_per_owned_acceptance", lambda row:
             row.update(cost_per_owned_acceptance_usd=999)),
        )
        for label, mutate in mutations:
            rows = self.paired_rows()
            mutate(rows[0])
            with self.subTest(mutation=label):
                self.assertEqual(self.run_audit(rows)["status"], "invalid")

    def test_tickets_are_not_mistaken_for_replicates(self):
        rows = [record("git", "g", self.protocol, self.digest),
                record("nool", "n", self.protocol, self.digest)]
        rows[0]["acceptance"] = {f"t{i}": True for i in range(100)}
        rows[0]["acceptance_conditional"] = dict(rows[0]["acceptance"])
        rows[0]["owned_acceptance"] = dict(rows[0]["acceptance"])
        rows[0]["agents"] = {t: {"model_reported": "pinned-model", "cost_usd": 0.01}
                             for t in rows[0]["acceptance"]}
        rows[0]["integration"] = [{"ticket": t, "landed_commit": "abc123"}
                                  for t in rows[0]["acceptance"]]
        rows[0]["cost_usd"] = 1
        rows[0]["cost_per_owned_acceptance_usd"] = 0.01
        rows[0]["throughput_accepted_per_min"] = 100
        rows[0]["throughput_owned_per_min"] = 100
        rows[0]["workflow_throughput_owned_per_min"] = 92.308
        rows[0]["ticket_order"] = list(rows[0]["acceptance"])
        report = self.run_audit(rows)
        self.assertEqual(report["status"], "insufficient_evidence")

    def test_duplicate_run_ids_invalidate_entire_bundle(self):
        rows = self.paired_rows()
        rows[-1]["run_id"] = rows[0]["run_id"]
        report = self.run_audit(rows)
        self.assertEqual(report["status"], "invalid")
        self.assertIn("RUN_ID_DUPLICATE", {x["code"] for x in report["issues"]})

    def test_protocol_tampering_is_detected(self):
        rows = self.paired_rows()
        self.protocol_path.write_text(self.protocol_path.read_text() + " ")
        report = self.run_audit(rows)
        self.assertEqual(report["status"], "invalid")
        self.assertIn("PROTOCOL_HASH_MISMATCH", {x["code"] for x in report["issues"]})

    def test_throughput_cannot_be_rewritten(self):
        rows = self.paired_rows()
        rows[0]["throughput_accepted_per_min"] = 999
        report = self.run_audit(rows)
        self.assertEqual(report["status"], "invalid")
        self.assertIn("THROUGHPUT_MISMATCH", {x["code"] for x in report["issues"]})

    def test_ticket_accounting_must_reconcile(self):
        for mutation in ("agents", "integration", "conditional"):
            rows = self.paired_rows()
            if mutation == "agents":
                rows[0]["agents"] = {}
            elif mutation == "integration":
                rows[0]["integration"].append({"ticket": "t1"})
            else:
                rows[0]["acceptance_conditional"] = {"other": True}
            with self.subTest(mutation=mutation):
                self.assertEqual(self.run_audit(rows)["status"], "invalid")

    def test_partial_and_cross_ticket_credit_runs_are_not_evidence(self):
        for field, value in (("ticket_limit", 8),
                             ("acceptance_artifact_suspect", ["t1"])):
            rows = self.paired_rows()
            rows[0][field] = value
            with self.subTest(field=field):
                self.assertEqual(self.run_audit(rows)["status"], "invalid")

    def test_actual_model_and_isolation_must_be_proven(self):
        for mutate in (lambda r: r["agents"]["t1"].update(model_reported=None),
                       lambda r: r["preflight"].update(user_config_isolated=False)):
            rows = self.paired_rows()
            mutate(rows[0])
            self.assertEqual(self.run_audit(rows)["status"], "invalid")

    def test_economics_rejects_unknown_or_unreconciled_cost(self):
        for value in (None, 2.0):
            rows = self.paired_rows()
            rows[0]["cost_usd"] = value
            report = self.run_audit(rows, profile="economics")
            self.assertEqual(report["status"], "invalid")

    def test_efficacy_does_not_treat_unknown_cost_as_zero(self):
        rows = self.paired_rows()
        for row in rows:
            row["cost_usd"] = None
            row["cost_per_owned_acceptance_usd"] = None
            row["agents"]["t1"]["cost_usd"] = None
        report = self.run_audit(rows, profile="efficacy")
        self.assertEqual(report["status"], "admissible_for_cell_level_inference")

    def test_protocol_minimum_cannot_be_weakened(self):
        report = self.run_audit(self.paired_rows(), min_reps=1)
        self.assertEqual(report["status"], "invalid")
        self.assertIn("MIN_REPETITIONS_WEAKENED", {x["code"] for x in report["issues"]})

    def test_missing_or_incomplete_attempt_ledger_invalidates_v2(self):
        rows = self.paired_rows()
        results = self.root / "manual-runs.jsonl"
        results.write_text("".join(json.dumps(row) + "\n" for row in rows))
        missing = audit(results, self.protocol_path)
        self.assertEqual(missing["status"], "invalid")
        ledger = self.root / "incomplete-attempts.jsonl"
        ledger.write_text(json.dumps({"schema": "nool.benchmark.attempt/v1",
                                      "event": "attempt_started", "run_id": "g0"}) + "\n")
        incomplete = audit(results, self.protocol_path, attempt_ledger=ledger)
        self.assertEqual(incomplete["status"], "invalid")
        self.assertIn("ATTEMPT_EVENT_COUNT_INVALID",
                      {item["code"] for item in incomplete["issues"]})

    def test_performance_requires_host_provenance(self):
        report = self.run_audit(self.paired_rows(), profile="performance")
        self.assertEqual(report["status"], "invalid")
        rows = self.paired_rows()
        for row in rows:
            row["environment"] = {"os": "linux", "architecture": "x86_64", "cpu": "fixed",
                                  "logical_cpus": 8, "memory_bytes": 16_000_000_000}
        self.assertEqual(self.run_audit(rows, profile="performance")["status"],
                         "admissible_for_cell_level_inference")

    def test_scripted_rows_are_explicitly_excluded(self):
        rows = self.paired_rows()
        scripted = copy.deepcopy(rows[0])
        scripted.update(run_id="validation", harness="scripted", model="scripted")
        scripted["preflight"]["adapter"] = "scripted"
        scripted["agents"]["t1"]["model_reported"] = "scripted"
        report = self.run_audit(rows + [scripted])
        self.assertEqual(report["status"], "admissible_for_cell_level_inference")
        self.assertEqual(report["excluded"][0]["reason_code"],
                         "SCRIPTED_PROTOCOL_VALIDATION_ONLY")

    def test_legacy_rows_are_quarantined_not_silently_pooled(self):
        rows = self.paired_rows()
        del rows[0]["evidence_schema"]
        report = self.run_audit(rows)
        self.assertEqual(report["status"], "insufficient_evidence")
        self.assertEqual(report["excluded"][0]["reason_code"], "LEGACY_SCHEMA_PRE_GATE")
        self.assertEqual(report["summary"]["records_valid"], 3)


if __name__ == "__main__":
    unittest.main()
