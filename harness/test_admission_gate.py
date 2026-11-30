import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from admission_gate import verify_trackc_admission, verify_trackd_admission


class AdmissionGateTests(unittest.TestCase):
    def _record(self, root, **fields):
        evidence = root / f"{fields['run_id']}.tar.gz"
        evidence.write_bytes(b"evidence")
        return {
            "attempt_classification": "valid_agent_success",
            "execution_ok": True,
            "evidence_transcript_count": 1,
            "evidence_bundle_path": evidence.name,
            "evidence_bundle_sha256": hashlib.sha256(
                evidence.read_bytes()).hexdigest(),
            **fields,
        }

    def test_trackc_requires_paired_git_nool_attempts(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ledger = root / "runs.jsonl"
            records = [
                self._record(
                    root, run_id="git", phase="admission", task="task-a",
                    cell="single_git", pair_id="pair-a",
                    model_requested="model",
                    protocol={"id": "protocol"}),
                self._record(
                    root, run_id="nool", phase="admission", task="task-a",
                    cell="single_nool", pair_id="pair-a",
                    model_requested="model",
                    protocol={"id": "protocol"}),
            ]
            ledger.write_text("".join(json.dumps(row) + "\n"
                                      for row in records))

            ready, reason = verify_trackc_admission(
                ledger, "protocol", "model", ["task-a"],
                ["single_git", "single_nool"], root)

            self.assertTrue(ready, reason)

    def test_trackd_requires_one_evidence_complete_paired_arm_set(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ledger = root / "fleet_runs.jsonl"
            arms = ["git_sdd", "git_speckit"]
            records = [
                self._record(
                    root, run_id=arm, phase="admission", arm=arm,
                    pair_id="pair-a", model="model",
                    protocol={"id": "protocol"})
                for arm in arms
            ]
            ledger.write_text("".join(json.dumps(row) + "\n"
                                      for row in records))

            ready, reason = verify_trackd_admission(
                ledger, "protocol", "model", arms, root)

            self.assertTrue(ready, reason)


if __name__ == "__main__":
    unittest.main()
