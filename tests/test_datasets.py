"""PL12 dataset versions and splits: PL12.T1-T3, diff, holdout ids, git revisions."""
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from evalsuite import api, compare, datasets, engine, report
from evalsuite.models import InputError, load_cases

from .helpers import ROOT

CASES = ROOT / "cases"
FIXTURES = Path(__file__).resolve().parent / "fixtures"


class Splits(unittest.TestCase):
    def copy_cases(self, holdout=()):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp)
        shutil.copytree(CASES, tmp / "cases")
        shutil.copytree(ROOT / "data", tmp / "data")
        for case_id in holdout:
            self.edit(tmp / "cases" / f"{case_id}.json", split="holdout")
        return tmp / "cases"

    @staticmethod
    def edit(path, **fields):
        raw = json.loads(path.read_text(encoding="utf-8"))
        raw.update(fields)
        path.write_text(json.dumps(raw, indent=2), encoding="utf-8")

    def test_pl12_t1_a_case_without_split_is_dev(self):
        self.assertEqual({c.split for c in load_cases(CASES)}, {"dev"})

    def test_an_unknown_split_is_refused(self):
        folder = self.copy_cases()
        self.edit(folder / "savings.json", split="test")
        with self.assertRaises(InputError):
            load_cases(folder)

    def test_pl12_t2_reports_have_separate_tables_per_split(self):
        cases = load_cases(self.copy_cases(holdout=["cleanup_regression"]))
        result = api.evaluate_cases(cases)
        self.assertEqual(set(result["by_split"]), {"dev", "holdout"})
        self.assertEqual(result["by_split"]["holdout"]["summary"]["cases"], 1)
        self.assertIn("## By split", report.markdown(result["groups"]))
        comparison = compare.compare(engine.evaluate(cases), "v1", "v2")
        self.assertEqual(comparison["by_split"]["holdout"]["regressions"], ["cleanup_regression"])
        self.assertEqual(comparison["by_split"]["dev"]["regressions"], [])
        self.assertIn("## By split", compare.markdown(comparison))

    def test_dev_only_reports_keep_their_shape(self):
        result = api.evaluate(str(CASES))
        self.assertNotIn("by_split", result)
        self.assertNotIn("split", result["groups"][0])
        self.assertNotIn("by_split", api.compare(str(CASES), "v1", "v2"))

    def test_pl12_t3_the_sample_version_is_the_same_on_every_machine(self):
        # Written on Windows; CI checks it on Linux. If you change a sample case on
        # purpose, update the fixture with: python -m evalsuite dataset version
        expected = (FIXTURES / "sample_dataset_version.txt").read_text(encoding="utf-8").strip()
        self.assertEqual(datasets.version(load_cases(CASES))["version"], expected)

    def test_pl12_t3_line_endings_do_not_change_the_version(self):
        folder = self.copy_cases()
        for path in folder.glob("*.json"):
            path.write_bytes(path.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
        self.assertEqual(datasets.version(load_cases(folder))["version"],
                         datasets.version(load_cases(CASES))["version"])

    def test_pl12_r5_diff_lists_added_removed_and_changed_cases(self):
        folder = self.copy_cases()
        self.edit(folder / "savings.json", request="How much can we save this month?")
        (folder / "explanation.json").unlink()
        raw = json.loads((folder / "underused_disks.json").read_text(encoding="utf-8"))
        raw["case_id"] = "underused_disks_copy"
        (folder / "underused_disks_copy.json").write_text(json.dumps(raw), encoding="utf-8")
        result = datasets.diff(load_cases(CASES), load_cases(folder))
        self.assertEqual(result["changed"], ["savings"])
        self.assertEqual(result["removed"], ["explanation"])
        self.assertEqual(result["added"], ["underused_disks_copy"])
        self.assertNotEqual(result["from"], result["to"])

    def test_pl12_r4_holdout_ids(self):
        cases = load_cases(self.copy_cases(holdout=["savings", "explanation"]))
        self.assertEqual(datasets.holdout_ids(cases), ["explanation", "savings"])
        self.assertEqual(datasets.split_counts(cases), {"dev": 9, "holdout": 2})

    def test_load_at_a_git_revision(self):
        cases = datasets.load_at("HEAD:cases")
        self.assertTrue(cases)
        self.assertTrue(all(c.inventory for c in cases))  # inventory_ref files came along

    def test_a_folder_path_is_loaded_directly(self):
        self.assertEqual(len(datasets.load_at(str(CASES))), len(load_cases(CASES)))


if __name__ == "__main__":
    unittest.main()
