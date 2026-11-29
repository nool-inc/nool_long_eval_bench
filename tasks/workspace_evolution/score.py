#!/usr/bin/env python3
"""Held-out scorer for the evolution trajectory.

The marker checks are structural task oracles. Repository tests and syntax
checks are separate global behavioral gates, so a marker cannot rescue broken
code. Agents never receive this directory in their working repository.
"""

from pathlib import Path
import json
import subprocess
import sys

from fixture import REPOS, reference_markers


def score(root):
    root = Path(root)
    acceptance = {}
    for task_id, (repo, rel, marker) in reference_markers().items():
        path = root / repo / rel
        acceptance[task_id] = path.is_file() and marker in path.read_text()
    repository_health = {}
    for repo, files in REPOS.items():
        base = root / repo
        syntax = [subprocess.run(["node", "--check", rel], cwd=base,
                                 capture_output=True, text=True)
                  for rel in files]
        tests = subprocess.run(["npm", "test", "--silent"], cwd=base,
                               capture_output=True, text=True)
        repository_health[repo] = {
            "syntax": all(item.returncode == 0 for item in syntax),
            "tests": tests.returncode == 0,
            "output_tail": (tests.stdout + tests.stderr)[-1000:],
        }
    return {"acceptance": acceptance,
            "repository_health": repository_health,
            "workspace_health": all(value["syntax"] and value["tests"]
                                    for value in repository_health.values())}


if __name__ == "__main__":
    print(json.dumps(score(sys.argv[1]), sort_keys=True))
