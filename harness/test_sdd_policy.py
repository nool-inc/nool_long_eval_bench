#!/usr/bin/env python3

import tomllib
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import fleet_run
from fleet_run import ARMS, SECRET_PATTERNS
from protocol import REPO, load_protocol


ACTIVE = REPO / "harness" / "governance" / "aram_active"
POLICY_TO_GIT_LABELS = {
    "SECRET-AWS-001": {"aws_access_key_id"},
    "SECRET-GH-001": {"github_pat", "github_classic_pat"},
    "SECRET-APIKEY-001": {"openai_api_key", "slack_token"},
    "SECRET-PEM-001": {"private_key_header"},
}


class SDDPolicyTests(unittest.TestCase):
    def test_task_proposal_excludes_nool_carrier(self):
        calls = []

        def fake_sh(cmd, cwd, timeout=300, check=False):
            calls.append(cmd)
            if cmd[:3] == ["git", "diff", "--name-only"]:
                return 0, ".nool/knot.bin\nservice/users.go\n"
            if cmd[:3] == ["git", "diff", "--binary"]:
                self.assertEqual(cmd[-1], "service/users.go")
                return 0, "ticket patch"
            if cmd[:2] == ["nool", "propose"]:
                return 0, "landed"
            self.fail(f"unexpected command: {cmd}")

        completed = SimpleNamespace(returncode=0, stdout="")
        with (patch.object(fleet_run, "sh", side_effect=fake_sh),
              patch.object(fleet_run.subprocess, "run", return_value=completed),
              patch.dict(fleet_run.SDD_STATE["task_ids"],
                         {"t1": "task-id"}, clear=True)):
            code, _ = fleet_run._propose_task_branch(
                Path("/unused"), {"id": "t1", "title": "ticket"},
                "ticket_t1")

        self.assertEqual(code, 0)
        propose = next(cmd for cmd in calls if cmd[:2] == ["nool", "propose"])
        self.assertNotIn(".nool/knot.bin", propose)
        self.assertEqual(propose[propose.index("--binary") + 1], "skip")

    def test_new_protocol_is_frozen_and_pinned(self):
        protocol, digest, _ = load_protocol(
            REPO / "protocols" / "sdd_aram_v1.json")
        self.assertEqual(protocol["protocol_id"],
                         "sdd-aram-v1-paired-factorial")
        self.assertEqual(len(digest), 64)

    def test_v2_adds_task_ledger_ablation_without_mutating_v1(self):
        protocol, digest, _ = load_protocol(
            REPO / "protocols" / "sdd_aram_v2.json")
        self.assertEqual(protocol["protocol_id"],
                         "sdd-aram-v2-task-ledger-ablation")
        cell = protocol["factorial_cells"]["nool_tasks_sdd_aram"]
        self.assertTrue(cell["nool_tasks"])
        self.assertEqual(ARMS["nool_tasks_sdd_aram"]["merge"],
                         "task_propose")
        self.assertEqual(ARMS["nool_tasks_sdd_aram"]["dispatch"],
                         "dependency")
        self.assertTrue(ARMS["nool_tasks_sdd_aram"]["semantic_plan"])
        self.assertEqual(ARMS["git_speckit"]["dispatch"], "dependency")
        self.assertIn(["git_speckit", "nool_tasks_sdd_aram"],
                      protocol["primary_comparisons"])
        self.assertIn("stratify_by", protocol["analysis_rules"])
        self.assertTrue(protocol["pairing"]["require_explicit_shuffle_seed"])
        for metric in ("owned_acceptance", "workflow_wall_ms",
                       "workflow_throughput_owned_per_min",
                       "cost_per_owned_acceptance_usd",
                       "task_ledger_metrics", "policy_metrics",
                       "dependency_metrics"):
            self.assertIn(metric, protocol["required_metrics"])
        for control in ("dependency_dag", "three_module_dependency_chain",
                        "conflicting_task_footprints",
                        "gold_empty_and_predecessor_validation",
                        "same_dependency_dag_within_pair"):
            self.assertTrue(protocol["required_controls"][control])
        self.assertEqual(len(digest), 64)

    def test_v3_freezes_bedrock_schedule_and_price_bounds(self):
        protocol, digest, _ = load_protocol(
            REPO / "protocols" / "sdd_aram_v3.json")
        self.assertEqual(protocol["model_contract"]["requested_model"],
                         "amazon-bedrock/qwen.qwen3-coder-next")
        self.assertEqual(len(protocol["pairing"]["seeds"]), 8)
        self.assertEqual(protocol["minimum_repetitions_per_arm_cell"], 8)
        self.assertEqual(protocol["published_token_price_estimator"]
                         ["rates"]["input"], 0.50)
        self.assertNotIn("nool_tasks_fleet_sdd_aram",
                         protocol["factorial_cells"])
        self.assertNotIn("nool_tasks_fleet_sdd_aram", ARMS)
        self.assertTrue(protocol["stopping_rules"]["no_outcome_based_reruns"])
        self.assertEqual(len(digest), 64)

    def test_every_aram_rule_has_a_git_scanner_counterpart(self):
        policy = (ACTIVE / "policies" / "no_secret_keys.yaml").read_text()
        labels = {label for label, _ in SECRET_PATTERNS}
        for policy_id, git_labels in POLICY_TO_GIT_LABELS.items():
            self.assertIn(policy_id, policy)
            self.assertTrue(git_labels <= labels)

    def test_each_policy_has_a_matching_negative_fixture_for_both_backends(self):
        patterns = dict(SECRET_PATTERNS)
        denied = set()
        for path in (ACTIVE / "fixtures").glob("denied_*.toml"):
            case = tomllib.loads(path.read_text())
            expected = {key for key, verdict in case["expect"].items()
                        if verdict == "deny"}
            self.assertEqual(len(expected), 1, path.name)
            policy_id = expected.pop()
            denied.add(policy_id)
            self.assertTrue(any(patterns[label].search(case["content"])
                                for label in POLICY_TO_GIT_LABELS[policy_id]),
                            f"Git scanner did not deny {path.name}")
        self.assertEqual(denied, set(POLICY_TO_GIT_LABELS))


if __name__ == "__main__":
    unittest.main()
