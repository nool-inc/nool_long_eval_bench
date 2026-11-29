import json
from pathlib import Path
import tempfile
import unittest

import workspace_run


class WorkspaceRunTests(unittest.TestCase):
    def test_protocol_has_complete_execution_contract(self):
        protocol = json.loads(workspace_run.PROTOCOL_PATH.read_text())
        execution = protocol["execution"]
        self.assertEqual(len(execution["seeds"]), 8)
        self.assertEqual(execution["workers"], 2)
        self.assertEqual(set(protocol["arms"]),
                         {arm for order in execution["arm_orders"] for arm in order})

    def test_hidden_score_rejects_unchanged_starter(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "workspace"
            import shutil
            shutil.copytree(workspace_run.TASK / "starter", root)
            corpus = json.loads(workspace_run.CORPUS_PATH.read_text())
            accepted, tests, probe = workspace_run.score(root, corpus)
            self.assertFalse(any(accepted.values()))
            self.assertTrue(all(value["passed"] for value in tests.values()))
            # The starter is internally consistent on v1; task acceptance,
            # not this drift probe alone, distinguishes the completed v2 migration.
            self.assertTrue(probe["passed"])

    def test_prompts_preserve_arm_information_boundary(self):
        ticket = json.loads(workspace_run.CORPUS_PATH.read_text())["tickets"][0]
        thin = workspace_run.prompt_for("git_home_repo", ticket)
        sdd = workspace_run.prompt_for("git_structured_sdd", ticket)
        nool = workspace_run.prompt_for("nool_workspace_tasks_aram", ticket, "abc123")
        self.assertNotIn("Allowed footprint", thin)
        self.assertIn("Allowed footprint", sdd)
        self.assertIn("Nool-governed", nool)
        self.assertIn("--task abc123", nool)

    def test_node_permission_allows_exact_npm_test(self):
        self.assertIn("npm test", workspace_run.adapter.ALLOWED_BASH)

    def test_workspace_permission_config_has_no_catch_all_ask_override(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = workspace_run.workspace_permission_config(tmp)
            config = json.loads(path.read_text())
            self.assertNotIn("permissions", config)
            permission = config["permission"]
            self.assertEqual(permission["bash"], "allow")
            self.assertEqual(permission["edit"], "allow")
            self.assertEqual(permission["webfetch"], "deny")
            self.assertNotIsInstance(permission["bash"], dict)

    def test_nonzero_agent_exit_fails_execution(self):
        agents = {"w101": {"exit_code": 1, "is_error": False,
                            "timed_out": False}}
        self.assertFalse(workspace_run.agents_executed_ok(agents, 1))

    def test_successful_agents_reconcile_to_expected_count(self):
        good = {"exit_code": 0, "is_error": False, "timed_out": False}
        self.assertTrue(workspace_run.agents_executed_ok({"a": good}, 1))
        self.assertFalse(workspace_run.agents_executed_ok({"a": good}, 2))

    def test_timeout_is_outcome_but_process_failure_is_infrastructure(self):
        timeout = {"exit_code": None, "is_error": False, "timed_out": True}
        failure = {"exit_code": 1, "is_error": False, "timed_out": False}
        self.assertTrue(workspace_run.infrastructure_ok({"a": timeout}, 1))
        self.assertFalse(workspace_run.infrastructure_ok({"a": failure}, 1))

    def test_corpus_requires_both_notice_severities(self):
        corpus = json.loads(workspace_run.CORPUS_PATH.read_text())
        self.assertEqual(corpus["evidence_contract"]["expected_notice_counts"],
                         {"contract": 2, "breaking": 2})

    def test_answered_breaking_notices_reconcile(self):
        items = [
            {"notice": {"severity": "contract"}, "replies": []},
            {"notice": {"severity": "breaking"},
             "replies": [{"verdict": "done"}]},
        ]
        result = workspace_run.summarize_notice_items(
            items, [{"severity": "contract"}, {"severity": "breaking"}], 1)
        self.assertEqual((result["delivered"], result["processed"],
                          result["replies_done"]), (1, 1, 1))


if __name__ == "__main__":
    unittest.main()
