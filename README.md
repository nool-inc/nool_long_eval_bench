# Nool benchmark suite

This repository tests what changes when software teams use Nool instead of
Git for change control and multi-agent coordination.

It does **not** produce one overall “Nool versus Git” score. Each study tests a
specific mechanism—landing, conflict handling, recovery, semantic planning,
or agent coordination—and keeps its raw evidence separate.

## Start here

| If you want to… | Read or run |
|---|---|
| Understand the results | [Results overview](docs/findings/2026-11-01-benchmark-results.md) |
| Review the study design | [Preregistered design](docs/superpowers/specs/2026-08-20-nool-benchmark-suite-design.md) |
| Review the proposed buyer study | [Buyer-grade workspace v3 design](docs/superpowers/specs/2026-11-30-buyer-decision-study-v3.md) |
| Audit the Codex setup | [Codex benchmark audit](docs/findings/2026-11-02-codex-benchmark-audit.md) |
| Evaluate enterprise controls | [Enterprise benchmark profile](docs/enterprise-benchmarks.md) |
| Run the free deterministic tests | `make trackB` |
| Smoke-test the workspace study | `python3 tasks/workspace_service/validate.py` |

## What is being compared

The suite has four tracks. Their results should be read independently.

| Track | Question | Uses an LLM? | Status |
|---|---|---:|---|
| B — mechanisms | Does the VCS prevent, detect, or recover from a specific failure? | No | Repeatable locally |
| C — coding agents | How does the same agent perform with Git versus Nool? | Yes | Pilot evidence |
| D — fleets | How do concurrent writers affect acceptance and repository health? | Yes | Synthetic, under-replicated |
| Workspace study | Can task semantics coordinate dependent changes across repositories? | Yes | Setup frozen; full study not run |

The main experimental rule is simple:

```text
same task + same model + same runtime
                 |
                 v
       change only the coordination system
```

## What the evidence says so far

This snapshot is current through **2026-11-30**. Earlier results remain part of
the record; later admission attempts do not overwrite or reinterpret them.

### Established earlier evidence

- Nool prevented several merge, attribution, and recovery failures in the
  deterministic mechanism tests.
- Nool’s governed landing path was slower than the comparable Git hook in the
  measured latency cells.
- With accurate task footprints, the measured Git scheduler and Nool fleet
  both accepted all tickets.
- With deliberately noisy footprints, Nool had a small lead, but that result
  has only two repetitions per condition.
- Coding-agent and enterprise runs remain integration pilots, not procurement
  evidence.
- The 2026-11-29 OpenCode/Qwen Track C run remains invalid for product
  comparison: all four cells scored 0/5, the intended shell allowlist was
  overridden by its catch-all rule, and the run transcripts were not retained.
  Track D stopped before one complete pair under its frozen stopping rule.

### Claude Sonnet 4.6 admission results

The single-task Track C admission pair was valid:

| Arm | Accepted | Wall time | Model cost |
|---|---:|---:|---:|
| Git | 1/1 | 32.8 s | $0.208413 |
| Nool | 1/1 | 37.2 s | $0.222819 |

The corrected 12-ticket Track D admission cells were also valid:

| Arm | Owned acceptance | Wall time | Model cost |
|---|---:|---:|---:|
| `git_competitive_sdd` | 12/12 | 193.7 s | $2.4252 |
| `nool_tasks_sdd_aram` | 12/12 | 700.9 s | $4.4221 |
| `git_speckit` | 12/12 | 191.3 s | $2.4038 |
| `nool_sdd_aram` | 12/12 | 322.4 s | $3.6049 |

All four arms tied on owned acceptance and final repository health. In the
primary admission comparison, the Nool task workflow used about 1.82 times the
model cost and 3.62 times the wall time of competitive Git. One admission seed
is useful plumbing evidence, not an efficacy estimate.

