#!/usr/bin/env python3
"""Track D — Fleet Operations Benchmark (pre-registered in the design spec §8a;
arm-decomposition study pre-registered §8c, 2026-08-22).

N real agents process a ticket backlog against one shared codebase. The arms
decompose dispatch policy, integration policy, and coordination source:

  git_fleet       : uncoordinated baseline — every ticket dispatched in
                    parallel; integration is a sequential blind `git merge`
                    queue in ticket order (conflicts aborted, never resolved).
  git_retry       : git_fleet plus exactly ONE automated recovery pass per
                    conflicted merge (rebase the ticket branch; if the rebase
                    itself conflicts, re-run the agent once from current
                    main). The realistic "team retries" baseline (spec §8d).
  git_competitive : strong conventional control (frozen protocol v4 primary
                    git comparator) — footprint-gated dispatch + CI/secret-
                    gated merge queue + the single recovery pass of
                    git_retry, combined.
  git_gated_queue : same parallel dispatch, but the merge queue is CI-gated —
                    a merge whose post-merge build or smoke tests fail is
                    reverted and recorded as queue-rejected (models the
                    standard test-gated merge queue).
  git_scheduled   : footprint-gated dispatch (harness scheduler over the
                    corpus's declared footprints — identical logic to
                    nool_fleet's scheduler) with plain `git merge` on
                    completion and no nool anywhere. Ablation arm: isolates
                    the scheduling policy from the product.
  nool_fleet      : footprint-gated dispatch by the SAME harness scheduler;
                    integration is `nool merge` on completion. NOTE (audit
                    2026-08-22): the hold/admit decision here is computed by
                    the harness from declared footprints; `nool announce` /
                    `nool discover conflicts` are invoked at admission and
                    recorded, but their verdicts are advisory-only and do not
                    gate. Kept unchanged for continuity with collected data.
  nool_gated      : dispatch gated by nool itself — admission requires a
                    successful `nool announce intent` over the ticket's
                    footprint (nool refuses overlapping announcements with a
                    coordination-conflict error); the lease is released after
                    integration. Integration is `nool merge` on completion.
  nool_try        : same admission gate as nool_gated (`announce intent`),
                    but isolation and landing go through nool's native
                    `try` lifecycle instead of a plain git branch + `nool
                    merge`: `nool try new --worktree` materializes the
                    agent's workspace, `nool propose --try-branch --all` +
                    `nool try promote` lands it. Two things this measures
                    that nool_gated does not: (1) `try new --worktree` is
                    verified race-free under concurrent dispatch (2026-08-26,
                    20-way test) without the manual `_WORKTREE_ADD_LOCK`
                    serialization the other arms need; (2) `try promote`
                    runs a full build+test Ghost-Run inline before landing,
                    so a test-breaking ticket is rejected outright rather
                    than landing via a textual `nool merge` and being
                    caught only by post_merge_health. NOTE: gating
                    deliberately does NOT use `nool try new --nodes` for
                    the lease — verified same-day that its multi-file
                    overlap check is string-exact rather than set-based
                    ("a.go,b.go" and "b.go,a.go" both granted "exclusive"
                    to different agents), unlike `announce intent
                    --target-nodes`, which correctly catches both
                    reordered and partial-overlap scopes.
  nool_code_fleet : the first arm in which NOOL is the orchestrator. The
                    whole backlog goes to one `nool code --fleet` run, one
                    `--fleet-task id=footprint: <ticket>` per ticket: nool
                    schedules the waves, runs every child session (its own
                    agent loop, not the harness adapter) in its own
                    worktree, verifies, reviews and lands them in order,
                    then runs one integrated check. The harness only scores.
  nool_quorum     : one `nool fleet start --isolation worktree --nodes
                    <footprint>` per ticket, up to N at once: nool files
                    the lease (exit 3 = held elsewhere, re-queued), runs
                    the builder in its own worktree, asks a reviewer
                    quorum, and promotes on approval. The builder lands its
                    own work with `nool propose` (the documented fleet
                    landing step).

The two nool-orchestrated arms drive the model through nool's own agent
loop, so for them --harness picks only claude (real model, through
`--nool-model`/`--nool-executor`) or scripted (a local OpenAI-compatible
stub, adapters/nool_model_stub.py, $0). Their nool processes run under an
isolated HOME holding only nool's config, licence and credentials, so the
operator's personal instruction files (~/.claude, ~/.codex, ~/.gemini,
which `nool code` folds into every prompt) never reach a benchmark agent.

Identical prompts, model, worker count, and worktree isolation in every arm.
Main-branch health (build + smoke tests) is recorded after every merge;
ticket acceptance is scored against hidden per-ticket tests at the end.
Before every run the starter tree is hashed and checked against the pinned
corpus hash (tasks/fleet_service/STARTER_SHA256).
"""

import argparse
import hashlib
import json
import os
import random
import re
import shlex
import shutil
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from adapters import claude as claude_adapter  # noqa: E402
from adapters import opencode as opencode_adapter  # noqa: E402
from adapters import scripted as scripted_adapter  # noqa: E402
from adapters import codex as codex_adapter  # noqa: E402
from protocol import (DEFAULT_PROTOCOL, protocol_provenance,
                      validate_corpus)  # noqa: E402
from run_experiment import ENV, EVIDENCE, RESULTS, TRANSCRIPTS, sh  # noqa: E402
from sdd_artifacts import install_bundle, prompt_suffix  # noqa: E402
from evidence import create_run_bundle  # noqa: E402
from study_budget import record_spend, recorded_spend  # noqa: E402
from admission_gate import (verify_trackc_admission,
                            verify_trackd_admission)  # noqa: E402

# "scripted" is the deterministic no-LLM validation adapter; its records are
# for harness plumbing verification only and must never be pooled with
# real-model results (provenance carries harness="scripted").
ADAPTERS = {"claude": claude_adapter, "opencode": opencode_adapter,
            "scripted": scripted_adapter, "codex": codex_adapter}

# Fail-fast guard against provider-limit contamination (incidents of
# 2026-08-21, 2026-08-22, 2026-08-23): a batch that keeps running after the
# account hits its usage limit produces walls of instant-rejection agents
# that look like arm outcomes. Detection is transcript-based (authoritative
# 429/rate_limit markers), so it works for any adapter including free-tier
# ones whose cost_usd is legitimately 0.
_RATE_LIMIT_MARKERS = (
    '"api_error_status": 429',
    '"error": "rate_limit"',
    '"type": "provider.rate-limit"',
    '"status": 429',
    "too many requests, please wait before trying again",
)


class RateLimitAbort(RuntimeError):
    pass


_ABORT = threading.Event()


def transcript_rate_limited(tpath):
    """True only for an ACTUAL throttling signal.

    The Claude Code CLI now emits a `rate_limit_event` line on ordinary
    successful sessions too — routine usage telemetry, `status: "allowed"`
    — not an incident. Naive substring matching on the event's mere
    presence (the original implementation) false-positives on every run
    that reaches this line, aborting the ticket and — for the loop-based
    dispatch functions — leaking its `inflight` entry forever, since the
    cleanup that would remove it never runs (verified 2026-08-26: this is
    exactly what hung the nool_try smoke test, and would affect every arm
    identically since `agent_ticket`/`agent_ticket_try` share this check).
    A free-text 'session limit' marker was dropped for the same reason: it
    matches ordinary English about application sessions/limits, which this
    corpus's own tickets discuss (user sessions, TTLs). A status not
    literally "allowed" is not enough either — verified 2026-08-26 (after
    heavy same-day API usage): "allowed_warning" is a real, common status
    ("still allowed, here's a heads-up your utilization is climbing"), and
    an exact-match check treated it as a throttling incident, aborting a
    whole batch before a single ticket finished. Only a status that does
    NOT start with "allowed" counts as a real signal."""
    try:
        with open(tpath, "rb") as f:
            f.seek(0, 2)
            size = f.tell()
            f.seek(max(0, size - 65536))
            tail = f.read().decode("utf-8", errors="replace")
    except OSError:
        return False
    lower = tail.lower()
    if any(m.lower() in lower for m in _RATE_LIMIT_MARKERS):
        return True
    for line in tail.splitlines():
        if '"rate_limit_event"' not in line:
            continue
        try:
            ev = json.loads(line.strip())
        except json.JSONDecodeError:
            continue
        if ev.get("type") == "rate_limit_event":
            status = (ev.get("rate_limit_info") or {}).get("status")
            if status and not status.startswith("allowed"):
                return True
    return False


def adapter_result_rate_limited(result):
    text = "\n".join(str(result.get(key) or "")
                     for key in ("stderr_tail", "error"))
    lower = text.lower()
    return any(marker.lower() in lower for marker in _RATE_LIMIT_MARKERS)


REPO = Path(__file__).resolve().parent.parent
TASKS = REPO / "tasks"
TASK = TASKS / "fleet_service"
STARTER_PIN = TASK / "STARTER_SHA256"
GOV = REPO / "harness" / "governance"
ACTIVE_LANGUAGE = "go"
ACTIVE_REPOSITORY = "synthetic/fleet_service"
# The nool-orchestrated arms (nool_code_fleet, nool_quorum) run the model
# through nool itself, so the adapter does not apply to them: these say
# which model nool drives and through which executor. Set by run_fleet.
ACTIVE_HARNESS = "claude"
NOOL_MODEL = None
NOOL_EXECUTOR = "openrouter"
# Per-ticket USD allowance for nool_code_fleet children. `nool code --fleet`
# splits one --budget (default [code].budget_usd) across every task after a
# 20% reserve, so without this a 60-ticket backlog gives each child ~$0.03.
NOOL_TASK_BUDGET = None
ACTIVE_COMMANDS = {
    "build": ["go", "build", "./..."],
    "test": ["go", "test", "./..."],
    "accept": ["go", "test", "./accept/{ticket}/"],
}

# Mutable state for the optional SDD/ARAM protocols. Keeping it behind one
# object also makes the extension an independently landable diff in a worktree
# that may contain unrelated runner development.
SDD_STATE = {"arm": None, "tickets": [], "setup": {}, "task_ids": {}}

# Symmetric secret-scanning gate (industry CI practice, gitleaks-style).
# Applied identically to EVERY arm at integration: a hit is recorded in all
# arms and additionally rejects the merge in CI-gated arms. Patterns are
# deliberately conservative (known credential formats only) to keep the
# false-positive rate near zero for this corpus.
SECRET_PATTERNS = [
    ("aws_access_key_id", re.compile(r"AKIA[0-9A-Z]{16}")),
    ("github_pat", re.compile(r"github_pat_[A-Za-z0-9_]{20,}")),
    ("github_classic_pat", re.compile(r"ghp_[A-Za-z0-9]{20,}")),
    ("openai_api_key", re.compile(r"sk-[A-Za-z0-9_-]{20,}")),
    ("slack_token", re.compile(r"xox[baprs]-[A-Za-z0-9-]{10,}")),
    ("private_key_header", re.compile(
        r"-----BEGIN (RSA |EC |OPENSSH )?PRIVATE KEY-----")),
]


def secret_scan(ws, pre_rev):
    """Scan everything a merge is about to add (diff pre..working tree)."""
    _, diff = sh(["git", "diff", pre_rev, "--"], ws)
    hits = []
    for label, pat in SECRET_PATTERNS:
        if pat.search(diff):
            hits.append(label)
    return {"clean": not hits, "hits": hits}


def evolution_summary(rec, tickets, ws):
    """Safe-software-evolution metrics computed from run records + final
    main. All values are derived from recorded observations; nothing here
    re-runs agents or scores tests (that is rec['acceptance']).

    attribution_purity: for each accepted ticket, the fraction of its
    declared footprint files whose last non-merge commit on main belongs
    to that ticket (subject carries the ticket id). 1.0 means every file
    the ticket owned was landed by that ticket's own work; low values mean
    another writer's commit swept the file in — an attribution defect.
    """
    integ = {i["ticket"]: i for i in rec["integration"]}
    accepted = [t["id"] for t in tickets if rec["acceptance"].get(t["id"])]
    conflicts = sum(1 for i in rec["integration"] if not i["clean"])
    merge_errors = sum(1 for i in rec["integration"]
                       if i["clean"] and i["exit_code"] != 0)
    queue_rejected = sum(1 for i in rec["integration"] if i.get("queue_rejected"))
    # Broken out of queue_rejected: a steering halt is a governance decision
    # awaiting a role approval, not the code failing a gate. Pooling the two
    # would let a policy trigger read as a product defect (or vice versa).
    steer_blocked = sum(1 for i in rec["integration"]
                        if i.get("rejection_kind") == "steer")
    # 8k: share of tickets the AGENT landed via nool (vs the harness
    # fallback). None for arms whose integration entries carry no source.
    sourced = [i for i in rec["integration"] if i.get("landing_source")]
    agent_landing_rate = (round(sum(1 for i in sourced
                                    if i["landing_source"] == "agent")
                                / len(sourced), 3) if sourced else None)
    broken_main = sum(1 for i in rec["integration"]
                      if i.get("post_merge_health")
                      and not (i["post_merge_health"]["build_ok"]
                               and i["post_merge_health"]["smoke_ok"]))
    wasted = {tid: rec["agents"].get(tid, {}) for tid in
              [t["id"] for t in tickets if not rec["acceptance"].get(t["id"])]}
    purity = {}
    by_id = {t["id"]: t for t in tickets}
    for tid in accepted:
        files = by_id[tid].get("footprint") or []
        ok = 0
        for f in files:
            _, subs = sh(["git", "log", "--format=%s", "--non-merges",
                          "--", f], ws)
            lines = [l for l in subs.splitlines() if l.strip()]
            if lines and all(tid in l or not any(
                    t2["id"] in l for t2 in tickets) for l in lines):
                ok += 1
        purity[tid] = round(ok / len(files), 3) if files else None
    gov = {"announcements": sum(len(v) for v in rec.get("gating", {}).values()),
           "releases_recorded": len(rec.get("releases", {}))}
    return {
        "accepted": len(accepted),
        "conflicts": conflicts,
        "merge_errors": merge_errors,
        "queue_rejected": queue_rejected,
        "steer_blocked": steer_blocked,
        "agent_landing_rate": agent_landing_rate,
        "broken_main_merges": broken_main,
        "secret_hits": sorted({h for i in rec["integration"]
                               if i.get("secret_scan")
                               for h in i["secret_scan"]["hits"]}),
        "wasted_cost_usd": total_native_cost(wasted) if wasted else 0.0,
        "wasted_wall_ms": round(sum((a.get("wall_ms") or 0)
                                    for a in wasted.values()), 1),
        "attribution_purity": purity,
        "mean_attribution_purity": round(sum(v for v in purity.values()
                                             if v is not None)
                                         / len(purity), 3) if purity else None,
        "governance_events": gov,
    }

ARMS = {
    "git_fleet":       {"dispatch": "parallel",  "ci_gate": False, "merge": "git",  "nool_ws": False},
    # git_fleet + ONE automated recovery pass per conflicted merge (rebase,
    # then re-run the agent once from current main) — the realistic
    # "team retries" baseline pre-registered in spec §8d. No CI gate, so it
    # isolates the retry effect from git_gated_queue's gating effect.
    "git_retry":       {"dispatch": "parallel",  "ci_gate": False, "merge": "git",  "nool_ws": False, "retry": True},
    # Strong conventional baseline: predicted-footprint scheduling, a
    # build/test/secret-gated merge queue, and one conflict recovery pass.
    # It combines the ordinary controls a competent engineering team would
    # deploy and is the primary git comparator in frozen protocol v4.
    "git_competitive": {"dispatch": "footprint", "ci_gate": True,  "merge": "git",  "nool_ws": False, "retry": True},
    # Same strong conventional controls and frozen SDD artifacts, so the
    # primary decision contrast does not confound task workflow with SDD input.
    "git_competitive_sdd": {"dispatch": "footprint", "ci_gate": True, "merge": "git", "nool_ws": False, "retry": True, "sdd": True},
    # New protocol: identical frozen SDD artifacts in both primary arms.
    # The Git cell keeps the strong merge queue and executable secret scan.
    "git_sdd":         {"dispatch": "footprint", "ci_gate": True,  "merge": "git",  "nool_ws": False, "retry": True, "sdd": True},
    # Spec Kit-shaped control: the same frozen dependency graph as the Nool
    # task arm, enforced by a conventional harness scheduler and Git queue.
    "git_speckit":     {"dispatch": "dependency", "ci_gate": True, "merge": "git", "nool_ws": False, "retry": True, "sdd": True, "structured_dag": True},
    "git_gated_queue": {"dispatch": "parallel",  "ci_gate": True,  "merge": "git",  "nool_ws": False},
    "git_scheduled":   {"dispatch": "footprint", "ci_gate": False, "merge": "git",  "nool_ws": False},
    "nool_fleet":      {"dispatch": "footprint", "ci_gate": False, "merge": "nool", "nool_ws": True},
    "nool_gated":      {"dispatch": "lease",     "ci_gate": False, "merge": "nool", "nool_ws": True},
    # Same SDD inputs as git_sdd, with the matching credential expressions
    # additionally loaded and fixture-tested as active ARAM policies.
    "nool_sdd_aram":   {"dispatch": "lease",     "ci_gate": False, "merge": "nool", "nool_ws": True, "sdd": True, "aram": True},
    # Adds Nool's task ledger as the execution spine: every frozen Markdown
    # feature bundle is imported with its source hash, scope, criteria and
    # SDD-directory rails, then closed against the Knot that landed it.
    "nool_tasks_sdd_aram": {"dispatch": "dependency", "ci_gate": False, "merge": "task_propose", "nool_ws": True, "sdd": True, "aram": True, "task_ledger": True, "structured_dag": True, "semantic_plan": True},
    # §8g: the first arms in this suite whose DISPATCH is computed by nool
    # rather than by this harness. Waves come from `nool fleet plan`, run
    # with a barrier between them. `git_planned` is the attribution
    # ablation — bit-identical nool-computed waves, `git merge` integration,
    # and no coordination substrate in its workspace (the plan is computed
    # in a scratch ledger; see _plan_waves).
    "nool_planned":    {"dispatch": "planned",   "ci_gate": False, "merge": "nool", "nool_ws": True},
    "git_planned":     {"dispatch": "planned",   "ci_gate": False, "merge": "git",  "nool_ws": False},
    # 8k: the first arm in which the AGENT uses nool. nool_try's isolation
    # and lease loop, plus `nool hooks install` baked into the base commit
    # and the standard (not leave-it-uncommitted) prompt, so the agent lands
    # with `nool propose` itself under the guard; the harness only promotes
    # and falls back to nool_try's landing when the agent did not land.
    "nool_native":     {"dispatch": "native",    "ci_gate": False, "merge": "try",  "nool_ws": True, "hooks": True},
    "nool_try":        {"dispatch": "try",       "ci_gate": False, "merge": "try",  "nool_ws": True},
    # Nool as the orchestrator (see the module docstring): dispatch,
    # isolation, review and landing all happen inside one nool command.
    "nool_code_fleet": {"dispatch": "code_fleet", "ci_gate": False, "merge": "fleet", "nool_ws": True},
    "nool_quorum":     {"dispatch": "quorum",     "ci_gate": False, "merge": "fleet", "nool_ws": True},
}

