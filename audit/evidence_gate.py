#!/usr/bin/env python3
"""Fail-closed admissibility audit for Nool fleet benchmark evidence.

This module is intentionally independent of the benchmark runner and analysis
code.  It consumes only the frozen protocol and immutable JSONL run records.
It never repairs, imputes, or silently drops malformed evidence.
"""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from datetime import datetime
import hashlib
import json
import math
from pathlib import Path
import random
import re
import sys
from typing import Any


SCHEMA = "nool.benchmark.evidence-audit/v1"
PROFILES = ("efficacy", "economics", "performance")
EXIT_INVALID = 2
EXIT_INSUFFICIENT = 3

BASE_PROVENANCE = {
    "evidence_schema", "run_id", "arm", "repository", "language", "source_kind", "corpus",
    "starter_sha", "model", "harness", "n_workers", "nool_version",
    "git_version", "preflight", "commands", "protocol", "started_utc",
    "finished_utc", "ticket_tier", "footprint_source", "corpus_sha256",
    "task_artifacts_sha256",
}


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def issue(code: str, message: str, *, run_id: str | None = None,
          line: int | None = None, severity: str = "error") -> dict[str, Any]:
    result: dict[str, Any] = {
        "severity": severity,
        "code": code,
        "message": message,
    }
    if run_id is not None:
        result["run_id"] = run_id
    if line is not None:
        result["line"] = line
    return result


def finite_number(value: Any, *, allow_zero: bool = True) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    return math.isfinite(value) and (value >= 0 if allow_zero else value > 0)


def utc_time(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else None


def load_protocol(path: Path) -> tuple[dict[str, Any], str, list[dict[str, Any]]]:
    problems: list[dict[str, Any]] = []
    try:
        protocol = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError) as exc:
        return {}, "", [issue("PROTOCOL_UNREADABLE", str(exc))]
    digest = sha256(path)
    pin = path.with_suffix(".sha256")
    if not pin.is_file():
        problems.append(issue("PROTOCOL_PIN_MISSING", f"missing {pin}"))
    else:
        expected = pin.read_text().split()[0]
        if digest != expected:
            problems.append(issue(
                "PROTOCOL_HASH_MISMATCH",
                f"protocol sha256 {digest} does not match pin {expected}",
            ))
    for key in ("protocol_id", "status", "primary_unit", "required_metrics",
                "primary_comparisons", "minimum_repetitions_per_arm_cell",
                "analysis_rules", "stratify_by"):
        # stratify_by is nested in current protocols; handled just below.
        if key == "stratify_by":
            if not (protocol.get("analysis_rules") or {}).get("stratify_by"):
                problems.append(issue("PROTOCOL_FIELD_MISSING", "analysis_rules.stratify_by"))
        elif key not in protocol:
            problems.append(issue("PROTOCOL_FIELD_MISSING", key))
    if protocol.get("status") != "frozen":
        problems.append(issue("PROTOCOL_NOT_FROZEN", "protocol status is not frozen"))
    if protocol.get("primary_unit") != "run":
        problems.append(issue("WRONG_REPLICATE_UNIT", "primary unit must be run"))
    return protocol, digest, problems


def read_jsonl(path: Path) -> tuple[list[tuple[int, dict[str, Any]]], list[dict[str, Any]]]:
    rows: list[tuple[int, dict[str, Any]]] = []
    problems: list[dict[str, Any]] = []
    try:
        lines = path.read_text().splitlines()
    except OSError as exc:
        return [], [issue("RESULTS_UNREADABLE", str(exc))]
    for line_no, raw in enumerate(lines, 1):
        if not raw.strip():
            problems.append(issue("BLANK_RESULT_LINE", "blank JSONL line", line=line_no))
            continue
        try:
            row = json.loads(raw)
        except json.JSONDecodeError as exc:
            problems.append(issue("MALFORMED_JSON", str(exc), line=line_no))
            continue
        if not isinstance(row, dict):
            problems.append(issue("RESULT_NOT_OBJECT", "run must be a JSON object", line=line_no))
            continue
        rows.append((line_no, row))
    return rows, problems


