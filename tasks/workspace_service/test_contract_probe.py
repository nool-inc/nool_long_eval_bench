import subprocess
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parent


class ContractProbeTests(unittest.TestCase):
    def test_starter_provider_and_callers_agree(self):
        completed = subprocess.run(
            ["node", str(ROOT / "acceptance" / "contract_probe.mjs"),
             str(ROOT / "starter")], capture_output=True, text=True)
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
        self.assertIn('"provider":"/v1/charges"', completed.stdout)


if __name__ == "__main__":
    unittest.main()
