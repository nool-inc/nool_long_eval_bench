import hashlib
import json
import tarfile
import tempfile
import unittest
from pathlib import Path

from evidence import create_run_bundle


class EvidenceBundleTests(unittest.TestCase):
    def test_bundle_contains_hashed_inputs_transcript_and_clean_snapshot(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            task = root / "task"
            workspace = root / "workspace"
            protocol = root / "protocol.json"
            transcript = root / "transcript.jsonl"
            output = root / "evidence"
            task.mkdir()
            workspace.mkdir()
            (task / "spec.md").write_text("frozen task")
            (workspace / "main.go").write_text("package main")
            (workspace / ".nool").mkdir()
            (workspace / ".nool" / "identity.key").write_text("secret")
            (workspace / ".env").write_text("secret")
            protocol.write_text('{"status":"frozen"}')
            transcript.write_text('{"type":"step_finish"}\\n')
            bundle = create_run_bundle(
                "run-1", {"run_id": "run-1"}, workspace, task, protocol,
                [transcript], output, root)

            bundle_path = root / bundle["evidence_bundle_path"]
            digest = hashlib.sha256(bundle_path.read_bytes()).hexdigest()
            self.assertEqual(bundle["evidence_bundle_sha256"], digest)
            with tarfile.open(bundle_path, "r:gz") as archive:
                names = set(archive.getnames())
                self.assertIn("manifest.json", names)
                self.assertIn("workspace/main.go", names)
                self.assertIn("task/spec.md", names)
                self.assertIn("protocols/protocol.json", names)
                self.assertIn("transcripts/transcript.jsonl", names)
                self.assertNotIn("workspace/.nool/identity.key", names)
                self.assertNotIn("workspace/.env", names)
                manifest = json.load(archive.extractfile("manifest.json"))
            self.assertEqual(manifest["run_id"], "run-1")
            self.assertEqual(len(manifest["transcripts"]), 1)
            self.assertEqual(manifest["task"]["files"][0]["sha256"],
                             hashlib.sha256(b"frozen task").hexdigest())


if __name__ == "__main__":
    unittest.main()
