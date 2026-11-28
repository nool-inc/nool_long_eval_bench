# External evidence gate

`evidence_gate.py` is an independent, fail-closed audit boundary between raw
fleet records and any externally presented comparison. It does not import the
runner, its scorers, or the analysis code, so a shared implementation bug
cannot make both collection and admissibility agree accidentally.

Run it before producing a table or claim:

```bash
python3 audit/evidence_gate.py \
  --results results/trackc/fleet_runs.jsonl \
  --protocol protocols/fleet_v4.json \
  --attempt-ledger results/trackc/attempts_v2.jsonl \
  --profile efficacy \
  --artifact tasks/fleet_service/tickets_v3.json \
  --output work/external-evidence-audit.json
```

Exit `0` means at least one exactly stratified primary-comparison cell has the
protocol's required number of independent **runs per arm**. Exit `2` means the
bundle is invalid; exit `3` means structurally valid but underpowered. An exit
`0` is deliberately described as “admissible for cell-level inference,” not
“Nool wins.” The report embeds SHA-256 hashes and byte lengths for the results,
protocol, and supporting artifacts.

Profiles are claim-specific:

- `efficacy` permits unknown monetary cost but never converts it to zero.
- `economics` requires every native agent cost and the run total to reconcile.
- `performance` additionally requires recorded host OS, architecture, CPU,
  logical CPU count, and memory. Results without those facts cannot support a
  performance comparison.

The gate rejects protocol hash drift, duplicate run IDs, missing provenance,
unproven user-configuration isolation, unreported actual models, timestamp and
throughput inconsistencies, incomplete ticket accounting, malformed final
health, weakened repetition thresholds, and unreconciled economics. Scripted
adapter rows are excluded only because the frozen protocol explicitly says
they validate plumbing rather than provide product evidence.

Run the adversarial tests with:

```bash
python3 -m unittest discover -s audit -p 'test_*.py' -v
```

## What this does not establish

The audit does not make the acceptance oracle independent, prove that every
attempted process produced a record, establish external replication, or turn a
synthetic workload into a buyer workload. Those require, respectively:

1. acceptance tests owned and mutation-tested by a party other than the
   product team;
2. a durable start/end attempt ledger written outside the benchmark process;
3. a second operator and environment reproducing the frozen protocol; and
4. pinned brownfield tasks selected before either arm is run.

Those limitations stay in the machine-readable `claim_limit` and must remain
beside any externally reported result.

Hardened records declare `evidence_schema: fleet-run/v2`. Earlier records in
the append-only ledger are reported as `LEGACY_SCHEMA_PRE_GATE` and never
pooled with them. This is a schema boundary, not a date or outcome filter:
future failed runs receive the same schema and therefore cannot disappear from
the audit merely because their outcome is unfavorable.

The harness writes a separate, fsync-backed `attempts_v2.jsonl` start/end
ledger. The gate requires exactly one start and terminal event per hardened
record and rejects interrupted or failed attempts that produced no result.
