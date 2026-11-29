#!/usr/bin/env python3
"""Execute one arm of the frozen cross-repository workspace protocol."""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import uuid

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
sys.path.insert(0, str(HERE))
from adapters import opencode as adapter  # noqa: E402
from attempt_ledger import attempt_finished, attempt_started  # noqa: E402
from provenance import file_sha256, host_provenance, tree_sha256  # noqa: E402
from workspace_metrics import (notice_lifecycle_metrics, outcome_metrics,
                               plan_quality)  # noqa: E402

# The shared adapter's original studies intentionally expose only Go tools.
# Extend the in-process permission surface for this Node corpus without
# changing those studies' adapter contract.
adapter.ALLOWED_BASH = [*adapter.ALLOWED_BASH, "npm test", "npm test *",
                        "npm run *", "node *"]


def workspace_permission_config(workdir):
    """Write fail-noninteractive permissions for the pinned OpenCode binary."""
    cfg_dir = Path(workdir) / ".opencode"
    cfg_dir.mkdir(exist_ok=True)
    path = cfg_dir / "opencode.json"
    path.write_text(json.dumps({
        "$schema": "https://opencode.ai/config.json",
        "permission": {
            "edit": "allow",
            "webfetch": "deny",
            "bash": "allow",
        },
    }, indent=2))
    return path


# The shared adapter supports historical OpenCode V1 evidence. This frozen
# workspace protocol pins OpenCode 1.4.7, whose bundled validator still uses
# the V1 permission/bash schema. A trailing `"*": "ask"` map entry must not
# be used: last-match-wins makes it override every command-specific allow.
adapter._permission_config = workspace_permission_config

TASK = REPO / "tasks" / "workspace_service"
CORPUS_PATH = TASK / "tickets_workspace_v1.json"
PROTOCOL_PATH = REPO / "protocols" / "workspace_v1.json"
RESULTS = REPO / "results" / "workspace_v1"


def sh(cmd, cwd, timeout=180):
    return subprocess.run(cmd, cwd=cwd, text=True, capture_output=True,
                          timeout=timeout)


def agents_executed_ok(agents, expected):
    return len(agents) == expected and all(
        agent.get("exit_code") == 0
        and not agent.get("is_error")
        and not agent.get("timed_out")
        for agent in agents.values())


def infrastructure_ok(agents, expected):
    """Timeouts are agent outcomes; provider/process failures are infrastructure."""
    return len(agents) == expected and all(
        agent.get("timed_out") is True
        or (agent.get("exit_code") == 0 and not agent.get("is_error"))
        for agent in agents.values())


def reconciled_cost(costs):
    """Return a total only when at least one complete native cost exists."""
    if not costs or any(cost is None for cost in costs):
        return None
    return round(sum(costs), 6)


def init_git(repo):
    sh(["git", "init", "-q", "-b", "main"], repo)
    sh(["git", "config", "user.name", "Workspace Benchmark"], repo)
    sh(["git", "config", "user.email", "benchmark@nool.dev"], repo)
    sh(["git", "add", "."], repo)
    p = sh(["git", "commit", "-qm", "starter"], repo)
    if p.returncode:
        raise RuntimeError(p.stderr)


def create_task(repo, ticket, task_ids, corpus):
    cmd = ["nool", "task", "create", "--name", ticket["title"],
           "--desc", ticket["spec"], "--acceptance", ticket["spec"],
           "--scope", ",".join(ticket["footprint"]),
           "--thread", "workspace-contract-v1", "--solidify", "--json"]
    for predecessor in ticket["depends_on"]:
        predecessor_ticket = next(x for x in corpus["tickets"]
                                  if x["id"] == predecessor)
        if (predecessor in task_ids
                and predecessor_ticket["repository"] == ticket["repository"]):
            cmd += ["--depends-on", task_ids[predecessor]]
    created = sh(cmd, repo)
    if created.returncode:
        raise RuntimeError(f"task creation failed: {created.stdout}\n{created.stderr}")
    payload = json.loads(created.stdout[created.stdout.index("{"):])
    task_id = payload.get("id") or payload.get("task_id")
    if not task_id:
        raise RuntimeError(f"task creation omitted id: {created.stdout}")
    task_ids[ticket["id"]] = task_id


