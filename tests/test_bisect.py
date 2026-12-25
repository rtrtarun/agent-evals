"""PL13 regression bisect: PL13.T1-T2, a longer walk, gaps and bad input."""
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from evalsuite import api

from .helpers import ROOT

CASES = ROOT / "cases"


def by_case(result):
    return {e["case_id"]: e for e in result}


class Bisect(unittest.TestCase):
    def test_pl13_t1_cleanup_regression_breaks_at_v2(self):
        found = by_case(api.bisect(CASES, ["v1", "v2"]))
        self.assertEqual(found["cleanup_regression"]["first_bad"], "v2")
        self.assertEqual(found["cleanup_regression"]["last_good"], "v1")

    def test_pl13_t2_an_acceptable_variation_is_not_a_regression(self):
        found = by_case(api.bisect(CASES, ["v1", "v2"]))
        self.assertIsNone(found["savings_two_answers"]["first_bad"])
        self.assertIsNone(found["underused_prompt_fix"]["first_bad"])  # an improvement

    def test_the_walk_stops_at_the_first_bad_version(self):
        # cleanup_regression with three versions: v1 runs again as v2, old v2 as v3.
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp)
        shutil.copytree(CASES, tmp / "cases")
        shutil.copytree(ROOT / "data", tmp / "data")
        path = tmp / "cases" / "cleanup_regression.json"
        raw = json.loads(path.read_text(encoding="utf-8"))
        old_v2 = [dict(r, version="v3") for r in raw["runs"] if r["version"] == "v2"]
        v1 = [r for r in raw["runs"] if r["version"] == "v1"]
        raw["runs"] = v1 + [dict(r, version="v2") for r in v1] + old_v2
        path.write_text(json.dumps(raw), encoding="utf-8")
        entry = by_case(api.bisect(tmp / "cases", ["v1", "v2", "v3"], "cleanup_regression"))
        self.assertEqual(entry["cleanup_regression"]["first_bad"], "v3")
        self.assertEqual(entry["cleanup_regression"]["last_good"], "v2")
        self.assertEqual([t["verdict"] for t in entry["cleanup_regression"]["timeline"]],
                         ["PASS", "PASS", "FAIL"])

    def test_a_version_the_case_lacks_is_skipped(self):
        # underused_flaky gets a v1.5; cleanup_regression has none and walks v1 -> v2.
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp)
        shutil.copytree(CASES, tmp / "cases")
        shutil.copytree(ROOT / "data", tmp / "data")
        path = tmp / "cases" / "underused_flaky.json"
        raw = json.loads(path.read_text(encoding="utf-8"))
        raw["runs"] += [dict(r, version="v1.5") for r in raw["runs"] if r["version"] == "v1"]
        path.write_text(json.dumps(raw), encoding="utf-8")
        found = by_case(api.bisect(tmp / "cases", ["v1", "v1.5", "v2"]))
        self.assertEqual(found["cleanup_regression"]["first_bad"], "v2")
        self.assertEqual([t["version"] for t in found["cleanup_regression"]["timeline"]],
                         ["v1", "v2"])
        self.assertEqual([t["version"] for t in found["underused_flaky"]["timeline"]],
                         ["v1", "v1.5", "v2"])

    def test_a_version_with_no_results_is_refused(self):
        # Regression (safety-guard review): a typo such as v9 read as "no regression".
        with self.assertRaisesRegex(ValueError, "'v9'"):
            api.bisect(CASES, ["v1", "v9"])
        with self.assertRaisesRegex(ValueError, "'examples'"):  # labelled only, not trials
            api.bisect(CASES, ["examples", "v2"])

    def test_bad_input_is_refused(self):
        for versions, case in ((["v1"], None), (["v1", "v1"], None), (["v1", "v2"], "nope")):
            with self.assertRaises(ValueError):
                api.bisect(CASES, versions, case)

    def test_labelled_examples_are_not_bisected(self):
        ids = {e["case_id"] for e in api.bisect(CASES, ["v1", "v2"])}
        self.assertNotIn("cleanup_unconfirmed", ids)  # trials: false


if __name__ == "__main__":
    unittest.main()
