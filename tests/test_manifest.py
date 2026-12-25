"""PL4 run manifest: PL4.T1-T3, plus line endings and running outside git."""
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from evalsuite import api, manifest, report
from evalsuite.models import load_cases

from .helpers import ROOT

CASES = ROOT / "cases"


class Manifest(unittest.TestCase):
    def copy_cases(self):
        """A temporary copy of cases/ and data/, so case files can be edited."""
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp)
        shutil.copytree(CASES, tmp / "cases")
        shutil.copytree(ROOT / "data", tmp / "data")
        return tmp / "cases"

    def test_pl4_t1_same_input_same_manifest_and_report(self):
        cases = load_cases(CASES)
        first, man1 = api.evaluate_cases(cases, with_manifest=True)
        second, man2 = api.evaluate_cases(load_cases(CASES), with_manifest=True)
        self.assertEqual(man1, man2)
        self.assertEqual(json.dumps(report.data(first["groups"]), sort_keys=True),
                         json.dumps(report.data(second["groups"]), sort_keys=True))
        self.assertNotIn("case_set_hash", json.dumps(first))  # never inside the result

    def test_pl4_t2_editing_a_case_changes_only_the_case_set_hash(self):
        folder = self.copy_cases()
        before = manifest.build(load_cases(folder))
        path = folder / "savings.json"
        raw = json.loads(path.read_text(encoding="utf-8"))
        raw["request"] += " Please."
        path.write_text(json.dumps(raw), encoding="utf-8")
        after = manifest.build(load_cases(folder))
        changed = {k for k in before if before[k] != after[k]} - {"dirty"}
        self.assertEqual(changed, {"case_set_hash"})

    def test_pl4_t3_comparing_across_a_changed_check_is_refused(self):
        old = manifest.build(load_cases(CASES))
        new = json.loads(json.dumps(old))
        new["checks_version"]["C4"] = "0" * 16
        with self.assertRaises(ValueError) as caught:
            manifest.check_comparable(old, new)
        self.assertIn("C4", str(caught.exception))
        self.assertEqual(manifest.check_comparable(old, new, allow_check_change=True), ["C4"])
        self.assertEqual(manifest.check_comparable(old, old), [])

    def test_line_endings_and_formatting_do_not_change_the_hash(self):
        folder = self.copy_cases()
        before = manifest.case_set_hash(load_cases(folder))
        for path in folder.glob("*.json"):
            raw = json.loads(path.read_text(encoding="utf-8"))
            path.write_bytes(json.dumps(raw, indent=4).replace("\n", "\r\n").encode("utf-8"))
        self.assertEqual(manifest.case_set_hash(load_cases(folder)), before)

    def test_judge_criteria_version_only_when_the_judge_ran(self):
        cases = load_cases(CASES)
        self.assertIsNone(manifest.build(cases)["judge_criteria_version"])
        self.assertIsNotNone(manifest.build(cases, judge="ollama")["judge_criteria_version"])

    def test_outside_git_the_commit_is_unknown(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        self.assertEqual(manifest.git_state(tmp), (None, False))

    def test_every_check_is_listed(self):
        from evalsuite.checks import REGISTRY
        self.assertEqual(set(manifest.checks_version()), set(REGISTRY))


if __name__ == "__main__":
    unittest.main()
