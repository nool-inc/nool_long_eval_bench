import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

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

    def test_workspace_profile_does_not_mutate_shared_adapter(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = workspace_run.adapter._permission_config(tmp)
            rules = json.loads(path.read_text())["permission"]["bash"]
        self.assertIsInstance(rules, dict)
        self.assertEqual(rules["*"], "ask")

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

    def test_cost_requires_nonempty_complete_native_accounting(self):
        self.assertIsNone(workspace_run.reconciled_cost([]))
        self.assertIsNone(workspace_run.reconciled_cost([0.25, None]))
        self.assertEqual(workspace_run.reconciled_cost([0.1, 0.2]), 0.3)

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

    def test_create_task_only_binds_same_repo_dependency(self):
        corpus = {"tickets": [
            {"id": "a", "repository": "one"},
            {"id": "b", "repository": "one"},
            {"id": "x", "repository": "two"},
        ]}
        ticket = {"id": "b", "repository": "one", "title": "B",
                  "spec": "do B", "footprint": ["src/b.js"],
                  "depends_on": ["a", "x"]}
        result = type("Result", (), {"returncode": 0,
                      "stdout": '{"id":"made"}', "stderr": ""})()
        with patch("workspace_run.sh", return_value=result) as mocked:
            task_ids = {"a": "task-a", "x": "task-x"}
            workspace_run.create_task("repo", ticket, task_ids, corpus)
        command = mocked.call_args.args[0]
        self.assertIn("task-a", command)
        self.assertNotIn("task-x", command)
        self.assertEqual(task_ids["b"], "made")

    def test_prepare_notice_tasks_returns_notice_and_processed_evidence(self):
        corpus = {"repositories": {"checkout-web": "checkout",
                                   "usage-reports": "reports"},
                  "tickets": [
                      {"id": "w103"}, {"id": "w104"},
                      {"id": "w105"}, {"id": "w106"}]}
        outputs = [
            type("Result", (), {"returncode": 0, "stderr": "",
                  "stdout": '[{"id":"n1","severity":"breaking",'
                            '"task_id":"t1"}]'})(),
            type("Result", (), {"returncode": 0, "stderr": "",
                  "stdout": '[{"id":"n2","severity":"breaking",'
                            '"task_id":"t2"}]'})(),
        ]
        with patch("workspace_run.sh", side_effect=outputs), \
             patch("workspace_run.create_task"):
            notice_ids, processed = workspace_run.prepare_notice_tasks(
                Path("/tmp/ws"), corpus, {})
        self.assertEqual(notice_ids, {"w103": "n1", "w104": "n2"})
        self.assertEqual([item["id"] for item in processed], ["n1", "n2"])
        self.assertTrue(all("processed_epoch_ms" in item for item in processed))


if __name__ == "__main__":
    unittest.main()
