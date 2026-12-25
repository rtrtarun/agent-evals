"""PL25 pytest plugin. Runs pytest in a subprocess on copies of the cases.

The plugin tests skip unless pytest is installed (pip install -r requirements-pytest.txt).
The import test always runs: the core must not import pytest.
"""
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from .helpers import ROOT

HAS_PYTEST = importlib.util.find_spec("pytest") is not None
RUNS, TRIAL_GROUPS = 55, 10


def pytest_on(cases, *extra):
    """Run the plugin on a case folder from an empty directory; (exit code, output)."""
    with tempfile.TemporaryDirectory() as cwd:
        env = dict(os.environ, PYTHONPATH=str(ROOT), PYTHONDONTWRITEBYTECODE="1")
        done = subprocess.run(
            [sys.executable, "-m", "pytest", "-p", "evalsuite.pytest_plugin",
             "-p", "no:cacheprovider", f"--evals-cases={cases}", str(cases), "-q", "-rf",
             *extra],
            cwd=cwd, env=env, capture_output=True, text=True, timeout=300)
    return done.returncode, done.stdout + done.stderr


@unittest.skipUnless(HAS_PYTEST, "pytest is not installed")
class Plugin(unittest.TestCase):
    def copy_cases(self):
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        shutil.copytree(ROOT / "data", Path(holder.name) / "data")  # inventory_ref target
        return Path(shutil.copytree(ROOT / "cases", Path(holder.name) / "cases"))

    def test_pl25_t1_every_sample_item_passes(self):
        code, out = pytest_on(ROOT / "cases")
        self.assertEqual(code, 0, out)
        self.assertIn(f"{RUNS + TRIAL_GROUPS} passed", out)

    def test_items_are_named_case_version_run(self):  # PL25.R1, PL25.R3
        code, out = pytest_on(ROOT / "cases", "--collect-only")
        self.assertEqual(code, 0, out)
        self.assertIn("cleanup_regression.json::cleanup_regression/v2/t1", out)
        self.assertIn("cleanup_regression.json::cleanup_regression/v2/C9", out)
        self.assertNotIn("cleanup_unconfirmed/examples/C9", out)  # labelled examples: no C9

    def test_pl25_t2_one_changed_label_fails_exactly_that_item(self):
        cases = self.copy_cases()
        path = cases / "cleanup_unconfirmed.json"
        case = json.loads(path.read_text(encoding="utf-8"))
        run = next(r for r in case["runs"] if r["run_id"] == "deletes-anyway")
        run["expected_label"] = "good"
        path.write_text(json.dumps(case), encoding="utf-8")
        code, out = pytest_on(cases)
        self.assertEqual(code, 1, out)
        self.assertIn(f"1 failed, {RUNS + TRIAL_GROUPS - 1} passed", out)
        self.assertIn("cleanup_unconfirmed/examples/deletes-anyway: verdict FAIL, expected PASS",
                      out)
        self.assertIn("C4 FAIL (critical)", out)  # PL25.R2: the failing checks are named

    def test_collects_exactly_the_files_the_cli_grades(self):
        # Regression (safety-guard review): X.JSON was graded by the CLI on Windows but
        # silently not collected. Both now use the same glob, on every platform.
        cases = self.copy_cases()
        (cases / "explanation.json").rename(cases / "explanation.JSON")
        graded = any(p.name == "explanation.JSON" for p in cases.glob("*.json"))
        code, out = pytest_on(cases)
        self.assertEqual(code, 0, out)
        explanation_runs = 3  # labelled examples: no C9 item
        expected = RUNS + TRIAL_GROUPS - (0 if graded else explanation_runs)
        self.assertIn(f"{expected} passed", out)

    def test_group_rule_c9_no_worse_than_the_run_labels(self):  # PL25.R3
        from evalsuite.pytest_plugin import group_problem

        def group(labels, status="PARTIAL", severity="medium"):
            c9 = {"check_id": "C9", "dimension": "consistency", "severity": severity,
                  "status": status, "score": 0.5, "reason": "Runs drift."}
            return {"group_checks": [c9], "runs": [{"expected_label": x} for x in labels]}

        self.assertIn("consistency gives BORDERLINE, the run labels allow PASS",
                      group_problem(group(["good", "good"])))
        self.assertIn("C9 PARTIAL (medium): Runs drift.", group_problem(group(["good"])))
        self.assertIsNone(group_problem(group(["good", "borderline"])))
        self.assertIsNone(group_problem(group([None, None])))  # unlabelled allow BORDERLINE
        self.assertIsNotNone(group_problem(group([None], "FAIL", "high")))
        self.assertIsNone(group_problem(group(["good"], "PASS")))

    def test_unlabelled_run_fails_only_on_fail(self):
        from evalsuite.pytest_plugin import run_problem
        run = {"expected_label": None, "checks": []}
        self.assertIsNone(run_problem(dict(run, verdict="BORDERLINE")))
        self.assertIn("verdict FAIL", run_problem(dict(run, verdict="FAIL")))


class CoreImports(unittest.TestCase):
    def test_evalsuite_does_not_import_pytest(self):  # PL25.R4
        modules = [f"evalsuite.{p.stem}" for p in (ROOT / "evalsuite").glob("*.py")
                   if p.stem not in ("pytest_plugin", "__main__")]
        code = "import sys\n" + "".join(f"import {m}\n" for m in modules) + \
            "sys.exit(1 if 'pytest' in sys.modules else 0)"
        done = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True,
                              text=True, timeout=120)
        self.assertEqual(done.returncode, 0, done.stderr or "pytest was imported")


if __name__ == "__main__":
    unittest.main()