An earlier `nool_tasks_sdd_aram` attempt reported 0/12 because the harness
included the tracked `.nool/knot.bin` carrier in every task proposal. That
attempt is retained but quarantined as infrastructure-invalid; it is not a
product-quality outcome. See the
[carrier invalidation note](results/trackc/invalidated_2026-11-30_nool-carrier-binary/NOTE.md).

### Confirmatory status

No valid confirmatory pair exists. The first 60-ticket Git attempt reached
55/60 apparent acceptance but six agents received Bedrock HTTP 429 responses,
making the complete run infrastructure-invalid. It cost $10.6528. The retry
stopped early on the first detected rate limit, as intended; its complete cost
was not reconciled. No matched Nool confirmatory arm ran.

Consequently, the admission results do not establish a winner and the 55/60
invalid run must not be used as comparative evidence.

See the [results overview](docs/findings/2026-11-01-benchmark-results.md) for
the earlier studies and the
[2026-11-29 Track C/D audit](docs/findings/2026-11-29-qwen-bcd-run.md) for the
Qwen invalidation. The retained Sonnet 4.6 ledgers are
[`admission_runs.jsonl`](results/trackc/admission_runs.jsonl),
[`fleet_runs.jsonl`](results/trackc/fleet_runs.jsonl), and
[`sonnet46_spend.jsonl`](results/trackc/sonnet46_spend.jsonl).

## The workspace study

This is the buyer-oriented study now being prepared. It compares three matched
ways to deliver the same cross-repository change:

```text
Arm A: Git home repository
Arm B: Git + structured specification-driven development
Arm C: Nool tasks + semantic fleet plan + active ARAM policies
```

The fixture contains three repositories:

```text
                       billing-api
                      (API provider)
                         /      \
               contract/        \contract
                       /          \
              checkout-web   usage-reports
                (consumer)      (consumer)
```

The frozen task graph contains both serial and parallel work:

```text
Wave 1   [w101 publish v2 route]
                      |
Wave 2   [w102 remove v1 route]
                   /     \
Wave 3   [w103 checkout] [w104 reports]
                   |         |
Wave 4   [w105 test]     [w106 test]
```

Nool 8.0.2 observed the expected wave widths: `1, 1, 2, 2`. The record includes
the real Nool task IDs, command, input hashes, conflict evidence, and width
decision:

- [Frozen protocol](protocols/workspace_v1.json)
- [Protocol checksum](protocols/workspace_v1.sha256)
- [Observed semantic plan](tasks/workspace_service/observed_plan_v1.json)
- [Workspace architecture](ARCHITECTURE.md)

Validate the fixture without model spend:

```bash
python3 tasks/workspace_service/validate.py
python3 tasks/workspace_service/preflight.py --paid \
  --observed-plan tasks/workspace_service/observed_plan_v1.json
```

A passing preflight proves that the setup is internally consistent. It is not
a benchmark result. Buyer evidence still requires the full matched run,
notice/reply accounting, provider-failure invalidation, and replication on
buyer-selected repositories.

## Buyer-grade workspace study — prospective

The frozen six-task workspace study and the smoke-ready
`workspace-evolution-v2` artifacts remain unchanged. They are setup evidence,
not paid benchmark results. The proposed v3 study is a new preregistration; it
does not replace or retroactively change any earlier protocol or outcome.

The planned workload has 24 executable tasks across `billing-api`,
`checkout-web`, `usage-reports`, and `fraud-worker`, carried through four
stateful episodes:

1. Roll out integer minor-unit money, idempotency, and a compatible v2 charge
   boundary across the provider and all consumers.
2. Evolve the charge-event schema through a dual-publish compatibility window,
   migrate consumers, and retire the old schema safely.
3. Exercise compatible same-file edits, a disjoint-file semantic contract
   conflict, and deliberately incomplete scope information.
4. Recover from a compatibility rollback, an injected regression, an
   edit-before-land worker interruption, and a submit-before-response
   interruption.

A separate deterministic governance lane will test secret detection,
billing-code-without-test enforcement, scope rails, independent approval, and
safe lookalike false positives against equivalent Git controls.

