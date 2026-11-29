#!/usr/bin/env python3
"""Host launcher: refresh AWS Login credentials before every Docker arm."""

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
import sys

REPO = Path(__file__).resolve().parents[1]
PROTOCOL = REPO / "protocols" / "workspace_v1.json"
RUNS = REPO / "results" / "workspace_v1" / "runs.jsonl"
IMAGE = "nool-bench-bedrock-enterprise:v3"


def credentials():
    completed = subprocess.run(
        ["aws", "configure", "export-credentials", "--profile", "default",
         "--format", "process"], capture_output=True, text=True, check=True)
    value = json.loads(completed.stdout)
    expiration = datetime.fromisoformat(value["Expiration"])
    remaining = (expiration - datetime.now(timezone.utc)).total_seconds()
    if remaining < 660:
        raise RuntimeError(f"AWS credentials have only {remaining:.0f}s remaining")
    return {
        "AWS_ACCESS_KEY_ID": value["AccessKeyId"],
        "AWS_SECRET_ACCESS_KEY": value["SecretAccessKey"],
        "AWS_SESSION_TOKEN": value["SessionToken"],
        "AWS_REGION": "us-east-1", "AWS_DEFAULT_REGION": "us-east-1",
    }


def recorded_cost(offset):
    if not RUNS.exists():
        return 0.0
    total = 0.0
    with RUNS.open() as stream:
        stream.seek(offset)
        for line in stream:
            cost = json.loads(line).get("cost_usd")
            if cost is not None:
                total += cost
    return total


def run_arm(arm, rep, seed, execution):
    fresh = credentials()
    env = dict(os.environ, **fresh)
    command = [
        "docker", "run", "--rm", "--init", "--entrypoint", "python3",
        "--mount", f"type=bind,src={REPO},dst=/work",
        "--mount", "source=nool-bench-license-v3,target=/root/.config/nool",
        "--mount", "source=nool-bench-state-v3,target=/root/.nool",
        "-e", "AWS_ACCESS_KEY_ID", "-e", "AWS_SECRET_ACCESS_KEY",
        "-e", "AWS_SESSION_TOKEN", "-e", "AWS_REGION",
        "-e", "AWS_DEFAULT_REGION", "-w", "/work", IMAGE,
        "harness/workspace_run.py", "--arm", arm,
        "--model", execution["requested_model"], "--seed", str(seed),
        "--rep", str(rep), "--timeout", str(execution["agent_timeout_seconds"]),
    ]
    return subprocess.run(command, cwd=REPO, env=env).returncode


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--reps", type=int, default=8)
    parser.add_argument("--budget-usd", type=float, default=500)
    args = parser.parse_args()
    protocol = json.loads(PROTOCOL.read_text())
    execution = protocol["execution"]
    if args.reps > len(execution["seeds"]):
        parser.error("reps exceed the frozen schedule")
    offset = RUNS.stat().st_size if RUNS.exists() else 0
    for index, seed in enumerate(execution["seeds"][:args.reps]):
        for arm in execution["arm_orders"][index % len(execution["arm_orders"])]:
            if recorded_cost(offset) >= args.budget_usd:
                print(json.dumps({"halted": True, "reason": "budget",
                                  "spent": recorded_cost(offset)}))
                return 2
            rc = run_arm(arm, index + 1, seed, execution)
            if rc:
                print(json.dumps({"halted": True, "reason": "arm_failure",
                                  "rep": index + 1, "arm": arm, "exit_code": rc}))
                return rc
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

