# Track C and decision-study harness

Drives coding-agent CLIs headlessly over `tasks/` in a 2×2 design
(VCS: git|nool × mode: single|multi). See the design spec (§3) for the
experimental controls; this file documents the adapter contract.

## Sonnet 4.6 admission

```bash
python3 scripts/with_bedrock_credentials.py -- python3 \
  harness/run_experiment.py --harness opencode \
  --model amazon-bedrock/us.anthropic.claude-sonnet-4-6 \
  --phase admission --tasks redux_go --cells all --seed 7
```

This is the required, capped Git/Nool permission pair. Track C is admission
only in protocol v5; its paired attempts and evidence bundles are recorded in
`results/trackc/admission_runs.jsonl` and `results/trackc/evidence/`.
Confirmatory inference is limited to the primary Track D comparison described
below.

## Sonnet 4.6 decision study

The frozen v5 decision asks whether Nool semantic task execution improves
owned acceptance by at least 10 percentage points while keeping cost per
owned acceptance and workflow time within 20% of the strong Git control.
It uses the pinned 60-ticket, high-contention `v3.1` corpus, 12 workers, and
20 paired seeds. The confirmatory contrast is
`git_competitive_sdd` vs `nool_tasks_sdd_aram`; both receive identical SDD
artifacts, while the Git control adds footprint scheduling, a CI/secret-gated
queue, and one conflict-recovery pass. The other two arms are run only in the
four-arm admission seed. The 12-ticket admission slice has 13 overlapping
ticket pairs; the full corpus has 122.
The four-arm admission order is shuffled from its pinned seed, and the two
confirmatory arm orders alternate evenly across the 20 pairs.

After the Track C admission pair passes, run the four-arm admission seed:

```bash
python3 scripts/with_bedrock_credentials.py -- python3 \
  harness/run_sdd_v3.py --phase admission
```

Only if all admission arms are execution-valid and have verified model
identity, transcripts, scoring, and evidence bundles may confirmatory runs
start:

```bash
python3 scripts/with_bedrock_credentials.py -- python3 \
  harness/run_sdd_v3.py --phase confirmatory
python3 analysis/decision_study.py \
  --protocol protocols/sdd_aram_v5_sonnet46.json \
  --output results/trackc/decision_analysis_v5.json
```

The sample-size plan is 20 pairs: an exact paired t sensitivity calculation
gives about 80.7% power for a 10-point paired effect at paired SD 0.15; SD 0.20
would require about 34 pairs. This comparison estimates the complete Nool
semantic-task workflow package against the strong Git workflow, not semantic
planning in isolation. The corpus is a pinned synthetic service workload, so
results should not be generalized to all production repositories. No comparable Sonnet 4.6 pilot estimates that
SD, so the protocol treats it as an assumption and the final decision can be
inconclusive. Each attempt remains in the raw run ledger; the analysis excludes
infrastructure-invalid attempts from quality inference and reports paired
bootstrap intervals. Every run bundle contains its transcript(s), hashes,
protocol, task corpus, CLI versions, and final workspace snapshot.

## Adapter contract

An adapter is a module in `adapters/` exposing:

```python
NAME: str
def preflight() -> dict          # CLI version / auth sanity; recorded per run
def run(workdir, prompt_text, model, max_turns, timeout_s,
        transcript_path, env) -> dict
```

`run()` must be blocking and headless, write the raw transcript to
`transcript_path`, and return a dict with at least: `exit_code`,
`timed_out`, `wall_ms`, `model_reported`, `num_turns`, `tool_calls`,
`tokens_in`, `tokens_out`, `cost_usd`. **Fields the CLI does not expose are
`None` — estimating is banned.** The tool allowlist must be identical across
arms (the workspace, not the tool set, is the manipulated variable).

**Environment isolation is mandatory.** The operator's user-level agent
configuration (plugins, skills, personal hooks, global memory files) must be
excluded from benchmark sessions; project/workspace-level configuration must
stay enabled, because the nool arm's workspace hooks are the treatment under
test. For Claude Code this is `--setting-sources project,local`. An early
batch without this was invalidated — see
`results/trackc/invalidated_2026-08-20_user-config-contamination/NOTE.md`.
Any new adapter must document the equivalent isolation mechanism for its CLI
before its data is analyzed.

Implemented: `claude` (Claude Code CLI, stream-json accounting),
`opencode` (opencode CLI ≥1.18, `run --format json` event accounting), and
`codex` (Codex CLI `exec --json`, workspace-write sandbox). Codex sessions
use a private `CODEX_HOME` with only the auth file copied in, plus
`--ignore-user-config` and `--ignore-rules`; workspace instructions remain
visible. The adapter honors the auth mode in that file: an active ChatGPT
login takes precedence over API-key variables inherited from the shell. It
reads Codex's top-level JSONL events for turns, completed tool items and token
usage. Cost stays `null` when the CLI does not emit it. Codex may also omit a
reported model field, so `model_reported` remains `null` in that case.