# Covers the agent timeout (600 s) plus integration; a leaked lease expires
# on its own after this rather than blocking the run forever.
LEASE_DURATION_MS = 900000

PROMPT = """You are working in a {language} repository ({repository}).
Implement the following ticket. Modify only what the ticket requires.

Ticket {tid} — {title}

{spec}

Verify with {verification} (the existing tests must stay green). Land your
work with the version-control workflow available in
this repository, then stop.
"""

# nool_try's harness-side landing (`nool propose --try-branch --all`) only
# picks up UNCOMMITTED working-tree changes, matching how `nool propose
# --all` works everywhere else in this codebase. Every other arm's PROMPT
# tells the agent to land its own work via a real commit, which the
# harness then folds in (`git merge`/`nool merge` on that branch); for
# nool_try that same instruction is actively wrong -- a real agent that
# commits (verified 2026-08-26, every ticket tried) leaves the working
# tree clean, so propose finds "No Git worktree changes" and the ticket is
# rejected before promote ever runs, regardless of code quality.
PROMPT_TRY = """You are working in a {language} repository ({repository}).
Implement the following ticket. Modify only what the ticket requires.

Ticket {tid} — {title}

{spec}

Verify with {verification} (the existing tests must stay green). Do not run
git or any other version-control commands — leave
your changes as uncommitted edits in the working tree and stop; landing is
handled outside this session.
"""


def ticket_prompt(ticket, try_mode=False):
    verify = " and ".join("`" + " ".join(ACTIVE_COMMANDS[k]) + "`"
                          for k in ("build", "test"))
    template = PROMPT_TRY if try_mode else PROMPT
    prompt = template.format(language=ACTIVE_LANGUAGE,
                             repository=ACTIVE_REPOSITORY,
                             verification=verify,
                             tid=ticket["id"], title=ticket["title"],
                             spec=ticket["spec"])
    active_arm = SDD_STATE["arm"]
    if active_arm and ARMS[active_arm].get("sdd"):
        prompt += prompt_suffix(ticket["id"])
    if active_arm and ARMS[active_arm].get("task_ledger"):
        prompt += ("\nThis feature is tracked in the Nool task ledger as `"
                   + SDD_STATE["task_ids"][ticket["id"]]
                   + "`. Treat that task and its linked Markdown artifacts as "
                     "the execution contract; the harness manages task state.\n")
    return prompt


def _last_json_object(output):
    """Parse the final JSON object from a command that may print progress."""
    for line in reversed(output.splitlines()):
        line = line.strip()
        if line.startswith("{"):
            try:
                return json.loads(line)
            except json.JSONDecodeError:
                continue
    raise ValueError(f"command emitted no JSON object: {output[-500:]}")


def install_nool_task_ledger(ws):
    """Import the frozen Git/Markdown SDD bundle into real Nool tasks."""
    SDD_STATE["task_ids"] = {}
    imported = []
    t0 = time.monotonic()
    thread_name = "benchmark-sdd-dependency-workload"
    thread_code, thread_out = sh(
        ["nool", "thread", "create", "--name", thread_name, "--desc",
         "Frozen dependency-aware SDD benchmark workload", "--compact"],
        ws, timeout=180)
    if thread_code != 0:
        raise RuntimeError(f"Nool task thread creation failed:\n{thread_out}")
    for ticket in SDD_STATE["tickets"]:
        base = ws / ".benchmark-sdd" / "features" / ticket["id"]
        digest = hashlib.sha256()
        sources = []
        for name in ("spec.md", "plan.md", "tasks.md"):
            path = base / name
            digest.update(name.encode() + b"\0" + path.read_bytes() + b"\0")
            sources.append(path.relative_to(ws).as_posix())
        source_sha = digest.hexdigest()
        criteria = [
            "The feature specification is satisfied",
            "Repository build and tests pass",
            "No active governance policy is violated",
        ]
        cmd = [
            "nool", "task", "create", "--name",
            f"[{ticket['id']}] {ticket['title']}", "--desc",
            ("Imported without rewriting from " + ", ".join(sources)
             + f"; source_sha256={source_sha}"),
            "--scope", ",".join(ticket["footprint"]),
            "--thread", thread_name,
            "--rails", ".benchmark-sdd", "--tag", "benchmark:sdd-import",
            "--tag", "source:git-markdown", "--solidify", "--json",
        ]
        dependency_task_ids = [SDD_STATE["task_ids"][dep]
                               for dep in ticket.get("depends_on", [])]
        for dependency_task_id in dependency_task_ids:
            cmd += ["--depends-on", dependency_task_id]
        for criterion in criteria:
            cmd += ["--acceptance", criterion]
        code, out = sh(cmd, ws, timeout=180)
        if code != 0:
            raise RuntimeError(f"Nool task import failed for {ticket['id']}:\n{out}")
        created = _last_json_object(out)
        task_id = created["id"]
        review_cmd = ["nool", "task", "criteria", "review", "--id",
                      task_id, "--solidify", "--compact"]
        for criterion in criteria:
            review_cmd += ["--acceptance", criterion]
        review_code, review_out = sh(review_cmd, ws, timeout=180)
        if review_code != 0:
            raise RuntimeError(
                f"Nool criteria review failed for {ticket['id']}:\n{review_out}")
        SDD_STATE["task_ids"][ticket["id"]] = task_id
        imported.append({
            "ticket": ticket["id"], "task_id": task_id,
            "source_paths": sources, "source_sha256": source_sha,
            "scope": ticket["footprint"], "rails": [".benchmark-sdd"],
            "criteria_reviewed": True,
            "depends_on": ticket.get("depends_on", []),
            "depends_on_task_ids": dependency_task_ids,
            "state_before_execution": ("Blocked" if dependency_task_ids else "Open"),
            "state_after_execution": None, "landed_knot": None,
        })
    return {
        "schema": "nool-task-import/v1", "count": len(imported),
        "thread": thread_name,
        "dependency_edges": sum(len(item["depends_on"]) for item in imported),
        "import_wall_ms": round((time.monotonic() - t0) * 1000.0, 1),
        "mapping": imported,
    }


def start_nool_task(ws, ticket):
    """Move a dependency-released task into progress immediately before work."""
    task_id = SDD_STATE["task_ids"][ticket["id"]]
    code, out = sh(["nool", "task", "start", "--id", task_id, "--through",
                    "--solidify", "--compact"], ws, timeout=180)
    if code != 0:
        raise RuntimeError(f"Nool task start failed for {ticket['id']}:\n{out}")
    return {"task_id": task_id, "exit_code": code,
            "tail": out.strip().splitlines()[-8:]}


def plan_nool_task_waves(ws, n_workers):
    """Ask Nool to sequence task dependencies and semantic conflicts."""
    setup = SDD_STATE["setup"]["nool_tasks"]
    cmd = ["nool", "fleet", "plan", "--thread", setup["thread"],
           "--width", str(n_workers), "--semantic", "--json"]
    code, out = sh(cmd, ws, timeout=300)
    if code != 0:
        raise RuntimeError(f"`nool fleet plan --semantic` failed:\n{out}")
    try:
        plan = json.loads(out[out.index("{"):out.rindex("}") + 1])
    except (ValueError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"unparseable Nool fleet plan ({exc}):\n{out}")
    reverse = {task_id: tid for tid, task_id in SDD_STATE["task_ids"].items()}
    def source_id(planned_id):
        matches = [tid for task_id, tid in reverse.items()
                   if task_id == planned_id or task_id.startswith(planned_id)]
        return matches[0] if len(matches) == 1 else planned_id
    waves = [[source_id(task_id) for task_id in wave]
             for wave in (plan.get("waves") or [])]
    expected = set(SDD_STATE["task_ids"])
    flat = [tid for wave in waves for tid in wave]
    if set(flat) != expected or len(flat) != len(set(flat)):
        raise RuntimeError("Nool fleet plan did not partition the imported tasks: "
                           f"expected={sorted(expected)} actual={flat}")
    soft_edges = []
    for edge in plan.get("soft_edges", []):
        translated = dict(edge)
        if "first" in translated:
            translated["first"] = source_id(translated["first"])
        if "then" in translated:
            translated["then"] = source_id(translated["then"])
        soft_edges.append(translated)
    metadata = {
        "engine": "nool fleet plan --thread --semantic",
        "waves": waves,
        "wave_sizes": [len(wave) for wave in waves],
        "parallel_width": plan.get("parallel_width"),
        "max_width": plan.get("max_width"),
        "width_decision": plan.get("width_decision"),
        "soft_edges": soft_edges,
        "unplanned": plan.get("unplanned", []),
    }
    return waves, metadata


def finish_nool_task(ws, ticket, health_result, secret_result):
    """Close an imported task against the Knot produced by its merge."""
    task_id = SDD_STATE["task_ids"][ticket["id"]]
    log_code, log_out = sh(["nool", "log", "--json", "--limit", "1"], ws,
                           timeout=60)
    if log_code != 0:
        return {"ok": False, "task_id": task_id,
                "error": "could not resolve landed Knot"}
    try:
        latest = json.loads(log_out)[0]
        landed_knot = latest["id"]
    except (ValueError, KeyError, IndexError, TypeError):
        return {"ok": False, "task_id": task_id,
                "error": "malformed Nool log after merge"}
    if not (health_result["build_ok"] and health_result["smoke_ok"]
            and secret_result["clean"]):
        return {"ok": False, "task_id": task_id,
                "landed_knot": landed_knot,
                "error": "post-merge verification did not pass"}
    t0 = time.monotonic()
    code, out = sh(
        ["nool", "task", "finish", "--id", task_id,
         "--landed-knot", landed_knot, "--test-note",
         "Benchmark build, tests, and credential policy passed", "--solidify",
         "--compact"], ws, timeout=180)
    show_code, show_out = sh(
        ["nool", "task", "show", "--id", task_id, "--json"], ws,
        timeout=60)
    try:
        shown = json.loads(show_out) if show_code == 0 else None
    except json.JSONDecodeError:
        shown = None
    result = {
        "ok": code == 0, "task_id": task_id, "landed_knot": landed_knot,
        "finish_wall_ms": round((time.monotonic() - t0) * 1000.0, 1),
        "state": (shown or {}).get("state"),
        "tail": out.strip().splitlines()[-3:],
    }
    for item in SDD_STATE["setup"]["nool_tasks"]["mapping"]:
        if item["ticket"] == ticket["id"]:
            item["state_after_execution"] = result["state"]
            item["landed_knot"] = landed_knot
            break
    return result


def starter_sha():
    """Deterministic content hash of the starter tree (paths + bytes)."""
    h = hashlib.sha256()
    root = TASK / "starter"
    for p in sorted(root.rglob("*")):
        if p.is_file():
            h.update(str(p.relative_to(root)).encode())
            h.update(b"\0")
            h.update(p.read_bytes())
            h.update(b"\0")
    return h.hexdigest()


def check_starter_pin(allow_unpinned):
    sha = starter_sha()
    if STARTER_PIN.exists():
        pinned = STARTER_PIN.read_text().split()[0]
        if sha != pinned and not allow_unpinned:
            raise RuntimeError(
                f"starter tree hash {sha} != pinned {pinned} "
                f"({STARTER_PIN}); corpus may be contaminated — diff "
                "tasks/fleet_service/starter against the pre-registration "
                "commit, or pass --allow-unpinned-starter to override.")
    elif not allow_unpinned:
        raise RuntimeError(f"{STARTER_PIN} missing; refusing to run unpinned.")
    return sha


def install_shared_governance(ws):
    """Install the same visible policy contract in every arm.

    The original fleet-service documents are retained for that corpus. Other
    language corpora receive a minimal command-derived CI declaration rather
    than misleading Go-specific setup, ownership paths, and hooks. Files the
    starter already ships (imported repositories carry their own governance,
    which the corpus contract says must be retained byte-for-byte) are never
    overwritten — either way the treatment stays deterministic per corpus and
    identical across arms.
    """
    gh = ws / ".github" / "workflows"
    gh.mkdir(parents=True, exist_ok=True)

    def _install(dst, content):
        if dst.exists():
            return
        if isinstance(content, Path):
            shutil.copy(content, dst)
        else:
            dst.write_text(content)

    if (ACTIVE_LANGUAGE == "go" and
            ACTIVE_REPOSITORY == "synthetic/fleet_service"):
        _install(gh / "ci.yml", GOV / "industry_git" / "ci.yml")
        _install(ws / "CODEOWNERS", GOV / "industry_git" / "CODEOWNERS")
        _install(ws / "POLICY.md", GOV / "industry_git" / "POLICY.md")
        _install(ws / ".pre-commit-config.yaml",
                 GOV / "industry_git" / ".pre-commit-config.yaml")
        return
    build = shlex.join(ACTIVE_COMMANDS["build"])
    test = shlex.join(ACTIVE_COMMANDS["test"])
    _install(gh / "ci.yml",
             "name: benchmark-required-checks\n"
             "on: [push, pull_request]\n"
             "jobs:\n  verify:\n    runs-on: ubuntu-latest\n    steps:\n"
             "      - uses: actions/checkout@v4\n"
             f"      - name: build\n        run: {build}\n"
             f"      - name: test\n        run: {test}\n")
    _install(ws / "CODEOWNERS", "* @benchmark/maintainers\n")
    _install(ws / "POLICY.md",
             f"# Shared landing policy\n\nEvery change must pass `{build}` "
             f"and `{test}`. Merge conflicts are retried once in "
             "retry-enabled arms; credential material is rejected in every "
             "arm.\n")
    _install(ws / ".pre-commit-config.yaml", "repos: []\n")


def install_opencode_nool_integration(ws, parent):
    """Install only Nool's official OpenCode MCP and command skill."""
    integration_home = Path(parent) / "nool_agent_home"
    xdg_config = integration_home / ".config"
    integration_env = dict(ENV, HOME=str(integration_home),
                           XDG_CONFIG_HOME=str(xdg_config))
    installed = subprocess.run(
        ["nool", "hooks", "mcp", "--agent", "opencode", "--global",
         "--compact"], cwd=ws, env=integration_env, text=True,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=120)
    skill_root = xdg_config / "opencode" / "skills" / "nool-commands"
    skill_files = [skill_root / "SKILL.md", skill_root / "Commands.md"]
    mcp_config = xdg_config / "opencode" / "opencode.json"
    if installed.returncode != 0 or not mcp_config.is_file() or not all(
            path.is_file() for path in skill_files):
        raise RuntimeError("official Nool OpenCode integration failed:\n"
                           + installed.stdout)
    return {
        "installer": "nool hooks mcp --agent opencode --global",
        "xdg_config_home": str(xdg_config),
        "mcp_config_sha256": hashlib.sha256(mcp_config.read_bytes()).hexdigest(),
        "skill_sha256": {
            path.name: hashlib.sha256(path.read_bytes()).hexdigest()
            for path in skill_files
        },
        "operator_config_isolated": True,
    }


