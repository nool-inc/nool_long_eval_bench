import json
import tempfile
import unittest
from pathlib import Path

from preflight import validate


class WorkspacePreflightTests(unittest.TestCase):
    def plan(self, waves, width):
        temp = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False)
        json.dump({"waves": waves, "parallel_width": width}, temp)
        temp.close()
        self.addCleanup(Path(temp.name).unlink, missing_ok=True)
        return temp.name

    def test_authored_fixture_passes_unpaid_admission(self):
        validate()

    def test_singleton_observed_plan_is_refused(self):
        singleton = [[f"w10{i}"] for i in range(1, 7)]
        with self.assertRaises(SystemExit):
            validate(observed_plan=self.plan(singleton, 1))

    def test_expected_parallel_plan_passes(self):
        waves = [["w101"], ["w102"], ["w103", "w104"],
                 ["w105", "w106"]]
        validate(observed_plan=self.plan(waves, 2))

    def test_draft_protocol_refuses_paid_execution(self):
        waves = [["w101"], ["w102"], ["w103", "w104"],
                 ["w105", "w106"]]
        with self.assertRaises(SystemExit):
            validate(observed_plan=self.plan(waves, 2), paid=True)


if __name__ == "__main__":
    unittest.main()
