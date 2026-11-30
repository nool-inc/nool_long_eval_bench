# Sonnet 4.6 decision study — preregistration and admission status

## Decision question

Under realistic, high-contention work, does Nool's semantic task workflow
increase correctly accepted work enough to justify its added cost and latency?
The adoption threshold is a paired owned-acceptance improvement of at least
10 percentage points, with cost per owned acceptance and workflow time each no
more than 20% above the Git control.

## Design changes before confirmatory spending

The Qwen runs remain invalid for product comparison. The earlier Sonnet v4
draft is superseded before confirmatory collection; this study is frozen as
protocol v5 and must not be pooled with Qwen or earlier pilots.

The SDD-specific 12-ticket corpus was not retained for confirmation: its task
footprints overlap in only one of 66 possible pairs. The pinned `v3.1` corpus
has 60 tickets and 122 overlapping pairs. Its first 12 tickets, used only for
the four-arm admission seed, have 13 overlapping pairs.

To focus the $600 cap on the decision, confirmatory spending is restricted to
`git_competitive_sdd` versus `nool_tasks_sdd_aram`, with 12 workers, identical
SDD inputs/tasks/model/harness, paired seeds, and alternating arm order. The
Git control uses footprint scheduling, a CI/secret-gated queue, and one
conflict-recovery pass. The other two arms are exercised in the admission seed
but are not confirmatory contrasts.
The four-arm admission order is shuffled from its pinned seed; confirmatory
order alternates evenly across the 20 pairs.
Track C is limited to the required single-agent Git/Nool permission pair;
Track B is not being rerun as part of this decision study.

The primary contrast estimates the complete Nool semantic-task workflow
package against the strong Git workflow; it does not isolate semantic
planning from Nool task-ledger/governance features. The pinned workload is a
synthetic service corpus, which limits generalization to production
repositories.

## Sample-size rationale

The actionable effect is +10 percentage points in the run-level share of
owned accepted tickets. At two-sided alpha 0.05, paired t sensitivity
calculations give:

| Assumed paired SD | Pairs for approximately 80% power | Power with 8 pairs | Power with 20 pairs |
|---:|---:|---:|---:|
| 0.10 | 10 | 68.1% | 98.9% |
| 0.15 | 20 | 37.1% | 80.7% |
| 0.20 | 34 | 23.2% | 56.5% |

There is no directly comparable Sonnet 4.6 paired pilot from which to estimate
the SD. The 0.15 planning value is therefore an explicit assumption, not an
empirical estimate; the analysis reports paired bootstrap intervals and may
conclude that the result is inconclusive. The 20-pair design is a decision
between that uncertainty and the fixed spend cap, not a claim that every
plausible variance is resolved.

## Admission and evidence gates

Admission is staged:

1. Verify the exact OpenCode/Bedrock model identity, the 600-second credential
   window and refresh setup, and the required shell permissions.
2. Complete one paired Git/Nool permission task.
3. Complete one four-arm Track D seed on the high-contention 12-ticket slice.
4. Start the 20 confirmatory pairs only if all admission attempts have
   successful execution, exact model identity, scoring, transcripts, and
   verified evidence bundles.

Infrastructure-invalid attempts remain in the ledgers and shared spend
accounting but are excluded from agent-quality estimates. Each run's archive
contains the frozen protocol, task tree and hashes, transcript(s) and hashes,
CLI versions, final workspace snapshot, and run metadata. A missing transcript,
unknown run cost, or unverifiable bundle blocks subsequent runs.

The total paid-run cap remains $600, including the $0.106364 permission smoke
already recorded. The successful smoke is explicitly adjudicated from the raw
transcript and sanitized session export: all four required commands exited 0,
and the export reports exactly the pinned Bedrock model. The source JSONL row's
parser defect is preserved and documented in
`results/trackc/permission_smoke_adjudication.json`. Its raw transcripts and
sanitized export are bundled in
`results/trackc/evidence/permission-smoke-preflight.tar.gz`. This preflight
predates v5 and has no final workspace snapshot; it is not product-comparison
evidence. The new formal admission runs must satisfy the complete v5 evidence
contract.

## Status

The pre-v5 permission/model smoke is verified as a preflight, and credential
refresh validation passed beyond the 600-second session maximum. The old smoke
is not v5 admission or benchmark outcome evidence because it lacks the v5
protocol and final workspace snapshot. A v5 model/permission check, the formal
Track C Git/Nool pair, the Track D admission seed, and confirmatory pairs remain
pending. The Qwen comparison remains invalid; no Sonnet product comparison
result is currently available.
