import copy
import json
import tempfile
import unittest
from pathlib import Path

from validate import ROOT, validate


class EvolutionCorpusTests(unittest.TestCase):
    def mutate(self, callback):
        corpus = json.loads((ROOT / "corpus_v2.json").read_text())
        callback(corpus)
        tmp = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False)
        json.dump(corpus, tmp)
        tmp.close()
        self.addCleanup(Path(tmp.name).unlink, missing_ok=True)
        return tmp.name

    def test_authored_corpus_passes(self):
        result = validate()
        self.assertEqual(result["episodes"], 3)
        self.assertGreaterEqual(result["tasks"], 20)

    def test_missing_task_from_waves_fails(self):
        path = self.mutate(lambda c: c["episodes"][0]["waves"][-1].pop())
        with self.assertRaises(SystemExit):
            validate(path)

    def test_reversed_dependency_fails(self):
        def reverse(corpus):
            corpus["episodes"][0]["tasks"][0]["depends_on"] = ["e1t3"]
        with self.assertRaises(SystemExit):
            validate(self.mutate(reverse))

    def test_missing_conflicts_fails(self):
        def remove(corpus):
            for episode in corpus["episodes"]:
                for task in episode["tasks"]:
                    task.pop("conflicts_with", None)
        with self.assertRaises(SystemExit):
            validate(self.mutate(remove))


if __name__ == "__main__":
    unittest.main()