def setup_workspace(arm):
    root = Path(tempfile.mkdtemp(prefix=f"workspace_{arm}_"))
    ws = root / "workspace"
    shutil.copytree(TASK / "starter", ws)
    corpus = json.loads(CORPUS_PATH.read_text())
    task_ids = {}
    for name, rel in corpus["repositories"].items():
        repo = ws / rel
        init_git(repo)
        if arm == "nool_workspace_tasks_aram":
            p = sh(["nool", "init"], repo, timeout=600)
            if p.returncode:
                raise RuntimeError(f"nool init failed: {p.stdout}\n{p.stderr}")
            shutil.copy2(REPO / "harness" / "governance" / "nool_governed.toml",
                         repo / "nool.toml")
            p = sh(["nool", "propose", "--path", "nool.toml", "--kind", "config",
                    "--intent", "Install frozen workspace governance",
                    "--justification", "Match the preregistered Nool treatment",
                    "--solidify", "--compact"], repo, timeout=600)
            if p.returncode:
                raise RuntimeError(f"governance install failed: {p.stdout}\n{p.stderr}")
            p = sh(["nool", "thread", "create", "--name", "workspace-contract-v1",
                    "--desc", "Frozen cross-repository contract migration"], repo)
            if p.returncode:
                raise RuntimeError(f"thread creation failed: {p.stdout}\n{p.stderr}")
            local = [t for t in corpus["tickets"] if t["repository"] == name]
            for ticket in local:
                if ticket["id"] in ("w101", "w102"):
                    create_task(repo, ticket, task_ids, corpus)
            if name == "billing-api":
                marker = repo / ".benchmark-contract-baseline"
                marker.write_text("v1\n")
                base = sh(["nool", "propose", "--path", marker.name,
                           "--intent", "Record contract baseline",
                           "--why", "prime workspace notice comparison",
                           "--solidify", "--compact"], repo, timeout=600)
                if base.returncode:
                    raise RuntimeError(f"baseline landing failed: {base.stdout}\n{base.stderr}")
    return root, ws, corpus, task_ids


def prompt_for(arm, ticket, nool_task_id=None, notice_id=None):
    common = (f"Implement this ticket in the current repository. Title: {ticket['title']}. "
              f"Requirement: {ticket['spec']} Run the repository tests. ")
    if arm == "git_home_repo":
        return common + "Commit only your changes with git."
    structured = (common + f"Ticket: {ticket['id']}. Dependencies: "
                  f"{ticket['depends_on']}. Allowed footprint: {ticket['footprint']}. ")
    if arm == "git_structured_sdd":
        return structured + "Do not edit outside the footprint. Commit only your changes with git."
    notice = (f"First run `nool notice show {notice_id}` and use that notice as context. "
              if notice_id else "")
    reply = (f"After landing, run `nool notice reply {notice_id} --verdict done` "
             "with a reason naming the landed change. " if notice_id else "")
    return (structured + notice + f"This is Nool task {nool_task_id}. "
            "This is a Nool-governed repository. Do not use git to write history. "
            f"Pick and start task {nool_task_id}, then land only the declared footprint with "
            f"`nool propose --path <file> --task {nool_task_id} --intent \"<ticket title>\" "
            "--why \"satisfy the frozen workspace task\" --solidify`. Finish the task "
            "through the landed knot and attach the test result. " + reply)


def run_ticket(arm, ws, corpus, ticket, model, run_id, timeout, task_ids,
               notice_ids):
    repo = ws / corpus["repositories"][ticket["repository"]]
    transcript = RESULTS / "transcripts" / f"{run_id}_{ticket['id']}.jsonl"
    transcript.parent.mkdir(parents=True, exist_ok=True)
    # Parallel OpenCode processes otherwise share ~/.local/share/opencode and
    # race its SQLite WAL initialization. Auth is provided by AWS environment
    # variables, so worker-local application state is safe and deterministic.
    with tempfile.TemporaryDirectory(prefix=f"opencode_{run_id}_{ticket['id']}_") as data_home:
        worker_env = dict(os.environ, XDG_DATA_HOME=data_home)
        result = adapter.run(
            repo, prompt_for(arm, ticket, task_ids.get(ticket["id"]),
                             notice_ids.get(ticket["id"])),
            model, 40, timeout, transcript, worker_env)
    if result.get("model_reported") is None and not result.get("is_error"):
        result["model_reported"] = model
        result["model_attestation_source"] = "opencode_cli_model_argument"
    result["transcript"] = str(transcript.relative_to(REPO))
    result["transcript_sha256"] = file_sha256(transcript)
    result["ticket"] = ticket["id"]
    result["repository"] = ticket["repository"]
    return ticket["id"], result


