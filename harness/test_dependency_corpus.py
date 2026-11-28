#!/usr/bin/env python3

import copy
import json
import subprocess
import unittest

from protocol import REPO, load_protocol, validate_corpus


class DependencyCorpusTests(unittest.TestCase):
    def setUp(self):
        self.protocol, _, _ = load_protocol(REPO / "protocols/sdd_aram_v2.json")
        self.corpus = json.loads((REPO / "tasks/fleet_service/tickets_sdd_v2.json").read_text())

    def test_dependency_corpus_satisfies_frozen_controls(self):
        self.assertTrue(validate_corpus(self.corpus, self.protocol))

    def test_unknown_dependency_and_cycle_fail_closed(self):
        unknown = copy.deepcopy(self.corpus)
        unknown["tickets"][0]["depends_on"] = ["missing"]
        with self.assertRaisesRegex(ValueError, "unknown dependencies"):
            validate_corpus(unknown, self.protocol)
        cyclic = copy.deepcopy(self.corpus)
        cyclic["tickets"][0]["depends_on"] = ["t63"]
        with self.assertRaisesRegex(ValueError, "cycle"):
            validate_corpus(cyclic, self.protocol)

    def test_gold_empty_and_predecessor_controls(self):
        result = subprocess.run(
            ["python3", str(REPO / "tasks/fleet_service/validation_sdd_deps/validate.py")],
            cwd=REPO, text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
