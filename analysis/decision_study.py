#!/usr/bin/env python3
"""Paired analysis for the Sonnet decision-focused study."""

import argparse
import json
import random
import statistics
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "harness"))
from admission_gate import _valid_evidence  # noqa: E402
from protocol import load_protocol  # noqa: E402


REPO = Path(__file__).resolve().parents[1]
DEFAULT_RESULTS = REPO / "results" / "trackc" / "fleet_runs.jsonl"


def _percentile(values, probability):
    ordered = sorted(values)
    if not ordered:
        return None
    position = (len(ordered) - 1) * probability
    lower = int(position)
    upper = min(lower + 1, len(ordered) - 1)
    fraction = position - lower
    return ordered[lower] * (1 - fraction) + ordered[upper] * fraction


def _bootstrap_interval(values, seed, samples=20000):
    if not values:
        return None
    rng = random.Random(seed)
    estimates = [
        statistics.mean(rng.choices(values, k=len(values)))
        for _ in range(samples)
    ]
    return [
        round(_percentile(estimates, 0.025), 6),
        round(_percentile(estimates, 0.975), 6),
    ]


def _owned_rate(record):
    owned = record.get("owned_acceptance")
    if not isinstance(owned, dict) or not owned:
        return None
    return sum(value is True for value in owned.values()) / len(owned)


def _cost_per_owned(record):
    rate = _owned_rate(record)
    count = sum(value is True for value in record["owned_acceptance"].values())
    cost = record.get("cost_usd")
    if rate is None or count == 0 or cost is None:
        return None
    return float(cost) / count


def _pair_metric_ratio(treatment, control, metric):
    if metric == "cost_per_owned":
        numerator = _cost_per_owned(treatment)
        denominator = _cost_per_owned(control)
    else:
        numerator = treatment.get("workflow_wall_ms")
        denominator = control.get("workflow_wall_ms")
    if numerator is None or denominator is None or denominator <= 0:
        return None
    return float(numerator) / float(denominator)


