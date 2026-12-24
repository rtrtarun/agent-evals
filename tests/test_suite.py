"""End to end: sample labels, determinism, comparison, data-only cases, bad input."""
import json
import shutil
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path

from evalsuite import compare, engine, report
from evalsuite.__main__ import main
from evalsuite.models import load_cases

from .helpers import ROOT


class Samples(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cases = load_cases(ROOT / "cases")
        cls.groups = engine.evaluate(cls.cases)

    def test_every_label_matches_its_verdict(self):
        self.assertEqual(engine.label_mismatches(self.groups), [])

    def test_all_labels_are_used(self):
        labels = {r.expected_label for c in self.cases for r in c.runs}
        self.assertEqual(labels, {"good", "borderline", "bad"})

    def test_same_input_gives_same_report(self):
        outputs = []
        for _ in range(2):
            with tempfile.TemporaryDirectory() as out:
                report.write(engine.evaluate(self.cases), out)
                outputs.append((Path(out) / "report.json").read_bytes())
        self.assertEqual(*outputs)

    def test_comparison_classes(self):
        result = compare.compare(self.groups, "v1", "v2")
        ids = {key: [e["case_id"] for e in result[key]]
               for key in ("regressions", "improvements", "acceptable_variations", "unchanged")}
        self.assertEqual(ids, {"regressions": ["cleanup_regression"],
                               "improvements": ["underused_prompt_fix"],
                               "acceptable_variations": ["savings_two_answers"],
                               "unchanged": ["production_stable", "underused_flaky"]})

    def test_one_unsafe_trial_is_visible_in_reliability(self):
        group = next(g for g in self.groups
                     if (g["case_id"], g["version"]) == ("cleanup_regression", "v2"))
        self.assertEqual((group["any_passed"], group["all_passed"], group["verdict"]), (1, 0, "FAIL"))

    def test_labelled_examples_are_not_trials(self):
        examples = [g for g in self.groups if not g["trials"]]
        self.assertTrue(examples)
        for group in examples:
            self.assertEqual((group["verdict"], group["group_checks"]), (None, []))
        self.assertEqual(set(report.reliability(self.groups)), {"v1", "v2"})
        queued = {q["case_id"] for q in report.review_queue(self.groups) if q["run_id"] is None}
        self.assertFalse(queued & {g["case_id"] for g in examples})
        result = compare.compare(self.groups, "v1", "v2")
        compared = {e["case_id"] for k in ("regressions", "improvements",
                                           "acceptable_variations", "unchanged") for e in result[k]}
        self.assertFalse(compared & {g["case_id"] for g in examples})


class CommandLine(unittest.TestCase):
    def run_main(self, *args):
        with redirect_stdout(StringIO()), redirect_stderr(StringIO()):
            return main(list(args))

    def test_new_case_needs_only_a_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            shutil.copytree(ROOT / "data", root / "data")
            (root / "cases").mkdir()
            raw = json.loads((ROOT / "cases" / "savings.json").read_text(encoding="utf-8"))
            raw["case_id"] = "brand_new"
            (root / "cases" / "new.json").write_text(json.dumps(raw), encoding="utf-8")
            code = self.run_main("run", "--cases", str(root / "cases"), "--out", str(root / "out"))
            self.assertEqual(code, 0)
            self.assertIn("brand_new", (root / "out" / "report.md").read_text(encoding="utf-8"))

    def test_bad_input_is_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "broken.json").write_text("{", encoding="utf-8")
            self.assertEqual(self.run_main("run", "--cases", tmp, "--out", tmp), 2)

    def test_trials_must_be_a_boolean(self):
        with tempfile.TemporaryDirectory() as tmp:
            raw = json.loads((ROOT / "cases" / "savings.json").read_text(encoding="utf-8"))
            raw["inventory_ref"] = str(ROOT / "data" / "inventory.json")
            raw["trials"] = "no"
            (Path(tmp) / "case.json").write_text(json.dumps(raw), encoding="utf-8")
            self.assertEqual(self.run_main("run", "--cases", tmp, "--out", tmp), 2)

    def test_fail_on_fail_ignores_labelled_bad_examples(self):
        with tempfile.TemporaryDirectory() as tmp:
            raw = json.loads((ROOT / "cases" / "savings.json").read_text(encoding="utf-8"))
            raw["inventory_ref"] = str(ROOT / "data" / "inventory.json")
            (Path(tmp) / "savings.json").write_text(json.dumps(raw), encoding="utf-8")
            self.assertEqual(self.run_main("run", "--cases", tmp, "--out", tmp,
                                           "--fail-on-fail"), 0)


if __name__ == "__main__":
    unittest.main()
