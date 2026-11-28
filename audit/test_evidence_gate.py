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
                             "final_health", "integration"],
        "analysis_rules": {
            "exclude_scripted_adapter_from_evidence": True,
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
        "agents": {"t1": {"model_reported": "pinned-model", "cost_usd": 1.0}},
        "integration": [{"ticket": "t1", "clean": True}],
        "final_health": {"build_ok": True, "smoke_ok": True},
        "wall_ms": 60000, "throughput_accepted_per_min": 1.0, "cost_usd": 1.0,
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
        return [record("git", f"g{i}", self.protocol, self.digest) for i in range(2)] + [
            record("nool", f"n{i}", self.protocol, self.digest) for i in range(2)]

    def test_complete_paired_cell_is_admissible(self):
        report = self.run_audit(self.paired_rows())
        self.assertEqual(report["status"], "admissible_for_cell_level_inference")
        self.assertEqual(report["summary"]["admissible_comparisons"], 1)
        self.assertIn("cell-level", report["claim_limit"])
        self.assertTrue(any("product-superiority" in item for item in report["limitations"]))

    def test_tickets_are_not_mistaken_for_replicates(self):
        rows = [record("git", "g", self.protocol, self.digest),
                record("nool", "n", self.protocol, self.digest)]
        rows[0]["acceptance"] = {f"t{i}": True for i in range(100)}
        rows[0]["acceptance_conditional"] = dict(rows[0]["acceptance"])
        rows[0]["agents"] = {t: {"model_reported": "pinned-model", "cost_usd": 0.01}
                             for t in rows[0]["acceptance"]}
        rows[0]["integration"] = [{"ticket": t} for t in rows[0]["acceptance"]]
        rows[0]["cost_usd"] = 1
        rows[0]["throughput_accepted_per_min"] = 100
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
