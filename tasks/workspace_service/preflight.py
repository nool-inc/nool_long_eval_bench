#!/usr/bin/env python3
"""Admission gates for paid workspace benchmark execution."""

import argparse
import hashlib
import json
import tomllib
from pathlib import Path


ROOT = Path(__file__).resolve().parent
REPO = ROOT.parents[1]


def load(path):
    return json.loads(Path(path).read_text())


def validate(*, observed_plan=None, paid=False):
    corpus = load(ROOT / "tickets_workspace_v1.json")
    protocol = load(REPO / "protocols" / "workspace_v1.json")
    protocol_path = REPO / "protocols" / "workspace_v1.json"
    workspace = tomllib.loads((ROOT / "starter" / "workspace.toml").read_text())
    governance = tomllib.loads(
        (REPO / "harness" / "governance" / "nool_governed.toml").read_text())
    errors = []

    tickets = corpus["tickets"]
    by_id = {ticket["id"]: ticket for ticket in tickets}
    if len(by_id) != len(tickets):
        errors.append("duplicate task IDs")
    edge_count = 0
    for ticket in tickets:
        unknown = set(ticket["depends_on"]) - set(by_id)
        if unknown:
            errors.append(f"{ticket['id']} unknown dependencies: {sorted(unknown)}")
        edge_count += len(ticket["depends_on"])
        repo = ROOT / "starter" / corpus["repositories"][ticket["repository"]]
        for scope in ticket["footprint"]:
            if not (repo / scope).is_file():
                errors.append(f"{ticket['id']} missing semantic scope: {scope}")
    if edge_count == 0:
        errors.append("corpus has no dependency edges")
    expected_waves = corpus["expected_parallel_waves"]
    if max(map(len, expected_waves), default=0) <= 1:
        errors.append("corpus has no authored parallel wave")

    manifest = workspace["workspace"]
    actual_edges = {(edge["from"], edge["on"], edge["kind"])
                    for edge in manifest.get("depends", [])}
    expected_edges = {
        ("checkout-web", "billing-api", "contract"),
        ("usage-reports", "billing-api", "contract"),
    }
    if actual_edges != expected_edges:
        errors.append(f"workspace contract edges differ: {sorted(actual_edges)}")
    if manifest.get("notices", {}).get("enabled") is not True:
        errors.append("workspace notices are disabled")
    if manifest.get("notices", {}).get("mode") != "gate":
        errors.append("workspace notices must use gate mode")

    for section, key, expected in (
        ("analysis", "ast_enabled", True),
        ("reification", "enabled", True),
        ("reification", "run_ghost_tests", True),
        ("fleet", "width", 2),
        ("fleet", "max_width", 2),
    ):
        if governance.get(section, {}).get(key) != expected:
            errors.append(f"nool.toml profile requires [{section}] {key}={expected}")

    if protocol["arms"] != corpus["required_arms"]:
        errors.append("protocol arms do not match the corpus controls")
    gates = protocol.get("admission_gates", {})
    if not gates or not all(value is True for value in gates.values()):
        errors.append("protocol admission gates are incomplete")
    failure_rule = protocol.get("infrastructure_failure_rule", {})
    if not (failure_rule.get("invalidate_entire_pair")
            and failure_rule.get("retain_every_attempt")):
        errors.append("protocol infrastructure invalidation rule is incomplete")
    if paid:
        pin = protocol_path.with_suffix(".sha256")
        if protocol.get("status") != "frozen" or not pin.is_file():
            errors.append("paid execution requires a frozen, hash-pinned protocol")
        elif pin.read_text().split()[0] != hashlib.sha256(
                protocol_path.read_bytes()).hexdigest():
            errors.append("workspace protocol hash does not match its pin")

    if observed_plan is not None:
        observed_path = Path(observed_plan)
        if hashlib.sha256(observed_path.read_bytes()).hexdigest() != protocol.get(
                "observed_plan_sha256"):
            errors.append("observed plan hash does not match the frozen protocol")
        plan = load(observed_path)
        waves = plan.get("waves") or []
        observed_ids = [item for wave in waves for item in wave]
        if set(observed_ids) != set(by_id) or len(observed_ids) != len(by_id):
            errors.append("observed plan does not partition the task corpus")
        if max(map(len, waves), default=0) <= 1:
            errors.append("observed semantic plan has no parallel wave")
        if plan.get("parallel_width", 0) <= 1:
            errors.append("observed semantic plan reports width <= 1")
    elif paid:
        errors.append("paid execution requires --observed-plan")

    if errors:
        raise SystemExit("workspace preflight refused:\n- " + "\n- ".join(errors))
    print(json.dumps({"admitted": True, "paid": paid,
                      "tasks": len(tickets), "dependency_edges": edge_count,
                      "authored_max_width": max(map(len, expected_waves))},
                     sort_keys=True))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--observed-plan")
    parser.add_argument("--paid", action="store_true")
    args = parser.parse_args()
    validate(observed_plan=args.observed_plan, paid=args.paid)


if __name__ == "__main__":
    main()