def command_is_valid(value: Any) -> bool:
    return (isinstance(value, list) and bool(value)
            and all(isinstance(part, str) and part for part in value))


def validate_record(row: dict[str, Any], line: int, protocol: dict[str, Any],
                    protocol_digest: str, profile: str) -> list[dict[str, Any]]:
    rid = row.get("run_id") if isinstance(row.get("run_id"), str) else None
    out: list[dict[str, Any]] = []

    missing = sorted(BASE_PROVENANCE - set(row))
    missing += sorted(set(protocol.get("required_metrics") or []) - set(row))
    for key in missing:
        out.append(issue("REQUIRED_FIELD_MISSING", key, run_id=rid, line=line))

    for key in BASE_PROVENANCE - {"preflight", "commands", "protocol"}:
        if key in row and row[key] in (None, "", [], {}):
            out.append(issue("PROVENANCE_EMPTY", key, run_id=rid, line=line))

    for key in ("corpus_sha256", "task_artifacts_sha256"):
        if key in row and not (isinstance(row[key], str)
                               and re.fullmatch(r"[0-9a-f]{64}", row[key])):
            out.append(issue("ARTIFACT_HASH_INVALID", key, run_id=rid, line=line))
    if ("n_workers" in row
            and (isinstance(row["n_workers"], bool)
                 or not isinstance(row["n_workers"], int)
                 or row["n_workers"] < 1)):
        out.append(issue("WORKER_COUNT_INVALID", "n_workers must be a positive integer",
                         run_id=rid, line=line))
    if row.get("ticket_limit") is not None:
        out.append(issue("PARTIAL_CORPUS_RUN",
                         "ticket_limit runs validate plumbing and are not evidence",
                         run_id=rid, line=line))
    if row.get("acceptance_artifact_suspect"):
        out.append(issue("ACCEPTANCE_ORACLE_SUSPECT",
                         "one or more tickets passed without their own work landing",
                         run_id=rid, line=line))
    if ((row.get("evolution") or {}).get("steer_blocked") or 0) > 0:
        out.append(issue("UNMATCHED_GOVERNANCE_INTERVENTION",
                         "a steering gate, not the compared workflow, held work",
                         run_id=rid, line=line))

    provenance = row.get("protocol")
    expected = {
        "id": protocol.get("protocol_id"), "sha256": protocol_digest,
        "status": "frozen", "primary_unit": "run",
    }
    if not isinstance(provenance, dict):
        out.append(issue("PROTOCOL_PROVENANCE_INVALID", "protocol must be an object",
                         run_id=rid, line=line))
    else:
        for key, value in expected.items():
            if provenance.get(key) != value:
                out.append(issue("PROTOCOL_PROVENANCE_MISMATCH",
                                 f"protocol.{key} != {value!r}", run_id=rid, line=line))

    commands = row.get("commands")
    if not isinstance(commands, dict):
        out.append(issue("COMMANDS_INVALID", "commands must be an object", run_id=rid, line=line))
    else:
        for name in ("build", "test", "accept"):
            if not command_is_valid(commands.get(name)):
                out.append(issue("COMMAND_INVALID", f"commands.{name}", run_id=rid, line=line))
        if (command_is_valid(commands.get("accept"))
                and "{ticket}" not in " ".join(commands["accept"])):
            out.append(issue("ACCEPT_COMMAND_UNSCOPED", "accept command lacks {ticket}",
                             run_id=rid, line=line))

    preflight = row.get("preflight")
    if not isinstance(preflight, dict):
        out.append(issue("PREFLIGHT_INVALID", "preflight must be an object", run_id=rid, line=line))
    else:
        if preflight.get("adapter") != row.get("harness"):
            out.append(issue("ADAPTER_MISMATCH", "preflight adapter differs from harness",
                             run_id=rid, line=line))
        if not preflight.get("cli_version"):
            out.append(issue("CLI_VERSION_MISSING", "preflight cli_version absent",
                             run_id=rid, line=line))
        if preflight.get("user_config_isolated") is not True:
            out.append(issue("ISOLATION_UNPROVEN",
                             "preflight does not prove user configuration isolation",
                             run_id=rid, line=line))

    start, finish = utc_time(row.get("started_utc")), utc_time(row.get("finished_utc"))
    if start is None or finish is None:
        out.append(issue("TIMESTAMP_INVALID", "timestamps must be timezone-aware ISO-8601",
                         run_id=rid, line=line))
    elif finish < start:
        out.append(issue("NEGATIVE_ELAPSED_TIME", "finished_utc precedes started_utc",
                         run_id=rid, line=line))

    wall_ms = row.get("wall_ms")
    if not finite_number(wall_ms, allow_zero=False):
        out.append(issue("WALL_TIME_INVALID", "wall_ms must be positive and finite",
                         run_id=rid, line=line))

    acceptance = row.get("acceptance")
    conditional = row.get("acceptance_conditional")
    owned = row.get("owned_acceptance")
    agents = row.get("agents")
    integration = row.get("integration")
    metric_contract = set(protocol.get("required_metrics") or [])
    if not (isinstance(acceptance, dict) and acceptance
            and all(isinstance(k, str) and isinstance(v, bool)
                    for k, v in acceptance.items())):
        out.append(issue("ACCEPTANCE_INVALID", "acceptance must map tickets to booleans",
                         run_id=rid, line=line))
        ticket_ids: set[str] = set()
    else:
        ticket_ids = set(acceptance)
    if not (isinstance(conditional, dict)
            and set(conditional) == ticket_ids
            and all(v is None or isinstance(v, bool) for v in conditional.values())):
        out.append(issue("CONDITIONAL_ACCEPTANCE_INVALID",
                         "conditional acceptance must cover the same tickets",
                         run_id=rid, line=line))
    if not isinstance(agents, dict) or set(agents) != ticket_ids:
        out.append(issue("AGENT_ACCOUNTING_MISMATCH",
                         "agents must cover exactly the scored tickets",
                         run_id=rid, line=line))
    if not isinstance(integration, list):
        out.append(issue("INTEGRATION_INVALID", "integration must be a list",
                         run_id=rid, line=line))
    else:
        integration_ids = [item.get("ticket") for item in integration if isinstance(item, dict)]
        if (len(integration_ids) != len(integration)
                or len(integration_ids) != len(set(integration_ids))
                or set(integration_ids) != ticket_ids):
            out.append(issue("INTEGRATION_ACCOUNTING_MISMATCH",
                             "integration must cover each scored ticket exactly once",
                             run_id=rid, line=line))

    if "owned_acceptance" in metric_contract:
        if not (isinstance(owned, dict) and set(owned) == ticket_ids
                and all(isinstance(value, bool) for value in owned.values())):
            out.append(issue("OWNED_ACCEPTANCE_INVALID",
                             "owned acceptance must cover the same tickets with booleans",
                             run_id=rid, line=line))
        elif isinstance(conditional, dict) and isinstance(integration, list):
            by_ticket = {item.get("ticket"): item for item in integration
                         if isinstance(item, dict)}
            expected_owned = {
                ticket: bool(conditional.get(ticket) is True
                             and (by_ticket.get(ticket) or {}).get("landed_commit")
                             and not (by_ticket.get(ticket) or {}).get(
                                 "queue_rejected", False))
                for ticket in ticket_ids
            }
            if owned != expected_owned:
                out.append(issue("OWNED_ACCEPTANCE_MISMATCH",
                                 "owned acceptance does not reconcile to landing and conditional scoring",
                                 run_id=rid, line=line))

        pair_id = row.get("pair_id")
        if not isinstance(pair_id, str) or not pair_id.strip():
            out.append(issue("PAIR_ID_INVALID", "pair_id must be a non-empty string",
                             run_id=rid, line=line))
        seed = row.get("shuffle_seed")
        if isinstance(seed, bool) or not isinstance(seed, int):
            out.append(issue("SHUFFLE_SEED_INVALID",
                             "paired evidence requires an explicit integer seed",
                             run_id=rid, line=line))
        order = row.get("ticket_order")
        if not (isinstance(order, list) and len(order) == len(ticket_ids)
                and len(set(order)) == len(order) and set(order) == ticket_ids):
            out.append(issue("TICKET_ORDER_INVALID",
                             "ticket_order must be a permutation of scored tickets",
                             run_id=rid, line=line))

    health = row.get("final_health")
    if not (isinstance(health, dict)
            and isinstance(health.get("build_ok"), bool)
            and isinstance(health.get("smoke_ok"), bool)):
        out.append(issue("FINAL_HEALTH_INVALID", "build_ok and smoke_ok must be booleans",
                         run_id=rid, line=line))

    if ticket_ids and finite_number(wall_ms, allow_zero=False):
        expected_rate = sum(acceptance.values()) / (wall_ms / 60000)
        actual_rate = row.get("throughput_accepted_per_min")
        if not finite_number(actual_rate):
            out.append(issue("THROUGHPUT_INVALID", "throughput must be finite and non-negative",
                             run_id=rid, line=line))
        # The runner records this derived metric to three decimal places.
        elif not math.isclose(actual_rate, expected_rate, rel_tol=1e-6, abs_tol=0.00051):
            out.append(issue("THROUGHPUT_MISMATCH",
                             f"reported {actual_rate}, recomputed {expected_rate}",
                             run_id=rid, line=line))

    if "owned_acceptance" in metric_contract:
        workflow_ms = row.get("workflow_wall_ms")
        if (not finite_number(workflow_ms, allow_zero=False)
                or (finite_number(wall_ms, allow_zero=False)
                    and workflow_ms < wall_ms)):
            out.append(issue("WORKFLOW_TIME_INVALID",
                             "workflow_wall_ms must be positive and include wall_ms",
                             run_id=rid, line=line))
        if isinstance(owned, dict) and ticket_ids:
            owned_count = sum(owned.values())
            for field, elapsed in (
                    ("throughput_owned_per_min", wall_ms),
                    ("workflow_throughput_owned_per_min", workflow_ms)):
                actual = row.get(field)
                if not finite_number(elapsed, allow_zero=False):
                    continue
                expected = owned_count / (elapsed / 60000)
                if (not finite_number(actual)
                        or not math.isclose(actual, expected, rel_tol=1e-6,
                                          abs_tol=0.00051)):
                    out.append(issue("OWNED_THROUGHPUT_MISMATCH",
                                     f"{field} does not reconcile to owned acceptance and time",
                                     run_id=rid, line=line))
            per_owned = row.get("cost_per_owned_acceptance_usd")
            total_cost = row.get("cost_usd")
            if owned_count and finite_number(total_cost):
                expected_cost = total_cost / owned_count
                if (not finite_number(per_owned)
                        or not math.isclose(per_owned, expected_cost,
                                          rel_tol=1e-6, abs_tol=0.000001)):
                    out.append(issue("COST_PER_OWNED_MISMATCH",
                                     "cost per owned acceptance does not reconcile",
                                     run_id=rid, line=line))
            elif per_owned is not None:
                out.append(issue("COST_PER_OWNED_UNDEFINED",
                                 "cost per owned acceptance must be null when cost or denominator is unavailable",
                                 run_id=rid, line=line))

        tasks = row.get("task_ledger_metrics")
        if not isinstance(tasks, dict) or not isinstance(tasks.get("applicable"), bool):
            out.append(issue("TASK_LEDGER_METRICS_INVALID",
                             "task_ledger_metrics must declare applicability",
                             run_id=rid, line=line))
        elif tasks["applicable"]:
            counts = [tasks.get(name) for name in
                      ("attempted", "imported", "landed", "completed", "orphaned")]
            if (not all(isinstance(value, int) and not isinstance(value, bool)
                        and value >= 0 for value in counts)
                    or not (tasks["completed"] <= tasks["landed"]
                            <= tasks["imported"] == tasks["attempted"])
                    or tasks["orphaned"] != tasks["imported"] - tasks["completed"]
                    or not finite_number(tasks.get("import_wall_ms"))
                    or not finite_number(tasks.get("finish_wall_ms"))):
                out.append(issue("TASK_LEDGER_METRICS_MISMATCH",
                                 "task counts and lifecycle timing must reconcile",
                                 run_id=rid, line=line))

        dependency = row.get("dependency_metrics")
        if (not isinstance(dependency, dict)
                or not isinstance(dependency.get("applicable"), bool)):
            out.append(issue("DEPENDENCY_METRICS_INVALID",
                             "dependency_metrics must declare applicability",
                             run_id=rid, line=line))
        elif dependency["applicable"]:
            waits = dependency.get("dependency_wait_ms")
            predecessors = dependency.get("predecessor_landed_commits")
            waves = dependency.get("waves")
            flattened = ([tid for wave in waves for tid in wave]
                         if isinstance(waves, list)
                         and all(isinstance(wave, list) for wave in waves) else [])
            valid = (
                dependency.get("graph_present") is True
                and isinstance(dependency.get("enforced"), bool)
                and isinstance(dependency.get("edge_count"), int)
                and dependency["edge_count"] > 0
                and isinstance(waits, dict)
                and all(tid in ticket_ids and finite_number(value)
                        for tid, value in waits.items())
                and isinstance(predecessors, dict)
                and isinstance(dependency.get("blocked_tickets"), list)
                and isinstance(dependency.get("ordering_violations"),
                               (int, type(None))))
            if dependency.get("enforced"):
                valid = (valid and bool(waves) and len(flattened) == len(set(flattened))
                         and set(flattened) <= ticket_ids
                         and dependency.get("ordering_violations") == 0)
            if row.get("arm") in ("git_speckit", "nool_tasks_sdd_aram"):
                valid = valid and dependency.get("enforced") is True
            if row.get("arm") == "git_speckit":
                valid = (valid and dependency.get("planner") ==
                         "conventional DAG and file-overlap scheduler")
            if row.get("arm") == "nool_tasks_sdd_aram":
                plan = row.get("plan")
                valid = (valid and dependency.get("planner") ==
                         "nool fleet plan --thread --semantic"
                         and isinstance(plan, dict)
                         and plan.get("engine") == dependency.get("planner")
                         and plan.get("waves") == waves
                         and isinstance(plan.get("soft_edges"), list)
                         and plan.get("unplanned") == [])
            if not valid:
                out.append(issue("DEPENDENCY_METRICS_MISMATCH",
                                 "dependency graph, waves, waits, and ordering must reconcile",
                                 run_id=rid, line=line))


        policy = row.get("policy_metrics")
        if not isinstance(policy, dict) or not isinstance(policy.get("applicable"), bool):
            out.append(issue("POLICY_METRICS_INVALID",
                             "policy_metrics must declare applicability",
                             run_id=rid, line=line))
        elif policy["applicable"] and not (
                policy.get("fixture_control_passed") is True
                and policy.get("lifecycle_denial_passed") is True):
            out.append(issue("POLICY_CONTROL_FAILED",
                             "active ARAM evidence requires passing fixture and lifecycle controls",
                             run_id=rid, line=line))

    if isinstance(agents, dict):
        reported_models = {agent.get("model_reported") for agent in agents.values()
                           if isinstance(agent, dict)}
        if None in reported_models or "" in reported_models:
            out.append(issue("ACTUAL_MODEL_UNPROVEN", "one or more agents omit model_reported",
                             run_id=rid, line=line))
        elif reported_models != {row.get("model")}:
            out.append(issue("MODEL_DRIFT", f"reported models: {sorted(reported_models)!r}",
                             run_id=rid, line=line))

    if profile == "economics":
        if not isinstance(agents, dict):
            pass
        else:
            costs = [agent.get("cost_usd") for agent in agents.values()
                     if isinstance(agent, dict)]
            total = row.get("cost_usd")
            if len(costs) != len(agents) or not all(finite_number(cost) for cost in costs):
                out.append(issue("AGENT_COST_UNKNOWN", "every agent cost must be known",
                                 run_id=rid, line=line))
            elif not finite_number(total):
                out.append(issue("TOTAL_COST_UNKNOWN", "run cost must be known",
                                 run_id=rid, line=line))
            elif not math.isclose(sum(costs), total, rel_tol=1e-7, abs_tol=0.001):
                out.append(issue("COST_UNRECONCILED",
                                 f"agent sum {sum(costs)} != run total {total}",
                                 run_id=rid, line=line))

    if profile == "performance":
        environment = row.get("environment")
        required = {"os", "architecture", "cpu", "logical_cpus", "memory_bytes"}
        if not isinstance(environment, dict) or not required <= set(environment):
            out.append(issue("HOST_PROVENANCE_MISSING",
                             "performance evidence requires pinned host metadata",
                             run_id=rid, line=line))

    return out


