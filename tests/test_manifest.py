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

    def test_every_check_and_grading_module_is_listed(self):
        from evalsuite.checks import REGISTRY
        grading = {f"evalsuite/{name}" for name in manifest.GRADING_MODULES}
        self.assertEqual(set(manifest.checks_version()), set(REGISTRY) | grading)

    def test_pl4_r1_a_change_in_text_or_engine_blocks_the_comparison(self):  # M1.10 item 5
        old = {"checks_version": manifest.checks_version()}
        for name in ("text.py", "engine.py"):
            copy = Path(tempfile.mkdtemp())
            self.addCleanup(shutil.rmtree, copy)
            shutil.copytree(manifest.PACKAGE, copy, dirs_exist_ok=True,
                            ignore=shutil.ignore_patterns("__pycache__"))
            with open(copy / name, "a", encoding="utf-8") as handle:
                handle.write("\n# a grading change\n")
            new = {"checks_version": manifest.checks_version(copy)}
            with self.assertRaisesRegex(ValueError, f"evalsuite/{name}"):
                manifest.check_comparable(old, new)
            self.assertEqual(manifest.check_comparable(old, new, allow_check_change=True),
                             [f"evalsuite/{name}"])

    def test_the_hashed_modules_are_everything_the_grading_code_imports(self):
        """Walk relative imports from the checks and the hashed modules: every evalsuite
        module reached must be hashed, so a new helper cannot slip past PL4.R1."""
        import ast
        package = manifest.PACKAGE
        hashed = {package / name for name in manifest.GRADING_MODULES}
        todo = list(hashed) + sorted((package / "checks").glob("c*.py"))
        seen = set()
        while todo:
            path = todo.pop()
            if path in seen:
                continue
            seen.add(path)
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if isinstance(node, ast.ImportFrom) and node.level:
                    base = path.parent
                    for _ in range(node.level - 1):
                        base = base.parent
                    names = [node.module] if node.module else [a.name for a in node.names]
                    for name in names:
                        target = base.joinpath(*name.split("."))
                        for candidate in (target.with_suffix(".py"), target / "__init__.py"):
                            if candidate.is_file():
                                todo.append(candidate)
        checks = set((package / "checks").glob("c*.py"))
        self.assertEqual(seen - checks - hashed, set())
        for display in ("report.py", "server.py", "mcp.py", "__main__.py", "compare.py"):
            self.assertNotIn(package / display, hashed)


if __name__ == "__main__":
    unittest.main()
