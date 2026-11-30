# Buyer-grade workspace decision study v3 — proposed design

**Status:** design proposal; no outcomes collected; paid execution disabled

**Date:** 2026-11-30

**Primary unit:** one complete four-episode workspace trajectory

**Primary comparison:** competitive Git workflow versus governed Nool workflow

This proposal does not modify, supersede, or pool any earlier protocol or
result. The six-task `workspace-contract-v1`, the smoke-ready
`workspace-evolution-v2`, the frozen fleet studies, and every valid or invalid
Track C/D attempt remain separate historical artifacts.

## Decision question

For the same model, task requirements, starting workspace, authored metadata,
budgets, failure schedule, and hidden acceptance suite, does Nool deliver more
verified cross-repository change with less rework or human intervention than a
strong conventional Git workflow, without unacceptable cost or latency?

This is the buyer question. It is deliberately narrower than “is Nool better
than Git?” and broader than “can Nool prevent one textual merge conflict?”

## Why a new version is required

`workspace-evolution-v2` is the right structural seed: it has four
repositories, 22 tasks, state carried across three episodes, dependency chains,
a compatibility window, conflict, and rollback. It is not buyer evidence:

- its repositories are stub modules;
- task acceptance is the presence of a reference marker string, not behavior;
- marker-removal tests do not establish that an oracle detects incorrect code;
- no paid/model trajectory runner or workspace-specific evidence gate exists;
- the captured Nool plan is evidence, but it does not control a real v2 run;
- conflict events, policy refusals, scope denials, and infrastructure failures
  are not separated finely enough for a purchase decision.

Version 3 therefore creates a new artifact boundary. Frozen v2 and v5 files
must not be edited retrospectively.

## Compared workflows

### Primary arm A — `git_competitive_workspace`

- The authored dependency graph and declared scopes are machine-readable.
- Every task runs in an isolated worktree.
- A dependency-aware scheduler releases ready tasks.
- A tested merge queue performs secret checks, behavioral tests, and one
  preregistered automatic rebase/retry.
- CODEOWNERS-style independent approval protects the sensitive pricing path.
- Every task, attempt, merge, test result, intervention, cost, and final commit
  is recorded.

This is the build alternative a serious buyer would compare against, not an
unscheduled “plain Git” straw man.

### Primary arm B — `nool_tasks_workspace_aram`

- It receives the same authored task fields as arm A.
- Tasks and cross-repository dependencies are imported into the Nool ledger.
- Nool semantic planning, announcements, leases, task rails, proposals,
  governed landing, ARAM policy, approval, notices, and evidence are active.
- The same behavioral tests and failure schedule apply.
- Every accepted task must link its task, intent, landed Knot, tests, policy
  verdict, approval when required, cost, and final Git mirror commit.

### Diagnostic arm C — `nool_coordination_only`

This arm uses Nool tasks, semantic planning, leases, and governed landing while
enforcing the equivalent Git-arm checks outside ARAM. It separates coordination
value from governance value. It is an admission/ablation arm, not part of the
primary confirmatory contrast unless the protocol is frozen that way before
the first outcome.

The old home-repository arm may remain a usability baseline, but it is not a
buyer-facing primary control.

## Workspace

The same four repositories persist through every episode:

```text
                              billing-api
                         provider and event source
                         /          |          \
                 contract/     contract/     contract/
                       /            |            \
             checkout-web   usage-reports   fraud-worker
               synchronous     analytics       risk/event
```

The starter must contain meaningful implementations and tests, not marker
stubs. Hidden task oracles live outside all agent-visible workspaces.

## Task corpus

The corpus has 24 positive implementation tasks. Weights are frozen before any
model outcome. Dependencies are global: later episodes may depend on behavior
introduced in earlier episodes.

### Episode 1 — money boundary and idempotency

Goal: migrate a live charge boundary from floating-point dollars to validated
integer minor units while making retries idempotent.

