"""Auditable derived metrics for dependency-aware workspace benchmarks."""

from __future__ import annotations

from collections import defaultdict
from statistics import median


def _ancestors(tickets):
    parents = {t["id"]: set(t.get("depends_on", [])) for t in tickets}
    memo = {}

    def visit(task_id, active=frozenset()):
        if task_id in memo:
            return memo[task_id]
        if task_id in active:
            raise ValueError("dependency cycle")
        result = set(parents[task_id])
        for parent in parents[task_id]:
            result.update(visit(parent, active | {task_id}))
        memo[task_id] = result
        return result

    return {task_id: visit(task_id) for task_id in parents}


def plan_quality(tickets, waves):
    """Score ordering safety and available parallelism without model outcomes."""
    task_ids = {t["id"] for t in tickets}
    flattened = [task_id for wave in waves for task_id in wave]
    if len(flattened) != len(set(flattened)) or set(flattened) != task_ids:
        raise ValueError("waves must partition the task corpus")
    wave_of = {task_id: index for index, wave in enumerate(waves)
               for task_id in wave}
    direct_edges = [(parent, t["id"]) for t in tickets
                    for parent in t.get("depends_on", [])]
    violations = [(parent, child) for parent, child in direct_edges
                  if wave_of[parent] >= wave_of[child]]
    ancestors = _ancestors(tickets)
    independent_pairs = 0
    coscheduled_independent_pairs = 0
    ids = sorted(task_ids)
    for index, left in enumerate(ids):
        for right in ids[index + 1:]:
            if left not in ancestors[right] and right not in ancestors[left]:
                independent_pairs += 1
                coscheduled_independent_pairs += wave_of[left] == wave_of[right]
    return {
        "dependency_edges": len(direct_edges),
        "ordering_violations": len(violations),
        "ordering_valid": not violations,
        "parallel_width": max(map(len, waves), default=0),
        "independent_pairs": independent_pairs,
        "coscheduled_independent_pairs": coscheduled_independent_pairs,
        "parallel_opportunity_recall": (round(coscheduled_independent_pairs /
                                               independent_pairs, 6)
                                        if independent_pairs else None),
    }


def outcome_metrics(tickets, waves, acceptance, agents, workflow_wall_ms,
                    total_cost_usd):
    """Separate primary completion from propagation, rework, and efficiency."""
    ancestors = _ancestors(tickets)
    accepted = {task_id for task_id, value in acceptance.items() if value is True}
    rejected = set(acceptance) - accepted
    poisoned = {task_id for task_id in rejected
                if any(parent in rejected for parent in ancestors[task_id])}
    isolated = rejected - poisoned
    successful_agent_rejected = {
        task_id for task_id in rejected
        if agents.get(task_id, {}).get("exit_code") == 0
        and not agents.get(task_id, {}).get("is_error")
    }
    weights = {t["id"]: float(t.get("weight", 1.0)) for t in tickets}
    total_weight = sum(weights.values())
    accepted_weight = sum(weights[task_id] for task_id in accepted)
    agent_work_ms = sum(float(agent.get("wall_ms") or 0)
                        for agent in agents.values())
    ideal_wave_ms = sum(max((float(agents.get(task_id, {}).get("wall_ms") or 0)
                             for task_id in wave), default=0)
                        for wave in waves)
    per_wave = [{"wave": index, "tasks": list(wave),
                 "accepted": sum(acceptance.get(task_id) is True
                                 for task_id in wave),
                 "attempted": len(wave)}
                for index, wave in enumerate(waves)]
    return {
        "completion_rate": (round(len(accepted) / len(tickets), 6)
                            if tickets else None),
        "weighted_partial_credit": (round(accepted_weight / total_weight, 6)
                                    if total_weight else None),
        "downstream_poisoned_tasks": len(poisoned),
        "downstream_poisoned_task_ids": sorted(poisoned),
        "isolated_failed_tasks": len(isolated),
        "isolated_failed_task_ids": sorted(isolated),
        "apparent_agent_success_but_rejected": len(successful_agent_rejected),
        "apparent_agent_success_but_rejected_ids": sorted(successful_agent_rejected),
        "accepted_per_wave": per_wave,
        "agent_work_ms": round(agent_work_ms, 1),
        "ideal_dependency_wave_ms": round(ideal_wave_ms, 1),
        "concurrency_speedup": (round(agent_work_ms / workflow_wall_ms, 6)
                              if workflow_wall_ms else None),
        "orchestration_overhead_ratio": (round((workflow_wall_ms - ideal_wave_ms) /
                                               workflow_wall_ms, 6)
                                         if workflow_wall_ms else None),
        "cost_per_accepted_task_usd": (round(total_cost_usd / len(accepted), 6)
                                       if total_cost_usd is not None and accepted
                                       else None),
    }


def notice_lifecycle_metrics(items, processed):
    """Measure breaking-notice recall, processing, completion, and latency."""
    breaking = [item for item in items
                if item.get("notice", {}).get("severity") == "breaking"]
    processed_by_id = {item.get("id"): item for item in processed}
    process_latencies = []
    done_latencies = []
    for item in breaking:
        emitted = int(item["notice"]["emitted_hlc"].split("-")[0])
        process = processed_by_id.get(item.get("id"), {})
        if process.get("processed_epoch_ms") is not None:
            process_latencies.append(process["processed_epoch_ms"] - emitted)
        for reply in item.get("replies", []):
            if reply.get("verdict") == "done":
                done = int(reply["created_hlc"].split("-")[0])
                done_latencies.append(done - emitted)
    return {
        "breaking_notice_count": len(breaking),
        "processed_breaking_count": sum(item.get("severity") == "breaking"
                                        for item in processed),
        "done_reply_count": len(done_latencies),
        "delivery_to_process_ms_median": (median(process_latencies)
                                          if process_latencies else None),
        "delivery_to_done_ms_median": (median(done_latencies)
                                       if done_latencies else None),
        "delivery_to_process_ms": process_latencies,
        "delivery_to_done_ms": done_latencies,
    }
