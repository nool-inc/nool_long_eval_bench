import json
from pathlib import Path
import tempfile
import unittest

from attempt_ledger import attempt_finished, attempt_started


class AttemptLedgerTests(unittest.TestCase):
    def test_start_and_failure_are_durable_and_identifiable(self):
        with tempfile.TemporaryDirectory() as parent:
            path = Path(parent) / "attempts.jsonl"
            record = {
                "run_id": "r1", "arm": "nool", "harness": "claude",
                "model": "pinned", "protocol": {"sha256": "p"},
                "corpus_sha256": "c" * 64, "task_artifacts_sha256": "a" * 64,
            }
            attempt_started(path, record)
            attempt_finished(path, "r1", False, "RuntimeError")
            events = [json.loads(line) for line in path.read_text().splitlines()]
            self.assertEqual([event["event"] for event in events],
                             ["attempt_started", "attempt_finished"])
            self.assertEqual(events[-1]["outcome"], "failed_before_record")
            self.assertEqual({event["run_id"] for event in events}, {"r1"})


if __name__ == "__main__":
    unittest.main()