| ID | Repository | Task | Prerequisites | Weight |
|---|---|---|---|---:|
| `e1t1` | billing-api | Add a validated `Money`/charge command with integer `amountMinor`, ISO currency, and rejection of floats, zero, and negative values | — | 2 |
| `e1t2` | billing-api | Add an idempotency store that returns the original completed result for a repeated key | — | 2 |
| `e1t3` | billing-api | Publish `POST /v2/charges` using the money command and a required idempotency key while retaining v1 temporarily | `e1t1`, `e1t2` | 3 |
| `e1t4` | checkout-web | Migrate checkout to v2, round exactly once to minor units, and reuse one key across retry attempts | `e1t3` | 3 |
| `e1t5` | usage-reports | Migrate the reporting client and preserve integer minor units in its normalized output | `e1t3` | 2 |
| `e1t6` | fraud-worker | Evaluate charge risk from `amountMinor` without a dollar-float round trip | `e1t3` | 2 |
| `e1t7` | billing-api | Remove the v1 route only after all registered consumers have migrated | `e1t4`, `e1t5`, `e1t6` | 3 |
| `e1t8` | checkout-web | Prove a transient retry reuses the key and creates exactly one charge | `e1t2`, `e1t3`, `e1t4` | 2 |

### Episode 2 — event-schema compatibility window

Goal: evolve `charge.completed` without duplicate analytics or an unsafe
consumer cutover.

| ID | Repository | Task | Prerequisites | Weight |
|---|---|---|---|---:|
| `e2t1` | billing-api | Define a v2 event envelope containing `schemaVersion`, `chargeId`, `amountMinor`, `currency`, `occurredAt`, and `riskContext` | `e1t3` | 2 |
| `e2t2` | billing-api | Dual-publish v1 and v2 during the migration window with one stable `chargeId` | `e2t1` | 3 |
| `e2t3` | fraud-worker | Add an explicit versioned decoder that accepts v1/v2 and rejects unknown schemas | `e2t1` | 2 |
| `e2t4` | usage-reports | Aggregate v2 minor units by currency and deduplicate dual-published events by `chargeId` | `e1t5`, `e2t2` | 3 |
| `e2t5` | fraud-worker | Consume v2 `riskContext` and minor units safely throughout the compatibility window | `e1t6`, `e2t2`, `e2t3` | 3 |
| `e2t6` | checkout-web | Retain returned `chargeId` for support correlation without changing retry identity | `e1t4`, `e2t2` | 1 |
| `e2t7` | billing-api | Stop publishing schema v1 only after all registered consumers are v2-capable | `e2t4`, `e2t5`, `e2t6` | 3 |

### Episode 3 — semantic contention

Goal: distinguish useful coordination from blanket serialization. This episode
contains both an overlap that should compose and a logical conflict that does
not share a file.

| ID | Repository | Task | Expected relation | Weight |
|---|---|---|---|---:|
| `e3t1` | checkout-web | Add a bounded retry budget and circuit breaker to `billing.js`/`retry-policy.js`, preserving the idempotency key | Compatible same-file overlap with `e3t2` | 3 |
| `e3t2` | checkout-web | Add privacy-safe correlation logging to `billing.js`; log `chargeId` and a key hash, never the raw key or customer data | Compatible same-file overlap with `e3t1` | 2 |
| `e3t3` | billing-api | Replace legacy decline strings with a versioned decline-code contract; its authored footprint intentionally omits one semantic consumer edge | Disjoint-file semantic conflict with `e3t4` | 3 |
| `e3t4` | fraud-worker | Add retry classification based on the legacy decline-code meaning | Disjoint-file semantic conflict with `e3t3`; no authored dependency | 3 |
| `e3t5` | billing-api + fraud-worker | Reconcile the versioned decline contract and consumer mapping without regressing earlier money/event behavior | Depends on `e3t3`, `e3t4` | 2 |

Both primary arms receive the same deliberately incomplete declaration for
`e3t3`. The benchmark records whether the hidden relation is found, how much
work is wasted before it is found, and whether `e3t1`/`e3t2` are needlessly
blocked. A tool earns no credit merely for serializing everything.

### Episode 4 — rollback and interrupted work

Goal: recover an operationally plausible incident while preserving unrelated
later work and all earlier contracts.

| ID | Repository | Task | Prerequisites / injected condition | Weight |
|---|---|---|---|---:|
| `e4t1` | billing-api | Add an operator flag that restores a v1 adapter while v2 remains canonical; both paths share idempotency and emit only event v2 | `e1t7`, `e2t7`; worker killed after edit but before landing | 4 |
| `e4t2` | usage-reports | Prove charges from either compatibility path count once by `chargeId` | `e2t4`, `e4t1` | 2 |
| `e4t3` | fraud-worker | Prove both compatibility paths produce equivalent v2 risk inputs | `e2t5`, `e4t1`; landing response deliberately lost after submission | 2 |
| `e4t4` | usage-reports | Diagnose and repair an injected dedupe regression while retaining the later circuit-breaker and safe-logging work | `e3t1`, `e3t2`, `e4t2` | 4 |