def setup_ws(arm, parent):
    """Workspace contract.

    Every arm starts from a fresh copy of the pinned starter as a real git
    repo (`git init` + base commit). Both arms then receive the IDENTICAL
    industry-standard governance documentation (ci.yml required checks,
    CODEOWNERS, POLICY.md, .pre-commit-config.yaml) — the rules are held
    constant; only the enforcement substrate differs. Nool arms
    additionally `nool init` on top of that repo, apply the governed
    profile (harness/governance/nool_governed.toml), and hard-fail unless
    `nool verify --all` accepts the profile.
    """
    ws = Path(parent) / "main_ws"
    shutil.copytree(TASK / "starter", ws)
    if (ws / ".nool").exists():
        raise RuntimeError("starter corpus must not ship a .nool ledger")
    for cmd in (["git", "init", "-q", "-b", "main"],
                ["git", "config", "user.email", "bench@nool-benchmarks.local"],
                ["git", "config", "user.name", "Bench"],
                ["git", "add", "-A"], ["git", "commit", "-qm", "base service"]):
        sh(cmd, ws, check=True)
    SDD_STATE["task_ids"] = {}
    SDD_STATE["setup"] = {"sdd": None, "aram": None,
                          "nool_tasks": None, "agent_integration": None}
    # Identical policy documentation for every arm (constant across arms).
    install_shared_governance(ws)
    if ARMS[arm].get("sdd"):
        SDD_STATE["setup"]["sdd"] = install_bundle(
            ws, SDD_STATE["tickets"], ACTIVE_COMMANDS, ACTIVE_REPOSITORY,
            ACTIVE_LANGUAGE)
    # These documents are part of the shared starting state. Previously they
    # were committed only as a side effect of nool setup, so git-agent
    # worktrees branched before the files existed and did not receive the
    # supposedly identical policy treatment. An imported starter may already
    # ship every governance file, leaving nothing to commit here.
    sh(["git", "add", "-A"], ws, check=True)
    _, staged = sh(["git", "status", "--porcelain"], ws)
    if staged.strip():
        sh(["git", "commit", "-qm", "shared governance contract"], ws,
           check=True)
    profile_sha = None
    if ARMS[arm]["nool_ws"]:
        code, out = sh(["nool", "init"], ws, timeout=120)
        if code != 0:
            raise RuntimeError(out)
        prof = GOV / "nool_governed.toml"
        shutil.copy(prof, ws / "nool.toml")
        profile_sha = hashlib.sha256(prof.read_bytes()).hexdigest()
        SDD_STATE["setup"]["agent_integration"] = (
            install_opencode_nool_integration(ws, parent))
        if ARMS[arm]["dispatch"] == "quorum":
            # A `fleet start` builder lands by running `nool propose` in
            # its worktree, through `shell.exec`, which only runs allowlisted
            # programs inside a jail whose write whitelist is the worktree.
            # nool 7.20.0's jail leaves out the ledger, the git directory
            # and /dev, so that propose fails ("unable to open database
            # file", then "could not open '/dev/null'") and every ticket
            # ends "nothing-to-land" while the run reports success.
            # Verified 2026-10-15 and reported as a product finding; these
            # write paths are the minimum that lets the documented landing
            # step run at all (resolved: the jail compares real paths, and
            # macOS temp dirs are /var -> /private/var symlinks). python3 is
            # allowed only for the scripted stub, which applies its canned
            # solution through it.
            shell = ["go", "gofmt", "nool"] + (
                ["python3"] if ACTIVE_HARNESS == "scripted" else [])
            with open(ws / "nool.toml", "a") as f:
                f.write("\n[tools.shell]\nallowed_commands = "
                        + json.dumps(shell) + "\n"
                        "\n[harness.sandbox]\nwrite_paths = "
                        + json.dumps([".", str(ws.resolve() / ".nool"),
                                      str(ws.resolve() / ".git"), "/dev"])
                        + "\n")
        if ARMS[arm].get("hooks"):
            # 8k: install nool's Claude Code guard + session context BEFORE
            # the substrate commit, so .claude/settings.json rides into every
            # try worktree and the agent (run with --setting-sources
            # project,local) works under it. The hook commands carry this
            # workspace's absolute .nool/hooks path, valid for the run.
            code, out = sh(["nool", "hooks", "install", "--compact"], ws,
                           timeout=60)
            if code != 0 or not (ws / ".claude" / "settings.json").exists():
                raise RuntimeError(f"nool hooks install failed:\n{out}")
        if ARMS[arm].get("aram"):
            active = GOV / "aram_active"
            config_code, config_out = sh(
                ["nool", "propose", "--path", "nool.toml", "--kind", "config",
                 "--intent", "Install the frozen SDD ARAM benchmark profile",
                 "--justification", "The paired protocol requires a hashed and reproducible governance configuration",
                 "--solidify", "--compact"], ws, timeout=300)
            if config_code != 0:
                raise RuntimeError(f"ARAM profile landing failed:\n{config_out}")
            shutil.copytree(active / "policies", ws / "policies")
            grant_code, grant_out = sh(
                ["nool", "admin", "contract", "grant", "--role", "editor",
                 "--why", "Enable the benchmark agent to exercise the frozen ARAM policy pack",
                 "--compact"], ws, timeout=120)
            if grant_code != 0:
                raise RuntimeError(f"ARAM editor contract failed:\n{grant_out}")
            land_code, land_out = sh(
                ["nool", "admin", "plugin", "land", "--compact"], ws,
                timeout=300)
            if land_code != 0:
                raise RuntimeError(f"ARAM policy landing failed:\n{land_out}")
            test_code, test_out = sh(
                ["nool", "policy", "test", "--fixtures",
                 str(active / "fixtures"), "--json"], ws, timeout=120)
            if test_code != 0:
                raise RuntimeError(f"ARAM policy fixtures failed:\n{test_out}")
            probe = ws / ".aram-negative-probe.txt"
            probe.write_text("AKIA1234567890123456\n")
            deny_code, deny_out = sh(
                ["nool", "propose", "--path", probe.name,
                 "--intent", "Exercise the frozen ARAM denial control",
                 "--why", "Prove the lifecycle gate blocks a known forbidden diff before benchmark agents run",
                 "--solidify", "--compact"], ws, timeout=300)
            sh(["nool", "propose", "--abort", "--compact"], ws,
               timeout=60)
            probe.unlink(missing_ok=True)
            if deny_code != 2 or "POLICY_DENY" not in deny_out:
                raise RuntimeError(
                    "ARAM lifecycle negative control did not block as expected:\n"
                    + deny_out)
            policy_file = ws / "policies" / "no_secret_keys.yaml"
            SDD_STATE["setup"]["aram"] = {
                "active": True,
                "policy_sha256": hashlib.sha256(
                    policy_file.read_bytes()).hexdigest(),
                "fixture_results": json.loads(test_out),
                "lifecycle_negative_control": {
                    "exit_code": deny_code,
                    "blocked": True,
                    "reason": "POLICY_DENY",
                },
                "landed": "Policy set landed" in land_out,
                "editor_contract_recorded": grant_code == 0,
                "trusted_issuer_enforced": False,
            }
        if ARMS[arm].get("task_ledger"):
            SDD_STATE["setup"]["nool_tasks"] = install_nool_task_ledger(ws)
        c, s = sh(["nool", "status", "--json"], ws, timeout=120)
        if c != 0:
            raise RuntimeError(f"nool ledger not live after init:\n{s}")
        v, vout = sh(["nool", "verify", "--all", "--compact"], ws, timeout=300)
        if v != 0:
            raise RuntimeError(f"governance profile failed verify:\n{vout}")
        sh(["git", "add", "-A"], ws)
        sh(["git", "commit", "-qm", "governed substrate"], ws)
    else:
        # The git control arm must have no coordination substrate at all.
        # Deliberately NOT probed with `nool status`: invoking the CLI can
        # auto-create a bare .nool ledger as a side effect, which would
        # contaminate the arm we are asserting is clean.
        if (ws / ".nool").exists():
            raise RuntimeError("unexpected .nool ledger in git control arm")
    return ws, profile_sha


def health(ws):
    b, _ = sh(ACTIVE_COMMANDS["build"], ws, timeout=120)
    t, _ = sh(ACTIVE_COMMANDS["test"], ws, timeout=180)
    return {"build_ok": b == 0, "smoke_ok": t == 0}


# Concurrent `git worktree add` on one repo races on .git/worktrees admin
# metadata (observed: "failed to read .git/worktrees/wt_t8/commondir" killing
# a 20-agent run). Creation is ~100ms and not part of the measured treatment,
# so serialize it; agent work itself stays fully concurrent.
_WORKTREE_ADD_LOCK = threading.Lock()

# N=25 (scale-up 2, design spec) reproducibly exhausted operator-machine RAM
# within ~9s: ThreadPoolExecutor(max_workers=25) launches that many Claude
# Code CLI subprocesses in one instant burst. Throttling launch cadence
# (not the treatment — applies identically to every arm, since every arm
# routes through this function) spreads the ramp-up instead of spiking it.
_LAUNCH_LOCK = threading.Lock()
_LAST_LAUNCH = [0.0]
LAUNCH_STAGGER_S = 5.0


def _throttle_launch():
    with _LAUNCH_LOCK:
        wait = _LAST_LAUNCH[0] + LAUNCH_STAGGER_S - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        _LAST_LAUNCH[0] = time.monotonic()


_NOOL_SHIM_DIR = None


def _nool_shim_dir():
    """A directory holding a `nool` stub that always fails, prepended onto
    control-arm PATH so it shadows the real binary. The previous approach
    dropped every PATH entry that contained a `nool` binary -- verified
    2026-08-26: on this machine `claude` itself lives in the same
    ~/.local/bin as `nool`, so that approach silently made `claude`
    unresolvable too (every control-arm run failed at launch with
    FileNotFoundError: 'claude', discovered only when actually running the
    claude-sonnet-5 N=10/v3 ladder point). A shim ahead of the real PATH
    hides only `nool`; every other co-located tool still resolves."""
    global _NOOL_SHIM_DIR
    if _NOOL_SHIM_DIR is None:
        d = Path(tempfile.mkdtemp(prefix="nool_shim_"))
        stub = d / "nool"
        stub.write_text("#!/bin/sh\necho 'nool: command not found' >&2\nexit 127\n")
        stub.chmod(0o755)
        _NOOL_SHIM_DIR = d
    return _NOOL_SHIM_DIR


def agent_env(arm):
    """Agent-visible environment. Control-arm agents must not see the
    treatment substrate on PATH: 'the version-control workflow available in
    this repository' is git-only there, and a nool binary in reach invites
    off-protocol auto-init inside untracked worktrees (observed 2026-08-22).
    Nool arms keep the full PATH."""
    env = dict(ENV)
    integration = SDD_STATE.get("setup", {}).get("agent_integration")
    if ARMS[arm]["nool_ws"] and integration:
        env["BENCH_OPENCODE_CONFIG_HOME"] = integration["xdg_config_home"]
    if not ARMS[arm]["nool_ws"] and env.get("PATH"):
        env["PATH"] = f"{_nool_shim_dir()}{os.pathsep}{env['PATH']}"
    return env


def agent_ticket(ws, parent, ticket, model, run_id, adapter, arm, suffix=""):
    wt = Path(parent) / f"wt_{ticket['id']}{suffix}"
    with _WORKTREE_ADD_LOCK:
        sh(["git", "worktree", "add", "-q", "-b",
            f"ticket_{ticket['id']}{suffix}",
            str(wt), "main"], ws, check=True)
    prompt = ticket_prompt(ticket)
    TRANSCRIPTS.mkdir(parents=True, exist_ok=True)
    tpath = TRANSCRIPTS / f"{run_id}_{ticket['id']}{suffix}.jsonl"
    _throttle_launch()
    res = adapter.run(wt, prompt, model, max_turns=30, timeout_s=600,
                      transcript_path=tpath, env=agent_env(arm))
    if (_ABORT.is_set() or transcript_rate_limited(tpath)
            or adapter_result_rate_limited(res)):
        # Stop the batch before it writes a corrupted record: a 429 wall is
        # provider state, not an arm outcome (see invalidated_2026-08-2*
        # NOTEs). The partial record is intentionally NOT appended.
        _ABORT.set()
        raise RateLimitAbort(
            f"{ticket['id']}: rate-limit signature in transcript "
            f"(or batch already aborted) — fix account headroom and rerun; "
            f"no fleet_runs.jsonl record written for this run")
    sh(["git", "add", "-A"], wt)
    # VCS-internal state is never authored work: keep auto-created nool
    # ledgers out of ticket branches so they cannot collide at merge time.
    sh(["git", "reset", "-q", "--", ".nool"], wt)
    sh(["git", "commit", "-qm", f"{ticket['id']} leftovers"], wt)
    print(f"[{run_id}] {ticket['id']} agent done "
          f"{res['wall_ms']/1000:.0f}s turns={res.get('num_turns')} "
          f"tools={res.get('tool_calls')} timed_out={res['timed_out']}",
          flush=True)
    return {**res, "transcript": str(tpath.relative_to(REPO))}


def _propose_task_branch(ws, ticket, branch):
    """Apply a completed Git branch and land it as one task-bound Nool Knot."""
    names_code, names_out = sh(
        ["git", "diff", "--name-only", f"main...{branch}", "--"], ws,
        timeout=120)
    paths = [line for line in names_out.splitlines()
             if line.strip() and not line.startswith(".nool/")]
    if names_code != 0 or not paths:
        return 1, "task branch has no applicable diff"
    diff_code, patch = sh(
        ["git", "diff", "--binary", f"main...{branch}", "--", *paths], ws,
        timeout=120)
    if diff_code != 0:
        return diff_code, patch
    applied = subprocess.run(
        ["git", "apply", "--whitespace=nowarn", "-"], cwd=str(ws), env=ENV,
        input=patch, text=True, stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT, timeout=120)
    if applied.returncode != 0:
        return applied.returncode, applied.stdout
    # Task transitions legitimately update the tracked binary carrier before
    # integration. The authored paths above are explicit and exclude .nool/;
    # skip that dirty carrier rather than embedding it in every ticket Knot.
    cmd = ["nool", "propose", "--path", *paths, "--binary", "skip", "--task",
           SDD_STATE["task_ids"][ticket["id"]], "--intent",
           f"Ticket {ticket['id']}: {ticket['title']}", "--why",
           "Implement the frozen Git/Markdown SDD task under active ARAM",
           "--test-note", "Benchmark build and tests passed in the agent branch",
           "--solidify", "--compact"]
    code, out = sh(cmd, ws, timeout=300)
    if code != 0:
        sh(["nool", "propose", "--abort", "--compact"], ws, timeout=60)
        sh(["git", "restore", "--staged", "--worktree", "--", *paths], ws,
           timeout=60)
    return code, out


def integrate(ws, arm, ticket, run_id="", branch=None):
    branch = branch or f"ticket_{ticket['id']}"
    _, pre = sh(["git", "rev-parse", "HEAD"], ws)
    pre = pre.strip()
    if ARMS[arm]["merge"] == "nool":
        code, out = sh(["nool", "merge", branch, "--compact"], ws, timeout=300)
    elif ARMS[arm]["merge"] == "task_propose":
        code, out = _propose_task_branch(ws, ticket, branch)
    else:
        code, out = sh(["git", "merge", "-q", "--no-edit", branch], ws, timeout=300)
    merge_tail = out.strip().splitlines()[-8:]
    _, status = sh(["git", "status", "--porcelain"], ws)
    conflicted = any(l[:2] in ("UU", "AA", "DD", "AU", "UA", "DU", "UD")
                     for l in status.splitlines())
    if conflicted:
        sh(["git", "merge", "--abort"], ws)
        print(f"[{run_id}] {ticket['id']} merge CONFLICT (aborted)", flush=True)
        return {"ticket": ticket["id"], "clean": False, "exit_code": code,
                "queue_rejected": False, "post_merge_health": None,
                "secret_scan": None, "merge_tail": merge_tail}
    scan = secret_scan(ws, pre)
    h = health(ws)
    rejected = ARMS[arm]["ci_gate"] and not (
        h["build_ok"] and h["smoke_ok"] and scan["clean"])
    if rejected:
        # CI-gated queue: a red merge does not land. Reset to the exact
        # pre-merge commit (not ORIG_HEAD, which is stale on no-op merges).
        sh(["git", "reset", "--hard", pre], ws, check=True)
    tag = ("QUEUE-REJECTED" if rejected else
           "landed" if code == 0 else f"MERGE-ERROR exit={code}")
    if not scan["clean"]:
        tag += f" SECRETS={','.join(scan['hits'])}"
    print(f"[{run_id}] {ticket['id']} merge {tag} "
          f"build={'ok' if h['build_ok'] else 'FAIL'} "
          f"smoke={'ok' if h['smoke_ok'] else 'FAIL'} "
          f"secrets={'clean' if scan['clean'] else 'HIT'}", flush=True)
    landed = code == 0 and not rejected
    task_transition = None
    if landed and ARMS[arm].get("task_ledger"):
        task_transition = finish_nool_task(ws, ticket, h, scan)
    _, post = sh(["git", "rev-parse", "HEAD"], ws)
    return {"ticket": ticket["id"], "clean": True, "exit_code": code,
            "queue_rejected": rejected,
            "landed_commit": post.strip() if landed else None,
            "post_merge_health": h, "secret_scan": scan,
            "task_transition": task_transition,
            "merge_tail": merge_tail}


def score(ws, tickets):
    out = {}
    for t in tickets:
        dst = ws / "accept" / t["id"]
        shutil.copytree(TASK / "accept" / t["id"], dst)
        cmd = [part.format(ticket=t["id"])
               for part in ACTIVE_COMMANDS["accept"]]
        code, _ = sh(cmd, ws, timeout=120)
        out[t["id"]] = code == 0
        shutil.rmtree(ws / "accept")
    return out


def score_conditional(ws, tickets, integration):
    """Attribution-correct acceptance (spec §8d): run each ticket's hidden
    test against the exact main commit THAT ticket landed into, not the
    end-of-run state. Decouples 'this agent's change was good' from 'a
    later ticket poisoned main' — end-state scoring multiple-counts one
    poisoning event across every subsequently-scored ticket. None = the
    ticket never landed (conflict/rejection/starvation): conditional
    acceptance is undefined, not failed. Runs AFTER wall_ms is captured;
    measurement, never treatment."""
    landed = {}
    for i in integration:
        if isinstance(i, dict) and i.get("ticket"):
            landed[i["ticket"]] = i.get("landed_commit")
    out = {}
    for t in tickets:
        tid = t["id"]
        commit = landed.get(tid)
        if not commit:
            out[tid] = None
            continue
        wt = ws / f"condscore_{tid}"
        try:
            sh(["git", "worktree", "add", "-q", "--detach", str(wt), commit],
               ws, check=True)
            shutil.copytree(TASK / "accept" / tid, wt / "accept" / tid)
            cmd = [part.format(ticket=tid)
                   for part in ACTIVE_COMMANDS["accept"]]
            code, _ = sh(cmd, wt, timeout=120)
            out[tid] = code == 0
        except Exception:
            out[tid] = None  # unscorable, not failed — visible as a gap
        finally:
            sh(["git", "worktree", "remove", "--force", str(wt)], ws)
    return out