Paid execution remains disabled until the fixture has real behavioral hidden
tests, every task oracle rejects its starter and behavioral mutants, the full
reference composition passes, longitudinal regressions are detected, all
attempt and cost records reconcile, and the protocol is frozen and
hash-pinned. The complete task matrix, controls, metrics, and buyer decision
rule are in the
[buyer-grade workspace v3 design](docs/superpowers/specs/2026-11-30-buyer-decision-study-v3.md).

## Run the benchmarks

### Free mechanism suite

Requirements: macOS or Linux, Python 3.11+, Git, and the Nool CLI on `PATH`.
Every result records tool and platform provenance.

```bash
make trackB
python3 analysis/summarize.py
```

Individual scripts live in `micro/`. They cover landing overhead, concurrent
writers, recovery, guardrails, swarm merges, context retrieval, regression
localization, and blast-radius precision.

For the larger admission-cost study:

```bash
make b10-freeze
make b10-sanity
make b10
make b10-self
```

### Agent experiment

Agent runs cost money. Pin one model and use it for every compared cell.

```bash
cd harness
python3 run_experiment.py --harness claude --model <model-id> \
  --tasks redux_go --cells all --reps 5
```

Claude Code, OpenCode, and Codex adapters are implemented. See
[harness/README.md](harness/README.md) for isolation and accounting details.
Before a paid OpenCode run, verify in headless mode that every intended
allowlisted command executes without an approval prompt. OpenCode resolves
overlapping permission patterns using the last matching rule.

### Fleet experiment

The current comparative fleet protocol is
[fleet_v4.json](protocols/fleet_v4.json), pinned by
[fleet_v4.sha256](protocols/fleet_v4.sha256).

```bash
make validate-study
make validate-harness
python3 harness/fleet_run.py --harness claude --model <model-id> \
  --task-root tasks/fleet_service --tickets tickets_v3.json \
  --arms git_competitive,nool_gated --workers 10 --reps 10
```

## How to audit a result

Follow the evidence in this order:

```text
frozen protocol
      |
      v
run record + environment/model identifiers
      |
      v
transcript hash + acceptance artifacts
      |
      v
analysis script
      |
      v
reported table or figure
```

Useful locations:

| Path | Contents |
|---|---|
| `protocols/` | Frozen protocols and SHA-256 pins |
| `micro/` | Deterministic mechanism benchmarks |
| `harness/` | Agent and fleet runners |
| `tasks/` | Starters, task catalogs, and held-out checks |
| `results/micro/` | Raw deterministic results |
| `results/trackc/` | Raw agent and fleet records |
| `results/replications/` | Per-version replication snapshots |
| `analysis/` | Tables, figures, and statistical summaries |
| `docs/findings/` | Human-readable findings and audit notes |

Transcript contents are not committed, but their SHA-256 manifest is. Verify
it with `make check-transcripts`.

Do not treat a run as audit-ready when its referenced transcripts are absent
from that manifest. This occurred in the invalidated 2026-11-29 Qwen run.

## Important limitations

- This is a vendor-run study; the preregistration was not externally
  timestamped.
- Most current fleet evidence uses one synthetic Go corpus.
- Several agent and fleet cells are below their preregistered sample size.
- Collected runs were local rather than containerized.
- Semantic coordination assumes each agent has a distinct Nool identity.
- Historical runs retain their original harness behavior; later fixes do not
  retroactively change those results.
- The 2026-11-29 Qwen C/D records are retained as invalid attempts, not pooled
  with valid evidence. Track C used a misordered OpenCode permission policy;
  Track D produced no complete paired seed.
- The Nool native coding agent is excluded because it is alpha; matched arms
  use the same external agent runtime and model.

These limits are part of the result, not footnotes to remove. The
[design specification](docs/superpowers/specs/2026-08-20-nool-benchmark-suite-design.md)
contains the full validity and analysis plan.

## License

Apache-2.0. See `LICENSE` and `NOTICE`.
