#!/usr/bin/env python3
"""Track C experiment runner — 2x2 (VCS: git|nool x mode: single|multi).

Per run: fresh workspace from the task's starter, agent(s) driven headlessly
via the harness adapter with the SAME pinned model in every cell, hidden
tests copied in only at scoring time, one JSONL record appended to
results/trackc/runs.jsonl (transcripts stored separately, gitignored).

Multi-agent protocol (identical decomposition across arms): each sub-agent
works in an isolated git worktree on its own branch and commits with git —
worktrees are deliberately outside nool tracking in both arms, so the arms
differ ONLY at integration: `git merge` vs `nool merge`, applied in fixed
order with no conflict resolution. Single-agent cells exercise the full
in-workspace workflow difference (nool hooks + propose/solidify vs git).
"""

import argparse
import concurrent.futures as cf
import hashlib
import json
import os
import random
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from adapters import claude as claude_adapter  # noqa: E402
from adapters import opencode as opencode_adapter  # noqa: E402
from adapters import codex as codex_adapter  # noqa: E402
from evidence import create_run_bundle  # noqa: E402
from protocol import load_protocol  # noqa: E402
from study_budget import record_spend, recorded_spend  # noqa: E402
from admission_gate import verify_trackc_admission  # noqa: E402

REPO = Path(__file__).resolve().parent.parent
TASKS = REPO / "tasks"
RESULTS = REPO / "results" / "trackc"
TRANSCRIPTS = RESULTS / "transcripts"
EVIDENCE = RESULTS / "evidence"
TRACKC_PROTOCOL = REPO / "protocols" / "sdd_aram_v5_sonnet46.json"

ADAPTERS = {"claude": claude_adapter, "opencode": opencode_adapter,
            "codex": codex_adapter}
CELLS = ["single_git", "single_nool", "multi_git", "multi_nool"]

ENV = dict(os.environ, NOOL_NO_DAEMON="1", GIT_TERMINAL_PROMPT="0")


