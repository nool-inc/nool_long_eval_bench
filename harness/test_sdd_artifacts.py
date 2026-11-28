#!/usr/bin/env python3

import json
import tempfile
import unittest
from pathlib import Path

from sdd_artifacts import ROOT, install_bundle, prompt_suffix


class SDDArtifactTests(unittest.TestCase):
    def test_bundle_is_deterministic_and_complete(self):
        tickets = [{"id": "t1", "title": "Foundation", "spec": "Do it.",
                    "footprint": ["model/x.go"], "depends_on": []},
                   {"id": "t2", "title": "Feature", "spec": "Use it.",
                    "footprint": ["service/x.go"], "depends_on": ["t1"]}]
        commands = {"build": ["go", "build", "./..."],
                    "test": ["go", "test", "./..."]}
        with tempfile.TemporaryDirectory() as left, tempfile.TemporaryDirectory() as right:
            a = install_bundle(Path(left), tickets, commands, "example/repo", "go")
            b = install_bundle(Path(right), tickets, commands, "example/repo", "go")
            self.assertEqual(a["sha256"], b["sha256"])
            self.assertEqual(a["ticket_count"], 2)
            self.assertEqual(a["dependency_edge_count"], 1)
            for name in ("spec.md", "plan.md", "tasks.md"):
                self.assertTrue((Path(left) / ROOT / "features" / "t1" / name).is_file())
            manifest = json.loads((Path(left) / ROOT / "manifest.json").read_text())
            self.assertEqual(manifest["artifact_order"],
                             ["constitution", "spec", "plan", "tasks"])
            self.assertEqual(manifest["dependency_edges"],
                             [{"from": "t1", "to": "t2"}])
            self.assertIn("t1 -> t2", (Path(left) / ROOT / "tasks.md").read_text())
            self.assertIn("`t1` must be landed", (Path(left) / ROOT /
                          "features" / "t2" / "spec.md").read_text())

    def test_prompt_points_to_frozen_artifacts(self):
        suffix = prompt_suffix("t9")
        self.assertIn("t9/spec.md", suffix)
        self.assertIn(".benchmark-sdd/tasks.md", suffix)
        self.assertIn("Do not edit", suffix)


if __name__ == "__main__":
    unittest.main()
