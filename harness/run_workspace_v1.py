#!/usr/bin/env python3
"""Run registered workspace blocks in outcome-independent order."""

import argparse
import json
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
PROTOCOL = REPO / "protocols" / "workspace_v1.json"
RUNS = REPO / "results" / "workspace_v1" / "runs.jsonl"


def batch_cost(offset):
    if not RUNS.exists():
        return 0.0
    total = 0.0
    with RUNS.open() as stream:
        stream.seek(offset)
        for line in stream:
            value = json.loads(line).get("cost_usd")
            if value is not None:
                total += value
    return total


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--reps", type=int)
    p.add_argument("--budget-usd", type=float)
    args = p.parse_args()
    protocol = json.loads(PROTOCOL.read_text())
    execution = protocol["execution"]
    reps = args.reps or protocol["minimum_repetitions_per_arm_cell"]
    if reps > len(execution["seeds"]):
        p.error("requested reps exceed frozen seed schedule")
    budget = args.budget_usd if args.budget_usd is not None else execution["batch_budget_usd"]
    offset = RUNS.stat().st_size if RUNS.exists() else 0
    for index, seed in enumerate(execution["seeds"][:reps]):
        order = execution["arm_orders"][index % len(execution["arm_orders"])]
        for arm in order:
            if batch_cost(offset) >= budget:
                print(json.dumps({"halted": True, "reason": "budget",
                                  "spent": batch_cost(offset), "budget": budget}))
                return 2
            cmd = [sys.executable, str(HERE / "workspace_run.py"),
                   "--arm", arm, "--model", execution["requested_model"],
                   "--seed", str(seed), "--rep", str(index + 1),
                   "--timeout", str(execution["agent_timeout_seconds"])]
            result = subprocess.run(cmd, cwd=REPO)
            if result.returncode:
                print(json.dumps({"halted": True, "reason": "arm_failure",
                                  "rep": index + 1, "arm": arm,
                                  "exit_code": result.returncode}))
                return result.returncode
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
