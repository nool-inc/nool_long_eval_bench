"""Shared spend ledger for the Sonnet 4.6 Bedrock study."""

import json
from pathlib import Path


REPO = Path(__file__).resolve().parent.parent
SPEND_LEDGER = REPO / "results" / "trackc" / "sonnet46_spend.jsonl"


def recorded_spend(protocol_id, model, path=SPEND_LEDGER):
    total = 0.0
    unknown_cost_runs = []
    path = Path(path)
    if not path.exists():
        return total, unknown_cost_runs
    with path.open() as stream:
        for line_number, line in enumerate(stream, start=1):
            try:
                record = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(
                    f"invalid spend ledger JSON at {path}:{line_number}") from exc
            if (record.get("protocol_id") != protocol_id
                    or record.get("model") != model):
                continue
            cost = record.get("cost_usd")
            if cost is None:
                unknown_cost_runs.append(record.get("run_id", f"line-{line_number}"))
            else:
                total += float(cost)
    return total, unknown_cost_runs


def record_spend(protocol_id, model, run_id, cost_usd, classification,
                 path=SPEND_LEDGER):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    record = {
        "protocol_id": protocol_id,
        "model": model,
        "run_id": run_id,
        "cost_usd": cost_usd,
        "attempt_classification": classification,
    }
    with path.open("a") as stream:
        stream.write(json.dumps(record, sort_keys=True) + "\n")
