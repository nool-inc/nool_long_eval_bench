#!/usr/bin/env python3
"""Fail-closed validation for the cross-repository workspace fixture."""

import json
import shutil
import subprocess
import tempfile
import tomllib
from pathlib import Path


ROOT = Path(__file__).resolve().parent
STARTER = ROOT / "starter"
TICKETS = ROOT / "tickets_workspace_v1.json"
GOVERNANCE = ROOT.parents[1] / "harness" / "governance" / "nool_governed.toml"
REPOS = (
    Path("engineering/platform/billing-api"),
    Path("engineering/product/checkout-web"),
    Path("data/analytics/usage-reports"),
)


def run(argv, cwd, *, capture=False):
    completed = subprocess.run(
        argv, cwd=cwd, text=True, check=False,
        stdout=subprocess.PIPE if capture else None,
        stderr=subprocess.STDOUT if capture else None,
    )
    if completed.returncode:
        raise RuntimeError(
            f"{' '.join(argv)} failed in {cwd}:\n{completed.stdout or ''}")
    return completed.stdout or ""


def main():
    corpus = json.loads(TICKETS.read_text())
    tickets = corpus["tickets"]
    ids = {ticket["id"] for ticket in tickets}
    if len(ids) != len(tickets):
        raise RuntimeError("workspace ticket IDs must be unique")
    for ticket in tickets:
        unknown = set(ticket["depends_on"]) - ids
        if unknown:
            raise RuntimeError(f"{ticket['id']} has unknown dependencies: {unknown}")
        repo = STARTER / corpus["repositories"][ticket["repository"]]
        for scope in ticket["footprint"]:
            if not (repo / scope).is_file():
                raise RuntimeError(
                    f"{ticket['id']} semantic scope does not exist: {scope}")
    expected = corpus["expected_parallel_waves"]
    if not any(len(wave) > 1 for wave in expected):
        raise RuntimeError("workspace corpus must contain a parallel wave")
    if {tid for wave in expected for tid in wave} != ids:
        raise RuntimeError("expected waves must partition all workspace tasks")

    manifest = tomllib.loads((STARTER / "workspace.toml").read_text())
    edges = manifest["workspace"]["depends"]
    expected_edges = {
        ("checkout-web", "billing-api", "contract"),
        ("usage-reports", "billing-api", "contract"),
    }
    actual_edges = {(edge["from"], edge["on"], edge["kind"])
                    for edge in edges}
    if actual_edges != expected_edges:
        raise RuntimeError(f"workspace edges differ: {actual_edges}")
    if manifest["workspace"]["notices"].get("enabled") is not True:
        raise RuntimeError("workspace notices must be enabled")
    if manifest["workspace"]["notices"].get("mode") != "gate":
        raise RuntimeError("workspace notices must use gate mode")
    with tempfile.TemporaryDirectory(prefix="nool_workspace_fixture_") as tmp:
        workspace = Path(tmp) / "acme"
        shutil.copytree(STARTER, workspace)
        for relative in REPOS:
            repo = workspace / relative
            run(["git", "init", "-q", "-b", "main"], repo)
            run(["git", "config", "user.email", "help@nool.dev"], repo)
            run(["git", "config", "user.name", "Nool Benchmark"], repo)
            run(["git", "add", "-A"], repo)
            run(["git", "commit", "-qm", "workspace fixture"], repo)
            run(["nool", "init", "--compact"], repo)
            shutil.copy2(GOVERNANCE, repo / "nool.toml")
            run(["nool", "propose", "--path", "nool.toml", "--kind", "config",
                 "--intent", "Install workspace benchmark governance",
                 "--justification", "Validate the exact governed profile before model execution",
                 "--solidify", "--compact"], repo)
            run(["nool", "playbook", "plan", "benchmark-preflight",
                 "--compact"], repo)
            run(["npm", "test", "--silent"], repo)

        raw = run(["nool", "workspace", "doctor", "--json"], workspace,
                  capture=True)
        report = json.loads(raw[raw.index("{"):raw.rindex("}") + 1])
        if report.get("projects_discovered") != 3:
            raise RuntimeError(f"workspace doctor did not discover 3 projects:\n{raw}")
        if report.get("healthy") is not True:
            raise RuntimeError(f"workspace doctor did not report ok:\n{raw}")
        run(["node", str(ROOT / "acceptance" / "contract_probe.mjs"),
             str(workspace)], workspace)
        print("workspace fixture validation: PASS "
              "(3 repositories, 2 contract edges, notices enabled)")


if __name__ == "__main__":
    main()