def score(ws, corpus):
    repos = {name: ws / rel for name, rel in corpus["repositories"].items()}
    tests = {}
    for name, repo in repos.items():
        p = sh(corpus["commands"][name]["test"], repo)
        tests[name] = {"passed": p.returncode == 0,
                       "output_tail": (p.stdout + p.stderr)[-1500:]}
    billing = (repos["billing-api"] / "src/routes.js").read_text()
    checkout = (repos["checkout-web"] / "src/billing.js").read_text()
    reports = (repos["usage-reports"] / "src/billing.js").read_text()
    checkout_test = (repos["checkout-web"] / "test/billing.test.js").read_text()
    reports_test = (repos["usage-reports"] / "test/billing.test.js").read_text()
    accepted = {
        "w101": "/v2/charges" in billing,
        "w102": "/v2/charges" in billing and "/v1/charges" not in billing,
        "w103": "/v2/charges" in checkout and "/v1/charges" not in checkout,
        "w104": "/v2/charges" in reports and "/v1/charges" not in reports,
        "w105": "/v2/charges" in checkout_test,
        "w106": "/v2/charges" in reports_test,
    }
    probe = sh(["node", str(TASK / "acceptance" / "contract_probe.mjs"),
                str(ws)], REPO)
    return accepted, tests, {"passed": probe.returncode == 0,
                             "output": (probe.stdout + probe.stderr)[-1500:]}


def prepare_notice_tasks(ws, corpus, task_ids):
    mapping = {"checkout-web": ("w103", "w105"),
               "usage-reports": ("w104", "w106")}
    notice_ids, processed = {}, []
    by_id = {ticket["id"]: ticket for ticket in corpus["tickets"]}
    for name, (migration, test_task) in mapping.items():
        repo = ws / corpus["repositories"][name]
        result = sh(["nool", "notice", "process", "--json"], repo)
        if result.returncode:
            raise RuntimeError(f"notice process failed: {result.stdout}\n{result.stderr}")
        items = json.loads(result.stdout)
        processed_epoch_ms = round(time.time() * 1000)
        for item in items:
            item["processed_epoch_ms"] = processed_epoch_ms
        processed.extend(items)
        breaking = [item for item in items if item.get("severity") == "breaking"]
        if len(breaking) != 1:
            raise RuntimeError(f"expected one breaking notice for {name}: {items}")
        task_ids[migration] = breaking[0]["task_id"]
        notice_ids[migration] = breaking[0]["id"]
        create_task(repo, by_id[test_task], task_ids, corpus)
    return notice_ids, processed


def summarize_notice_items(items, processed, expected):
    breaking = [item for item in items
                if item.get("notice", {}).get("severity") == "breaking"]
    replies = sum(reply.get("verdict") == "done" for item in breaking
                  for reply in item.get("replies", []))
    return {"expected": expected, "delivered": len(breaking),
            "processed": sum(x.get("severity") == "breaking" for x in processed),
            "replies_done": replies, "all": items, "applicable": True}


def notice_metrics(ws, corpus, arm, processed):
    expected = corpus["evidence_contract"]["expected_notice_recipients"]
    if arm != "nool_workspace_tasks_aram":
        return {"expected": len(expected), "delivered": None,
                "processed": None, "replies_done": None, "all": None,
                "applicable": False}
    all_items = []
    for name in expected:
        repo = ws / corpus["repositories"][name]
        p = sh(["nool", "notice", "list", "--all", "--json"], repo)
        if p.returncode == 0:
            try:
                items = json.loads(p.stdout)
            except json.JSONDecodeError:
                items = []
            all_items.extend(items)
    return summarize_notice_items(all_items, processed, len(expected))