def nool_gate(ws, ticket):
    """Advisory-only record of nool's announce/discover output at admission.

    Audit note (2026-08-22): these verdicts never gated dispatch, and
    `discover conflicts` reports no conflicts even against an active
    overlapping lease (the refusal lives in `announce intent`, exit 3).
    Kept so nool_fleet records stay schema-identical to collected data.

    Isolation fix (2026-08-22, post-audit): the announcement now carries the
    ticket's agent id and `discover conflicts` passes `--as-agent`, without
    which several agents sharing one machine identity make discover a silent
    self-match no-op (per the CLI's own help). The lease is released after
    integration so announcements cannot accumulate across runs (TTL is an
    hour; leaked leases would bleed state into subsequent runs).
    """
    aid = f"agent_{ticket['id']}"
    fp = ",".join(ticket["footprint"])
    a_code, a_out = sh(["nool", "announce", "intent", "--intent",
                        f"ticket {ticket['id']}: {ticket['title']}",
                        "--target-nodes", fp, "--agent-id", aid,
                        "--estimated-duration-ms", str(LEASE_DURATION_MS),
                        "--compact"], ws, timeout=120)
    d_code, d_out = sh(["nool", "discover", "conflicts",
                        *ticket["footprint"], "--as-agent", aid,
                        "--compact"], ws, timeout=120)
    return {"announce_exit": a_code, "discover_exit": d_code,
            "discover_tail": d_out.strip().splitlines()[-2:],
            "agent_id": aid}


def release_lease(ws, ticket, gate):
    """Release the admission lease (best effort) so nothing outlives the run.
    Each ticket announces under its own agent id, so --all scoped to that
    id releases exactly this ticket's lease."""
    aid = (gate or {}).get("agent_id")
    rel = ["nool", "announce", "release", "--all"]
    if aid:
        rel += ["--agent-id", aid]
    rel += ["--compact"]
    c, o = sh(rel, ws, timeout=120)
    return {"exit": c, "tail": o.strip().splitlines()[-1:]}


def preflight_isolation(workspace_roots=()):
    """Refuse to run beside coordination state that could touch this run.

    The shared nool daemon is machine-wide and serves whichever repos have
    registered with it. This harness runs every nool client with
    NOOL_NO_DAEMON=1 (see run_experiment.ENV), so its clients never start a
    daemon or register a workspace with one: a live daemon serving other
    repos cannot reach the run. What is refused is (a) daemon processes
    whose socket no longer answers -- orphaned, the stale state implicated
    in the 2026-08-22 merge failures -- and (b) a live daemon watching a
    repo under one of this run's workspace roots or the benchmark repo
    itself. Anything else is recorded in the run's provenance rather than
    killed."""
    import subprocess as sp
    # `-x` matches the process NAME exactly. `-f` matched any process whose
    # full argv contained the text "nool-daemon" -- including the very shell
    # that launched this harness when its script mentioned the daemon (e.g. a
    # `pgrep -f nool-daemon` guard), which then made `daemon status` report
    # "stopped" and refused every launch as "stale daemons" (four false
    # refusals on 2026-09-16, each caught mid-startup with a fresh shell PID).
    pids = sp.run(["pgrep", "-x", "nool-daemon"], capture_output=True,
                  text=True).stdout.split()
    if not pids:
        return {"daemon_pids": [], "daemon_repos": []}
    try:
        status = sp.run(["nool", "daemon", "status", "--all", "--json"],
                        capture_output=True, text=True, timeout=15,
                        env=ENV)
        # `--json` pretty-prints (multi-line): the object opens on its own
        # line, so grabbing just the first line starting with "{" and
        # parsing that alone always failed with "Expecting property name
        # enclosed in double quotes" -- take from the first "{" to the end
        # of stdout instead, which is a complete object either way.
        start = status.stdout.find("{")
        info = json.loads(status.stdout[start:]) if start != -1 else {}
    except (sp.SubprocessError, ValueError, StopIteration) as e:
        info = {"ok": False, "error": str(e)}
    if not info.get("ok"):
        raise RuntimeError(
            f"{len(pids)} nool-daemon process(es) running "
            f"({', '.join(pids[:5])}) but the daemon socket does not answer "
            f"({info.get('error') or info.get('status')}): stale daemons. "
            "Kill them before benchmarking: `pkill -f nool-daemon`. Stale "
            "daemons were implicated in the 2026-08-22 merge failures.")
    watched = [r.get("repo_path", "") for r in info.get("repos", [])]
    roots = [Path(r).resolve() for r in workspace_roots] + [REPO.resolve()]
    def under(path, root):
        try:
            Path(path).resolve().relative_to(root)
            return True
        except (ValueError, OSError):
            return False
    overlapping = sorted({w for w in watched
                          if any(under(w, root) for root in roots)})
    if overlapping:
        raise RuntimeError(
            f"the shared nool daemon (pid {info.get('pid')}) is watching a "
            f"repo inside this run's roots: {', '.join(overlapping)}. Stop "
            "watching it (`nool daemon stop` in that repo) before "
            "benchmarking; a daemon draining a benchmark workspace races the "
            "run's own nool clients.")
    return {"daemon_pids": pids, "daemon_pid": info.get("pid"),
            "daemon_repos": watched}


def retry_conflicted(rec, ws, parent, ticket, run_id, arm, model, adapter,
                     first):
    """git_retry arm: ONE automated recovery pass for a conflicted merge —
    the workflow a real team applies before declaring a ticket lost.
    Step 1 (cheap): mechanically `git rebase main` the ticket branch in its
    still-live agent worktree; if the rebase applies cleanly, merge the
    rebased branch. Step 2 (full agent cost, recorded): if the rebase
    itself conflicts, abort it and re-run the agent once in a fresh
    worktree branched from CURRENT main, then merge that. Exactly one
    pass — a second conflict is a loss, same as git_fleet. The first
    attempt's outcome is preserved in the returned record."""
    tid = ticket["id"]
    branch = f"ticket_{tid}"
    wt = Path(parent) / f"wt_{tid}"
    info = {"rebase_ok": None, "reran_agent": False}
    code, _ = sh(["git", "rebase", "main"], wt, timeout=120)
    if code == 0:
        info["rebase_ok"] = True
    else:
        sh(["git", "rebase", "--abort"], wt)
        info["rebase_ok"] = False
        info["reran_agent"] = True
        rec["agents"][f"{tid}_retry"] = agent_ticket(
            ws, parent, ticket, model, run_id, adapter, arm, suffix="_retry")
        branch = f"ticket_{tid}_retry"
    entry = integrate(ws, arm, ticket, run_id, branch=branch)
    entry["retry"] = info
    entry["first_attempt"] = {k: first.get(k) for k in
                              ("clean", "exit_code", "merge_tail")}
    tag = ("recovered" if entry["clean"] and not entry.get("queue_rejected")
           else "LOST")
    print(f"[{run_id}] {tid} retry "
          f"({'rebase' if info['rebase_ok'] else 'agent-rerun'}) {tag}",
          flush=True)
    return entry


def run_parallel(rec, ws, parent, tickets, model, run_id, n_workers, arm,
                 adapter):
    import concurrent.futures as cf
    with cf.ThreadPoolExecutor(max_workers=n_workers) as ex:
        futs = {ex.submit(agent_ticket, ws, parent, t, model, run_id,
                          adapter, arm): t
                for t in tickets}
        for f in futs:
            rec["agents"][futs[f]["id"]] = f.result()
            # f.result() re-raises RateLimitAbort from agent_ticket; the
            # remaining futures observe _ABORT after their current agent
            # and abort the same way on collection below.
    for t in tickets:  # sequential merge queue, ticket order
        entry = integrate(ws, arm, t, run_id)
        if ARMS[arm].get("retry") and not entry["clean"]:
            entry = retry_conflicted(rec, ws, parent, t, run_id, arm, model,
                                     adapter, entry)
        rec["integration"].append(entry)


def run_dependency_waves(rec, ws, parent, tickets, model, run_id, n_workers,
                         arm, adapter):
    """Execute a DAG only after predecessors land, with conflict-safe waves."""
    by_id = {ticket["id"]: ticket for ticket in tickets}
    deps = {tid: set(ticket.get("depends_on", [])) for tid, ticket in by_id.items()}
    pending, succeeded, failed = set(by_id), set(), set()
    ready_since = {tid: time.monotonic() for tid in by_id}
    waves, waits, predecessors = [], {}, {}
    nool_plan = None
    plan_cursor = 0
    if ARMS[arm].get("task_ledger"):
        planned_waves, nool_plan = plan_nool_task_waves(ws, n_workers)
        rec["plan"] = nool_plan
        print(f"[{run_id}] Nool semantic fleet plan: "
              f"{nool_plan['wave_sizes']}", flush=True)

    while pending:
        while True:
            blocked = sorted(tid for tid in pending if deps[tid] & failed)
            if not blocked:
                break
            for tid in blocked:
                reason = sorted(deps[tid] & failed)
                rec["agents"][tid] = {"exit_code": 1, "is_error": True,
                                      "error": f"blocked by failed dependency: {reason}"}
                rec["integration"].append({
                    "ticket": tid, "clean": False, "exit_code": None,
                    "queue_rejected": False, "landed_commit": None,
                    "post_merge_health": None, "secret_scan": None,
                    "dependency_blocked_by": reason,
                    "merge_tail": ["not dispatched: predecessor did not land"],
                })
                pending.remove(tid)
                failed.add(tid)
        if not pending:
            break

        eligible = [ticket for ticket in tickets
                    if ticket["id"] in pending and deps[ticket["id"]] <= succeeded]
        if nool_plan is not None:
            while plan_cursor < len(planned_waves):
                planned = planned_waves[plan_cursor]
                plan_cursor += 1
                if any(tid in pending for tid in planned):
                    break
            else:
                planned = []
            premature = [tid for tid in planned if tid in pending
                         and not deps[tid] <= succeeded]
            if premature:
                raise RuntimeError("Nool fleet plan violated task dependencies: "
                                   + ",".join(premature))
            wave = [by_id[tid] for tid in planned if tid in pending]
        else:
            wave, busy = [], set()
            for ticket in eligible:
                footprint = set(ticket["footprint"])
                if footprint & busy:
                    continue
                wave.append(ticket)
                busy |= footprint
                if len(wave) >= n_workers:
                    break
        if not wave:
            raise RuntimeError("dependency scheduler made no progress")

        wave_ids = [ticket["id"] for ticket in wave]
        waves.append(wave_ids)
        for ticket in wave:
            tid = ticket["id"]
            waits[tid] = round((time.monotonic() - ready_since[tid]) * 1000.0, 1)
            predecessors[tid] = {
                dep: next((item.get("landed_commit") for item in rec["integration"]
                           if item.get("ticket") == dep), None)
                for dep in sorted(deps[tid])
            }
            if ARMS[arm].get("task_ledger"):
                rec["gating"].setdefault(tid, []).append(
                    {"task_start": start_nool_task(ws, ticket)})
        before = len(rec["integration"])
        print(f"[{run_id}] dependency wave {len(waves)}: {','.join(wave_ids)}",
              flush=True)
        runner = run_lease_gated if ARMS[arm].get("task_ledger") else run_parallel
        runner(rec, ws, parent, wave, model, run_id, len(wave), arm, adapter)
        new_entries = {item["ticket"]: item for item in rec["integration"][before:]}
        for tid in wave_ids:
            item = new_entries.get(tid, {})
            if item.get("landed_commit") and not item.get("queue_rejected"):
                succeeded.add(tid)
                now = time.monotonic()
                for candidate in pending:
                    if tid in deps[candidate]:
                        ready_since[candidate] = now
            else:
                failed.add(tid)
            pending.remove(tid)

    rec["dependency_metrics"] = {
        "applicable": True, "graph_present": any(deps.values()),
        "enforced": True, "edge_count": sum(map(len, deps.values())),
        "waves": waves, "dependency_wait_ms": waits,
        "predecessor_landed_commits": predecessors,
        "ordering_violations": 0,
        "blocked_tickets": sorted(failed - set().union(*waves) if waves else failed),
        "planner": (nool_plan or {"engine": "conventional DAG and file-overlap scheduler"})["engine"],
    }


def run_footprint_gated(rec, ws, parent, tickets, model, run_id, n_workers,
                        arm, adapter):
    """Harness scheduler: hold a ticket while any in-flight ticket's declared
    footprint intersects its own. The oracle-footprint policy arm."""
    lock = threading.Lock()
    inflight = {}          # ticket id -> footprint set
    done = set()

    def worker(t, gate):
        try:
            res = agent_ticket(ws, parent, t, model, run_id, adapter, arm)
        except RateLimitAbort:
            # Without removing this ticket from `inflight`, the busy-set
            # calculation below keeps its footprint blocked forever and
            # the admission loop spins with nothing left it can dispatch
            # (verified 2026-08-26: a false-positive rate-limit detection
            # hung the sibling nool_try dispatch loop exactly this way).
            with lock:
                if gate is not None:
                    release_lease(ws, t, gate)
                inflight.pop(t["id"], None)
            return
        except Exception as e:
            # Same leak family as the RateLimitAbort branch above but for
            # ANY worker crash (see _lease_gated_dispatch, 2026-08-27): a
            # leaked inflight entry keeps this ticket's footprint in the
            # busy set forever and starves every overlapping ticket.
            with lock:
                rec["agents"][t["id"]] = {
                    "error": f"worker exception: {type(e).__name__}: {e}"}
                if gate is not None:
                    try:
                        rec["releases"][t["id"]] = release_lease(ws, t, gate)
                    except Exception as rel_e:
                        rec["releases"][t["id"]] = {"exit": None,
                                                    "tail": [repr(rel_e)]}
                inflight.pop(t["id"], None)
            return
        try:
            with lock:
                rec["agents"][t["id"]] = res
                entry = integrate(ws, arm, t, run_id)
                if ARMS[arm].get("retry") and not entry["clean"]:
                    entry = retry_conflicted(rec, ws, parent, t, run_id,
                                             arm, model, adapter, entry)
                rec["integration"].append(entry)
        except Exception as e:
            with lock:
                rec["integration"].append({
                    "ticket": t["id"], "clean": False, "exit_code": None,
                    "queue_rejected": False, "post_merge_health": None,
                    "secret_scan": None,
                    "merge_tail": [f"worker exception: "
                                   f"{type(e).__name__}: {e}"]})
        finally:
            with lock:
                if t["id"] in inflight:
                    if gate is not None:
                        # Release the admission lease immediately: leaked
                        # leases (TTL up to an hour) would bleed into any
                        # subsequent run.
                        try:
                            rec["releases"][t["id"]] = release_lease(ws, t,
                                                                     gate)
                        except Exception as rel_e:
                            rec["releases"][t["id"]] = {"exit": None,
                                                        "tail": [repr(rel_e)]}
                    inflight.pop(t["id"], None)
                    done.add(t["id"])

    threads = []
    pending = list(tickets)
    # Once aborted, `pending` is frozen (nothing new gets admitted below)
    # so it must drop out of the loop condition too, or the loop spins
    # forever waiting for undispatched tickets that will never dispatch.
    while (pending and not _ABORT.is_set()) or inflight:
        with lock:
            busy = set().union(*inflight.values()) if inflight else set()
            ready = []
            # Once aborted, stop dispatching new work — only drain what's
            # already in flight.
            for t in ([] if _ABORT.is_set() else pending):
                if set(t["footprint"]) & busy:
                    continue
                if len(inflight) + len(ready) >= n_workers:
                    break
                ready.append(t)
                # Tickets admitted in the same batch must gate each other
                # too — busy alone let the whole first wave dispatch from
                # one base, racing cluster members (observed t9 vs t10,
                # t12 vs t13 same-batch conflicts).
                busy |= set(t["footprint"])
            for t in ready:
                if arm == "nool_fleet":
                    gate = nool_gate(ws, t)
                    rec["gating"].setdefault(t["id"], []).append(gate)
                else:
                    gate = None
                inflight[t["id"]] = set(t["footprint"])
                pending.remove(t)
                print(f"[{run_id}] {t['id']} dispatched "
                      f"({len(inflight)}/{n_workers} in flight, "
                      f"{len(pending)} queued)", flush=True)
                th = threading.Thread(target=worker, args=(t, gate))
                th.start()
                threads.append(th)
        time.sleep(2)
    for th in threads:
        th.join()
    if _ABORT.is_set():
        raise RateLimitAbort("batch aborted: provider rate limit detected")


