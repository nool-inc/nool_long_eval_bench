#!/usr/bin/env python3
"""Admission smoke for fixtures, scorer, protocol and captured semantic plan."""

from pathlib import Path
import hashlib
import json
import tempfile

from fixture import materialize
from score import score
from validate import validate

ROOT = Path(__file__).resolve().parent
REPO = ROOT.parents[1]


def smoke():
    corpus_summary = validate()
    plan = json.loads((ROOT / "observed_plan_v2.json").read_text())
    task_ids = {task["id"] for episode in json.loads(
        (ROOT / "corpus_v2.json").read_text())["episodes"]
                for task in episode["tasks"]}
    if set(plan.get("task_id_map", {})) != task_ids:
        raise SystemExit("observed Nool plan does not cover the corpus")
    flattened = [task for wave in plan.get("waves", []) for task in wave]
    # `fleet plan` renders compact task ids in waves while task_id_map keeps
    # the full content-addressed ids.  Compare by unambiguous prefix instead
    # of treating the two documented representations as different tasks.
    full_ids = set(plan["task_id_map"].values())
    planned_ids = {
        next((full for full in full_ids if full.startswith(compact)), compact)
        for compact in flattened
    }
    if planned_ids != full_ids or len(flattened) != len(full_ids):
        raise SystemExit("observed Nool plan does not partition task ids")
    protocol_path = REPO / "protocols/workspace_evolution_v2.json"
    pin = (REPO / "protocols/workspace_evolution_v2.sha256").read_text().split()[0]
    if hashlib.sha256(protocol_path.read_bytes()).hexdigest() != pin:
        raise SystemExit("workspace evolution protocol hash mismatch")
    with tempfile.TemporaryDirectory() as starter_dir, \
         tempfile.TemporaryDirectory() as reference_dir:
        starter = score(materialize(starter_dir))
        reference = score(materialize(reference_dir, reference=True))
    if not starter["workspace_health"] or any(starter["acceptance"].values()):
        raise SystemExit("starter must be healthy and accept no evolution tasks")
    if not reference["workspace_health"] or not all(reference["acceptance"].values()):
        raise SystemExit("reference must be healthy and accept every evolution task")
    return {**corpus_summary, "nool_plan_waves": len(plan["waves"]),
            "nool_plan_width": plan.get("parallel_width"),
            "semantic_soft_edges": len(plan.get("soft_edges", [])),
            "starter_accepted": sum(starter["acceptance"].values()),
            "reference_accepted": sum(reference["acceptance"].values()),
            "workspace_health": True}


if __name__ == "__main__":
    print(json.dumps(smoke(), sort_keys=True))
