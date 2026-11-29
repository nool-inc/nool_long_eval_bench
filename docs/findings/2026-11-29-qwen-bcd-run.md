# OpenCode/Qwen Track C and D audit — 2026-11-29

## Decision

The 2026-11-29 Track C and Track D runs do not support a Git-versus-Nool
product claim.

- Track C completed 20 valid model executions but suffered a permission-policy
  defect and a severe floor effect. It is invalid for product comparison.
- Track D produced no complete four-arm pair. Its frozen stopping rule halted
  execution on credential and model/runtime errors. It is incomplete.
- Every attempt remains in the raw ledger. Infrastructure-invalid attempts are
  reported rather than deleted or outcome-rerun.

The raw Qwen records and the credential-safe launcher were pushed on branch
`qwen-bcd-results` at Nool knot `18dfc552`. The OpenCode worker-state isolation
fix was pushed on branch `opencode-worker-isolation-fix` at knot `fb0ec744`.
The branches remain separate from main while unrelated local edits overlap the
same harness and result files.

## Track C: observed results

The model/runtime was OpenCode 1.4.7 with
`amazon-bedrock/qwen.qwen3-coder-next`. Each cell used five repetitions.

| Cell | Executions | Hidden tests passed | `go build` passed with hidden tests present | Recorded model cost |
|---|---:|---:|---:|---:|
| Single agent + Git | 5/5 | 0/5 | 3/5 | $0.3381 |
| Single agent + Nool | 5/5 | 0/5 | 4/5 | $0.3618 |
| Multi-agent + Git | 5/5 | 0/5 | 1/5 | $0.3638 |
| Multi-agent + Nool | 5/5 | 0/5 | 5/5 | $0.4059 |
| **Total** | **20/20** | **0/20** | — | **$1.4696** |

One additional multi-agent Nool attempt failed when its AWS session token
expired. It is retained in the ledger and excluded from the 20 executions
above.

The acceptance failures were not one uniform bug. They included incomplete
public APIs, invalid generic operations, middleware behavior errors,
unsubscribe errors, panics, and missing symbols after integration.

### Permission-policy defect

The OpenCode adapter authored its Bash permission map in this order:

```text
go build *  -> allow
go test *   -> allow
go vet *    -> allow
gofmt *     -> allow
git *       -> allow
nool *      -> allow
*           -> ask
```

OpenCode uses the last matching permission rule. The final catch-all therefore
overrode the preceding allows. In headless execution, approval requests were
automatically rejected. Run records show rejections for `go build ./...`,
`git status`, `git branch`, file inspection, and other routine operations.

This defect was shared across Git and Nool cells, but it prevented the agents
from reliably validating their work and contributed to the 0/20 floor. Equal
handicapping does not make the result useful: a benchmark with no accepted
outcomes cannot estimate the treatment effect. OpenCode documents both the
last-match rule and the V1-to-V2 permission-schema change in its
[permission documentation](https://opencode.ai/docs/permissions) and
[migration guide](https://opencode.ai/docs/migrate-v1).

### Multi-agent integration

Git integrated both branches cleanly in all five multi-agent repetitions, but
the integrated implementations still failed acceptance.

Nool integration outcomes by repetition were:

```text
rep 0: 1/2 branches integrated
rep 1: 1/2 branches integrated
rep 2: 0/2 branches integrated
rep 3: 1/2 branches integrated
rep 4: 1/2 branches integrated
```

The Track C runner recorded only exit code and clean/conflicted state; it
discarded `nool merge` output. Therefore the exact Nool refusal reasons cannot
be audited. Missing middleware APIs in final trees are consistent with the
second branch not landing, but attribution beyond that is not supported by
the retained evidence.

### Missing transcript evidence

The result records reference per-agent JSONL transcripts inside an isolated
try worktree. Those transcript files were ignored by Git and were removed with
the worktree before a SHA-256 manifest was created. The summary records remain,
but the run is not transcript-auditable. This independently prevents using the
run as external evidence.

## Track D: attempt history

The frozen v3 schedule required eight paired seeds and four arms per seed:

```text
Git + static SDD
Git + dependency-aware SDD
Nool + SDD + ARAM
Nool tasks + semantic plan + SDD + ARAM
```

No seed completed all four arms. Only seed 7 began.

| Attempt | Execution status | Owned acceptance | Why it stopped or was invalidated |
|---|---|---:|---|
| Git + static SDD | valid arm, pair later invalidated | 3/12 | Following arm failed infrastructure |
| Git + dependency-aware SDD | invalid | 2/12 | AWS credential provider failed after the first wave |
| Git + static SDD retry | valid arm, pair later invalidated | 2/12 | Nool arm later failed infrastructure |
| Git + dependency-aware SDD retry | valid arm, pair later invalidated | 9/12 | Nool arm later failed infrastructure |
| Nool + SDD + ARAM | invalid | 2/12 | AWS session token expired during a 394-second agent attempt |
| Git + static SDD retry | invalid | 3/12 | OpenCode repeated-tool-call (`doom_loop`) approval was auto-rejected |
| Nool semantic-task arm | not reached | — | Schedule already halted |

The preregistered rule invalidates the entire pair after an infrastructure
failure. Consequently, the apparently large 2/12 versus 9/12 difference is
diagnostic only and must not be presented as a comparison.

### What the Nool merge errors meant

Track D retained merge tails, unlike Track C. Many apparent Nool merge errors
were not semantic-conflict findings. Their tails reported:

```text
Semantic convergence checked (no same-symbol collisions)
Already up to date.
nothing to commit, working tree clean
Merge passed its integrity check but git commit failed.
```

Those entries indicate a no-op branch: there was no landable change to commit.
They should be classified separately from semantic conflicts, policy refusals,
and integration-test failures.

The last halt was initially described as Qwen requesting a nonexistent tool.
The more accurate interpretation is that OpenCode's repeated-tool-call guard
requested `doom_loop` approval, which a headless client rejected. The protocol
requires halting on model/runtime errors, so continuing would have violated the
frozen stopping rule.

## Required gates before another paid run

1. Generate the catch-all permission rule first and the specific allows last,
   using the schema required by the pinned OpenCode version.
2. Add a headless permission smoke that proves `go build`, `go test`,
   `git status`, and the required Nool commands execute without prompting.
3. Preserve Track C merge stdout/stderr and classify no-op, conflict, policy,
   and validation failures separately.
4. Reject no-op agent branches before integration and report them as agent
   failures, not merge failures.
5. Persist transcripts or their content hashes before deleting any worktree;
   make transcript-manifest verification an admission gate.
6. Exercise AWS credential refresh longer than the maximum agent timeout.
7. Run one complete four-arm seed as a paid admission batch. Begin the eight
   confirmatory pairs only if every arm has valid model identity, credentials,
   transcripts, permission behavior, and scoring artifacts.
8. Freeze a new protocol version. Do not pool corrected runs with the records
   described here.

## Audit disposition

```text
Track C  INVALID     permission defect + floor effect + missing transcripts
Track D  INCOMPLETE  zero complete pairs + required infrastructure/model halt
```

The correct outcome of this run is not a vendor comparison. It is a set of
reproducible admission failures that must be fixed before the next paid study.
