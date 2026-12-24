"""GitHub Action entry point (evalsuite.ci): outputs, job summary and gates."""
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path

from evalsuite import ci

from .helpers import ROOT


class ActionEntryPoint(unittest.TestCase):
    def run_ci(self, **extra):
        holder = tempfile.TemporaryDirectory()  # enterContext needs Python 3.11; we support 3.10
        self.addCleanup(holder.cleanup)
        tmp = Path(holder.name)
        env = {"EVALS_CASES": str(ROOT / "cases"), "EVALS_OUT": str(tmp / "out"),
               "GITHUB_OUTPUT": str(tmp / "output"), "GITHUB_STEP_SUMMARY": str(tmp / "summary"),
               **extra}
        with redirect_stdout(StringIO()) as printed:
            code = ci.main(env)
        read = lambda name: (tmp / name).read_text(encoding="utf-8") if (tmp / name).exists() else ""  # noqa: E731
        return code, read("output"), read("summary"), printed.getvalue(), tmp / "out"

    def test_reports_outputs_and_summary(self):
        code, output, summary, _, out = self.run_ci(EVALS_BASE="v1", EVALS_NEW="v2")
        self.assertEqual(code, 0)
        self.assertIn("regressions=1", output)
        self.assertIn("label-mismatches=0", output)
        self.assertIn("# Agent evals", summary)
        self.assertIn("cleanup_regression", summary)
        for name in ("report.json", "report.md", "comparison.json", "comparison.md"):
            self.assertTrue((out / name).exists(), name)

    def test_gates(self):
        code, _, _, printed, _ = self.run_ci(EVALS_BASE="v1", EVALS_NEW="v2",
                                             EVALS_FAIL_ON_REGRESSION="true")
        self.assertEqual(code, 1)
        self.assertIn("::error::", printed)
        self.assertEqual(self.run_ci(EVALS_FAIL_ON_FAIL="true")[0], 1)  # planned FAIL in v2

    def test_bad_input_exits_2(self):
        code, _, _, printed, _ = self.run_ci(EVALS_CASES=str(ROOT / "no-such-dir"))
        self.assertEqual(code, 2)
        self.assertIn("::error::", printed)


if __name__ == "__main__":
    unittest.main()