def analyze_records(records, protocol, repo_root=REPO, seed=7,
                    bootstrap_samples=20000):
    comparison = protocol["primary_comparisons"][0]
    control_arm, treatment_arm = comparison
    model = protocol["model_contract"]["requested_model"]
    protocol_id = protocol["protocol_id"]
    counts = Counter()
    candidates = defaultdict(list)
    attempt_ledger = []

    for record in records:
        if ((record.get("protocol") or {}).get("id") != protocol_id
                or record.get("model") != model):
            continue
        phase = record.get("phase")
        attempt_ledger.append({
            "run_id": record.get("run_id"),
            "pair_id": record.get("pair_id"),
            "phase": phase,
            "arm": record.get("arm"),
            "attempt_classification": record.get(
                "attempt_classification", "unclassified"),
            "evidence_bundle_path": record.get("evidence_bundle_path"),
            "evidence_bundle_sha256": record.get("evidence_bundle_sha256"),
        })
        if phase == "admission":
            counts["admission_attempts"] += 1
            continue
        if phase != "confirmatory":
            continue
        counts["confirmatory_attempts"] += 1
        counts[record.get("attempt_classification", "unclassified")] += 1
        candidates[record.get("pair_id")].append(record)

    paired = []
    excluded = {}
    for pair_id, attempts in candidates.items():
        by_arm = defaultdict(list)
        for attempt in attempts:
            by_arm[attempt.get("arm")].append(attempt)
        if (len(by_arm[control_arm]) != 1
                or len(by_arm[treatment_arm]) != 1):
            excluded[pair_id] = "missing or duplicate primary-arm attempt"
            continue
        control, treatment = by_arm[control_arm][0], by_arm[treatment_arm][0]
        if any(attempt.get("attempt_classification")
               not in ("valid_agent_success", "valid_agent_failure")
               for attempt in (control, treatment)):
            excluded[pair_id] = "infrastructure-invalid attempt"
            continue
        if any(not _valid_evidence(attempt, repo_root)
               for attempt in (control, treatment)):
            excluded[pair_id] = "missing or unverifiable evidence bundle"
            continue
        if (control.get("shuffle_seed") != treatment.get("shuffle_seed")
                or control.get("ticket_order") != treatment.get("ticket_order")):
            excluded[pair_id] = "pair protocol mismatch"
            continue
        control_rate = _owned_rate(control)
        treatment_rate = _owned_rate(treatment)
        if control_rate is None or treatment_rate is None:
            excluded[pair_id] = "owned acceptance missing"
            continue
        paired.append({
            "pair_id": pair_id,
            "owned_acceptance_effect": treatment_rate - control_rate,
            "cost_per_owned_ratio": _pair_metric_ratio(
                treatment, control, "cost_per_owned"),
            "workflow_time_ratio": _pair_metric_ratio(
                treatment, control, "workflow_time"),
            "control_owned_rate": control_rate,
            "treatment_owned_rate": treatment_rate,
        })

    effects = [pair["owned_acceptance_effect"] for pair in paired]
    cost_ratios = [pair["cost_per_owned_ratio"] for pair in paired
                   if pair["cost_per_owned_ratio"] is not None]
    time_ratios = [pair["workflow_time_ratio"] for pair in paired
                   if pair["workflow_time_ratio"] is not None]
    effect = statistics.mean(effects) if effects else None
    effect_ci = _bootstrap_interval(effects, seed, bootstrap_samples)
    cost_ratio = statistics.mean(cost_ratios) if cost_ratios else None
    cost_ci = _bootstrap_interval(cost_ratios, seed + 1, bootstrap_samples)
    time_ratio = statistics.mean(time_ratios) if time_ratios else None
    time_ci = _bootstrap_interval(time_ratios, seed + 2, bootstrap_samples)

    decision = "inconclusive"
    target_pairs = protocol["sample_size_plan"]["confirmatory_pairs"]
    threshold = protocol["decision_threshold"]
    if (len(paired) >= target_pairs and effect is not None and effect_ci
            and cost_ratio is not None and cost_ci
            and time_ratio is not None and time_ci):
        if (effect >= threshold["minimum_worthwhile_owned_acceptance_improvement"]
                and effect_ci[0] > 0
                and cost_ratio <= threshold[
                    "maximum_acceptable_cost_per_owned_acceptance_ratio"]
                and time_ratio <= threshold[
                    "maximum_acceptable_workflow_time_ratio"]):
            decision = "adopt"
        elif (effect_ci[1] <
              threshold["minimum_worthwhile_owned_acceptance_improvement"]
              or cost_ci[0] >
              threshold["maximum_acceptable_cost_per_owned_acceptance_ratio"]
              or time_ci[0] >
              threshold["maximum_acceptable_workflow_time_ratio"]):
            decision = "no_go"

    return {
        "protocol_id": protocol_id,
        "model": model,
        "comparison": {
            "control": control_arm,
            "treatment": treatment_arm,
        },
        "decision_threshold": threshold,
        "sample_size_plan": protocol["sample_size_plan"],
        "attempt_counts": dict(sorted(counts.items())),
        "attempt_ledger": attempt_ledger,
        "valid_paired_count": len(paired),
        "target_paired_count": target_pairs,
        "paired_owned_acceptance_effect": (
            round(effect, 6) if effect is not None else None),
        "paired_owned_acceptance_95pct_bootstrap_ci": effect_ci,
        "mean_cost_per_owned_acceptance_ratio": (
            round(cost_ratio, 6) if cost_ratio is not None else None),
        "cost_ratio_95pct_bootstrap_ci": cost_ci,
        "mean_workflow_time_ratio": (
            round(time_ratio, 6) if time_ratio is not None else None),
        "workflow_time_ratio_95pct_bootstrap_ci": time_ci,
        "pairs_without_cost_ratio": len(paired) - len(cost_ratios),
        "pairs_without_time_ratio": len(paired) - len(time_ratios),
        "excluded_pairs": excluded,
        "decision": decision,
        "paired_records": paired,
    }


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--protocol", default=str(
        REPO / "protocols" / "sdd_aram_v5_sonnet46.json"))
    parser.add_argument("--results", default=str(DEFAULT_RESULTS))
    parser.add_argument("--output")
    parser.add_argument("--seed", type=int, default=20261130)
    args = parser.parse_args(argv)
    protocol, digest, protocol_path = load_protocol(args.protocol)
    records_path = Path(args.results)
    records = []
    if records_path.exists():
        with records_path.open() as stream:
            for line_number, line in enumerate(stream, start=1):
                try:
                    records.append(json.loads(line))
                except json.JSONDecodeError as exc:
                    parser.error(f"invalid JSON at {records_path}:{line_number}: {exc}")
    report = analyze_records(records, protocol, REPO, args.seed)
    report["protocol_sha256"] = digest
    report["protocol_path"] = str(protocol_path.relative_to(REPO))
    output = json.dumps(report, indent=2, sort_keys=True)
    if args.output:
        Path(args.output).write_text(output + "\n")
    print(output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
