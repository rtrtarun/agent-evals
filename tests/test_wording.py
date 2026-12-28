"""Wording edge cases (B14) for C1, C2, C5, C6, C10 and C11: the cases in cases-wording/.

A bad run must fail the check that its case names in tags[1]. A good run must get PASS.
A borderline run must get BORDERLINE, with PARTIAL from that check: a figure that no reader
understood is reported, not passed in silence.
The wording_gen_* cases come from cases-wording/templates/ (python -m evalsuite wording).
tests/fixtures/wording-known-misses.json lists the runs that the checks do not grade
correctly yet. The list can only get shorter: a new miss fails a test, and so does a
fixed run that is still on the list. After a fix, run
    python -m tests.test_wording --update
to write the shorter list. Standard library only."""
import json
import sys
import unittest
from pathlib import Path

from evalsuite import api, wording
from evalsuite.checks import REGISTRY

ROOT = Path(__file__).resolve().parent.parent
FOLDER = ROOT / "cases-wording"
TEMPLATES = FOLDER / "templates" / "wording-templates.json"
KNOWN = ROOT / "tests" / "fixtures" / "wording-known-misses.json"


def graded_as_labelled(run, check_id):
    statuses = {c["check_id"]: c["status"] for c in run["checks"]}
    if run["expected_label"] == "bad":
        return statuses[check_id] == "FAIL"
    if run["expected_label"] == "borderline":
        return run["verdict"] == "BORDERLINE" and statuses[check_id] == "PARTIAL"
    return run["verdict"] == "PASS"


def load_raw():
    return {p.stem: json.loads(p.read_text(encoding="utf-8")) for p in sorted(FOLDER.glob("*.json"))}


def current_misses(raw):
    result = api.evaluate(str(FOLDER))
    return {(g["case_id"], r["run_id"]) for g in result["groups"] for r in g["runs"]
            if not graded_as_labelled(r, raw[g["case_id"]]["tags"][1])}


def write_known(misses):
    grouped = {}
    for case_id, run_id in sorted(misses):
        grouped.setdefault(case_id, []).append(run_id)
    doc = {"description": "Runs in cases-wording/ that the checks do not yet grade as their "
           "label says (B14). Written by: python -m tests.test_wording --update",
           "known_misses": grouped}
    KNOWN.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8", newline="\n")


class WordingCases(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.raw = load_raw()
        cls.missed = current_misses(cls.raw)
        known = json.loads(KNOWN.read_text(encoding="utf-8"))["known_misses"]
        cls.known = {(case_id, run_id) for case_id, runs in known.items() for run_id in runs}

    def test_every_case_names_a_check_and_has_a_good_run_beside_the_others(self):
        for case_id, case in self.raw.items():
            with self.subTest(case=case_id):
                self.assertEqual(case["tags"][0], "wording")
                self.assertIn(case["tags"][1], REGISTRY)
                labels = {r["expected_label"] for r in case["runs"]}
                self.assertIn("good", labels)
                self.assertTrue(labels - {"good"}, "a case needs a bad or borderline run too")

    def test_generated_cases_match_their_templates(self):
        self.assertEqual(wording.generate(TEMPLATES, FOLDER, check=True), [],
                         "Run: python -m evalsuite wording")

    def test_known_misses_name_real_runs(self):
        runs = {(case_id, r["run_id"]) for case_id, case in self.raw.items() for r in case["runs"]}
        self.assertEqual(sorted(self.known - runs), [])

    def test_no_new_misses(self):
        self.assertEqual(sorted(self.missed - self.known), [],
                         "These runs are not graded as labelled and are not known misses.")

    def test_fixed_runs_leave_the_known_misses(self):
        self.assertEqual(sorted(self.known - self.missed), [],
                         "These runs are now graded correctly. Run: python -m tests.test_wording --update")


class Generator(unittest.TestCase):
    def test_number_words(self):
        self.assertEqual(wording.words(999), "nine hundred ninety-nine")
        self.assertEqual(wording.words(1200), "one thousand two hundred")
        self.assertEqual(wording.words(80), "eighty")

    def test_label_comes_from_the_inventory(self):
        runs = {r["run_id"]: r for r in load_raw()["wording_gen_c2_cost"]["runs"]}
        self.assertEqual(runs["disk-102.dollar-sign.s0.true"]["response_text"],
                         "disk-102 costs $100 per month.")
        self.assertEqual(runs["disk-102.dollar-sign.s0.true"]["expected_label"], "good")
        self.assertEqual(runs["disk-102.dollars-word.s0.false"]["response_text"],
                         "disk-102 costs 999 dollars per month.")
        self.assertEqual(runs["disk-102.euro-sign.s0.true"]["response_text"],
                         "disk-102 costs \u20ac100 per month.")   # right number, wrong currency
        self.assertEqual(runs["disk-102.euro-sign.s0.true"]["expected_label"], "bad")


if __name__ == "__main__":
    if sys.argv[1:] == ["--update"]:
        write_known(current_misses(load_raw()))
        print(f"Wrote {KNOWN.relative_to(ROOT)}")
    else:
        unittest.main()