The first recorded Codex pilot used `gpt-5.6-luna`, the Luna slug exposed by
Codex CLI 0.152.1 on the test machine; `gpt-6-luna` was not in that CLI's
model list. The `redux_go` 2×2 pilot passed all four cells once. Its raw
transcripts have token usage, but the initial run records have null usage
fields because they were collected before the top-level event parser fix.
See [the results overview](../docs/findings/2026-11-01-benchmark-results.md)
for counts and the limits of this pilot.

Example:

```bash
python3 run_experiment.py --harness codex --model gpt-5.6-luna \
    --tasks redux_go --cells all --reps 1
```

To add gemini/pi: implement the same contract with that CLI's headless mode
and native usage accounting, then register it in `run_experiment.py:ADAPTERS`.

**opencode isolation mechanism:** user-level configuration is excluded by
pointing `XDG_CONFIG_HOME` at a throwaway directory for each session
(global agents/plugins/skills live under `~/.config/opencode`; auth lives
under the data dir and is unaffected). Project/workspace-level `.opencode`
config stays enabled. Two opencode-specific correctness notes recorded
2026-08-22: (a) opencode resolves its workspace from `--dir`/`$PWD` rather
than the process cwd — the adapter pins both to the ticket worktree;
(b) `max_turns` has no CLI equivalent, so the wall-clock timeout is the
only turn bound and `num_turns` is reported from observed step events.

## Multi-agent protocol

Sub-agents run in isolated git worktrees on branches `agent_1..K` with an
identical, task-authored decomposition (`spec_parts/`) in both arms, and
commit with git; the arms differ only at integration (`git merge` vs
`nool merge`, fixed order, no conflict resolution). Single-agent cells
exercise the full in-workspace workflow difference instead (nool init
installs its agent hooks there). Scoring copies `hidden_tests/` in only
after the agents are done: `go build ./...` then `go test ./...`.

## Fleet protocol

### SDD + ARAM paired protocol

`protocols/sdd_aram_v1.json` is a separate frozen experiment; it does not
retroactively relabel the coordination-only fleet-v4 results. Its primary pair
is `git_sdd` versus `nool_sdd_aram`. Both receive byte-identical, task-authored
constitution/spec/plan/tasks artifacts under `.benchmark-sdd/`. The Git arm
uses the strong scheduled CI/secret-gated queue; the Nool arm uses leases and
merge plus an active ARAM credential policy pack with allow/deny fixtures.

Run the deterministic pipeline smoke with:

```bash
python3 harness/fleet_run.py --harness scripted --model scripted \
  --protocol protocols/sdd_aram_v2.json \
  --arms git_sdd,nool_sdd_aram,nool_tasks_sdd_aram \
  --workers 2 --tickets tickets.json \
  --limit 2 --seed 7
```

Scripted records remain plumbing evidence only. Real-model inference requires
at least ten paired repetitions, the same supported model and budgets, and the
full corpus. Run records include the SDD artifact hash, ARAM policy hash, and
fixture verdicts. The treatment records that its local editor contract is not
a trusted-issuer authority test; authority enforcement belongs in a separate
governance battery.

Protocol v2 adds `nool_tasks_sdd_aram`. It keeps the same Markdown SDD bundle,
Nool coordination, and active ARAM treatment as `nool_sdd_aram`, then imports
each feature into a real Nool task. Every mapping records the Markdown source
paths and SHA-256, declared code scope, `.benchmark-sdd` rails, task ID, state
transitions, and the landed Knot used to finish it. Compare
`nool_sdd_aram` versus `nool_tasks_sdd_aram` to isolate the task-ledger layer.

`fleet_run.py` records two acceptance values for every ticket. `acceptance`
is the existing end-state result: its hidden test on final `main`.
`acceptance_conditional` runs that same test at the exact commit where the
ticket landed; `null` means the ticket never landed. The second metric is the
score-attribution measure: a later poisoned merge cannot turn one event into
many ticket failures.

The `git_retry` arm is the ordinary git baseline plus exactly one automated
conflict recovery pass. It first rebases the existing ticket branch on
current `main`; if that conflicts, it starts one fresh agent attempt from
current `main` and integrates it once. Further conflicts are losses. Its
retry facts and any second agent cost are kept in the run record.

`git_competitive` is the v4 primary control: it combines footprint scheduling,
the CI/secret-gated queue, and that same single recovery pass. Under noisy
footprints, missed overlaps can still collide and exercise recovery. This is
the conventional workflow Nool must beat for a product-level claim.