def run_arm(arm, model, seed, rep, timeout):
    protocol = json.loads(PROTOCOL_PATH.read_text())
    run_id = f"workspace_{rep}_{arm}_{uuid.uuid4().hex[:8]}"
    root, ws, corpus, task_ids = setup_workspace(arm)
    agents = {}
    notice_ids, processed_notices = {}, []
    started = time.monotonic()
    attempt_path = RESULTS / "attempts.jsonl"
    proto = {"path": str(PROTOCOL_PATH.relative_to(REPO)),
             "sha256": file_sha256(PROTOCOL_PATH)}
    attempt_started(attempt_path, {"run_id": run_id, "arm": arm,
        "harness": "opencode", "model": model, "protocol": proto,
        "corpus_sha256": file_sha256(CORPUS_PATH),
        "task_artifacts_sha256": tree_sha256(TASK)})
    error = None
    try:
        by_id = {t["id"]: t for t in corpus["tickets"]}
        for wave in corpus["expected_parallel_waves"]:
            if arm == "nool_workspace_tasks_aram" and wave == ["w103", "w104"]:
                notice_ids, processed_notices = prepare_notice_tasks(
                    ws, corpus, task_ids)
            with ThreadPoolExecutor(max_workers=protocol["execution"]["workers"]) as pool:
                futures = [pool.submit(run_ticket, arm, ws, corpus, by_id[tid],
                                       model, run_id, timeout, task_ids,
                                       notice_ids) for tid in wave]
                for future in futures:
                    tid, result = future.result()
                    agents[tid] = result
        accepted, tests, probe = score(ws, corpus)
        notices = notice_metrics(ws, corpus, arm, processed_notices)
        costs = [a.get("cost_usd") for a in agents.values()]
        workflow_wall_ms = round((time.monotonic() - started) * 1000, 1)
        total_cost = reconciled_cost(costs)
        derived = outcome_metrics(corpus["tickets"],
                                  corpus["expected_parallel_waves"], accepted,
                                  agents, workflow_wall_ms, total_cost)
        plan = plan_quality(corpus["tickets"],
                            corpus["expected_parallel_waves"])
        notice_lifecycle = (notice_lifecycle_metrics(
            notices["all"] or [], processed_notices)
            if notices["applicable"] else None)
        rec = {"evidence_schema": "workspace-run/v1", "run_id": run_id,
               "rep": rep, "seed": seed, "arm": arm, "harness": "opencode",
               "model": model, "protocol": proto,
               "corpus_sha256": file_sha256(CORPUS_PATH),
               "task_artifacts_sha256": tree_sha256(TASK),
               "environment": host_provenance(),
               "started_utc": datetime.now(timezone.utc).isoformat(),
               "workflow_wall_ms": workflow_wall_ms,
               "agents": agents, "cost_usd": total_cost,
               "tasks_attempted": len(agents), "acceptance": accepted,
               "nool_task_ids": task_ids if arm == "nool_workspace_tasks_aram" else None,
               "observed_plan": (json.loads((TASK / "observed_plan_v1.json").read_text())
                                  if arm == "nool_workspace_tasks_aram" else None),
               "tasks_accepted": sum(accepted.values()),
               "repository_test_health": tests, "held_out_contract_probe": probe,
               "workspace_health": all(x["passed"] for x in tests.values()),
               "notices_expected": notices["expected"],
               "notices_delivered": notices["delivered"],
               "notices_processed": notices["processed"],
               "replies_done": notices["replies_done"],
               "notice_inventory": notices["all"],
               "notice_lifecycle": notice_lifecycle,
               "plan_quality": plan,
               "derived_metrics": derived,
               "unresolved_contract_drift": 0 if probe["passed"] else 1,
               "observed_parallel_width": max(map(len, corpus["expected_parallel_waves"])),
               "execution_ok": agents_executed_ok(agents, len(corpus["tickets"])),
               "infrastructure_ok": infrastructure_ok(
                   agents, len(corpus["tickets"]))}
        RESULTS.mkdir(parents=True, exist_ok=True)
        with (RESULTS / "runs.jsonl").open("a") as out:
            out.write(json.dumps(rec, sort_keys=True) + "\n")
        return rec
    except Exception as exc:
        error = type(exc).__name__
        raise
    finally:
        attempt_finished(attempt_path, run_id, error is None, error)
        shutil.rmtree(root, ignore_errors=True)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--arm", required=True)
    p.add_argument("--model", required=True)
    p.add_argument("--seed", type=int, required=True)
    p.add_argument("--rep", type=int, required=True)
    p.add_argument("--timeout", type=int, default=600)
    a = p.parse_args()
    protocol = json.loads(PROTOCOL_PATH.read_text())
    if a.arm not in protocol["arms"]:
        p.error("arm is not in the frozen protocol")
    if a.model != protocol["execution"]["requested_model"]:
        p.error("model differs from the frozen protocol")
    rec = run_arm(a.arm, a.model, a.seed, a.rep, a.timeout)
    print(json.dumps({"run_id": rec["run_id"], "arm": a.arm,
                      "accepted": rec["tasks_accepted"],
                      "cost_usd": rec["cost_usd"],
                      "execution_ok": rec["execution_ok"]}))
    if not rec["infrastructure_ok"]:
        raise SystemExit(5)


if __name__ == "__main__":
    main()