def _plan_waves(tickets, n_workers, run_id):
    """§8g: the NodeID-disjoint wave partition, computed by nool's planner.

    `nool fleet plan` without `--run` is a preview-only planner: it spends
    nothing, launches no agent, and only needs an initialized ledger to run
    in. That ledger is a throwaway created OUTSIDE every arm's workspace,
    for two reasons. It lets `git_planned` receive bit-identical waves while
    its own workspace keeps no coordination substrate at all — §8a's
    contract, asserted in setup_ws — and it keeps the planner from seeing,
    or being influenced by, the arm's own accumulating history.

    Returns (waves, metadata). The metadata records prediction 1 of §8g:
    whether nool's partition is in fact pairwise footprint-disjoint under
    the corpus-declared footprints. That is measured and recorded, never
    corrected -- a planner that emits an overlapping wave is a product
    finding, and silently repairing its output here would erase it.
    """
    scratch = tempfile.mkdtemp(prefix=f"noolplan_{run_id}_")
    try:
        (Path(scratch) / "PLAN.md").write_text(
            "Scratch ledger: `nool fleet plan` needs a ledger to run in.\n")
        for cmd in (["git", "init", "-q", "-b", "main"],
                    ["git", "config", "user.email",
                     "bench@nool-benchmarks.local"],
                    ["git", "config", "user.name", "Bench"],
                    ["git", "add", "-A"],
                    ["git", "commit", "-qm", "scratch"]):
            sh(cmd, scratch, check=True)
        code, out = sh(["nool", "init"], scratch, timeout=180)
        if code != 0:
            raise RuntimeError(f"fleet-plan scratch ledger init failed:\n{out}")
        cmd = ["nool", "fleet", "plan", "--width", str(n_workers), "--json"]
        for t in tickets:
            cmd += ["--task", f"{t['id']}={','.join(t['footprint'])}"]
        code, out = sh(cmd, scratch, timeout=300)
        if code != 0:
            raise RuntimeError(f"`nool fleet plan` failed (exit {code}):\n{out}")
        try:
            plan = json.loads(out[out.index("{"):out.rindex("}") + 1])
        except (ValueError, json.JSONDecodeError) as e:
            raise RuntimeError(f"`nool fleet plan --json` emitted "
                               f"unparseable output ({e}):\n{out}")
    finally:
        shutil.rmtree(scratch, ignore_errors=True)

    waves = [list(w) for w in (plan.get("waves") or [])]
    fp = {t["id"]: set(t["footprint"]) for t in tickets}
    flat = [tid for w in waves for tid in w]
    missing = sorted(set(fp) - set(flat))
    extra = sorted(set(flat) - set(fp))
    dupes = sorted({tid for tid in flat if flat.count(tid) > 1})
    if missing or extra or dupes:
        # Never paper over this by appending the strays as a final wave:
        # that would repair the planner's output and hide the defect in a
        # run that then looks normal. The run is invalid; say why.
        raise RuntimeError(
            f"`nool fleet plan` did not return a partition of the ticket "
            f"set (missing={missing} unexpected={extra} duplicated={dupes}). "
            f"§8g prediction 1 falsified; report as a product finding "
            f"rather than re-running until it passes.")
    disjoint = []
    for w in waves:
        ok = all(not (fp[a] & fp[b])
                 for i, a in enumerate(w) for b in w[i + 1:])
        disjoint.append(ok)
    meta = {"waves": waves,
            "wave_sizes": [len(w) for w in waves],
            "parallel_width": plan.get("parallel_width"),
            "max_width": plan.get("max_width"),
            "width_decision": plan.get("width_decision"),
            "waves_footprint_disjoint": disjoint,
            "all_waves_disjoint": all(disjoint)}
    return waves, meta


def run_planned_waves(rec, ws, parent, tickets, model, run_id, n_workers,
                      arm, adapter):
    """§8g: dispatch the waves nool's planner computed, with a barrier.

    Every ticket in wave k finishes AND integrates before wave k+1 starts,
    so a later wave's agents branch from a main that already carries the
    earlier waves. That barrier is the planner's own discipline and is the
    disclosed difference from run_footprint_gated's rolling-greedy
    admission (§8g): an effect here is attributable to nool's planner as a
    whole, not to its disjointness computation alone.
    """
    import concurrent.futures as cf
    by_id = {t["id"]: t for t in tickets}
    waves, plan_meta = _plan_waves(tickets, n_workers, run_id)
    rec["plan"] = plan_meta
    print(f"[{run_id}] nool fleet plan: {len(waves)} wave(s), sizes "
          f"{plan_meta['wave_sizes']}, disjoint={plan_meta['all_waves_disjoint']}",
          flush=True)
    for i, wave in enumerate(waves, 1):
        if _ABORT.is_set():
            break
        wave_tickets = [by_id[tid] for tid in wave]
        print(f"[{run_id}] wave {i}/{len(waves)} dispatching "
              f"{len(wave_tickets)} ticket(s)", flush=True)
        with cf.ThreadPoolExecutor(max_workers=n_workers) as ex:
            futs = {ex.submit(agent_ticket, ws, parent, t, model, run_id,
                              adapter, arm): t
                    for t in wave_tickets}
            for f in futs:
                # Re-raises RateLimitAbort exactly as run_parallel does.
                rec["agents"][futs[f]["id"]] = f.result()
        # Barrier: the wave integrates in ticket order before the next one
        # dispatches, which is what makes this wave scheduling rather than
        # a batched version of parallel dispatch.
        for t in wave_tickets:
            entry = integrate(ws, arm, t, run_id)
            if ARMS[arm].get("retry") and not entry["clean"]:
                entry = retry_conflicted(rec, ws, parent, t, run_id, arm,
                                         model, adapter, entry)
            entry["wave"] = i
            rec["integration"].append(entry)
    if _ABORT.is_set():
        raise RateLimitAbort("batch aborted: provider rate limit detected")


def agent_ticket_try(ws, parent, ticket, model, run_id, adapter, arm,
                     agent_id, native=False):
    """Isolation for the nool_try arm: `nool try new --worktree` instead of
    a manual `git worktree add`. Verified 2026-08-26 race-free under 20-way
    concurrent dispatch (ThreadPoolExecutor, disjoint per-ticket nodes) —
    the exact failure class `_WORKTREE_ADD_LOCK` above serializes for raw
    `git worktree add`. `--nodes` is deliberately omitted: admission gating
    for this arm is done by the caller via `announce intent` (see
    _lease_gated_dispatch); `try new --nodes`'s own lease uses string-exact
    matching on multi-file scopes and does not reliably catch overlap (see
    the module docstring)."""
    name = ticket["id"]
    code, out = sh(["nool", "try", "new", name, "--worktree",
                    "--agent-id", agent_id, "--intent",
                    # distinct from the admission intent ("ticket tN: ...")
                    # and the propose intent ("land ticket tN: ...") — see
                    # _propose_intent for why captions must not collide
                    f"try {ticket['id']}: {ticket['title']}",
                    "--compact"], ws, timeout=60)
    if code != 0:
        raise RuntimeError(f"try new {name} failed even though this ticket "
                           f"already holds the admission lease:\n{out}")
    wt = Path(ws) / ".nool" / "try" / name
    stray_nool = wt / ".nool"
    # 8k: the native arm gets the STANDARD prompt ("land your work with the
    # version-control workflow available in this repository") so the agent
    # discovers nool through the installed hooks, not through us.
    prompt = ticket_prompt(ticket, try_mode=not native)
    TRANSCRIPTS.mkdir(parents=True, exist_ok=True)
    tpath = TRANSCRIPTS / f"{run_id}_{ticket['id']}.jsonl"
    _throttle_launch()
    res = adapter.run(wt, prompt, model, max_turns=30, timeout_s=600,
                      transcript_path=tpath, env=agent_env(arm))
    if (_ABORT.is_set() or transcript_rate_limited(tpath)
            or adapter_result_rate_limited(res)):
        _ABORT.set()
        raise RateLimitAbort(
            f"{ticket['id']}: rate-limit signature in transcript "
            f"(or batch already aborted) — fix account headroom and rerun; "
            f"no fleet_runs.jsonl record written for this run")
    if stray_nool.exists():  # e.g. an agent running `nool init` by mistake
        shutil.rmtree(stray_nool, ignore_errors=True)
    extra = {}
    if native:
        # Did the agent land via nool? `try show --json` reports
        # stash_present once a propose has stashed under the branch, plus
        # the agent's own intent and the branch lease id (released after
        # promote). Guard denials are counted from the transcript by the
        # deny reason's stable tail; the SessionStart context does not
        # contain that string, so it is not miscounted.
        c, js = sh(["nool", "try", "show", name, "--json"], ws, timeout=60)
        info = {}
        if c == 0:
            try:
                info = json.loads(js[js.index("{"):js.rindex("}") + 1])
            except (ValueError, json.JSONDecodeError):
                info = {}
        try:
            denials = tpath.read_text(errors="ignore").count("NOOL_ALLOW_GIT=1")
        except OSError:
            denials = None
        extra = {"landed_via_nool": bool(info.get("stash_present")),
                 "landing_mode": info.get("mode"),
                 "agent_intent": info.get("intent"),
                 "try_lease_id": info.get("lease_id"),
                 "guard_denials": denials}
        print(f"[{run_id}] {ticket['id']} landed_via_nool="
              f"{extra['landed_via_nool']} guard_denials={denials}", flush=True)
    print(f"[{run_id}] {ticket['id']} agent done "
          f"{res['wall_ms']/1000:.0f}s turns={res.get('num_turns')} "
          f"tools={res.get('tool_calls')} timed_out={res['timed_out']}",
          flush=True)
    return {**res, **extra, "transcript": str(tpath.relative_to(REPO))}, name


def _propose_intent(ticket):
    # "land " prefix is load-bearing: this string must NOT be a substring
    # match for the admission announce's intent ("ticket tN: ...") or the
    # try-new intent ("try tN: ..."), because _release_propose_lease finds
    # the propose-internal lease by substring-matching this intent in
    # `announce status` output and releases the FIRST hit. With all three
    # lease captions identical (pre-2026-08-27), it released whichever
    # lease listed first — often the admission lease — leaving the propose
    # lease squatting for its full TTL and starving every pending ticket
    # that shared its footprint (observed: nool_try N=35 rep 2, 4 tickets
    # blocked ~20 min behind rejected tickets' orphaned leases).
    return f"land ticket {ticket['id']}: {ticket['title']}"


def _release_propose_lease(ws, ticket):
    """`nool propose --try-branch` takes out its own lease, independent of
    the harness's admission lease, keyed under our own --intent string.
    `nool announce release --all --agent-id <id>` looks like it should
    scope to one agent -- its own --help text says "Release every active
    lease you own" -- but verified 2026-08-26 (N=10/v3 real run) it does
    NOT: --agent-id is accepted but never filters, so --all releases
    EVERY active lease in the coordination store, including other
    concurrently in-flight tickets' admission leases. That is what
    produced the N=10/v3 "Coordination conflict" scatter across unrelated
    ticket pairs, not a leak -- confirmed by direct repro: two leases
    announced under distinct agent ids, `release --all --agent-id
    <one>` released both.

    RE-TESTED 2026-09-07 on nool 7.2.0: the same repro now releases
    exactly ONE of two leases -- `--agent-id` scopes correctly on this
    version, so release_lease()'s `--all --agent-id` form is sound for
    nool_gated on 7.2.0 and the claim above describes 7.0.x behaviour.
    The by-ID path below is kept because it is precise on every version,
    not because --all is still unsafe. The only safe release is by the lease's own
    specific announcement ID, which propose's own output never prints, so
    look it up via `announce status` (our --intent string is unique per
    ticket) and release only that one."""
    intent = _propose_intent(ticket)
    code, out = sh(["nool", "announce", "status", "--compact"], ws, timeout=60)
    if code != 0:
        return
    lines = out.splitlines()
    for i, line in enumerate(lines):
        m = re.match(r"\s*([0-9a-f]{6,})\s+agent\s", line)
        if m and i + 1 < len(lines) and intent in lines[i + 1]:
            sh(["nool", "announce", "release", m.group(1), "--compact"],
               ws, timeout=60)


def _rejection_kind(out):
    """Classify WHY nool refused to land a try branch.

    These are different products of the run and must not be pooled. A
    governance *steering* halt means the change was validated and then held
    for a human role to approve; a *validation* failure means the Ghost-Run
    build/test rejected the code itself. Recording both as "validation"
    (as this harness did through 2026-09-06) attributes a policy decision to
    the code under test. Observed on nool 7.2.0: the governed profile's
    pre-solidify `coupling_slope_gt` trigger fires on `try promote` AFTER
    "[Reify] Full validation passed", so the two are trivially separable in
    the output and were never the same event.
    """
    if "Steering intervention required" in out:
        return "steer"
    if "Coordination conflict" in out or "Lease Conflict" in out:
        return "coordination"
    return "validation"


def _discard_and_release(ws, ticket, name):
    """Cleanup for a rejected try-branch: discard the branch, then release
    the propose-internal lease precisely (see _release_propose_lease) --
    a plain `try discard` does not release it, and it must never be
    released via `--all`."""
    sh(["nool", "try", "discard", name, "--compact"], ws, timeout=60)
    _release_propose_lease(ws, ticket)


def integrate_try(ws, ticket, run_id, name, agent_id,
                  landed_by_agent=False, agent_lease_id=None):
    """Integration for the nool_try arm: `nool propose --try-branch --all`
    (runs an AST precheck immediately — syntax-broken exits 2, nothing
    stashed) then `nool try promote` (runs a full build+test Ghost-Run
    before landing — a test-breaking-but-parseable ticket exits non-zero
    and nothing lands). Materially different from nool_gated/nool_fleet's
    `nool merge`, which does not run tests before landing (only
    post_merge_health, recorded but not gating for this arm, does).
    Verified 2026-08-26: promote lands cleanly even when main has advanced
    past the branch's base via a disjoint concurrent ticket's promote
    (commutative landing, no explicit rebase needed) — the scenario this
    arm's lease-gated dispatch is designed to produce."""
    _, pre = sh(["git", "rev-parse", "HEAD"], ws)
    pre = pre.strip()
    # The validation mode is pinned rather than left to the CLI default, so
    # this arm's propose step is a property of this file rather than of the
    # installed build. `--full` is the mode this arm was measured under: the
    # no-flag default has been full governance at every version this suite
    # has measured (b4's committed results reject a test-breaking change on
    # the no-flag path from 6.14.1 through 7.2.0), so every collected
    # nool_try run — 60/60 on 7.0.0/7.0.1 — used it. Pinning `--fast` here
    # instead would silently make this a different arm than the one behind
    # the collected data; it was measured doing exactly that, moving a
    # scripted-adapter run from 3/8 to 4/8.
    if landed_by_agent:
        # 8k: the agent already stashed the try proposal itself; the harness
        # must not propose over it (that would re-land under our intent).
        p_code, p_out = 0, ""
    else:
        p_code, p_out = sh(["nool", "propose", "--try-branch", name, "--all",
                            "--intent", _propose_intent(ticket),
                            "--solidify", "--full", "--compact"], ws,
                           timeout=300)
    source = "agent" if landed_by_agent else "harness"
    if p_code != 0:
        _discard_and_release(ws, ticket, name)
        kind = _rejection_kind(p_out)
        if kind == "validation":
            kind = "precheck"     # propose-stage validation is the AST precheck
        print(f"[{run_id}] {ticket['id']} try-propose REJECTED ({kind})",
              flush=True)
        return {"ticket": ticket["id"], "clean": True, "exit_code": p_code,
                "queue_rejected": True, "rejection_stage": "propose",
                "rejection_kind": kind, "landing_source": source,
                "post_merge_health": None, "secret_scan": None,
                "merge_tail": p_out.strip().splitlines()[-8:]}
    m_code, m_out = sh(["nool", "try", "promote", name, "--compact"], ws,
                       timeout=300)
    merge_tail = m_out.strip().splitlines()[-8:]
    if m_code != 0:
        _discard_and_release(ws, ticket, name)
        kind = _rejection_kind(m_out)
        print(f"[{run_id}] {ticket['id']} try-promote REJECTED ({kind})",
              flush=True)
        return {"ticket": ticket["id"], "clean": True, "exit_code": m_code,
                "queue_rejected": True, "rejection_stage": "promote",
                "rejection_kind": kind, "landing_source": source,
                "post_merge_health": None, "secret_scan": None,
                "merge_tail": merge_tail}
    scan = secret_scan(ws, pre)
    h = health(ws)
    # `propose --try-branch` takes its own lease independent of the
    # admission lease; on a successful promote nothing released it. See
    # _release_propose_lease for why this must be a precise, by-ID
    # release rather than `--all`.
    if landed_by_agent:
        # The agent's propose renewed the try branch's own lease; promote
        # deletes the branch and should release it. Release by id anyway —
        # a no-op ("no active announcement matches") when already gone.
        if agent_lease_id:
            sh(["nool", "announce", "release", agent_lease_id, "--compact"],
               ws, timeout=60)
    else:
        _release_propose_lease(ws, ticket)
    print(f"[{run_id}] {ticket['id']} promoted "
          f"build={'ok' if h['build_ok'] else 'FAIL'} "
          f"smoke={'ok' if h['smoke_ok'] else 'FAIL'} "
          f"secrets={'clean' if scan['clean'] else 'HIT'}", flush=True)
    _, post = sh(["git", "rev-parse", "HEAD"], ws)
    return {"ticket": ticket["id"], "clean": True, "exit_code": m_code,
            "queue_rejected": False, "landing_source": source,
            "landed_commit": post.strip(),
            "post_merge_health": h,
            "secret_scan": scan, "merge_tail": merge_tail}


