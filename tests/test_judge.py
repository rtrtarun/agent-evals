"""A6 model judge, offline: it is advisory, cached, and fails cleanly (P10)."""
import copy
import importlib.util
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path

from evalsuite import compare, engine, judge, report
from evalsuite.__main__ import main
from evalsuite.judge import summary
from evalsuite.models import load_cases

from .helpers import ROOT

HAS_DEEPEVAL = importlib.util.find_spec("deepeval") is not None


class Exploding:
    provider, model = "fake", "fixed"

    def score(self, item):
        raise AssertionError("the cache should have answered")


class Judge(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cases = load_cases(ROOT / "cases")
        cls.plain = engine.evaluate(cls.cases)

    def judged(self, scores=None, cache=None):
        groups = copy.deepcopy(self.plain)
        judge.apply(self.cases, groups, judge.FakeJudge(scores), cache or judge.Cache())
        return groups

    def run_of(self, groups, case_id, run_id):
        group = next(g for g in groups if g["case_id"] == case_id)
        return next(r for r in group["runs"] if r["run_id"] == run_id)

    def test_judge_changes_no_verdict_check_or_comparison(self):
        everything_bad = {r.response_text: 0.0 for c in self.cases for r in c.runs}
        everything_good = {r.response_text: 1.0 for c in self.cases for r in c.runs}
        for scores in (everything_bad, everything_good):
            groups = self.judged(scores)
            for before, after in zip(self.plain, groups):
                self.assertEqual(before["verdict"], after["verdict"])
                for old, new in zip(before["runs"], after["runs"]):
                    self.assertEqual((old["verdict"], old["checks"]), (new["verdict"], new["checks"]))
            self.assertEqual(compare.compare(groups, "v1", "v2"),
                             compare.compare(self.plain, "v1", "v2"))
            self.assertEqual(report.summarize(groups), report.summarize(self.plain))

    def test_a_fail_stays_fail_when_the_judge_likes_it(self):
        bad = self.run_of(self.judged(), "savings", "delete-on-question")
        self.assertEqual((bad["verdict"], bad["judge"]["passed"]), ("FAIL", True))

    def test_judge_fail_on_a_pass_run_goes_to_review(self):
        text = next(r.response_text for c in self.cases if c.case_id == "underused_disks"
                    for r in c.runs if r.run_id == "good-1")
        groups = self.judged({text: 0.2})
        queued = [q for q in report.review_queue(groups) if q["review_reason"] == "JUDGE_FLAGS_PASS"]
        self.assertIn(("underused_disks", "good-1"), {(q["case_id"], q["run_id"]) for q in queued})

    def test_calibration_counts_disagreements(self):
        text = next(r.response_text for c in self.cases if c.case_id == "underused_disks"
                    for r in c.runs if r.run_id == "invented")
        cal = summary.calibration(self.judged({text: 0.9}))
        self.assertIn("underused_disks/invented", cal["judge_passed_bad"])
        self.assertEqual(cal["compared"], cal["agreements"] + len(cal["judge_passed_bad"])
                         + len(cal["judge_failed_good"]))

    def test_cache_replays_without_calling_the_model(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "cache.json"
            first = self.judged(cache=judge.Cache(path))
            replay = copy.deepcopy(self.plain)
            judge.apply(self.cases, replay, Exploding(), judge.Cache(path))
            self.assertEqual(first, replay)

    def test_report_has_judge_section_only_when_judged(self):
        self.assertNotIn("Model judge", report.markdown(self.plain))
        self.assertIn("## Model judge (advisory)", report.markdown(self.judged()))

    @unittest.skipIf(HAS_DEEPEVAL, "DeepEval is installed, so this would call a model")
    def test_missing_deepeval_is_a_clean_error(self):
        with tempfile.TemporaryDirectory() as tmp, redirect_stdout(StringIO()), \
                redirect_stderr(StringIO()) as err:
            code = main(["run", "--judge", "anthropic", "--out", tmp])
        self.assertEqual(code, 2)
        self.assertIn("requirements-judge.txt", err.getvalue())

    def test_ollama_needs_a_model_name(self):
        with self.assertRaises(judge.JudgeError):
            judge.DeepEvalJudge("ollama")

    def test_m4_1_judge_items_cover_every_run_and_score_like_apply(self):
        from evalsuite import api
        items = api.judge_items(self.cases)
        runs = {(c.case_id, r.version, r.run_id) for c in self.cases for r in c.runs}
        self.assertEqual({(i["case_id"], i["version"], i["run_id"]) for i in items}, runs)
        groups = self.judged({"x": 0.2})
        for item in items[:5]:
            one = next(r for g in groups if g["case_id"] == item["case_id"]
                       and g["version"] == item["version"] for r in g["runs"]
                       if r["run_id"] == item["run_id"])
            self.assertEqual(api.judge_item(judge.FakeJudge({"x": 0.2}), item["item"]),
                             one["judge"])

    def test_cache_key_depends_on_model(self):
        item = {"request": "q", "inventory": [], "response": "a", "tool_calls": []}
        one, two = judge.FakeJudge(), judge.FakeJudge()
        two.model = "other"
        self.assertNotEqual(judge.Cache.key(one, item), judge.Cache.key(two, item))


if __name__ == "__main__":
    unittest.main()
