#!/usr/bin/env python3
"""Execute the frozen Sonnet 4.6 admission and paired-study schedule."""

import json
import argparse
import random
import subprocess
import sys
from pathlib import Path

from protocol import REPO, load_protocol
from admission_gate import verify_trackd_admission
from study_budget import recorded_spend


PROTOCOL_PATH = REPO / "protocols" / "sdd_aram_v5_sonnet46.json"
RESULTS_PATH = REPO / "results" / "trackc" / "fleet_runs.jsonl"


def trackd_admission_order(admission):
    order = list(admission["track_d_arm_order"])
    random.Random(admission["track_d_seed"]).shuffle(order)
    return order


def confirmatory_budget_cap(protocol):
    return protocol["stopping_rules"]["confirmatory_batch_budget_cap_usd"]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--harness", default="opencode", choices=("opencode",))
    parser.add_argument(
        "--model",
        default="amazon-bedrock/us.anthropic.claude-sonnet-4-6")
    parser.add_argument("--tickets", default="tickets_v3.json")
    parser.add_argument("--workers", type=int, default=12)
    parser.add_argument("--pairs", type=int, default=None,
                        help="number of confirmatory pairs; admission always runs one seed")
    parser.add_argument("--protocol", default=str(PROTOCOL_PATH),
                        help="frozen protocol JSON to execute")
    parser.add_argument("--budget-usd", type=float, default=None,
                        help="lower optional cap for this study phase")
    parser.add_argument("--phase", choices=("admission", "confirmatory"),
                        default="admission")
    args = parser.parse_args()
    protocol, digest, _ = load_protocol(args.protocol)
    expected_model = protocol["model_contract"]["requested_model"]
    if args.model != expected_model:
        parser.error(f"frozen protocol requires --model {expected_model}")
    if args.phase == "admission":
        if args.pairs not in (None, 1):
            parser.error("the admission phase is exactly one four-arm seed")
        admission = protocol["admission"]
        seeds = [admission["track_d_seed"]]
        orders = [trackd_admission_order(admission)]
        phase_cap = min(protocol["budget"]["admission_seed_cap_usd"],
                        admission["max_spend_usd"])
    else:
        ready, reason = verify_trackd_admission(
            RESULTS_PATH, protocol["protocol_id"], args.model,
            protocol["admission"]["track_d_required_arms"], REPO,
            expected_seed=protocol["admission"]["track_d_seed"],
            expected_worker_count=protocol["pairing"][
                "admission_worker_count"],
            expected_ticket_limit=protocol["corpus_contract"][
                "admission_ticket_limit"])
        if not ready:
            parser.error(f"confirmatory runs blocked: {reason}")
        seeds = protocol["pairing"]["seeds"]
        if args.pairs is not None:
            if args.pairs <= 0:
                parser.error("--pairs must be positive")
            seeds = seeds[:args.pairs]
        phase_cap = confirmatory_budget_cap(protocol)
    if args.budget_usd is not None:
        if args.budget_usd <= 0:
            parser.error("--budget-usd must be positive")
        phase_cap = min(phase_cap, args.budget_usd)
    total_cap = protocol["budget"]["user_confirmed_total_usd"]
    reserve = protocol["budget"]["reserve_before_starting_another_arm_usd"]
    orders = orders if args.phase == "admission" else protocol["pairing"]["arm_orders"]
    print(f"frozen protocol={protocol['protocol_id']} sha256={digest}", flush=True)
    for index, seed in enumerate(seeds):
        order = orders[index % len(orders)]
        print(f"pair {index + 1}/{len(seeds)} seed={seed} order={','.join(order)}",
              flush=True)
        for arm in order:
            spent, unknown_cost_runs = recorded_spend(
                protocol["protocol_id"], args.model)
            if unknown_cost_runs:
                print(json.dumps({
                    "halted": True,
                    "reason": "unknown_recorded_cost",
                    "run_ids": unknown_cost_runs,
                }), flush=True)
                return 2
            if spent >= phase_cap or spent + reserve >= total_cap:
                print(json.dumps({
                    "halted": True,
                    "reason": "study_budget_and_reserve_reached",
                    "phase_budget_usd": phase_cap,
                    "total_budget_usd": total_cap,
                    "reserve_usd": reserve,
                    "recorded_cost_usd": round(spent, 6),
                }), flush=True)
                return 2
            cmd = [
                sys.executable, str(REPO / "harness" / "fleet_run.py"),
                "--harness", args.harness, "--model", args.model,
                "--protocol", args.protocol, "--arms", arm,
                "--workers", str(args.workers), "--tickets", args.tickets,
                "--seed", str(seed), "--reps", "1", "--phase", args.phase,
                "--budget-usd", str(phase_cap),
                "--reserve-usd", str(reserve),
            ]
            if args.phase == "admission":
                cmd.extend([
                    "--limit",
                    str(protocol["corpus_contract"]["admission_ticket_limit"]),
                ])
            result = subprocess.run(cmd, cwd=REPO)
            if result.returncode:
                print(json.dumps({"halted": True, "pair": index + 1,
                                  "seed": seed, "arm": arm,
                                  "exit_code": result.returncode}), flush=True)
                return result.returncode
            spent, unknown_cost_runs = recorded_spend(
                protocol["protocol_id"], args.model)
            if unknown_cost_runs:
                print(json.dumps({
                    "halted": True,
                    "reason": "unknown_recorded_cost",
                    "run_ids": unknown_cost_runs,
                }), flush=True)
                return 2
            print(json.dumps({"study_recorded_cost_usd": round(spent, 6),
                              "phase_budget_usd": phase_cap}), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