def normalized_noise(row: dict[str, Any]) -> dict[str, float]:
    value = row.get("footprint_noise")
    if not value:
        return {"drop": 0.0, "add": 0.0}
    return {"drop": value.get("drop", 0.0), "add": value.get("add", 0.0)}


def cell_key(row: dict[str, Any], fields: list[str]) -> str:
    values = {}
    for field in fields:
        value = normalized_noise(row) if field == "footprint_noise" else row.get(field)
        values[field] = value
    return json.dumps(values, sort_keys=True, separators=(",", ":"))


def paired_effect(left_rows: dict[str, dict[str, Any]],
                  right_rows: dict[str, dict[str, Any]],
                  pair_ids: list[str], metric: str) -> dict[str, Any]:
    """Right-minus-left paired mean with a deterministic percentile interval."""
    def value(row: dict[str, Any]) -> float | None:
        if metric == "owned_acceptance_rate":
            owned = row.get("owned_acceptance")
            return (sum(owned.values()) / len(owned)
                    if isinstance(owned, dict) and owned else None)
        candidate = row.get(metric)
        return float(candidate) if finite_number(candidate) else None

    differences = []
    for pair_id in pair_ids:
        left_value, right_value = value(left_rows[pair_id]), value(right_rows[pair_id])
        if left_value is not None and right_value is not None:
            differences.append(right_value - left_value)
    result = {"estimand": metric, "direction": "right_minus_left",
              "n_pairs": len(differences), "mean_difference": None,
              "interval_95pct": None}
    if not differences:
        return result
    result["mean_difference"] = sum(differences) / len(differences)
    if len(differences) < 2:
        return result
    seed = int(hashlib.sha256(
        (metric + "\0" + "\0".join(pair_ids)).encode()).hexdigest()[:16], 16)
    rng = random.Random(seed)
    means = sorted(sum(rng.choice(differences) for _ in differences)
                   / len(differences) for _ in range(10000))
    result["interval_95pct"] = [means[249], means[9749]]
    return result


