import unittest

from protocol import REPO, load_protocol
from run_sdd_v3 import trackd_admission_order


class TrackDScheduleTests(unittest.TestCase):
    def test_admission_order_is_seeded_and_contains_all_required_arms(self):
        protocol, _, _ = load_protocol(
            REPO / "protocols" / "sdd_aram_v5_sonnet46.json")
        admission = protocol["admission"]

        first = trackd_admission_order(admission)
        second = trackd_admission_order(admission)

        self.assertEqual(first, second)
        self.assertCountEqual(first, admission["track_d_required_arms"])
        self.assertNotEqual(first, admission["track_d_arm_order"])


if __name__ == "__main__":
    unittest.main()
