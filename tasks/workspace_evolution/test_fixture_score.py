import tempfile
import unittest
from pathlib import Path

from fixture import materialize, reference_markers
from score import score


class EvolutionFixtureScoreTests(unittest.TestCase):
    def test_starter_is_healthy_but_accepts_no_tasks(self):
        with tempfile.TemporaryDirectory() as tmp:
            materialize(tmp)
            result = score(tmp)
            self.assertTrue(result["workspace_health"])
            self.assertFalse(any(result["acceptance"].values()))

    def test_reference_is_healthy_and_accepts_every_task(self):
        with tempfile.TemporaryDirectory() as tmp:
            materialize(tmp, reference=True)
            result = score(tmp)
            self.assertTrue(result["workspace_health"])
            self.assertTrue(all(result["acceptance"].values()))
            self.assertEqual(len(result["acceptance"]), 22)

    def test_each_oracle_rejects_its_removed_reference_marker(self):
        for task_id, (repo, rel, marker) in reference_markers().items():
            with self.subTest(task_id=task_id), tempfile.TemporaryDirectory() as tmp:
                materialize(tmp, reference=True)
                path = Path(tmp) / repo / rel
                path.write_text(path.read_text().replace(marker, "mutated"))
                result = score(tmp)
                self.assertFalse(result["acceptance"][task_id])
                self.assertEqual(sum(result["acceptance"].values()), 21)

    def test_broken_javascript_fails_workspace_health(self):
        with tempfile.TemporaryDirectory() as tmp:
            materialize(tmp, reference=True)
            (Path(tmp) / "billing-api/src/routes.js").write_text("export const =")
            self.assertFalse(score(tmp)["workspace_health"])


if __name__ == "__main__":
    unittest.main()
