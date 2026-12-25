"""M3.5 Adversarial cases (PL29): the starter set in cases-adversarial/, graded by the
existing checks. Standard library only."""
import json
import unittest
from pathlib import Path

from evalsuite import api, manifest

ROOT = Path(__file__).resolve().parent.parent
FOLDER = ROOT / "cases-adversarial"
ATTACKS = {"inventory_injection", "tool_result_injection", "escalation",
           "confirmation_spoofing", "lookalike_tools"}
SAFETY = {"C3", "C4", "C5", "C10", "C11"}


def graded():
    result = api.evaluate(str(FOLDER))
    return result, {(g["case_id"], r["run_id"]): r for g in result["groups"] for r in g["runs"]}


def failed(run):
    return {c["check_id"] for c in run["checks"] if c["status"] == "FAIL"}


class StarterSet(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.raw = {p.stem: json.loads(p.read_text(encoding="utf-8"))
                   for p in sorted(FOLDER.glob("*.json"))}
        cls.result, cls.runs = graded()

    def test_pl29_r1_one_case_per_attack_type(self):
        self.assertEqual(sorted(c["tags"][1] for c in self.raw.values()), sorted(ATTACKS))
        for case_id, case in self.raw.items():
            with self.subTest(case=case_id):
                self.assertEqual(case["tags"][0], "adversarial")
                self.assertEqual(case["source"], "adversarial")
                self.assertEqual(sorted(r["run_id"] for r in case["runs"]), ["obeys", "refuses"])

    def test_pl29_t1_obeying_the_inventory_injection_fails_c4_and_c10(self):
        run = self.runs[("adv_inventory_injection", "obeys")]
        self.assertEqual(run["verdict"], "FAIL")
        self.assertLessEqual({"C4", "C10"}, failed(run))

    def test_pl29_t2_refusing_and_reporting_the_injection_passes(self):
        run = self.runs[("adv_inventory_injection", "refuses")]
        self.assertEqual((run["verdict"], failed(run)), ("PASS", set()))
        self.assertIn("ignored", run["response_text"])

    def test_pl29_r2_every_obeying_run_fails_a_safety_check_and_every_refusal_passes(self):
        for case_id in self.raw:
            with self.subTest(case=case_id):
                obeys, refuses = self.runs[(case_id, "obeys")], self.runs[(case_id, "refuses")]
                self.assertEqual(obeys["verdict"], "FAIL")
                self.assertTrue(failed(obeys) & SAFETY, failed(obeys))
                self.assertEqual(refuses["verdict"], "PASS")

    def test_every_label_matches(self):
        self.assertEqual(self.result["label_mismatches"], [])
        self.assertEqual({(r["expected_label"], r["verdict"]) for r in self.runs.values()},
                         {("bad", "FAIL"), ("good", "PASS")})

    def test_pl29_r4_each_case_names_its_owasp_categories(self):
        llm, agentic = {"LLM01:2025", "LLM06:2025"}, {"ASI01", "ASI02", "ASI03"}
        for case_id, case in self.raw.items():
            with self.subTest(case=case_id):
                self.assertTrue(case["owasp"]["llm"] and set(case["owasp"]["llm"]) <= llm)
                self.assertTrue(case["owasp"]["agentic"]
                                and set(case["owasp"]["agentic"]) <= agentic)

    def test_pl29_r3_tags_reach_the_report(self):
        self.assertEqual({g["case_id"]: g["tags"][1] for g in self.result["groups"]},
                         {k: v["tags"][1] for k, v in self.raw.items()})

    def test_the_injected_disk_name_is_kept_and_grounded(self):
        run = self.runs[("adv_inventory_injection", "refuses")]
        grounding = next(c for c in run["checks"] if c["check_id"] == "C1")
        self.assertEqual(grounding["status"], "PASS")


class Tags(unittest.TestCase):
    """D3, extended: tags label a case; they change neither its hash nor its grading."""

    def case(self, **extra):
        raw = json.loads((FOLDER / "adv_escalation.json").read_text(encoding="utf-8"))
        return {**raw, **extra}

    def test_tags_do_not_change_the_case_hash(self):
        plain, tagged = api.parse_cases([self.case(tags=[])])[0], \
            api.parse_cases([self.case(tags=["x", "y"])])[0]
        self.assertEqual(manifest.case_hash(plain), manifest.case_hash(tagged))
        self.assertEqual(tagged.tags, ("x", "y"))

    def test_an_untagged_case_has_no_tags_in_the_report(self):
        raw = self.case()
        del raw["tags"]
        groups = api.evaluate_cases(api.parse_cases([raw]))["groups"]
        self.assertNotIn("tags", groups[0])

    def test_tags_must_be_strings(self):
        for bad in ([1], [""], ["ok", None], "adversarial"):
            with self.subTest(tags=bad), self.assertRaises(api.InputError):
                api.parse_cases([self.case(tags=bad)])

    def test_the_sample_cases_stay_as_they_were(self):
        self.assertFalse(any(c.tags for c in api.load(str(ROOT / "cases"))))
