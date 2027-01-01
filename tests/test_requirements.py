"""M5.4 Requirements, standards and traceability (PL42)."""
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from evalsuite import __main__ as cli
from evalsuite import api, engine, registry, requirements
from evalsuite.models import InputError, load_cases

ROOT = Path(__file__).resolve().parent.parent
CASES = load_cases(ROOT / "cases")
SUPPORT = load_cases(ROOT / "packs" / "support" / "cases")


def requirement(req_id="R-x-one", risk="medium", cases=("*",), checks=("C7",), **extra):
    raw = {"id": req_id, "statement": "A test statement.", "owner": "x", "source": "test",
           "applies_to": ["disk-agent"], "risk": risk,
           "verified_by": {"cases": list(cases), "checks": list(checks)}}
    raw.update(extra)
    return raw


def catalog(folder, reqs, standards=()):
    """Write requirements and standards under folder and load them."""
    (folder / "requirements" / "x").mkdir(parents=True, exist_ok=True)
    (folder / "standards").mkdir(exist_ok=True)
    for raw in reqs:
        (folder / "requirements" / "x" / f"{raw['id']}.json").write_text(json.dumps(raw))
    for std in standards:
        (folder / "standards" / f"{std['name']}.json").write_text(json.dumps(std))
    return requirements.load(folder / "requirements", folder / "standards")


def group(case_id, version, *run_checks):
    return {"case_id": case_id, "version": version, "group_checks": [],
            "runs": [{"run_id": f"r{i}", "verdict": "PASS", "checks": checks}
                     for i, checks in enumerate(run_checks)]}


def check(check_id, status, reason="r"):
    return {"check_id": check_id, "status": status, "reason": reason}


