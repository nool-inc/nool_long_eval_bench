#!/usr/bin/env python3
"""Fail-closed validation of the v3 semantic-planning corpus."""

import json
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STARTER = ROOT / "starter"
PATCHES = Path(__file__).resolve().parent / "patches"
CORPUS = ROOT / "tickets_sdd_v3.json"


def run(cmd, cwd):
    return subprocess.run(cmd, cwd=cwd, text=True, capture_output=True)


def workspace():
    temp = Path(tempfile.mkdtemp(prefix="sdd-v3-"))
    shutil.copytree(STARTER, temp / "repo")
    repo = temp / "repo"
    run(["git", "init", "-q"], repo)
    return temp, repo


def apply(repo, tids):
    for tid in tids:
        result = run(["git", "apply", str(PATCHES / f"{tid}.patch")], repo)
        if result.returncode:
            return False, f"{tid}: {result.stderr.strip()}"
    return True, ""


def acceptance(repo, tids):
    for tid in tids:
        shutil.copytree(ROOT / "accept" / tid, repo / "accept" / tid,
                        dirs_exist_ok=True)
    return run(["go", "test", "./..."], repo)


def closure(tid, deps):
    result = []
    seen = set()
    def visit(node):
        for dep in deps[node]:
            visit(dep)
        if node not in seen:
            seen.add(node); result.append(node)
    visit(tid)
    return result


def patch_paths(path):
    return set(re.findall(r"^diff --git a/(\S+) b/\S+$", path.read_text(), re.M))


def main():
    corpus = json.loads(CORPUS.read_text())
    tickets = {t["id"]: t for t in corpus["tickets"]}
    deps = {tid: t["depends_on"] for tid, t in tickets.items()}
    order = list(tickets)
    failures = []

    for tid, ticket in tickets.items():
        paths = patch_paths(PATCHES / f"{tid}.patch")
        if not paths or not paths <= set(ticket["footprint"]):
            failures.append(f"{tid} patch paths {sorted(paths)} exceed {ticket['footprint']}")

        temp, repo = workspace()
        try:
            if acceptance(repo, [tid]).returncode == 0:
                failures.append(f"empty starter unexpectedly passes {tid}")
        finally:
            shutil.rmtree(temp)

        gold = closure(tid, deps)
        temp, repo = workspace()
        try:
            ok, detail = apply(repo, gold)
            result = acceptance(repo, [tid]) if ok else None
            if not ok or result.returncode:
                output = detail if not ok else result.stdout + result.stderr
                failures.append(f"gold closure fails {tid}: {output[-700:]}")
        finally:
            shutil.rmtree(temp)

        for immediate in deps[tid]:
            without = [x for x in gold if x != immediate]
            temp, repo = workspace()
            try:
                ok, _ = apply(repo, without)
                result = acceptance(repo, [tid]) if ok else None
                if ok and result.returncode == 0:
                    failures.append(f"{tid} passes without immediate predecessor {immediate}")
            finally:
                shutil.rmtree(temp)

    temp, repo = workspace()
    try:
        ok, detail = apply(repo, order)
        result = acceptance(repo, order) if ok else None
        if not ok or result.returncode:
            output = detail if not ok else result.stdout + result.stderr
            failures.append(f"composed solution fails: {output[-1200:]}")
    finally:
        shutil.rmtree(temp)

    oracle = {tuple(pair) for pair in corpus["conflict_oracle"]["exact_file_pairs"]}
    overlaps = set()
    for i, left in enumerate(order):
        for right in order[i + 1:]:
            if set(tickets[left]["footprint"]) & set(tickets[right]["footprint"]):
                overlaps.add((left, right))
    if overlaps != oracle:
        failures.append(f"declared conflict oracle {sorted(oracle)} != footprint overlaps {sorted(overlaps)}")
    edge_count = sum(len(v) for v in deps.values())
    if edge_count != corpus["conflict_oracle"]["authored_dependency_edges"]:
        failures.append(f"dependency edge count {edge_count} disagrees with oracle")
    for tid, predecessors in deps.items():
        for predecessor in predecessors:
            if set(tickets[tid]["footprint"]) & set(tickets[predecessor]["footprint"]):
                failures.append(f"dependency {predecessor}->{tid} is not scope-disjoint")

    if failures:
        print("v3 corpus validation: FAIL")
        for failure in failures: print(f"- {failure}")
        return 1
    negatives = sum(len(v) for v in deps.values())
    print(f"v3 corpus validation: PASS (12 empty, 12 gold, {negatives} predecessor, 1 composed, exact conflict oracle)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
