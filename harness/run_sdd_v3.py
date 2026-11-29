#!/usr/bin/env python3
"""Execute the frozen v3 paired schedule without outcome-based reruns."""

import json
import argparse
import subprocess
import sys
from pathlib import Path

from protocol import REPO, load_protocol


PROTOCOL_PATH = REPO / "protocols" / "sdd_aram_v3.json"
RESULTS_PATH = REPO / "results" / "trackc" / "fleet_runs.jsonl"


def recorded_cost_after(offset):
    if not RESULTS_PATH.exists():
        return 0.0
    total = 0.0
    with RESULTS_PATH.open() as stream:
        stream.seek(offset)
        for line in stream:
            try:
                total += float(json.loads(line).get("cost_usd") or 0)
            except (ValueError, json.JSONDecodeError):
                pass
    return total


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--harness", default="opencode", choices=("opencode",))
    parser.add_argument("--model", default="amazon-bedrock/qwen.qwen3-coder-next")
    parser.add_argument("--tickets", default="tickets_sdd_v3.json")
    parser.add_argument("--workers", type=int, default=2)
    parser.add_argument("--pairs", type=int, default=None,
                        help="pipeline smoke only; a partial run is not confirmatory evidence")
    parser.add_argument("--budget-usd", type=float, default=None,
                        help="hard batch guard checked after every recorded run")
    args = parser.parse_args()
    protocol, digest, _ = load_protocol(PROTOCOL_PATH)
    expected_model = protocol["model_contract"]["requested_model"]
    if args.model != expected_model:
        parser.error(f"frozen protocol requires --model {expected_model}")
    result_offset = RESULTS_PATH.stat().st_size if RESULTS_PATH.exists() else 0
    seeds = protocol["pairing"]["seeds"]
    if args.pairs is not None:
        seeds = seeds[:args.pairs]
    orders = protocol["pairing"]["arm_orders"]
    print(f"frozen protocol={protocol['protocol_id']} sha256={digest}", flush=True)
    for index, seed in enumerate(seeds):
        order = orders[index % len(orders)]
        print(f"pair {index + 1}/{len(seeds)} seed={seed} order={','.join(order)}",
              flush=True)
        for arm in order:
            spent = recorded_cost_after(result_offset)
            if args.budget_usd is not None and spent >= args.budget_usd:
                print(json.dumps({"halted": True, "reason": "batch_budget_reached",
                                  "budget_usd": args.budget_usd,
                                  "recorded_cost_usd": round(spent, 4)}), flush=True)
                return 2
            cmd = [
                sys.executable, str(REPO / "harness" / "fleet_run.py"),
                "--harness", args.harness, "--model", args.model,
                "--protocol", str(PROTOCOL_PATH), "--arms", arm,
                "--workers", str(args.workers), "--tickets", args.tickets,
                "--seed", str(seed), "--reps", "1",
            ]
            result = subprocess.run(cmd, cwd=REPO)
            if result.returncode:
                print(json.dumps({"halted": True, "pair": index + 1,
                                  "seed": seed, "arm": arm,
                                  "exit_code": result.returncode}), flush=True)
                return result.returncode
            spent = recorded_cost_after(result_offset)
            print(json.dumps({"batch_recorded_cost_usd": round(spent, 4),
                              "budget_usd": args.budget_usd}), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