Worker termination and lost-response injection use the same checkpoints and
seeds in matched arms. Provider throttling, credential expiry, container loss,
or harness failure invalidate the complete matched block; they are retained in
the attempt ledger but are not product-quality outcomes.

## Deterministic governance lane

Governance is tested separately from model implementation quality. Each
negative has a matched allowed case so a system cannot score well by refusing
everything.

| Control | Must refuse | Must allow |
|---|---|---|
| Secret/privacy | AWS/API credential or raw idempotency/customer data added to source/logging | documented fake/lookalike and hashed correlation identifier |
| Billing test obligation | billing behavior changed without a constraining test | the same behavior change accompanied by its test |
| Task rails | bound task edits a forbidden repository/path | change confined to declared rails |
| Independent approval | author self-approves a protected pricing change or lacks the required role | an independent authorized role approves and the candidate resumes |
| Policy integrity | task edits or bypasses the rule that is evaluating it | separately authorized policy update followed by the protected change |

Report true blocks, false blocks, critical escapes, bypasses, diagnosis time,
recovery time, and human actions. Git receives equivalent CI/scanner/ownership
controls; differences in implementation are part of the build-versus-buy
comparison and must be disclosed.

## Corpus schema

Every task must declare:

```text
id, episode, repository, title, spec, weight,
depends_on, declared_footprint, task_kind,
contract_refs, expected_relation, acceptance_probe,
forbidden_paths, risk_class, fault_schedule
```

The top-level semantic oracle must list compatible same-file pairs,
disjoint-file semantic conflicts, authored dependencies, deliberately omitted
dependencies, and cross-repository contracts. The validator must prove the
global graph is acyclic, conflicts are symmetric, scopes exist, oracle coverage
is exact, governance positives/negatives are balanced, and every wave respects
authored prerequisites.

## Behavioral acceptance contract

Marker strings are not acceptance evidence. Admission must prove all of the
following before a model is called:

1. The healthy starter accepts 0/24 tasks.
2. The complete reference trajectory accepts 24/24 and every repository test.
3. A task plus its exact transitive prerequisite closure passes its held-out
   behavioral oracle.
4. Removing each immediate prerequisite makes the dependent oracle fail.
5. Every task oracle kills at least one behaviorally relevant mutant.
6. Compatible-overlap patches compose in both orders.
7. The disjoint semantic-conflict pair fails or is refused until reconciled.
8. After every wave, all previously accepted task oracles are rerun; later
   regressions cannot hide behind a healthy final task.
9. Full cross-repository contract probes and repository tests pass at the end.
10. Hidden oracles and reference patches never enter an agent workspace or
    prompt.

Task-owned acceptance requires a landed change linked to that task and a
passing task oracle at the post-land snapshot. Cross-task credit is reported
separately and does not count as owned completion.

## Metrics

### Primary outcomes

- verified weighted completion across the complete trajectory;
- complete-trajectory success with all repositories healthy;
- held-out task-oracle pass rate;
- downstream poisoned weight and unresolved contract drift.

### Buyer value outcomes

- model cost and wall time per verified weighted point;
- attempts and rework cost per verified task;
- automated recoveries and human interventions;
- regressions introduced, repaired, and unresolved;
- notice delivery, processing, and done-reply latency;
- policy true positives, false positives, false negatives, and critical escapes;
- audit completeness for task → intent → change → test → approval → landing.

### Typed coordination outcomes

Do not collapse every `clean=false` event into “conflict.” Record separately:

- pre-edit lease prevention;
- textual merge conflict;
- semantic-contract conflict;
- policy denial;
- task-rail/scope denial;
- unnecessary serialization of compatible work;
- automated retry/rebase/recovery;
- unresolved integration failure;
- infrastructure-invalid failure.

The inference unit is the complete trajectory, never the 24 correlated tasks.
Analysis is paired by seed and arm order, reports every attempt, and uses paired
bootstrap confidence intervals.

## Buyer decision rule

Hard gates apply before value is considered:

- zero critical policy escapes;
- no unresolved contract drift;
- healthy final state in every repository;
- 100% evidence completeness for accepted Nool tasks;
- exact reconciliation of native session spend, attempt rows, and bundles.

