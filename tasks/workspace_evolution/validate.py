#!/usr/bin/env python3
"""Fail-closed structural admission for the workspace-evolution corpus."""

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def validate(path=ROOT / "corpus_v2.json"):
    corpus = json.loads(Path(path).read_text())
    errors = []
    episodes = corpus.get("episodes", [])
    all_ids = set()
    conflict_count = dependency_count = 0
    for episode in episodes:
        tickets = episode.get("tasks", [])
        ids = {ticket["id"] for ticket in tickets}
        if len(ids) != len(tickets):
            errors.append(f"{episode['id']}: duplicate task ids")
        flattened = [task for wave in episode.get("waves", []) for task in wave]
        if len(flattened) != len(set(flattened)) or set(flattened) != ids:
            errors.append(f"{episode['id']}: waves do not partition tasks")
        wave_of = {task: index for index, wave in enumerate(episode["waves"])
                   for task in wave}
        for ticket in tickets:
            unknown = set(ticket.get("depends_on", [])) - ids
            if unknown:
                errors.append(f"{ticket['id']}: unknown dependencies {sorted(unknown)}")
            for parent in ticket.get("depends_on", []):
                dependency_count += 1
                if (parent in wave_of and ticket["id"] in wave_of
                        and wave_of[parent] >= wave_of[ticket["id"]]):
                    errors.append(f"{ticket['id']}: dependency is not earlier")
            for conflict in ticket.get("conflicts_with", []):
                conflict_count += 1
                if conflict not in ids:
                    errors.append(f"{ticket['id']}: unknown conflict {conflict}")
            if not ticket.get("footprint") or not ticket.get("spec"):
                errors.append(f"{ticket['id']}: missing scope or specification")
            if float(ticket.get("weight", 0)) <= 0:
                errors.append(f"{ticket['id']}: non-positive weight")
        all_ids.update(ids)
    if len(episodes) < 3:
        errors.append("requires at least three sequential episodes")
    if len(all_ids) < 20:
        errors.append("requires at least twenty tasks")
    if len(corpus.get("repositories", [])) < 3:
        errors.append("requires at least three repositories")
    if dependency_count < 12:
        errors.append("dependency graph is too sparse")
    if conflict_count < 2:
        errors.append("requires an explicit conflicting task pair")
    if errors:
        raise SystemExit("\n".join(errors))
    return {"episodes": len(episodes), "tasks": len(all_ids),
            "dependencies": dependency_count,
            "declared_conflict_references": conflict_count}


if __name__ == "__main__":
    print(json.dumps(validate(), sort_keys=True))