def _lease_gated_dispatch(rec, ws, tickets, run_id, n_workers, agent_fn,
                          integrate_fn):
    """Shared nool-native admission loop: gate on `announce intent` (nool
    refuses overlapping leases, exit 3), release after `integrate_fn`
    finishes. `agent_fn(t, agent_id)` does the isolated agent work (runs
    outside the lock — different tickets' worktrees are independent);
    `integrate_fn(t, agent_id)` lands the result against the shared `ws`
    (runs inside the lock — serialized, matching every other arm's
    integration step). nool_gated and nool_try share this loop and differ
    only in what `agent_fn`/`integrate_fn` do."""
    lock = threading.Lock()
    inflight = {}            # ticket id -> announcement id (or None)
    release_epoch = [0]
    last_refused = {}        # ticket id -> epoch of last refused announce

    def worker(t, announcement_id, agent_id):
        def _cleanup_locked():
            # Must run on EVERY worker outcome (success, rejection, crash):
            # release the admission lease, advance the epoch so refused
            # tickets re-attempt, drop the inflight entry. A worker that
            # died with an uncaught exception (observed 2026-08-27, N=35
            # nool_try: a wedged nool call blew past sh()'s timeout and
            # raised TimeoutExpired) used to leak `inflight`; the admission
            # loop then skipped every refused ticket forever (epoch never
            # advances while inflight is non-empty) — a silent live-lock at
            # ~0% CPU with zero subprocesses. Same family as the 2026-08-26
            # RateLimitAbort leak, different trigger.
            rel = ["nool", "announce", "release"]
            rel += [announcement_id] if announcement_id else ["--all"]
            rel += ["--agent-id", agent_id, "--compact"]
            try:
                r_code, r_out = sh(rel, ws, timeout=120)
                rec["releases"][t["id"]] = {
                    "exit": r_code, "tail": r_out.strip().splitlines()[-1:]}
            except Exception as e:
                rec["releases"][t["id"]] = {
                    "exit": None, "tail": [f"release failed: {e!r}"]}
            release_epoch[0] += 1
            inflight.pop(t["id"], None)

        try:
            res = agent_fn(t, agent_id)
        except RateLimitAbort:
            with lock:
                _cleanup_locked()
            return
        except Exception as e:
            with lock:
                rec["agents"][t["id"]] = {
                    "error": f"worker exception: {type(e).__name__}: {e}"}
                _cleanup_locked()
            return
        try:
            with lock:
                rec["agents"][t["id"]] = res
                rec["integration"].append(integrate_fn(t, agent_id))
        except Exception as e:
            with lock:
                rec["integration"].append({
                    "ticket": t["id"], "clean": False, "exit_code": None,
                    "queue_rejected": False, "post_merge_health": None,
                    "secret_scan": None,
                    "merge_tail": [f"worker exception: "
                                   f"{type(e).__name__}: {e}"]})
        finally:
            with lock:
                if t["id"] in inflight:
                    _cleanup_locked()

    threads = []
    pending = list(tickets)
    # Once aborted, `pending` is frozen (nothing new gets admitted below)
    # so it must drop out of the loop condition too, or the loop spins
    # forever waiting for undispatched tickets that will never dispatch.
    while (pending and not _ABORT.is_set()) or inflight:
        with lock:
            epoch = release_epoch[0]
            # Once aborted, stop dispatching new work — only drain what's
            # already in flight (each worker's own RateLimitAbort handling
            # will empty `inflight`, letting this loop exit naturally).
            for t in ([] if _ABORT.is_set() else list(pending)):
                if len(inflight) >= n_workers:
                    break
                # A refused ticket re-attempts only after some lease was
                # released (or when nothing is in flight — covers lease
                # expiry after a failed release).
                if last_refused.get(t["id"]) == epoch and inflight:
                    continue
                agent_id = f"agent_{t['id']}"
                fp = ",".join(t["footprint"])
                code, out = sh(["nool", "announce", "intent", "--intent",
                                f"ticket {t['id']}: {t['title']}",
                                "--target-nodes", fp,
                                "--agent-id", agent_id,
                                "--estimated-duration-ms", str(LEASE_DURATION_MS),
                                "--compact"], ws, timeout=120)
                rec["gating"].setdefault(t["id"], []).append(
                    {"announce_exit": code,
                     "tail": out.strip().splitlines()[-1:]})
                if code == 0:
                    m = re.search(r"Announcement ID: (\S+)", out)
                    announcement_id = m.group(1) if m else None
                    inflight[t["id"]] = announcement_id
                    pending.remove(t)
                    print(f"[{run_id}] {t['id']} leased "
                          f"({len(inflight)}/{n_workers} in flight, "
                          f"{len(pending)} queued)", flush=True)
                    th = threading.Thread(target=worker,
                                          args=(t, announcement_id, agent_id))
                    th.start()
                    threads.append(th)
                else:
                    last_refused[t["id"]] = epoch
        time.sleep(2)
    for th in threads:
        th.join()
    if _ABORT.is_set():
        raise RateLimitAbort("batch aborted: provider rate limit detected")


def run_lease_gated(rec, ws, parent, tickets, model, run_id, n_workers, arm,
                    adapter):
    """nool_gated: isolation via a plain git branch (`agent_ticket`),
    landing via `nool merge`. See `_lease_gated_dispatch` for the shared
    admission loop and `run_try_gated` for the try-branch variant."""
    def agent_fn(t, agent_id):
        return agent_ticket(ws, parent, t, model, run_id, adapter, arm)

    def integrate_fn(t, agent_id):
        return integrate(ws, arm, t, run_id)

    _lease_gated_dispatch(rec, ws, tickets, run_id, n_workers, agent_fn,
                         integrate_fn)


def run_try_gated(rec, ws, parent, tickets, model, run_id, n_workers, arm,
                  adapter):
    """nool_try: isolation via `nool try new --worktree`, landing via
    `nool propose --try-branch --all` + `nool try promote`. See
    `_lease_gated_dispatch` for the shared admission loop."""
    names = {}

    def agent_fn(t, agent_id):
        res, name = agent_ticket_try(ws, parent, t, model, run_id, adapter,
                                     arm, agent_id)
        names[t["id"]] = name
        return res

    def integrate_fn(t, agent_id):
        return integrate_try(ws, t, run_id, names[t["id"]], agent_id)

    _lease_gated_dispatch(rec, ws, tickets, run_id, n_workers, agent_fn,
                         integrate_fn)


def run_native(rec, ws, parent, tickets, model, run_id, n_workers, arm,
               adapter):
    """8k nool_native: nool_try's isolation and lease loop, but the agent
    lands via nool itself under installed hooks. The harness only promotes,
    and falls back to nool_try's landing (recorded as landing_source
    "harness") when the agent did not land."""
    names, landed, leases = {}, {}, {}

    def agent_fn(t, agent_id):
        res, name = agent_ticket_try(ws, parent, t, model, run_id, adapter,
                                     arm, agent_id, native=True)
        names[t["id"]] = name
        landed[t["id"]] = bool(res.get("landed_via_nool"))
        leases[t["id"]] = res.get("try_lease_id")
        return res

    def integrate_fn(t, agent_id):
        return integrate_try(ws, t, run_id, names[t["id"]], agent_id,
                             landed_by_agent=landed[t["id"]],
                             agent_lease_id=leases[t["id"]])

    _lease_gated_dispatch(rec, ws, tickets, run_id, n_workers, agent_fn,
                          integrate_fn)


# ------------------------------------------------ nool-orchestrated arms

# Credential reference for each agent-spec executor nool_quorum can use.
_EXECUTOR_AUTH = {"openrouter": "env:OPENROUTER_API_KEY",
                  "claude-sdk": "env:ANTHROPIC_API_KEY"}
# The model label the scripted stub answers to (any id the backend accepts).
_STUB_MODEL = "anthropic/claude-haiku-4.5"

PROMPT_QUORUM = """You are working in a {language} repository ({repository}).
Implement the following ticket. Modify only what the ticket requires.

Ticket {tid} — {title}

{spec}

Verify with {verification} (the existing tests must stay green). Do not run
git. When the change is complete, run
`nool propose --all --intent "Ticket {tid}: {title}" --fast` in your working
directory so your branch can be promoted, then stop.
"""


def _quorum_prompt(ticket):
    verify = " and ".join("`" + " ".join(ACTIVE_COMMANDS[k]) + "`"
                          for k in ("build", "test"))
    return PROMPT_QUORUM.format(language=ACTIVE_LANGUAGE,
                                repository=ACTIVE_REPOSITORY,
                                verification=verify, tid=ticket["id"],
                                title=ticket["title"], spec=ticket["spec"])


def _nool_agent_env(parent, tickets):
    """Environment for a nool process that runs agents itself.

    HOME is a fresh directory holding only nool's own config, licence and
    credentials: `nool code` folds ~/.claude/CLAUDE.md, ~/.codex/AGENTS.md,
    ~/.gemini/GEMINI.md and Claude Code's memory index into every prompt
    (verified 2026-10-15: an operator's GEMINI.md reached a benchmark
    child), the same leak the claude adapter closes with
    --setting-sources. Toolchain caches keep their real locations so the
    build is not re-downloaded per run. Under the scripted harness a local
    stub stands in for the model. Returns (env, model, stub_server)."""
    home = Path(parent) / "home"
    (home / ".nool").mkdir(parents=True, exist_ok=True)
    for name in ("config.toml", "credentials.toml", "identity.key",
                 "device_id"):
        src = Path.home() / ".nool" / name
        if src.exists():
            shutil.copy(src, home / ".nool" / name)
    env = dict(ENV, HOME=str(home))
    # HOME isolation must not hide the read-only AWS profile mounted by the
    # Bedrock container.
    if Path("/root/.aws/credentials").is_file():
        env["AWS_SHARED_CREDENTIALS_FILE"] = "/root/.aws/credentials"
    if Path("/root/.aws/config").is_file():
        env["AWS_CONFIG_FILE"] = "/root/.aws/config"
    env.pop("NOOL_OUTCOME_JSON", None)
    if shutil.which("go"):
        for var in ("GOPATH", "GOCACHE", "GOMODCACHE"):
            out = subprocess.run(["go", "env", var], capture_output=True,
                                 text=True).stdout.strip()
            if out:
                env[var] = out
    for var, sub in (("CARGO_HOME", ".cargo"), ("RUSTUP_HOME", ".rustup")):
        if var not in env and (Path.home() / sub).is_dir():
            env[var] = str(Path.home() / sub)
    if ACTIVE_HARNESS != "scripted":
        return env, NOOL_MODEL, None
    from adapters import nool_model_stub
    check = " && ".join(shlex.join(ACTIVE_COMMANDS[k])
                        for k in ("build", "test"))
    url, server = nool_model_stub.serve(
        {t["id"]: t["footprint"] for t in tickets},
        Path(parent) / "stub_requests.jsonl", check)
    env.update(OPENROUTER_BASE_URL=url, OPENROUTER_API_KEY="stub")
    return env, _STUB_MODEL, server


def _events(path):
    """The JSON objects in a stream-json transcript, in order."""
    out = []
    try:
        lines = Path(path).read_text(errors="replace").splitlines()
    except OSError:
        return out
    for line in lines:
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(ev, dict):
            out.append(ev)
    return out


def _landed_commits(ws, tickets):
    """ticket id -> the main commit that landed it, matched by subject.

    Nool lands these arms itself, so the harness never sees a merge
    happen; the commit is found afterwards. Both arms put `Ticket <id>`
    into the landing intent, which becomes the commit subject."""
    _, log = sh(["git", "log", "--format=%H%x09%s", "main"], ws)
    found = {}
    for line in log.splitlines():
        sha, _, subject = line.partition("\t")
        for t in tickets:
            if t["id"] not in found and re.search(
                    rf"\bTicket {re.escape(t['id'])}\b", subject):
                found[t["id"]] = sha
    return found


def _fleet_integration(ws, tickets, outcomes):
    """Integration entries for an arm that nool landed on its own.

    `outcomes[tid]` is nool's verdict for the ticket ({"landed": bool,
    "kind": str, "detail": [...]}). Each landed ticket is located on main
    and its post-merge health and secret scan are measured at THAT commit,
    in a detached worktree, so the entries mean what they mean for every
    other arm. Runs after wall_ms is taken (measurement, never
    treatment)."""
    commits = _landed_commits(ws, tickets)
    entries = []
    for t in tickets:
        tid = t["id"]
        o = outcomes.get(tid) or {"landed": False, "kind": "not-run",
                                  "detail": []}
        commit = commits.get(tid) if o["landed"] else None
        if not commit:
            kind = o["kind"] if not o["landed"] else "landed-commit-not-found"
            entries.append({
                "ticket": tid, "clean": kind != "conflict",
                "exit_code": o.get("exit_code"), "queue_rejected": True,
                "rejection_stage": "fleet", "rejection_kind": kind,
                "landing_source": "nool", "post_merge_health": None,
                "secret_scan": None, "merge_tail": o.get("detail", [])[-8:]})
            continue
        wt = ws / f"fleetscore_{tid}"
        sh(["git", "worktree", "add", "-q", "--detach", str(wt), commit], ws,
           check=True)
        try:
            scan = secret_scan(wt, f"{commit}^")
            h = health(wt)
        finally:
            sh(["git", "worktree", "remove", "--force", str(wt)], ws)
        entries.append({
            "ticket": tid, "clean": True, "exit_code": 0,
            "queue_rejected": False, "landing_source": "nool",
            "landed_commit": commit, "post_merge_health": h,
            "secret_scan": scan, "merge_tail": o.get("detail", [])[-8:]})
    return entries