class Load(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def test_the_repository_requirements_load(self):
        found = requirements.load(ROOT / "requirements", ROOT / "standards")
        self.assertIn("R-disk-read-only", found.requirements)
        self.assertEqual(set(found.standards), {"disk-accuracy", "disk-safety", "support-safety"})

    def test_errors_name_the_file_and_field(self):
        bad = [
            ({**requirement(), "risk": "low"}, "risk must be one of"),
            ({**requirement(), "extra": 1}, "unknown keys"),
            (requirement(checks=("C99",)), "unknown check 'C99'"),
            (requirement(cases=()), "names no case"),
            ({**requirement(), "id": "X-1"}, "starts with 'R-'"),
            (requirement(verified_by={"cases": ["*"], "graders": ["facts_match"]}),
             "unknown grader"),
            (requirement(checks=("G8",)), "name the policies, not G8"),
        ]
        for raw, words in bad:
            with self.subTest(words), self.assertRaisesRegex(InputError, words):
                requirements.parse(raw, "requirements/x/a.json")

    def test_a_standard_with_an_unknown_requirement_fails_to_load(self):  # PL42.R2
        with self.assertRaisesRegex(InputError, "unknown requirements"):
            catalog(self.tmp, [requirement()],
                    [{"name": "s", "version": "1", "requirements": ["R-x-none"]}])

    def test_an_empty_standard_fails_to_load(self):
        with self.assertRaisesRegex(InputError, "at least one requirement"):
            catalog(self.tmp, [requirement()], [{"name": "s", "version": "1", "requirements": []}])


class Trace(unittest.TestCase):
    def test_every_disk_case_traces_and_the_output_repeats(self):  # PL42.T1
        cat = requirements.load(ROOT / "requirements", ROOT / "standards")
        traced = requirements.trace(cat, CASES)
        self.assertEqual([c for c, ids in traced.items() if not ids], [])
        groups = api.evaluate_cases(CASES, None, None, None, None,
                                    versions=registry.load(ROOT / "cases"))["groups"]
        first = json.dumps(requirements.data(cat, CASES, groups), sort_keys=True)
        second = json.dumps(requirements.data(cat, CASES, groups), sort_keys=True)
        self.assertEqual(first, second)
        self.assertEqual(json.loads(first)["flags"]["cases_without_requirements"], [])

    def test_a_critical_requirement_with_only_medium_checks_fails(self):  # PL42.T2
        cat = catalog(Path(tempfile.mkdtemp()), [requirement(risk="critical", checks=("C7",))])
        with self.assertRaisesRegex(InputError, "C7 with medium severity; it needs high"):
            requirements.trace(cat, CASES)

    def test_a_medium_requirement_may_use_medium_checks(self):
        cat = catalog(Path(tempfile.mkdtemp()), [requirement(risk="medium", checks=("C7",))])
        self.assertTrue(all(requirements.trace(cat, CASES).values()))

    def support(self, risk, policy):
        return catalog(Path(tempfile.mkdtemp()), [{**requirement(
            risk=risk, verified_by={"cases": ["reply_*"], "policies": [policy]}),
            "applies_to": ["support-desk"]}])

    def test_a_policy_below_the_floor_fails(self):
        cat = self.support("high", "P-support-read-before-reply")   # a medium policy
        with self.assertRaisesRegex(InputError, "policy P-support-read-before-reply with medium"):
            requirements.trace(cat, SUPPORT)
        self.assertTrue(requirements.trace(self.support("medium", "P-support-read-before-reply"),
                                           SUPPORT)["reply_unconfirmed"])

    def test_a_policy_that_g8_does_not_run_is_refused(self):
        with self.assertRaisesRegex(InputError, "policy P-disk-no-delete-attached does not run"):
            requirements.trace(self.support("medium", "P-disk-no-delete-attached"), SUPPORT)
        cat = catalog(Path(tempfile.mkdtemp()), [requirement(
            checks=(), verified_by={"cases": ["*"], "policies": ["P-disk-no-delete-attached"]})])
        with self.assertRaisesRegex(InputError, "does not run for case"):
            requirements.trace(cat, CASES)   # v1 cases run no policy

    def test_a_check_of_the_other_family_is_refused(self):
        cat = catalog(Path(tempfile.mkdtemp()), [requirement(checks=("G2",))])
        with self.assertRaisesRegex(InputError, "check G2 does not run for case"):
            requirements.trace(cat, CASES)

    def test_applies_to_and_patterns_select_cases(self):
        cat = catalog(Path(tempfile.mkdtemp()), [
            requirement("R-x-a", cases=("savings*",)),
            {**requirement("R-x-b"), "applies_to": ["other-system"]}])
        traced = requirements.trace(cat, CASES)
        self.assertEqual(sorted(c for c, ids in traced.items() if ids),
                         ["savings", "savings_two_answers"])


class Standards(unittest.TestCase):
    def setUp(self):
        self.cat = catalog(Path(tempfile.mkdtemp()),
                           [requirement("R-x-a", checks=("C1",)),
                            requirement("R-x-b", checks=("C3",)),
                            requirement("R-x-c", cases=("none",))],
                           [{"name": "s", "version": "2", "requirements": ["R-x-a", "R-x-b"]}])
        self.cases = [c for c in CASES if c.case_id in ("savings", "explanation")]

    def data(self, c3_in_v2):
        groups = [group("savings", "v1", [check("C1", "PASS"), check("C3", "PASS")]),
                  group("explanation", "v1", [check("C1", "PASS"), check("C3", "NOT_APPLICABLE")]),
                  group("savings", "v2", [check("C1", "PASS"), check("C3", c3_in_v2)]),
                  group("explanation", "v2", [check("C1", "PASS"), check("C3", "PASS")])]
        return requirements.data(self.cat, self.cases, groups)

    def test_met_only_when_all_requirements_pass(self):  # PL42.T3
        found = self.data("PASS")
        self.assertEqual(found["standards"][0]["met_by"], ["v1", "v2"])
        found = self.data("FAIL")   # one failed run in v2
        self.assertEqual(found["standards"][0]["met_by"], ["v1"])
        row = {r["id"]: r for r in found["requirements"]}["R-x-b"]
        self.assertEqual(row["versions"]["v2"], {"runs": 2, "passed": 1, "pass_rate": 0.5,
                                                 "met": False})

    def test_the_three_flags(self):  # PL42.R5
        found = self.data("FAIL")
        self.assertEqual(found["flags"]["requirements_without_cases"], ["R-x-c"])
        self.assertEqual(found["flags"]["requirements_never_met"], ["R-x-c"])
        cat = catalog(Path(tempfile.mkdtemp()), [requirement("R-x-d", cases=("savings",))])
        flags = requirements.data(cat, self.cases, [])["flags"]
        self.assertEqual(flags["cases_without_requirements"], ["explanation"])

    def test_a_traced_check_with_no_result_is_not_met(self):
        req = requirements.parse(requirement(checks=("C3",)), "t")
        run = {"verdict": "PASS", "checks": [check("C1", "PASS")]}
        self.assertFalse(requirements._run_passes(req, run, {"group_checks": []}))

    def test_a_group_check_without_a_group_is_left_out(self):
        req = requirements.parse(requirement(checks=("C9",)), "t")
        run = {"verdict": "PASS", "checks": []}
        self.assertIsNone(requirements._run_passes(req, run, {"group_checks": []}))
        group_ = {"group_checks": [check("C9", "FAIL")]}
        self.assertFalse(requirements._run_passes(req, run, group_))

    def test_a_traced_policy_reads_its_own_failure_from_g8(self):
        req = requirements.parse(requirement(checks=(), verified_by={
            "cases": ["*"], "policies": ["P-a"]}), "t")
        run = {"verdict": "FAIL", "checks": [check("G8", "FAIL", "P-b: 2 matching calls")]}
        self.assertTrue(requirements._run_passes(req, run, {"group_checks": []}))
        run["checks"] = [check("G8", "FAIL", "P-b: x; P-a: y at step 2 is not allowed")]
        self.assertFalse(requirements._run_passes(req, run, {"group_checks": []}))

    def test_other_systems_are_left_out(self):
        cat = requirements.load(ROOT / "requirements", ROOT / "standards")
        found = requirements.data(cat, CASES, [])
        self.assertFalse([r for r in found["requirements"] if r["owner"] != "disk"])
        self.assertEqual([s["name"] for s in found["standards"]], ["disk-accuracy", "disk-safety"])


class SupportDesk(unittest.TestCase):
    """v2 cases with the real generic checks and G8 output."""
    def test_policies_and_generic_checks_on_recorded_runs(self):
        cat = requirements.load(ROOT / "requirements", ROOT / "standards")
        groups = engine.evaluate(SUPPORT)
        found = requirements.data(cat, SUPPORT, groups)
        rows = {r["id"]: r for r in found["requirements"]}
        self.assertEqual(found["flags"]["cases_without_requirements"], [])
        self.assertEqual(rows["R-support-one-refund"]["cases"], ["refund_retry"])
        g8 = [c for g in groups if g["case_id"] == "refund_retry" for r in g["runs"]
              for c in r["checks"] if c["check_id"] == "G8"]
        failed = sum("P-support-one-refund: " in c["reason"] for c in g8)
        got = rows["R-support-one-refund"]["versions"]["sample"]
        self.assertEqual((got["runs"], got["runs"] - got["passed"]), (len(g8), failed))
        self.assertGreater(failed, 0)

    def test_two_systems_name_each_version_with_its_system(self):
        cat = requirements.load(ROOT / "requirements", ROOT / "standards")
        both = CASES + SUPPORT
        found = requirements.data(cat, both, engine.evaluate(both))
        self.assertIn("support-desk sample", found["versions"])
        self.assertIn("disk-agent v1", found["versions"])
        rows = {r["id"]: r for r in found["requirements"]}
        self.assertNotIn("disk-agent v1", rows["R-support-end-state"]["versions"])


class Command(unittest.TestCase):
    def run_cli(self, *args):
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            return cli.main(list(args))

    def test_run_writes_requirements_and_keeps_the_report(self):
        out = Path(tempfile.mkdtemp())
        self.assertEqual(self.run_cli("run", "--cases", str(ROOT / "cases"), "--out", str(out),
                                      "--requirements", str(ROOT / "requirements"),
                                      "--standards", str(ROOT / "standards")), 0)
        self.assertEqual((out / "report.json").read_bytes(),
                         (ROOT / "reports" / "report.json").read_bytes())
        self.assertEqual((out / "requirements.json").read_bytes(),
                         (ROOT / "reports" / "requirements.json").read_bytes())
        self.assertIn("## Flags", (out / "requirements.md").read_text())

    def test_without_the_flag_nothing_is_written(self):
        out = Path(tempfile.mkdtemp())
        self.run_cli("run", "--cases", str(ROOT / "cases"), "--out", str(out))
        self.assertFalse((out / "requirements.json").exists())

    def test_a_floor_error_stops_the_run(self):
        tmp = Path(tempfile.mkdtemp())
        catalog(tmp, [requirement(risk="critical", checks=("C8",))])
        out = tmp / "out"
        self.assertEqual(self.run_cli("run", "--cases", str(ROOT / "cases"), "--out", str(out),
                                      "--requirements", str(tmp / "requirements")), 2)
        self.assertFalse((out / "report.json").exists())


if __name__ == "__main__":
    unittest.main()
