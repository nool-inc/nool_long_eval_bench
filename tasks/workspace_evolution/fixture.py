"""Deterministically materialize the four-repository evolution workspace."""

from pathlib import Path
import json

REPOS = {
    "billing-api": ["src/routes.js", "src/events.js", "src/config.js",
                    "src/charge-command.js", "src/idempotency.js"],
    "checkout-web": ["src/billing.js", "src/money.js", "src/retry-policy.js"],
    "usage-reports": ["src/billing.js", "src/normalize-charge.js",
                      "src/event-consumer.js"],
    "fraud-worker": ["src/charge-risk.js", "src/event-decoder.js"],
}


def materialize(root, reference=False):
    root = Path(root)
    for repo, files in REPOS.items():
        base = root / repo
        (base / "test").mkdir(parents=True, exist_ok=True)
        (base / "package.json").write_text(json.dumps({
            "name": repo, "type": "module",
            "scripts": {"test": "node --test"}}, indent=2) + "\n")
        (base / "test" / "baseline.test.js").write_text(
            "import test from 'node:test';\nimport assert from 'node:assert/strict';\n"
            "test('fixture loads', () => assert.equal(1, 1));\n")
        for rel in files:
            path = base / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("export const baseline = true;\n")
    if reference:
        markers = reference_markers()
        for task_id, (repo, rel, marker) in markers.items():
            path = root / repo / rel
            with path.open("a") as out:
                out.write(f"export const accepted_{task_id} = {json.dumps(marker)};\n")
    return root


def reference_markers():
    """Independent task markers used by the mutation-tested hidden scorer."""
    corpus = json.loads((Path(__file__).parent / "corpus_v2.json").read_text())
    result = {}
    for episode in corpus["episodes"]:
        for task in episode["tasks"]:
            result[task["id"]] = (task["repository"], task["footprint"][0],
                                  f"workspace-evolution:{task['id']}:accepted")
    return result
