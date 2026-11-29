#!/usr/bin/env python3
"""Recompute preregistered Qwen3 Coder Next Bedrock list-price equivalents."""

import argparse
import json
from pathlib import Path


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--results", default="results/trackc/fleet_runs.jsonl")
    parser.add_argument("--protocol", default="protocols/sdd_aram_v3.json")
    args = parser.parse_args()
    protocol = json.loads(Path(args.protocol).read_text())
    rates = protocol["published_token_price_estimator"]
    for line in Path(args.results).read_text().splitlines():
        row = json.loads(line)
        if (row.get("protocol") or {}).get("id") != protocol["protocol_id"]:
            continue
        agents = row.get("agents") or {}
        tokens = {
            "input": sum((a.get("tokens_in") or 0) for a in agents.values()),
            "output": sum((a.get("tokens_out") or 0) for a in agents.values()),
        }
        price = round((tokens["input"] * rates["rates"]["input"]
                       + tokens["output"] * rates["rates"]["output"])
                      / 1_000_000, 6)
        print(json.dumps({
            "run_id": row["run_id"], "arm": row["arm"], "tokens": tokens,
            "list_price_usd": price,
            "source": rates["source"], "rates_as_of": rates["rates_as_of"],
            "interpretation": rates["billing_disclaimer"],
        }, sort_keys=True))


if __name__ == "__main__":
    main()