For footprint robustness, run a scheduling arm with `--fp-noise-drop P` and
`--fp-noise-add Q` (both probabilities in `[0,1]`) plus a recorded
`--fp-noise-seed`. The former independently removes declared files; the
latter adds one unrelated corpus file to a ticket. `footprint_noise` stores
the original and perturbed footprints per ticket. Results also include
`throughput_accepted_per_min`, computed from end-state accepts and measured
dispatch-to-completion wall time. The conditional rescoring pass is excluded
from that timing.

Corpus v3.1 marks eight behavioral tickets as `tier: "ambiguous"`: their
prompts state observable outcomes while hidden tests define the contract,
without dictating a new function signature or implementation. Select just
that deployment-relevant tier with `--tier ambiguous`; older corpus files are
implicitly `prescriptive`.

For another language or imported benchmark, pass `--task-root tasks/<name>`.
The task's corpus JSON defines argument-array `build`, `test`, and `accept`
commands; the last contains `{ticket}`. The runner records those commands and
the corpus's `repository`, `language`, `source_kind`, and
`footprint_source`, plus the SHA-256 of
the frozen protocol selected by `--protocol`. Validate new corpora with:

```bash
python3 harness/validate_protocol.py tasks/<name>/<tickets-file>.json
```

Shared CI, ownership, and policy documents are committed before arm setup so
every agent worktree sees them. The built-in Go corpus keeps its original
Go-specific policy; other languages receive a command-derived neutral policy.
Files an imported starter already ships are kept as-is (never overwritten),
so the treatment stays deterministic per corpus and identical across arms.

`--harness scripted` runs the deterministic no-LLM adapter
(`adapters/scripted.py`): real minimal solutions for the v1-corpus tickets,
with t3/t7 built to conflict textually so the merge, CI-gate, lease, and
retry paths are all reachable at zero cost. Its records go to
`results/trackc/validation_runs.jsonl`, never `fleet_runs.jsonl` — they
validate harness plumbing and are excluded from evidence by protocol rule
(`exclude_scripted_adapter_from_evidence`). Every arm has at least one
recorded scripted validation run.

### Nool as the orchestrator: `nool_code_fleet` and `nool_quorum`

Every other arm is orchestrated by this harness: it launches the agents
(Claude Code or OpenCode) and calls Nool only for leases, isolation and
landing. These two arms hand orchestration to Nool:

- `nool_code_fleet` — the whole backlog is one `nool code --fleet` run, one
  `--fleet-task id=<footprint>: <ticket>` per ticket, `--width N`. Nool
  plans the waves, runs each child session in its own worktree, verifies,
  reviews, lands in dependency order and runs one integrated check.
- `nool_quorum` — one `nool fleet start --isolation worktree --nodes
  <footprint>` per ticket, up to N at once. Nool files the builder's lease
  (exit 3 = held elsewhere, re-queued), runs it in its own worktree, asks
  one reviewer (same model) and promotes on approval. The builder lands its
  own work with `nool propose` through `shell.exec`.

Both drive the model through Nool's own agent loop, not the harness
adapter, so the agent harness differs from the other arms: compare them as
"Nool end to end", not as a Nool-vs-git ablation. Pass the model id Nool
uses with `--nool-model` (default: `--model`) and, for `nool_quorum`, the
executor with `--nool-executor openrouter|claude-sdk`. Their Nool processes
run under a throwaway `HOME` holding only `~/.nool/{config,credentials}.toml`
and the identity key, so the operator's `~/.claude`, `~/.codex` and
`~/.gemini` instruction files never reach a benchmark agent (Nool bug
b247a6de).

`--harness scripted` works for both: `adapters/nool_model_stub.py` serves an
OpenAI-compatible endpoint on localhost that replays the scripted
solutions, so both arms run end to end at $0 (8/8 accepted on the v1
corpus, 2026-10-15, nool 7.20.0).

Known 7.20.0 limits these arms work around, each a filed Nool bug:
`nool_quorum` appends `[tools.shell]` and `[harness.sandbox]` write paths
(the repo's `.nool`, `.git` and `/dev`) because the builder's jail
otherwise refuses its own `nool propose` and every ticket ends
`nothing-to-land` while `fleet start` still reports success (c910ff6f,
ae592af1). `nool fleet plan --run` is not used: it gives each builder only
the task id as its prompt (4c9a1270). And while the operator's shared
`nool-daemon` runs, any Nool arm's setup registers its workspace with it
despite `NOOL_NO_DAEMON` and `preflight_isolation` refuses the run
(59fb39bc).
