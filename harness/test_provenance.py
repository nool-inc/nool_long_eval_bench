import unittest
from pathlib import Path
import tempfile

from provenance import file_sha256, host_provenance, tree_sha256


class ProvenanceTests(unittest.TestCase):
    def test_host_provenance_is_complete_non_identifying_and_stable(self):
        first = host_provenance()
        second = host_provenance()
        required = {"os", "os_release", "architecture", "cpu", "logical_cpus",
                    "memory_bytes", "python", "monotonic_clock",
                    "monotonic_resolution_s", "configuration_sha256"}
        self.assertEqual(required, set(first))
        self.assertEqual(first, second)
        self.assertEqual(len(first["configuration_sha256"]), 64)
        self.assertGreater(first["logical_cpus"], 0)
        self.assertGreater(first["memory_bytes"], 0)
        self.assertNotIn("hostname", first)
        self.assertNotIn("username", first)

    def test_task_tree_hash_detects_path_and_content_drift(self):
        with tempfile.TemporaryDirectory() as parent:
            root = Path(parent)
            (root / "hidden").mkdir()
            target = root / "hidden/test.txt"
            target.write_text("oracle-v1")
            original = tree_sha256(root)
            self.assertEqual(len(file_sha256(target)), 64)
            target.write_text("oracle-v2")
            changed = tree_sha256(root)
            self.assertNotEqual(original, changed)
            target.rename(root / "hidden/renamed.txt")
            self.assertNotEqual(changed, tree_sha256(root))


if __name__ == "__main__":
    unittest.main()
