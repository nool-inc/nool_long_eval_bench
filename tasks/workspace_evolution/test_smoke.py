import unittest

from smoke import smoke


class SmokeTests(unittest.TestCase):
    def test_frozen_plan_and_reference_fixture_pass_admission(self):
        result = smoke()
        self.assertEqual(result["starter_accepted"], 0)
        self.assertEqual(result["reference_accepted"], result["tasks"])
        self.assertTrue(result["workspace_health"])
        self.assertGreater(result["nool_plan_waves"], 0)


if __name__ == "__main__":
    unittest.main()