def sh(cmd, cwd, timeout=300, check=False):
    p = subprocess.run(cmd, cwd=str(cwd), env=ENV, timeout=timeout, text=True,
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    if check and p.returncode != 0:
        raise RuntimeError(f"{cmd} -> {p.returncode}\n{p.stdout}")
    return p.returncode, p.stdout


def load_task(task_id, agent_timeout_s=600):
    tdir = TASKS / task_id
    cfg = {}
    for line in (tdir / "task.yaml").read_text().splitlines():
        line = line.split("#")[0].rstrip()
        if ":" in line and not line.startswith(" "):
            k, v = line.split(":", 1)
            cfg[k.strip()] = v.strip()
    spec_hash = hashlib.sha256()
    for f in sorted(tdir.rglob("*.md")):
        spec_hash.update(f.read_bytes())
    return {
        "dir": tdir,
        "id": task_id,
        "k": int(cfg.get("multi_agent_k", 2)),
        "agent_timeout_s": agent_timeout_s,
        "spec_hash": spec_hash.hexdigest()[:16],
    }


def setup_workspace(task, arm, parent):
    ws = Path(parent) / "ws"
    shutil.copytree(task["dir"] / "starter", ws)
    sh(["git", "init", "-q", "-b", "main"], ws, check=True)
    sh(["git", "config", "user.email", "bench@nool-benchmarks.local"], ws, check=True)
    sh(["git", "config", "user.name", "Bench"], ws, check=True)
    sh(["git", "add", "-A"], ws, check=True)
    sh(["git", "commit", "-qm", "task starter"], ws, check=True)
    if arm == "nool":
        code, out = sh(["nool", "init"], ws, timeout=120)
        if code != 0:
            raise RuntimeError(f"nool init failed:\n{out}")
    return ws


def agent_run(adapter, ws, prompt, model, task, run_id, label):
    TRANSCRIPTS.mkdir(parents=True, exist_ok=True)
    tpath = TRANSCRIPTS / f"{run_id}_{label}.jsonl"
    return adapter.run(ws, prompt, model, max_turns=40,
                       timeout_s=task["agent_timeout_s"],
                       transcript_path=tpath, env=ENV), str(tpath.relative_to(REPO))


def merge_is_clean(exit_code, conflicted):
    return exit_code == 0 and not conflicted


def classify_integration(exit_code, conflicted, output):
    if exit_code == 0 and not conflicted:
        return "landed"
    if conflicted:
        return "conflict"
    if "nothing to commit" in output.lower() or "already up to date" in output.lower():
        return "no_op"
    return "integration_error"


def integrate(ws, arm, k):
    """Merge agent branches in fixed order; conflict -> record + abort."""
    outcomes = []
    for i in range(1, k + 1):
        if arm == "nool":
            code, out = sh(["nool", "merge", f"agent_{i}", "--compact"], ws, timeout=300)
        else:
            code, out = sh(["git", "merge", "-q", "--no-edit", f"agent_{i}"], ws, timeout=300)
        _, status = sh(["git", "status", "--porcelain"], ws)
        conflicted = any(l[:2] in ("UU", "AA", "DD", "AU", "UA", "DU", "UD")
                         for l in status.splitlines())
        if conflicted:
            sh(["git", "merge", "--abort"], ws)
        outcomes.append({
            "branch": f"agent_{i}",
            "clean": merge_is_clean(code, conflicted),
            "exit_code": code,
            "merge_tail": out.strip().splitlines()[-12:],
            "classification": classify_integration(code, conflicted, out),
        })
    return outcomes


def score(task, ws):
    copied = []
    created_dirs = set()
    hidden_root = task["dir"] / "hidden_tests"
    if not hidden_root.is_dir():
        raise FileNotFoundError(f"hidden test directory missing: {hidden_root}")
    hidden_files = sorted(path for path in hidden_root.rglob("*")
                          if path.is_file())
    if not hidden_files:
        raise FileNotFoundError(f"hidden tests missing under {hidden_root}")
    try:
        for source in hidden_files:
            relative = source.relative_to(hidden_root)
            target = ws / relative
            parent = target.parent
            while parent != ws and not parent.exists():
                created_dirs.add(parent)
                parent = parent.parent
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
            copied.append(target)
        b_code, b_out = sh(["go", "build", "./..."], ws, timeout=120)
        t_code, t_out = sh(["go", "test", "./..."], ws, timeout=120)
    finally:
        for target in copied:
            target.unlink(missing_ok=True)
        for directory in sorted(created_dirs, key=lambda p: len(p.parts),
                                reverse=True):
            try:
                directory.rmdir()
            except OSError:
                pass
    return {
        "build_ok": b_code == 0,
        "tests_ok": t_code == 0,
        "build_tail": b_out.strip().splitlines()[-3:],
        "test_tail": t_out.strip().splitlines()[-5:],
    }


def run_multi_agents(adapter, ws, parent, task, model, run_id):
    # Create every branch from the same base before any worker starts.
    work = []
    for i in range(1, task["k"] + 1):
        wt = Path(parent) / f"agent_{i}"
        sh(["git", "worktree", "add", "-q", "-b", f"agent_{i}", str(wt), "main"],
           ws, check=True)
        prompt = (task["dir"] / "spec_parts" / f"{i}.md").read_text()
        work.append((i, wt, prompt))

    def worker(part):
        i, wt, prompt = part
        res, tpath = agent_run(adapter, wt, prompt, model, task, run_id, f"a{i}")
        sh(["git", "add", "-A"], wt, check=True)
        sh(["git", "commit", "-qm", f"agent {i} leftovers"], wt)
        return {**res, "transcript": tpath, "part": i}

    with cf.ThreadPoolExecutor(max_workers=task["k"]) as pool:
        return list(pool.map(worker, work))


def classify_attempt(record):
    if record.get("fatal_error") or not record.get("execution_ok"):
        return "infrastructure_invalid"
    agents = record.get("agents") or [record.get("agent", {})]
    if record.get("harness") == "opencode" and any(
            agent.get("model_identity_matches") is not True for agent in agents):
        return "infrastructure_invalid"
    if not record.get("score"):
        return "infrastructure_invalid"
    if record["score"].get("tests_ok"):
        return "valid_agent_success"
    return "valid_agent_failure"


def counterbalanced_cell_orders(cells, reps, seed, cycles):
    requested = set(cells)
    schedules = [[cell for cell in cycle if cell in requested]
                 for cycle in cycles]
    schedules = [cycle for cycle in schedules if cycle]
    if not schedules or any(set(cycle) != requested for cycle in schedules):
        raise ValueError("protocol cell-order cycles must contain every selected cell")
    rng = random.Random(seed)
    rng.shuffle(schedules)
    return [list(schedules[index % len(schedules)]) for index in range(reps)]


def one_run(task, cell, rep, model, harness, *, pair_id, schedule_seed,
            order_position, task_order_index, protocol_path, protocol_digest,
            protocol_id, timeout_s, phase):
    adapter = ADAPTERS[harness]
    mode, arm = cell.split("_")
    run_id = f"{task['id']}_{cell}_r{rep}_{uuid.uuid4().hex[:8]}"
    opencode_version = None
    if harness == "opencode":
        opencode_version = subprocess.run(
            ["opencode", "--version"], capture_output=True,
            text=True).stdout.strip()
    rec = {
        "run_id": run_id, "task": task["id"], "cell": cell, "rep": rep,
        "harness": harness, "model_requested": model,
        "execution_protocol": "trackc-v2-concurrent-workers",
        "pair_id": pair_id,
        "phase": phase,
        "schedule_seed": schedule_seed,
        "cell_order_index": order_position,
        "task_order_index": task_order_index,
        "protocol": {
            "id": protocol_id,
            "path": str(protocol_path.relative_to(REPO)),
            "sha256": protocol_digest,
        },
        "spec_hash": task["spec_hash"],
        "started_utc": datetime.now(timezone.utc).isoformat(),
        "preflight": adapter.preflight(),
        "credential_guard": {
            "validated": os.environ.get(
                "BENCH_BEDROCK_CREDENTIALS_VALIDATED") == "1",
            "ttl_seconds_at_launch": os.environ.get(
                "BENCH_BEDROCK_CREDENTIAL_TTL_SECONDS"),
            "refresh_enabled": os.environ.get(
                "BENCH_BEDROCK_CREDENTIAL_REFRESH_ENABLED") == "1",
        },
        "nool_version": subprocess.run(["nool", "--version"], capture_output=True,
                                       text=True).stdout.strip(),
        "git_version": subprocess.run(["git", "--version"], capture_output=True,
                                      text=True).stdout.strip(),
        "go_version": subprocess.run(["go", "version"], capture_output=True,
                                     text=True).stdout.strip(),
        "opencode_version": opencode_version,
    }
    task["agent_timeout_s"] = timeout_s
    parent = tempfile.mkdtemp(prefix=f"trackc_{run_id}_")
    ws = None
    try:
        ws = setup_workspace(task, arm, parent)
        started = time.monotonic()
        if mode == "single":
            prompt = (task["dir"] / "spec.md").read_text()
            res, tpath = agent_run(adapter, ws, prompt, model, task, run_id, "solo")
            rec["agent"] = {**res, "transcript": tpath}
        else:
            rec["agents"] = run_multi_agents(adapter, ws, parent, task, model, run_id)
            rec["integration"] = integrate(ws, arm, task["k"])
        rec["wall_ms"] = round((time.monotonic() - started) * 1000, 1)
        sessions = rec.get("agents") or [rec["agent"]]
        rec["execution_ok"] = all(a.get("exit_code") == 0 and not a.get("is_error")
                                  and not a.get("timed_out")
                                  and (harness != "opencode"
                                       or a.get("model_identity_matches") is True)
                                  for a in sessions)
        rec["score"] = score(task, ws)
        rec["finished_utc"] = datetime.now(timezone.utc).isoformat()
    except Exception as e:
        rec["fatal_error"] = repr(e)
    finally:
        agents = rec.get("agents") or [rec.get("agent", {})]
        costs = [agent.get("cost_usd") for agent in agents]
        rec["cost_usd"] = None
        if costs and all(cost is not None for cost in costs):
            rec["cost_usd"] = round(sum(costs), 6)
        rec["attempt_classification"] = classify_attempt(rec)
        transcript_paths = [REPO / a["transcript"] for a in agents
                            if a.get("transcript")]
        if ws and ws.is_dir():
            try:
                rec.update(create_run_bundle(
                    run_id, rec, ws, task["dir"], protocol_path,
                    transcript_paths, EVIDENCE, REPO))
            except (OSError, ValueError, tarfile.TarError) as e:
                rec["evidence_error"] = repr(e)
                rec["attempt_classification"] = "infrastructure_invalid"
        shutil.rmtree(parent, ignore_errors=True)
    RESULTS.mkdir(parents=True, exist_ok=True)
    if phase == "admission":
        record_name = "admission_runs.jsonl"
    else:
        record_name = "runs.jsonl"
    with open(RESULTS / record_name, "a") as f:
        f.write(json.dumps(rec) + "\n")
    record_spend(protocol_id, model, run_id, rec["cost_usd"],
                 rec["attempt_classification"])
    ok = rec.get("score", {}).get("tests_ok")
    print(f"[{run_id}] tests_ok={ok}", flush=True)
    return rec


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--harness", default="claude", choices=list(ADAPTERS))
    ap.add_argument("--model", required=True,
                    help="pinned model id used for EVERY cell")
    ap.add_argument("--tasks")
    ap.add_argument("--cells", default="all")
    ap.add_argument("--reps", type=int)
    ap.add_argument("--seed", type=int, required=True,
                    help="seed for randomized, counterbalanced cell order")
    ap.add_argument("--protocol", default=str(TRACKC_PROTOCOL))
    ap.add_argument("--timeout-s", type=int)
    ap.add_argument("--phase", choices=("admission", "confirmatory"),
                    default="confirmatory")
    ap.add_argument("--budget-usd", type=float)
    ap.add_argument("--reserve-usd", type=float)
    args = ap.parse_args()

    protocol, protocol_digest, protocol_path = load_protocol(args.protocol)
    trackc = protocol["track_c"]
    model_contract = protocol["model_contract"]
    if args.model != protocol["model_contract"]["requested_model"]:
        ap.error(f"protocol requires --model "
                 f"{protocol['model_contract']['requested_model']}")
    if model_contract["cli"].split()[0] != args.harness:
        ap.error(f"protocol requires --harness {model_contract['cli'].split()[0]}")
    if model_contract.get("provider") == "aws-bedrock":
        if os.environ.get("BENCH_BEDROCK_CREDENTIALS_VALIDATED") != "1":
            ap.error("launch through scripts/with_bedrock_credentials.py")
        try:
            credential_ttl = int(os.environ.get(
                "BENCH_BEDROCK_CREDENTIAL_TTL_SECONDS", "0"))
        except ValueError:
            credential_ttl = 0
        minimum_ttl = protocol["credential_refresh"][
            "minimum_credential_ttl_seconds_at_admission"]
        if (credential_ttl < minimum_ttl
                or os.environ.get(
                    "BENCH_BEDROCK_CREDENTIAL_REFRESH_ENABLED") != "1"):
            ap.error(f"Bedrock credentials require refresh support and at least "
                     f"{minimum_ttl}s remaining at admission")
        if os.environ.get("AWS_REGION") != model_contract["region"]:
            ap.error(f"credential launcher must set AWS_REGION="
                     f"{model_contract['region']}")
    cli_preflight = ADAPTERS[args.harness].preflight()
    expected_version = model_contract["cli"]
    actual_version = cli_preflight.get("cli_version", "")
    if actual_version != expected_version:
        ap.error(f"protocol requires OpenCode {expected_version}; "
                 f"found {actual_version}")
    if args.tasks:
        task_ids = args.tasks.split(",")
    elif args.phase == "admission":
        task_ids = trackc.get("admission_task_ids", trackc["task_ids"])
    else:
        task_ids = trackc["task_ids"]
    if args.phase == "admission":
        default_reps = trackc["admission_reps_per_cell"]
    else:
        default_reps = trackc["reps_per_cell"]
    reps = default_reps
    if args.reps is not None:
        reps = args.reps
    timeout_s = trackc["agent_timeout_seconds"]
    if args.timeout_s is not None:
        timeout_s = args.timeout_s
    if reps <= 0 or timeout_s <= 0:
        ap.error("--reps and --timeout-s must be positive")
    if timeout_s > trackc["agent_timeout_seconds"]:
        ap.error("--timeout-s cannot exceed the frozen protocol maximum")
    if args.phase == "admission":
        default_cells = trackc.get("admission_cells", trackc["cells"])
    else:
        default_cells = trackc["cells"]
    if args.cells == "all":
        cells = default_cells
    else:
        cells = args.cells.split(",")
    unknown = sorted(set(cells) - set(trackc["cells"]))
    if unknown:
        ap.error(f"unknown Track C cells: {unknown}")
    if args.phase == "admission" and set(cells) - set(trackc.get(
            "admission_cells", trackc["cells"])):
        ap.error("admission phase may only use protocol admission cells")
    unknown_tasks = sorted(set(task_ids) - set(trackc["task_ids"]))
    if unknown_tasks:
        ap.error(f"unknown Track C tasks: {unknown_tasks}")
    if args.phase == "admission" and set(task_ids) - set(trackc.get(
            "admission_task_ids", trackc["task_ids"])):
        ap.error("admission phase may only use protocol admission tasks")
    if (args.phase == "admission"
            and args.seed != trackc.get("admission_seed", args.seed)):
        ap.error("admission seed does not match the frozen protocol")
    if args.phase == "confirmatory":
        if not trackc.get("confirmatory_required", True):
            ap.error("Track C is admission-only in this decision-focused protocol")
        ready, reason = verify_trackc_admission(
            RESULTS / "admission_runs.jsonl", protocol["protocol_id"],
            args.model, trackc.get("admission_task_ids", trackc["task_ids"]),
            trackc.get("admission_cells", trackc["cells"]), REPO,
            expected_seed=trackc.get("admission_seed"))
        if not ready:
            ap.error(f"confirmatory runs blocked: {reason}")
    if args.budget_usd is not None and args.budget_usd <= 0:
        ap.error("--budget-usd must be positive")
    if args.reserve_usd is not None and args.reserve_usd < 0:
        ap.error("--reserve-usd cannot be negative")
    rng = random.Random(args.seed)
    schedules = counterbalanced_cell_orders(
        cells, reps, args.seed, trackc["cell_order_cycles"])
    budget = protocol["budget"]
    if args.phase == "admission":
        phase_cap = budget["admission_seed_cap_usd"]
    else:
        phase_cap = budget["confirmatory_batch_budget_cap_usd"]
    if args.budget_usd is not None:
        phase_cap = min(phase_cap, args.budget_usd)
    total_cap = budget["user_confirmed_total_usd"]
    reserve = budget["reserve_before_starting_another_arm_usd"]
    if args.reserve_usd is not None:
        reserve = args.reserve_usd
    for rep, order in enumerate(schedules):
        ordered_tasks = list(task_ids)
        rng.shuffle(ordered_tasks)
        for task_order_index, task_id in enumerate(ordered_tasks):
            task = load_task(task_id, timeout_s)
            pair_material = (f"{protocol['protocol_id']}|{args.model}|"
                             f"{args.phase}|{task_id}|{rep}|{args.seed}")
            pair_id = hashlib.sha256(pair_material.encode()).hexdigest()[:20]
            for position, cell in enumerate(order):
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
                record = one_run(
                    task, cell, rep, args.model, args.harness,
                    pair_id=pair_id, schedule_seed=args.seed,
                    order_position=position, task_order_index=task_order_index,
                    protocol_path=protocol_path, protocol_digest=protocol_digest,
                    protocol_id=protocol["protocol_id"],
                    timeout_s=timeout_s, phase=args.phase)
                if record["attempt_classification"] == "infrastructure_invalid":
                    raise SystemExit(
                        f"Infrastructure-invalid attempt {record['run_id']}; "
                        "inspect its record and evidence bundle before proceeding")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