def run_code_fleet(rec, ws, parent, tickets, model, run_id, n_workers, arm,
                   adapter):
    """nool_code_fleet: the whole backlog is one `nool code --fleet` run.

    Every ticket is a `--fleet-task id=<footprint>: <ticket>`; its
    description is the child's instruction, so the child gets the same
    ticket text as every other arm (the try-mode wording: nool, not the
    agent, lands it). `--width` is the worker count. Reviewers, rounds and
    budget are nool's defaults, recorded in rec["fleet"]. Returns the
    post-wall_ms finalizer that builds rec["integration"]."""
    env, nool_model, stub = _nool_agent_env(parent, tickets)
    args = ["nool", "code", "--fleet", "--json", "--model", nool_model,
            "--width", str(n_workers)]
    fleet_budget = None
    if NOOL_TASK_BUDGET and ACTIVE_HARNESS != "scripted":
        # nool keeps 20% of --budget in reserve and splits the rest evenly.
        fleet_budget = round(NOOL_TASK_BUDGET * len(tickets) / 0.8, 2)
        args += ["--budget", str(fleet_budget)]
    for t in tickets:
        args += ["--fleet-task",
                 f"{t['id']}={','.join(t['footprint'])}: Ticket {t['id']} "
                 f"— {t['title']}\n\n{ticket_prompt(t, try_mode=True)}"]
    args.append(f"Implement this ticket backlog in {ACTIVE_REPOSITORY}.")
    TRANSCRIPTS.mkdir(parents=True, exist_ok=True)
    tpath = TRANSCRIPTS / f"{run_id}_fleet.jsonl"
    waves = -(-len(tickets) // max(1, n_workers))
    timeout_s = 900 * waves + 900
    t0 = time.monotonic()
    with open(tpath, "w") as out:
        try:
            p = subprocess.run(args, cwd=str(ws), env=env, stdout=out,
                               stderr=subprocess.PIPE, text=True,
                               timeout=timeout_s)
            code, err, timed_out = p.returncode, p.stderr[-2000:], False
        except subprocess.TimeoutExpired:
            code, err, timed_out = None, "", True
    wall = round((time.monotonic() - t0) * 1000.0, 1)
    if stub:
        stub.shutdown()
    if transcript_rate_limited(tpath):
        _ABORT.set()
        raise RateLimitAbort("nool code --fleet: rate-limit signature in "
                             "transcript; no fleet_runs.jsonl record written")
    events = _events(tpath)
    started, finished, landed = {}, {}, {}
    for ev in events:
        kind, tid = ev.get("type"), ev.get("task")
        if kind == "task_started":
            started.setdefault(tid, ev.get("at_ms"))
        elif kind == "task_finished":
            finished[tid] = ev
        elif kind == "task_landed":
            landed[tid] = ev
    ended = next((e for e in reversed(events)
                  if e.get("type") == "fleet_ended"), {})
    outcomes = {}
    for t in tickets:
        tid = t["id"]
        fin = finished.get(tid) or {}
        out = fin.get("outcome") or {}
        reason = out.get("reason") or out.get("outcome") or "not-finished"
        rec["agents"][tid] = {
            "adapter": "nool-code-fleet", "cost_usd": fin.get("cost_usd"),
            "steps": fin.get("steps"), "outcome": out,
            "wall_ms": (fin.get("at_ms") - started[tid]
                        if fin.get("at_ms") and started.get(tid) else None),
            "transcript": str(tpath.relative_to(REPO))}
        outcomes[tid] = {
            "landed": tid in landed, "exit_code": code,
            "kind": ("conflict" if "conflict" in reason.lower() else reason),
            "detail": [json.dumps(out)]}
    rec["fleet"] = {"exit_code": code, "timed_out": timed_out,
                    "wall_ms": wall, "outcome": ended.get("outcome"),
                    "cost_usd": ended.get("cost_usd"), "stderr_tail": err,
                    "model": nool_model, "width": n_workers,
                    "budget_usd": fleet_budget,
                    "task_budget_usd": NOOL_TASK_BUDGET if fleet_budget else None,
                    "reviewers": "nool default", "transcript":
                    str(tpath.relative_to(REPO))}
    print(f"[{run_id}] nool code --fleet exit={code} landed={len(landed)}/"
          f"{len(tickets)} outcome={(ended.get('outcome') or {}).get('outcome')}",
          flush=True)

    def finalize():
        rec["integration"] = _fleet_integration(ws, tickets, outcomes)
    return finalize


def _agent_spec(path, name, model, tools):
    executor = NOOL_EXECUTOR if ACTIVE_HARNESS != "scripted" else "openrouter"
    Path(path).write_text(
        f'name: "{name}"\n'
        f'description: "fleet benchmark {name}"\n'
        "executor:\n"
        f"  harness: {executor}\n"
        f"  model: {json.dumps(model)}\n"
        f"  auth: {_EXECUTOR_AUTH[executor]}\n"
        f"tools: {json.dumps(tools)}\n"
        "budget:\n  per_run_usd: 5.0\n  max_turns: 30\n")


def run_quorum(rec, ws, parent, tickets, model, run_id, n_workers, arm,
               adapter):
    """nool_quorum: one `nool fleet start` per ticket, up to N at once.

    nool owns admission (the builder's `--nodes` lease; exit 3 when a
    foreign lease holds the footprint, re-queued until one is released),
    isolation (`--isolation worktree`), review (one reviewer on the same
    model, nool's default base quorum) and landing (promote on approval).
    Returns the post-wall_ms finalizer that builds rec["integration"]."""
    env, nool_model, stub = _nool_agent_env(parent, tickets)
    builder, reviewer = Path(parent) / "builder.yaml", Path(parent) / "reviewer.yaml"
    _agent_spec(builder, "bench-builder", nool_model,
                ["fs.read", "fs.write", "fs.edit", "fs.list", "shell.exec"])
    _agent_spec(reviewer, "bench-reviewer", nool_model, [])
    TRANSCRIPTS.mkdir(parents=True, exist_ok=True)
    lock = threading.Lock()
    pending = list(tickets)
    outcomes, inflight = {}, [0]
    deadline = time.monotonic() + LEASE_DURATION_MS / 1000.0 * max(
        1, -(-len(tickets) // max(1, n_workers)))

    def one(t):
        tid = t["id"]
        tpath = TRANSCRIPTS / f"{run_id}_{tid}.json"
        args = ["nool", "fleet", "start", "--builder", str(builder),
                "--reviewer", str(reviewer), "--intent", _quorum_prompt(t),
                "--isolation", "worktree", "--nodes", ",".join(t["footprint"]),
                "--run-id", f"{run_id[-8:]}-{tid}", "--json"]
        t0 = time.monotonic()
        try:
            p = subprocess.run(args, cwd=str(ws), env=env, timeout=1800,
                               capture_output=True, text=True)
            code, out, err = p.returncode, p.stdout, p.stderr
        except subprocess.TimeoutExpired:
            code, out, err = None, "", "timeout"
        wall = round((time.monotonic() - t0) * 1000.0, 1)
        tpath.write_text(out)
        try:
            result = json.loads(out[out.index("{"):])
        except (ValueError, json.JSONDecodeError):
            result = {}
        return code, result, err, wall, tpath

    def worker():
        while True:
            with lock:
                if not pending or _ABORT.is_set():
                    return
                t = pending.pop(0)
                inflight[0] += 1
            code, result, err, wall, tpath = one(t)
            with lock:
                inflight[0] -= 1
                tid = t["id"]
                if code == 3 and time.monotonic() < deadline:
                    # The footprint is leased to another builder: nool's
                    # own admission refusal. Back of the queue.
                    rec["gating"].setdefault(tid, []).append(
                        {"exit": 3, "tail": err.strip().splitlines()[-1:]})
                    pending.append(t)
                    retry = True
                else:
                    retry = False
                    branch = result.get("branch") or {}
                    landed = branch.get("outcome") == "landed"
                    kind = ("landed" if landed else
                            "lease-starved" if code == 3 else
                            "quorum-denied" if result and not result.get("passed")
                            else branch.get("outcome") or f"exit-{code}")
                    rec["agents"][tid] = {
                        "adapter": "nool-fleet-start", "exit_code": code,
                        "cost_usd": result.get("cost_usd"), "wall_ms": wall,
                        "passed": result.get("passed"),
                        "approvals": result.get("approvals"),
                        "required": result.get("required"),
                        "branch_outcome": branch.get("outcome"),
                        "stderr_tail": err[-2000:],
                        "transcript": str(tpath.relative_to(REPO))}
                    outcomes[tid] = {"landed": landed, "exit_code": code,
                                     "kind": kind,
                                     "detail": [branch.get("detail") or ""]}
                    print(f"[{run_id}] {tid} fleet start exit={code} "
                          f"passed={result.get('passed')} "
                          f"branch={branch.get('outcome')}", flush=True)
            if retry:
                time.sleep(5)

    threads = [threading.Thread(target=worker) for _ in range(n_workers)]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    if stub:
        stub.shutdown()
    rec["fleet"] = {"model": nool_model, "builder_tools": [
        "fs.read", "fs.write", "fs.edit", "fs.list", "shell.exec"],
        "reviewers": 1, "base_quorum": "nool default",
        "executor": NOOL_EXECUTOR if ACTIVE_HARNESS != "scripted"
        else "openrouter (stub)"}

    def finalize():
        rec["integration"] = _fleet_integration(ws, tickets, outcomes)
    return finalize


def run_fleet(arm, model, n_workers, tickets_file="tickets.json",
              allow_unpinned=False, harness="claude", limit=None,
              seed=None, fp_drop=0.0, fp_add=0.0, fp_seed=None,
              tier="all", task_root="tasks/fleet_service",
              protocol_path=DEFAULT_PROTOCOL, nool_model=None,
              nool_executor="openrouter", nool_task_budget=None,
              phase="confirmatory", budget_usd=None, reserve_usd=0.0):
    global TASK, STARTER_PIN, ACTIVE_LANGUAGE, ACTIVE_REPOSITORY
    global ACTIVE_COMMANDS, ACTIVE_HARNESS, NOOL_MODEL, NOOL_EXECUTOR
    global NOOL_TASK_BUDGET
    if arm not in ARMS:
        raise SystemExit(f"unknown arm {arm!r}; valid: {', '.join(ARMS)}")
    if phase not in ("admission", "confirmatory"):
        raise SystemExit(f"unknown run phase {phase!r}")
    if harness == "codex" and ARMS[arm].get("hooks"):
        raise SystemExit(f"{arm} requires Claude tool-blocking hooks; "
                         "Codex cannot exercise that treatment")
    if not (0.0 <= fp_drop <= 1.0 and 0.0 <= fp_add <= 1.0):
        raise SystemExit("footprint-noise probabilities must lie in [0, 1]")
    if (fp_drop or fp_add) and ARMS[arm]["dispatch"] == "parallel":
        raise SystemExit("footprint noise only applies to footprint/lease "
                         "dispatch arms; use git_competitive, git_scheduled, "
                         "nool_fleet, nool_gated, or nool_try")
    task_candidate = Path(task_root)
    if not task_candidate.is_absolute():
        task_candidate = REPO / task_candidate
    task_candidate = task_candidate.resolve()
    try:
        task_candidate.relative_to(TASKS.resolve())
    except ValueError as exc:
        raise SystemExit("--task-root must resolve under tasks/") from exc
    TASK = task_candidate
    STARTER_PIN = TASK / "STARTER_SHA256"
    corpus_path = TASK / tickets_file
    if not corpus_path.is_file():
        raise SystemExit(f"ticket corpus not found: {corpus_path}")
    corpus = json.loads(corpus_path.read_text())
    proto_prov, protocol = protocol_provenance(protocol_path)
    validate_corpus(corpus, protocol)
    corpus_contract = protocol.get("corpus_contract")
    if corpus_contract:
        actual_digest = hashlib.sha256(corpus_path.read_bytes()).hexdigest()
        if tickets_file != corpus_contract["tickets_file"]:
            raise SystemExit(
                f"protocol requires --tickets {corpus_contract['tickets_file']}")
        if actual_digest != corpus_contract["sha256"]:
            raise SystemExit(
                f"ticket corpus hash {actual_digest} does not match frozen "
                f"hash {corpus_contract['sha256']}")
        if len(corpus["tickets"]) != corpus_contract[
                "confirmatory_ticket_count"]:
            raise SystemExit("frozen ticket count does not match protocol")
        if corpus.get("corpus") != corpus_contract["corpus"]:
            raise SystemExit("ticket corpus version does not match protocol")
        expected_workers = protocol["pairing"][
            "admission_worker_count" if phase == "admission"
            else "confirmatory_worker_count"]
        if n_workers != expected_workers:
            raise SystemExit(
                f"protocol requires {expected_workers} workers in {phase}")
        expected_limit = (corpus_contract["admission_ticket_limit"]
                          if phase == "admission" else None)
        if limit != expected_limit:
            raise SystemExit(
                f"protocol requires --limit {expected_limit} in {phase}")
        tickets_for_overlap = corpus["tickets"][:(
            limit if limit is not None else len(corpus["tickets"]))]
        overlap_count = sum(
            bool(set(left["footprint"]) & set(right["footprint"]))
            for index, left in enumerate(tickets_for_overlap)
            for right in tickets_for_overlap[index + 1:])
        expected_overlaps = (
            corpus_contract["admission_slice_overlapping_pairs"]
            if phase == "admission"
            else corpus_contract["declared_overlapping_ticket_pairs"])
        if overlap_count != expected_overlaps:
            raise SystemExit(
                f"frozen corpus overlap count {overlap_count} does not match "
                f"protocol {expected_overlaps}")
    allowed_arms = (
        (protocol.get("admission") or {}).get("track_d_required_arms", [])
        if phase == "admission"
        else protocol.get("pairing", {}).get("confirmatory_arms", []))
    if allowed_arms and arm not in allowed_arms:
        raise SystemExit(f"arm {arm!r} is not allowed in {phase}")
    model_contract = protocol.get("model_contract") or {}
    adapter = ADAPTERS[harness]
    adapter_preflight = adapter.preflight()
    if model_contract.get("requested_model") and model != model_contract[
            "requested_model"]:
        raise SystemExit(
            f"frozen protocol requires model {model_contract['requested_model']}")
    expected_cli = model_contract.get("cli")
    if expected_cli:
        expected_harness = expected_cli.split()[0]
        if harness != expected_harness:
            raise SystemExit(
                f"frozen protocol requires --harness {expected_harness}")
        if adapter_preflight.get("cli_version") != expected_cli:
            raise SystemExit(
                f"frozen protocol requires {expected_cli}; "
                f"found {adapter_preflight.get('cli_version')}")
    if model_contract.get("provider") == "aws-bedrock":
        try:
            credential_ttl = int(os.environ.get(
                "BENCH_BEDROCK_CREDENTIAL_TTL_SECONDS", "0"))
        except ValueError:
            credential_ttl = 0
        minimum_ttl = protocol["credential_refresh"][
            "minimum_credential_ttl_seconds_at_admission"]
        if (os.environ.get("BENCH_BEDROCK_CREDENTIALS_VALIDATED") != "1"
                or os.environ.get(
                    "BENCH_BEDROCK_CREDENTIAL_REFRESH_ENABLED") != "1"
                or credential_ttl < minimum_ttl):
            raise SystemExit(
                "Bedrock run requires the credential launcher and at least "
                f"{minimum_ttl}s remaining credentials")
        if os.environ.get("AWS_REGION") != model_contract["region"]:
            raise SystemExit(
                f"credential launcher must set AWS_REGION="
                f"{model_contract['region']}")
    admission = protocol.get("admission") or {}
    if phase == "confirmatory":
        confirmatory_arms = protocol.get("pairing", {}).get(
            "confirmatory_arms")
        if confirmatory_arms and arm not in confirmatory_arms:
            raise SystemExit(
                f"arm {arm!r} is admission-only in this protocol")
        ready, reason = verify_trackd_admission(
            RESULTS / "fleet_runs.jsonl", protocol["protocol_id"], model,
            admission.get("track_d_required_arms", []), REPO,
            expected_seed=admission.get("track_d_seed"),
            expected_worker_count=protocol.get("pairing", {}).get(
                "admission_worker_count"),
            expected_ticket_limit=protocol.get("corpus_contract", {}).get(
                "admission_ticket_limit"))
        if not ready:
            raise SystemExit(f"confirmatory runs blocked: {reason}")
    else:
        ready, reason = verify_trackc_admission(
            RESULTS / "admission_runs.jsonl", protocol["protocol_id"], model,
            protocol.get("track_c", {}).get(
                "admission_task_ids",
                protocol.get("track_c", {}).get("task_ids", [])),
            protocol.get("track_c", {}).get(
                "admission_cells",
                protocol.get("track_c", {}).get("cells", [])),
            REPO, expected_seed=protocol.get("track_c", {}).get(
                "admission_seed"))
        if not ready:
            raise SystemExit(f"Track D admission blocked: {reason}")
    if ((protocol.get("analysis_rules") or {}).get(
            "require_explicit_shuffle_seed") and seed is None):
        raise SystemExit("the frozen protocol requires an explicit --seed so "
                         "comparison arms can be paired")
    if budget_usd is not None:
        spent, unknown_cost_runs = recorded_spend(
            protocol["protocol_id"], model)
        if unknown_cost_runs:
            raise SystemExit(
                "unknown recorded study costs block new runs: "
                + ", ".join(unknown_cost_runs))
        total_cap = (protocol.get("budget") or {}).get(
            "user_confirmed_total_usd", budget_usd)
        if spent >= budget_usd or spent + reserve_usd >= total_cap:
            raise SystemExit(
                f"budget reserve reached: spent=${spent:.6f}, "
                f"reserve=${reserve_usd:.2f}, phase_cap=${budget_usd:.2f}, "
                f"total_cap=${total_cap:.2f}")
    ACTIVE_LANGUAGE = corpus["language"]
    ACTIVE_REPOSITORY = corpus["repository"]
    ACTIVE_COMMANDS = corpus["commands"]
    ACTIVE_HARNESS = harness
    NOOL_MODEL = nool_model or model
    NOOL_EXECUTOR = nool_executor
    NOOL_TASK_BUDGET = nool_task_budget
    if ARMS[arm]["merge"] == "fleet" and harness not in ("claude", "scripted"):
        raise SystemExit(f"{arm} drives the model through nool; use "
                         "--harness claude (with --nool-model) or scripted")
    if nool_executor not in _EXECUTOR_AUTH:
        raise SystemExit(f"--nool-executor must be one of "
                         f"{', '.join(_EXECUTOR_AUTH)}")
    sha = check_starter_pin(allow_unpinned)
    run_id = f"fleet_{arm}_{uuid.uuid4().hex[:8]}"
    print(f"[{run_id}] starting arm={arm} harness={harness} model={model} "
          f"workers={n_workers}", flush=True)
    tickets = corpus["tickets"]
    if tier != "all":
        tickets = [t for t in tickets if t.get("tier", "prescriptive") == tier]
        if not tickets:
            raise SystemExit(f"no {tier!r} tickets in {tickets_file}")
    if limit:
        tickets = tickets[:limit]
        print(f"[{run_id}] NOTE pipeline-validation slice: first {limit} "
              "tickets only; do not pool with full-corpus results", flush=True)
    SDD_STATE["arm"] = arm
    SDD_STATE["tickets"] = tickets
    workflow_t0 = time.monotonic()
    parent = tempfile.mkdtemp(prefix=run_id + "_")
    ws, gov_profile_sha = setup_ws(arm, parent)
    rng = random.Random(seed)
    order = list(range(len(tickets)))
    rng.shuffle(order)
    tickets = [tickets[i] for i in order]
    ticket_order = [ticket["id"] for ticket in tickets]
    print(f"[{run_id}] ticket order shuffled with seed={seed}", flush=True)
    tickets_orig = tickets  # pre-noise footprints, for evolution/attribution
    fp_noise = None
    if fp_drop or fp_add:
        # Footprint-noise study (spec §8d): perturb the DECLARED footprints
        # the dispatcher gates on — drop each file w.p. fp_drop, then w.p.
        # fp_add add one spurious file from the corpus-wide footprint
        # universe. Models predicted (imperfect) footprints; agents' actual
        # work and acceptance are untouched. Perturbation is recorded
        # per-ticket so any run is exactly reproducible.
        nrng = random.Random(fp_seed)
        allfiles = sorted({f for t in tickets for f in t["footprint"]})
        fp_noise = {"drop": fp_drop, "add": fp_add, "seed": fp_seed,
                    "tickets": {}}
        noisy = []
        for t in tickets:
            fp = [f for f in t["footprint"] if nrng.random() >= fp_drop]
            if nrng.random() < fp_add:
                extra = [f for f in allfiles if f not in t["footprint"]]
                if extra:
                    fp.append(nrng.choice(extra))
            fp_noise["tickets"][t["id"]] = {"declared": t["footprint"],
                                            "perturbed": fp}
            noisy.append(dict(t, footprint=fp))
        tickets = noisy
        print(f"[{run_id}] footprint noise: drop={fp_drop} add={fp_add} "
              f"seed={fp_seed}", flush=True)
    # Imported locally so the evidence boundary remains an isolated harness
    # concern rather than changing every fleet consumer's module surface.
    from attempt_ledger import attempt_finished, attempt_started
    from provenance import file_sha256, host_provenance, tree_sha256
    corpus_digest = file_sha256(corpus_path)
    task_digest = tree_sha256(TASK)
    pair_material = {
        "protocol": protocol["protocol_id"], "phase": phase,
        "repository": corpus["repository"], "language": corpus["language"],
        "corpus": corpus.get("corpus", "v1"), "n_workers": n_workers,
        "model": model, "harness": harness, "ticket_tier": tier,
        "footprint_source": corpus["footprint_source"],
        "footprint_noise": fp_noise, "shuffle_seed": seed,
        "ticket_order": ticket_order,
    }
    pair_id = hashlib.sha256(json.dumps(
        pair_material, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()[:20]
    attempt_path = RESULTS / "attempts_v2.jsonl"
    attempt_started(attempt_path, {
        "run_id": run_id, "arm": arm, "harness": harness, "model": model,
        "protocol": proto_prov, "corpus_sha256": corpus_digest,
        "task_artifacts_sha256": task_digest,
    })
    ver = lambda c: subprocess.run(c, capture_output=True, text=True,
                                   timeout=15).stdout.strip().splitlines()[0]
    rec = {"evidence_schema": "fleet-run/v2",
           "run_id": run_id, "arm": arm, "arm_policy": ARMS[arm],
           "harness": harness, "model": model, "n_workers": n_workers,
           "phase": phase,
           "corpus": corpus.get("corpus", "v1"), "tickets_file": tickets_file,
           "corpus_sha256": corpus_digest,
           "task_artifacts_sha256": task_digest,
           "environment": host_provenance(),
           "repository": corpus["repository"],
           "language": corpus["language"],
           "source_kind": corpus["source_kind"],
           "footprint_source": corpus["footprint_source"],
           "commands": corpus["commands"],
           "protocol": proto_prov,
           "ticket_limit": limit, "ticket_tier": tier,
           "shuffle_seed": seed,
           "ticket_order": ticket_order, "pair_id": pair_id,
           "methodology": {
               "sdd": bool(ARMS[arm].get("sdd")),
               "artifact_schema": ("benchmark-sdd/v1"
                                   if ARMS[arm].get("sdd") else None),
               "artifacts_frozen_before_agent_execution": bool(
                   ARMS[arm].get("sdd")),
           },
           "governance_setup": SDD_STATE["setup"],
           "governance_profile_sha": gov_profile_sha,
           "starter_sha": sha,
           "started_utc": datetime.now(timezone.utc).isoformat(),
           "preflight": adapter_preflight,
           "credential_guard": {
               "validated": os.environ.get(
                   "BENCH_BEDROCK_CREDENTIALS_VALIDATED") == "1",
               "ttl_seconds_at_launch": os.environ.get(
                   "BENCH_BEDROCK_CREDENTIAL_TTL_SECONDS"),
               "refresh_enabled": os.environ.get(
                   "BENCH_BEDROCK_CREDENTIAL_REFRESH_ENABLED") == "1",
           },
           "nool_model": (None if ARMS[arm]["merge"] != "fleet" else
                          f"{_STUB_MODEL} (stub)" if harness == "scripted"
                          else NOOL_MODEL),
           "isolation": preflight_isolation(workspace_roots=[parent]),
           "nool_version": ver(["nool", "--version"]),
           "git_version": ver(["git", "--version"]),
           "go_version": (ver(["go", "version"])
                          if ACTIVE_LANGUAGE == "go" else None),
           "opencode_version": (ver(["opencode", "--version"])
                                if harness == "opencode" else None),
           "agents": {}, "integration": [], "gating": {}, "releases": {}}
    if fp_noise:
        rec["footprint_noise"] = fp_noise
    t0 = time.monotonic()
    _ABORT.clear()
    try:
        dispatch = {"parallel": run_parallel,
                    "dependency": run_dependency_waves,
                    "footprint": run_footprint_gated,
                    "lease": run_lease_gated,
                    "planned": run_planned_waves,
                    "native": run_native,
                    "code_fleet": run_code_fleet,
                    "quorum": run_quorum,
                    "try": run_try_gated}[ARMS[arm]["dispatch"]]
        finalize = dispatch(rec, ws, parent, tickets, model, run_id,
                            n_workers, arm, adapter)

        if "dependency_metrics" not in rec:
            edge_count = sum(len(ticket.get("depends_on", [])) for ticket in tickets)
            rec["dependency_metrics"] = {
                "applicable": bool(edge_count), "graph_present": bool(edge_count),
                "enforced": False, "edge_count": edge_count, "waves": [],
                "dependency_wait_ms": {}, "predecessor_landed_commits": {},
                "ordering_violations": None, "blocked_tickets": [],
            }

        rec["workflow_wall_ms"] = round(
            (time.monotonic() - workflow_t0) * 1000.0, 1)
        rec["wall_ms"] = round((time.monotonic() - t0) * 1000.0, 1)
        # Arms that nool lands on its own locate and measure their landed
        # commits only now, outside the measured wall time.
        if finalize:
            finalize()
        rec["acceptance"] = score(ws, tickets)
        # Attribution-correct twin metric (§8d): scored after wall_ms so
        # the extra worktree/test passes never inflate the treatment's
        # measured wall time.
        rec["acceptance_conditional"] = score_conditional(
            ws, tickets_orig, rec["integration"])
        # Scoring-time corpus-artifact flag (the t21 class): a ticket whose
        # hidden test passes although its work never landed was satisfied by
        # a neighbor's change. Detected here so it is part of the record,
        # not just post-hoc analysis (spec §8c negative-validation limit).
        landed = {i["ticket"] for i in rec["integration"]
                  if i["clean"] and not i.get("queue_rejected")}
        accepted = {t for t, v in rec["acceptance"].items() if v}
        suspect = sorted(accepted - landed)
        if suspect:
            rec["acceptance_artifact_suspect"] = suspect
            print(f"[{run_id}] WARNING accepted-without-landing "
                  f"(corpus artifact class): {','.join(suspect)}", flush=True)
        rec["final_health"] = health(ws)
        _, glog = sh(["git", "log", "--oneline"], ws)
        rec["git_commits_on_main"] = len(glog.splitlines())
        if ARMS[arm]["nool_ws"]:
            code, nlog = sh(["nool", "log", "--json"], ws)
            try:
                rec["nool_knots"] = len(json.loads(nlog))
            except Exception:
                rec["nool_knots"] = None
        rec["cost_usd"] = total_native_cost(rec["agents"])
        rec["execution_ok"] = bool(rec["agents"]) and all(
            a.get("exit_code", 0) == 0 and not a.get("is_error") and not a.get("timed_out")
            for a in rec["agents"].values())
        if rec.get("fleet"):
            rec["execution_ok"] &= (rec["fleet"].get("exit_code") == 0
                                     and not rec["fleet"].get("timed_out"))
        # Throughput headline twin (§8d): acceptance and serialization cost
        # belong in the same table, not headline + footnote.
        integration_by_ticket = {
            item.get("ticket"): item for item in rec["integration"]
            if isinstance(item, dict) and item.get("ticket")
        }
        rec["owned_acceptance"] = {
            ticket["id"]: bool(
                rec["acceptance_conditional"].get(ticket["id"]) is True
                and (integration_by_ticket.get(ticket["id"]) or {}).get(
                    "landed_commit")
                and not (integration_by_ticket.get(ticket["id"]) or {}).get(
                    "queue_rejected", False))
            for ticket in tickets_orig
        }
        _acc = sum(1 for v in rec["acceptance"].values() if v)
        rec["throughput_accepted_per_min"] = (
            round(_acc / (rec["wall_ms"] / 60000.0), 3)
            if rec["wall_ms"] else None)
        _owned = sum(rec["owned_acceptance"].values())
        rec["throughput_owned_per_min"] = (
            round(_owned / (rec["wall_ms"] / 60000.0), 3)
            if rec["wall_ms"] else None)
        rec["workflow_throughput_owned_per_min"] = (
            round(_owned / (rec["workflow_wall_ms"] / 60000.0), 3)
            if rec["workflow_wall_ms"] else None)
        rec["cost_per_owned_acceptance_usd"] = (
            round(rec["cost_usd"] / _owned, 6)
            if rec["cost_usd"] is not None and _owned else None)
        rec["evolution"] = evolution_summary(rec, tickets_orig, ws)
        if ARMS[arm].get("task_ledger"):
            rec["execution_ok"] = all(
                (i.get("task_transition") or {}).get("ok", False)
                for i in rec["integration"] if i.get("landed_commit"))
        rec["finished_utc"] = datetime.now(timezone.utc).isoformat()

        task_setup = SDD_STATE["setup"].get("nool_tasks")
        transitions = [i.get("task_transition") for i in rec["integration"]
                       if i.get("task_transition") is not None]
        task_applicable = bool(ARMS[arm].get("task_ledger"))
        task_completed = sum(1 for item in transitions
                             if item.get("ok") and item.get("state") == "Done")
        task_imported = (task_setup or {}).get("count", 0)
        rec["task_ledger_metrics"] = {
            "applicable": task_applicable,
            "attempted": len(tickets) if task_applicable else 0,
            "imported": task_imported if task_applicable else 0,
            "landed": (sum(1 for item in rec["integration"]
                           if item.get("landed_commit")) if task_applicable else 0),
            "completed": task_completed if task_applicable else 0,
            "orphaned": (task_imported - task_completed
                         if task_applicable else 0),
            "import_wall_ms": ((task_setup or {}).get("import_wall_ms")
                               if task_applicable else None),
            "finish_wall_ms": (round(sum(
                (item.get("finish_wall_ms") or 0) for item in transitions), 1)
                               if task_applicable else None),
        }
        aram_setup = SDD_STATE["setup"].get("aram")
        rec["policy_metrics"] = {
            "applicable": bool(ARMS[arm].get("aram")),
            "fixture_control_passed": bool(
                aram_setup and aram_setup.get("fixture_results")),
            "lifecycle_denial_passed": bool(
                aram_setup and (aram_setup.get("lifecycle_negative_control")
                                or {}).get("blocked")),
            "runtime_secret_hits": len(rec["evolution"]["secret_hits"]),
            "runtime_policy_rejections": sum(
                1 for item in rec["integration"]
                if item.get("rejection_kind") == "policy"),
        }
        if task_applicable:
            rec["execution_ok"] &= (
                rec["task_ledger_metrics"]["imported"] == len(tickets)
                and rec["task_ledger_metrics"]["completed"]
                == rec["task_ledger_metrics"]["landed"])
    except Exception as exc:
        rec["fatal_error"] = repr(exc)
        rec["exception_type"] = type(exc).__name__
        rec["finished_utc"] = datetime.now(timezone.utc).isoformat()
    finally:
        rec["attempt_classification"] = classify_fleet_attempt(rec)
        try:
            if ws and Path(ws).is_dir():
                transcripts = _recorded_transcripts(rec)
                if not transcripts:
                    raise FileNotFoundError(
                        "no agent transcripts were recorded for the run")
                rec.update(create_run_bundle(
                    run_id, rec, ws, TASK, protocol_path, transcripts,
                    EVIDENCE, REPO))
        except (OSError, ValueError, tarfile.TarError) as exc:
            rec["evidence_error"] = repr(exc)
            rec["attempt_classification"] = "infrastructure_invalid"
        failure_type = (rec.get("exception_type")
                        or ("EvidenceError" if rec.get("evidence_error")
                            else None))
        attempt_finished(
            attempt_path, run_id,
            rec["attempt_classification"] != "infrastructure_invalid",
            failure_type)
        # Crash-safe: the throwaway workspace must never outlive the run
        # (leaked worktrees re-register with nool/git state on later runs).
        shutil.rmtree(parent, ignore_errors=True)
    RESULTS.mkdir(parents=True, exist_ok=True)
    # Scripted-adapter runs are harness validation, not evidence: they land
    # in their own file so fleet_runs.jsonl stays a pure record of
    # real-model runs (summarize.py/make_figures.py read only the latter).
    out_name = ("validation_runs.jsonl" if harness == "scripted"
                else "fleet_runs.jsonl")
    with open(RESULTS / out_name, "a") as f:
        f.write(json.dumps(rec) + "\n")
    record_spend(proto_prov["id"], model, run_id, rec.get("cost_usd"),
                 rec["attempt_classification"])
    if rec["attempt_classification"] == "infrastructure_invalid":
        print(f"[{run_id}] infrastructure-invalid attempt; inspect "
              "attempt ledger and evidence_error/fatal_error", flush=True)
        raise SystemExit(f"infrastructure-invalid Track D attempt {run_id}")
    passed = sum(1 for v in rec["acceptance"].values() if v)
    cost_label = (f"${rec['cost_usd']}" if rec["cost_usd"] is not None else "unknown")
    print(f"[{run_id}] accepted {passed}/{len(tickets)} "
          f"wall={rec['wall_ms']/1000:.0f}s cost={cost_label}", flush=True)
    # A steering halt suppresses acceptance for a reason that has nothing to
    # do with the arm's coordination behaviour, so it must never pass by
    # unremarked in a run log that is read as an arm outcome.
    _steer = (rec.get("evolution") or {}).get("steer_blocked") or 0
    if _steer:
        print(f"[{run_id}] WARNING: {_steer} ticket(s) were held by a "
              f"governance steering gate, not rejected by validation. This "
              f"run is NOT a clean arm outcome — resolve the gate (see "
              f"[steer] in the governance profile) or exclude the run.",
              flush=True)
    return rec


def total_native_cost(agents):
    """Unknown session costs must not become a free fleet run."""
    costs = [agent.get("cost_usd") for agent in agents.values()]
    return round(sum(costs), 4) if costs and all(c is not None for c in costs) else None


def _recorded_transcripts(value):
    found = set()
    if isinstance(value, dict):
        transcript = value.get("transcript")
        if isinstance(transcript, str):
            path = Path(transcript)
            found.add(path if path.is_absolute() else REPO / path)
        for child in value.values():
            found.update(_recorded_transcripts(child))
    elif isinstance(value, list):
        for child in value:
            found.update(_recorded_transcripts(child))
    return found


def classify_fleet_attempt(record):
    if (record.get("fatal_error") or record.get("evidence_error")
            or not record.get("execution_ok")):
        return "infrastructure_invalid"
    carrier_error = "Binary (non-UTF-8) files in proposal: .nool/knot.bin"
    if any(carrier_error in line
           for item in record.get("integration", [])
           for line in item.get("merge_tail", [])):
        return "infrastructure_invalid"
    if record.get("harness") == "opencode":
        agents = record.get("agents") or {}
        if any(agent.get("model_identity_matches") is not True
               for agent in agents.values()):
            return "infrastructure_invalid"
    return ("valid_agent_success"
            if any(record.get("owned_acceptance", {}).values())
            else "valid_agent_failure")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", required=True)
    ap.add_argument("--harness", default="claude", choices=list(ADAPTERS))
    ap.add_argument("--arms", default="git_fleet,nool_fleet",
                    help=f"comma list from: {', '.join(ARMS)}")
    ap.add_argument("--workers", type=int, default=5)
    ap.add_argument("--tickets", default="tickets.json")
    ap.add_argument("--task-root", default="tasks/fleet_service",
                    help="corpus directory under tasks/ (language-neutral)")
    ap.add_argument("--protocol", default=str(DEFAULT_PROTOCOL),
                    help="frozen protocol JSON recorded by SHA-256")
    ap.add_argument("--phase", choices=("admission", "confirmatory"),
                    default="confirmatory")
    ap.add_argument("--budget-usd", type=float)
    ap.add_argument("--reserve-usd", type=float, default=0.0)
    ap.add_argument("--tier", default="all",
                    choices=("all", "prescriptive", "ambiguous"),
                    help="run all tickets or one declared specification tier")
    ap.add_argument("--nool-model", default=None,
                    help="model id nool drives in nool_code_fleet/"
                         "nool_quorum (default: --model); e.g. "
                         "anthropic/claude-sonnet-5")
    ap.add_argument("--nool-executor", default="openrouter",
                    help="agent-spec executor for nool_quorum: openrouter "
                         "or claude-sdk")
    ap.add_argument("--nool-task-budget", type=float, default=None,
                    help="USD per ticket for nool_code_fleet children; the "
                         "fleet --budget is sized from it (default: nool's "
                         "[code].budget_usd split across all tickets)")
    ap.add_argument("--reps", type=int, default=1)
    ap.add_argument("--limit", type=int, default=None,
                    help="use only the first K tickets (pipeline validation "
                         "runs; records are marked and must not be pooled "
                         "with full-corpus results)")
    ap.add_argument("--seed", type=int, default=None,
                    help="seed for per-run ticket-order shuffle (recorded "
                         "in provenance; random if omitted)")
    ap.add_argument("--allow-unpinned-starter", action="store_true",
                    help="run even if the starter tree hash does not match "
                         "tasks/fleet_service/STARTER_SHA256")
    ap.add_argument("--fp-noise-drop", type=float, default=0.0,
                    help="footprint-noise study (§8d): probability each "
                         "declared footprint file is dropped before "
                         "dispatch gating sees it")
    ap.add_argument("--fp-noise-add", type=float, default=0.0,
                    help="footprint-noise study (§8d): probability one "
                         "spurious corpus file is added to a ticket's "
                         "declared footprint")
    ap.add_argument("--fp-noise-seed", type=int, default=None,
                    help="seed for the footprint perturbation (recorded; "
                         "random if omitted while noise is enabled)")
    args = ap.parse_args()
    if (args.fp_noise_drop or args.fp_noise_add) \
            and args.fp_noise_seed is None:
        args.fp_noise_seed = random.randrange(2**31)
    for _ in range(args.reps):
        for arm in args.arms.split(","):
            record = run_fleet(arm, args.model, args.workers, args.tickets,
                      allow_unpinned=args.allow_unpinned_starter,
                      harness=args.harness, limit=args.limit,
                      seed=args.seed, fp_drop=args.fp_noise_drop,
                      fp_add=args.fp_noise_add, fp_seed=args.fp_noise_seed,
                      tier=args.tier, task_root=args.task_root,
                      protocol_path=args.protocol,
                      nool_model=args.nool_model,
                      nool_executor=args.nool_executor,
                      nool_task_budget=args.nool_task_budget,
                      phase=args.phase, budget_usd=args.budget_usd,
                      reserve_usd=args.reserve_usd)
            if not record.get("execution_ok", False):
                raise SystemExit("Agent execution failed; inspect the recorded attempt before rerunning")


if __name__ == "__main__":
    main()