def validate_attempts(path: Path | None,
                      strict_rows: list[tuple[int, dict[str, Any]]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    if not strict_rows:
        return [], []
    if path is None or not path.is_file():
        return [], [issue("ATTEMPT_LEDGER_MISSING",
                          "fleet-run/v2 evidence requires the external attempt ledger")]
    events, problems = read_jsonl(path)
    starts: Counter[str] = Counter()
    finishes: Counter[str] = Counter()
    outcomes: dict[str, str] = {}
    for line, event in events:
        rid = event.get("run_id")
        if event.get("schema") != "nool.benchmark.attempt/v1" or not isinstance(rid, str):
            problems.append(issue("ATTEMPT_EVENT_INVALID", "bad schema or run_id", line=line))
            continue
        if event.get("event") == "attempt_started":
            starts[rid] += 1
        elif event.get("event") == "attempt_finished":
            finishes[rid] += 1
            outcomes[rid] = event.get("outcome")
        else:
            problems.append(issue("ATTEMPT_EVENT_INVALID", "unknown event", run_id=rid, line=line))
    result_ids = {row["run_id"] for _, row in strict_rows if isinstance(row.get("run_id"), str)}
    for rid in sorted(result_ids | set(starts) | set(finishes)):
        if starts[rid] != 1 or finishes[rid] != 1:
            problems.append(issue("ATTEMPT_EVENT_COUNT_INVALID",
                                  f"starts={starts[rid]} finishes={finishes[rid]}", run_id=rid))
        if rid not in result_ids:
            problems.append(issue("ATTEMPT_WITHOUT_RESULT",
                                  "attempt did not produce a fleet-run/v2 record", run_id=rid))
        elif outcomes.get(rid) != "record_ready":
            problems.append(issue("ATTEMPT_FAILED_BEFORE_RECORD",
                                  f"terminal outcome is {outcomes.get(rid)!r}", run_id=rid))
    return [event for _, event in events], problems


def audit(results_path: Path, protocol_path: Path, profile: str = "efficacy",
          min_reps: int | None = None, extra_artifacts: list[Path] | None = None,
          attempt_ledger: Path | None = None) -> dict[str, Any]:
    if profile not in PROFILES:
        raise ValueError(f"unknown profile {profile!r}")
    protocol, protocol_digest, problems = load_protocol(protocol_path)
    rows, read_problems = read_jsonl(results_path)
    problems.extend(read_problems)

    protocol_min = protocol.get("minimum_repetitions_per_arm_cell")
    if not isinstance(protocol_min, int) or protocol_min < 1:
        problems.append(issue("MIN_REPETITIONS_INVALID", "protocol minimum is not positive"))
        protocol_min = 1
    requested_min = protocol_min if min_reps is None else min_reps
    if requested_min < protocol_min:
        problems.append(issue("MIN_REPETITIONS_WEAKENED",
                              f"requested {requested_min}, protocol requires {protocol_min}"))

    # The schema boundary is outcome-independent: all new runs receive v2,
    # while historical records remain visible but cannot contaminate it.
    strict_rows = [(line, row) for line, row in rows
                   if row.get("evidence_schema") == "fleet-run/v2"]
    _, attempt_problems = validate_attempts(attempt_ledger, strict_rows)
    problems.extend(attempt_problems)
    ids = [row.get("run_id") for _, row in strict_rows]
    for rid, count in Counter(ids).items():
        if rid is None or count > 1:
            problems.append(issue("RUN_ID_DUPLICATE" if rid else "RUN_ID_MISSING",
                                  f"run id appears {count} time(s)", run_id=rid))

    excluded: list[dict[str, Any]] = []
    valid_rows: list[dict[str, Any]] = []
    exclude_scripted = bool((protocol.get("analysis_rules") or {}).get(
        "exclude_scripted_adapter_from_evidence"))
    for line, row in rows:
        if row.get("evidence_schema") != "fleet-run/v2":
            excluded.append({"run_id": row.get("run_id"), "line": line,
                             "reason_code": "LEGACY_SCHEMA_PRE_GATE"})
            continue
        if exclude_scripted and row.get("harness") == "scripted":
            excluded.append({"run_id": row.get("run_id"), "line": line,
                             "reason_code": "SCRIPTED_PROTOCOL_VALIDATION_ONLY"})
            continue
        record_problems = validate_record(row, line, protocol, protocol_digest, profile)
        problems.extend(record_problems)
        if not any(item["severity"] == "error" for item in record_problems):
            valid_rows.append(row)

    fields = list((protocol.get("analysis_rules") or {}).get("stratify_by") or [])
    cells: dict[str, dict[str, list[str]]] = defaultdict(lambda: defaultdict(list))
    for row in valid_rows:
        cells[cell_key(row, fields)][row["arm"]].append(row["run_id"])
    rows_by_id = {row["run_id"]: row for row in valid_rows}
    require_pairs = bool((protocol.get("analysis_rules") or {}).get(
        "require_pair_id_match_for_primary_comparisons"))

    comparisons = []
    complete = 0
    for left, right in protocol.get("primary_comparisons") or []:
        all_keys = sorted(key for key, arms in cells.items() if left in arms or right in arms)
        for key in all_keys:
            counts = {left: len(cells[key].get(left, [])), right: len(cells[key].get(right, []))}
            paired_ids: list[str] = []
            effects: list[dict[str, Any]] = []
            if require_pairs:
                pair_sets = {}
                arm_pairs = {}
                for arm in (left, right):
                    arm_rows = [rows_by_id[rid] for rid in cells[key].get(arm, [])]
                    values = [row.get("pair_id") for row in arm_rows]
                    duplicates = [pair for pair, count in Counter(values).items()
                                  if pair is not None and count > 1]
                    if duplicates:
                        problems.append(issue(
                            "PAIR_ID_DUPLICATE_ARM",
                            f"{arm} repeats pair ids {sorted(duplicates)!r}"))
                    pair_sets[arm] = {pair for pair in values
                                      if isinstance(pair, str) and pair}
                    arm_pairs[arm] = {row["pair_id"]: row for row in arm_rows
                                      if isinstance(row.get("pair_id"), str)
                                      and row.get("pair_id")}
                paired_ids = sorted(pair_sets[left] & pair_sets[right])
                replicate_count = len(paired_ids)
                effects = [paired_effect(arm_pairs[left], arm_pairs[right],
                                         paired_ids, metric)
                           for metric in (
                               "owned_acceptance_rate",
                               "workflow_throughput_owned_per_min",
                               "cost_per_owned_acceptance_usd")]
            else:
                replicate_count = min(counts.values())
            status = (
                "admissible"
                if replicate_count >= requested_min
                else "insufficient_evidence"
            )
            complete += status == "admissible"
            comparisons.append({
                "arms": [left, right], "cell": json.loads(key), "counts": counts,
                "paired_count": replicate_count,
                "pair_ids": paired_ids,
                "paired_effects": effects,
                "minimum_repetitions": requested_min, "status": status,
                "run_ids": {left: cells[key].get(left, []), right: cells[key].get(right, [])},
            })

    artifacts = []
    for role, path in [("results", results_path), ("protocol", protocol_path)]:
        if path.is_file():
            artifacts.append({"role": role, "path": str(path), "sha256": sha256(path),
                              "bytes": path.stat().st_size})
    for path in extra_artifacts or []:
        if path.is_file():
            artifacts.append({"role": "supporting", "path": str(path), "sha256": sha256(path),
                              "bytes": path.stat().st_size})
        else:
            problems.append(issue("ARTIFACT_MISSING", str(path)))
    if attempt_ledger and attempt_ledger.is_file():
        artifacts.append({"role": "attempt-ledger", "path": str(attempt_ledger),
                          "sha256": sha256(attempt_ledger),
                          "bytes": attempt_ledger.stat().st_size})

    errors = [item for item in problems if item["severity"] == "error"]
    if errors:
        status = "invalid"
    elif complete == 0:
        status = "insufficient_evidence"
    else:
        status = "admissible_for_cell_level_inference"
    return {
        "schema": SCHEMA,
        "status": status,
        "profile": profile,
        "claim_limit": "Admissibility permits cell-level analysis only.",
        "limitations": [
            "No product-superiority claim follows without an estimated effect and uncertainty.",
            "This audit cannot prove all attempted processes were recorded without an external attempt ledger.",
            "Acceptance-oracle independence and mutation adequacy require separately preserved evidence.",
            "External replication, protocol-wide coverage, buyer representativeness, and causal ROI are separate claims.",
        ],
        "protocol": {"id": protocol.get("protocol_id"), "sha256": protocol_digest,
                     "minimum_repetitions_per_arm_cell": protocol_min},
        "summary": {"records_read": len(rows), "records_valid": len(valid_rows),
                    "records_excluded": len(excluded), "errors": len(errors),
                    "admissible_comparisons": complete},
        "artifacts": artifacts,
        "coverage": {
            "languages": sorted({row.get("language") for row in valid_rows}),
            "repositories": sorted({row.get("repository") for row in valid_rows}),
            "harnesses": sorted({row.get("harness") for row in valid_rows}),
            "models": sorted({row.get("model") for row in valid_rows}),
        },
        "issues": problems,
        "excluded": excluded,
        "comparisons": comparisons,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--results", type=Path, required=True)
    parser.add_argument("--protocol", type=Path, required=True)
    parser.add_argument("--profile", choices=PROFILES, default="efficacy")
    parser.add_argument("--min-reps", type=int)
    parser.add_argument("--artifact", action="append", type=Path, default=[])
    parser.add_argument("--attempt-ledger", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    report = audit(args.results, args.protocol, args.profile, args.min_reps,
                   args.artifact, args.attempt_ledger)
    rendered = json.dumps(report, indent=2, sort_keys=True) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(rendered)
    else:
        sys.stdout.write(rendered)
    if report["status"] == "invalid":
        return EXIT_INVALID
    if report["status"] == "insufficient_evidence":
        return EXIT_INSUFFICIENT
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
