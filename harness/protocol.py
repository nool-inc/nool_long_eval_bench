"""Frozen-protocol and language-neutral fleet-corpus validation helpers."""

import hashlib
import json
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
DEFAULT_PROTOCOL = REPO / "protocols" / "fleet_v4.json"


def file_sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def load_protocol(path=DEFAULT_PROTOCOL):
    path = Path(path).resolve()
    data = json.loads(path.read_text())
    digest = file_sha256(path)
    pin = path.with_suffix(".sha256")
    if not pin.exists():
        raise ValueError(f"frozen protocol pin missing: {pin}")
    expected = pin.read_text().split()[0]
    if digest != expected:
        raise ValueError(f"frozen protocol hash {digest} != pin {expected}")
    required = {
        "protocol_id", "status", "primary_unit",
        "minimum_repetitions_per_arm_cell", "primary_comparisons",
        "required_corpus_fields", "required_commands", "required_metrics",
        "analysis_rules",
    }
    missing = sorted(required - set(data))
    if missing:
        raise ValueError(f"protocol missing fields: {missing}")
    if data["status"] != "frozen":
        raise ValueError("evidence runs require a frozen protocol")
    if data["primary_unit"] != "run":
        raise ValueError("fleet protocol primary unit must be 'run'")
    return data, digest, path


def validate_corpus(corpus, protocol):
    missing = sorted(set(protocol["required_corpus_fields"]) - set(corpus))
    if missing:
        raise ValueError(f"corpus missing protocol fields: {missing}")
    commands = corpus.get("commands") or {}
    missing_commands = sorted(set(protocol["required_commands"]) - set(commands))
    if missing_commands:
        raise ValueError(f"corpus missing commands: {missing_commands}")
    for name, command in commands.items():
        if not isinstance(command, list) or not command or not all(
                isinstance(part, str) and part for part in command):
            raise ValueError(f"commands.{name} must be a non-empty string array")
    if "{ticket}" not in " ".join(commands["accept"]):
        raise ValueError("commands.accept must contain a {ticket} placeholder")
    ids = [ticket.get("id") for ticket in corpus.get("tickets", [])]
    if not ids or any(not tid for tid in ids) or len(ids) != len(set(ids)):
        raise ValueError("ticket ids must be present and unique")
    by_id = {ticket["id"]: ticket for ticket in corpus["tickets"]}
    for ticket in corpus["tickets"]:
        for key in ("id", "title", "spec", "footprint"):
            if key not in ticket:
                raise ValueError(f"ticket {ticket.get('id')} missing {key}")
        if not isinstance(ticket["footprint"], list):
            raise ValueError(f"ticket {ticket['id']} footprint must be a list")
        deps = ticket.setdefault("depends_on", [])
        if (not isinstance(deps, list) or
                not all(isinstance(dep, str) and dep for dep in deps)):
            raise ValueError(f"ticket {ticket['id']} depends_on must be a string list")
        if ticket["id"] in deps:
            raise ValueError(f"ticket {ticket['id']} cannot depend on itself")
        unknown = sorted(set(deps) - set(by_id))
        if unknown:
            raise ValueError(f"ticket {ticket['id']} has unknown dependencies: {unknown}")

    visiting, visited = set(), set()
    def visit(tid):
        if tid in visiting:
            raise ValueError(f"dependency cycle includes {tid}")
        if tid in visited:
            return
        visiting.add(tid)
        for dep in by_id[tid]["depends_on"]:
            visit(dep)
        visiting.remove(tid)
        visited.add(tid)
    for tid in by_id:
        visit(tid)

    controls = protocol.get("required_controls") or {}
    edges = [(dep, ticket["id"]) for ticket in corpus["tickets"]
             for dep in ticket["depends_on"]]
    if controls.get("dependency_dag") and not edges:
        raise ValueError("protocol requires a non-empty dependency DAG")
    overlaps = []
    if controls.get("conflicting_task_footprints") or controls.get(
            "exact_conflict_oracle"):
        for i, left in enumerate(corpus["tickets"]):
            for right in corpus["tickets"][i + 1:]:
                if set(left["footprint"]) & set(right["footprint"]):
                    overlaps.append((left["id"], right["id"]))
        if controls.get("conflicting_task_footprints") and not overlaps:
            raise ValueError("protocol requires overlapping task footprints")
    if controls.get("disjoint_dependency_scopes"):
        touching = [(left, right) for left, right in edges
                    if set(by_id[left]["footprint"]) &
                    set(by_id[right]["footprint"])]
        if touching:
            raise ValueError(f"dependency edges must be scope-disjoint: {touching}")
        if not any(len(t["depends_on"]) > 1 for t in corpus["tickets"]):
            raise ValueError("scope-disjoint corpus requires a multi-parent join")
    if controls.get("exact_conflict_oracle"):
        oracle = corpus.get("conflict_oracle") or {}
        expected = {tuple(pair) for pair in oracle.get("exact_file_pairs", [])}
        actual = set(overlaps)
        if expected != actual:
            raise ValueError(f"conflict oracle {sorted(expected)} != overlaps {sorted(actual)}")
        if oracle.get("authored_dependency_edges") != len(edges):
            raise ValueError("conflict oracle dependency edge count mismatch")
    if controls.get("three_module_dependency_chain"):
        memo = {}
        def chains(tid):
            if tid not in memo:
                deps = by_id[tid]["depends_on"]
                if not deps:
                    memo[tid] = [[tid]]
                else:
                    memo[tid] = [
                        chain + [tid]
                        for dep in deps
                        for chain in chains(dep)
                    ]
            return memo[tid]
        valid = False
        for tid in by_id:
            for chain in chains(tid):
                modules = {path.split("/", 1)[0] for node in chain
                           for path in by_id[node]["footprint"]}
                valid |= len(chain) >= 3 and len(modules) >= 3
        if not valid:
            raise ValueError("protocol requires a dependency chain spanning three modules")
    return True


def protocol_provenance(path=DEFAULT_PROTOCOL):
    protocol, digest, resolved = load_protocol(path)
    try:
        display_path = str(resolved.relative_to(REPO))
    except ValueError:
        display_path = str(resolved)
    return {
        "id": protocol["protocol_id"],
        "sha256": digest,
        "path": display_path,
        "status": protocol["status"],
        "primary_unit": protocol["primary_unit"],
    }, protocol
