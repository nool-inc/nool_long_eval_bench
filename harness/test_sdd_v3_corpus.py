import json
import subprocess
import unittest
from copy import deepcopy

from protocol import REPO, validate_corpus


class V3CorpusTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.corpus = json.loads((REPO / "tasks/fleet_service/tickets_sdd_v3.json").read_text())
        cls.protocol = {
            "required_corpus_fields": ["corpus", "language", "repository", "source_kind", "footprint_source", "commands", "tickets"],
            "required_commands": ["build", "test", "accept"],
            "required_controls": {"dependency_dag": True, "three_module_dependency_chain": True,
                                  "conflicting_task_footprints": True,
                                  "disjoint_dependency_scopes": True,
                                  "exact_conflict_oracle": True},
        }

    def test_corpus_and_reference_solutions(self):
        self.assertTrue(validate_corpus(deepcopy(self.corpus), self.protocol))
        check = subprocess.run(["python3", str(REPO / "tasks/fleet_service/validation_sdd_v3/validate.py")],
                               cwd=REPO, capture_output=True, text=True)
        self.assertEqual(check.returncode, 0, check.stdout + check.stderr)

    def test_oracle_mutation_fails_closed(self):
        corpus = deepcopy(self.corpus)
        corpus["conflict_oracle"]["exact_file_pairs"] = []
        with self.assertRaisesRegex(ValueError, "conflict oracle"):
            validate_corpus(corpus, self.protocol)

    def test_dependency_scope_mutation_fails_closed(self):
        corpus = deepcopy(self.corpus)
        next(t for t in corpus["tickets"] if t["id"] == "t102")["footprint"] = ["model/user.go"]
        with self.assertRaisesRegex(ValueError, "scope-disjoint"):
            validate_corpus(corpus, self.protocol)


if __name__ == "__main__":
    unittest.main()
