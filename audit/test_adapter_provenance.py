import importlib.util
from pathlib import Path
import types
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]


def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "harness/adapters" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class AdapterProvenanceTests(unittest.TestCase):
    def test_preflights_attest_to_concrete_isolation_mechanisms(self):
        fake = types.SimpleNamespace(stdout="tool 1.0\n", stderr="", returncode=0)
        for name in ("claude", "opencode"):
            with self.subTest(adapter=name):
                adapter = load(name)
                with patch.object(adapter.subprocess, "run", return_value=fake):
                    result = adapter.preflight()
                self.assertTrue(result["user_config_isolated"])
                self.assertTrue(result["isolation_mechanism"])
                self.assertEqual(result["adapter"], name)


if __name__ == "__main__":
    unittest.main()