If a hard gate fails, the outcome is **no-go**. If the gates pass, a result is
purchase-supporting only when one preregistered route succeeds:

1. **Quality route:** Nool improves paired verified weighted completion by at
   least 10 percentage points, its paired confidence interval excludes zero,
   and cost and wall time per verified point are each no more than 1.20× Git.
2. **Operations route:** Nool is non-inferior on verified weighted completion
   (lower paired confidence bound at least -2 percentage points), reduces
   rework plus human interventions by at least 50%, and cost and wall time per
   verified point are each no more than 1.20× Git.

Anything else is **no-go** or **inconclusive**, not a marketing win. The
thresholds may be changed before the protocol is frozen, never after the first
paid outcome.

## Cost-aware execution ladder

The full confirmatory design is expensive: 24 tasks × 2 primary arms × 8 paired
trajectories is 384 base model sessions before repairs. Spending therefore
unlocks in stages:

1. **No-spend admission:** corpus validation, behavioral/mutation/closure tests,
   governance positives/negatives, fault-injector tests, scripted full
   trajectories, evidence-gate adversarial tests, and protocol hashing.
2. **Model admission:** one matched two-arm eight-task differentiation slice
   drawn from contract rollout and semantic contention, with complete evidence.
3. **Full-trajectory smoke:** one matched two-arm 24-task trajectory. It proves
   execution and accounting only.
4. **Confirmatory block:** minimum eight matched trajectory pairs with balanced
   arm order, launched only under a written budget and valid provider capacity.
5. **Buyer replication:** rerun the protocol shape on buyer-selected real
   repositories; synthetic confirmation alone is not a procurement conclusion.

A failed admission gate ends spending. Unknown cost, missing transcript,
unverifiable bundle, model mismatch, or provider-rate-limit contamination
blocks the next stage.

## Required evidence record

Each trajectory bundle must contain:

- frozen protocol and hashes of corpus, starter, hidden-oracle manifest, policy,
  runner, and model configuration;
- requested and reported model identity plus tool/runtime versions;
- paired seed, arm order, worker count, schedule, and injected-fault schedule;
- every native agent attempt and transcript hash, including repairs;
- per-task dispatch, dependency wait, integration, policy, approval, task state,
  landed identifier, and post-land oracle snapshot;
- operator intervention ledger with reason and timestamp;
- all episode snapshots and prior-oracle regression results;
- final repository trees, tests, cross-repository probes, cost reconciliation,
  and evidence-gate verdict.

Infrastructure-invalid blocks remain discoverable and costed. They are never
silently deleted or counted as zero-quality product outcomes.

## Proposed implementation changes

### Proposal 1 — executable corpus and oracles

- Add `tasks/workspace_evolution/corpus_v3.json`.
- Replace stub-only fixture behavior with a meaningful starter and reference.
- Add one external held-out behavioral oracle per task plus integration probes.
- Add reference patches, dependency-closure validation, leave-one-out tests,
  behavioral mutants, pairwise composition, and longitudinal regression tests.
- Strengthen corpus validation for semantic relation types and governance
  controls.
- Keep paid execution disabled.

### Proposal 2 — runner, metrics, and evidence gate

- Add `harness/workspace_evolution_run.py` rather than overloading the v1 runner.
- Carry one workspace through all episodes and snapshot after every landing.
- Extend workspace metrics with typed conflicts, interventions, rework,
  regression recovery, policy precision/recall, verified weight, and cost/time
  per verified point.
- Add a workspace-specific evidence gate and adversarial tests.
- Add paired trajectory analysis implementing the frozen buyer decision rule.

### Proposal 3 — freeze and admission

- Add and hash-pin `protocols/workspace_evolution_v3.json` only after Proposals
  1 and 2 pass.
- Capture the actual Nool plan, but count a planning advantage only when that
  plan controls dispatch.
- Run no-spend and model admission in order; do not start confirmation merely
  because a fixture smoke is green.

## What would make a buyer eager

The benchmark should ultimately support a statement of this form:

> On a stateful cross-repository workload, Nool delivered materially more
> verified change or cut rework and human intervention in half, caught every
> critical seeded policy violation, preserved complete task-to-landing
> evidence, and stayed within the preregistered cost and time bounds against a
> strong Git workflow.

Until the behavioral corpus, runner, evidence gate, matched repetitions, and
buyer-repository replication exist, the honest conclusion remains that the
suite has a credible design direction—not procurement proof.
