"""M3.6 Prompt and model registry link (PL16): versions.json in a case folder.

Standard library only. The service side is in test_service.py.
"""
import io
import json
import shutil
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from evalsuite import api, compare, manifest, registry
from evalsuite.__main__ import main
from evalsuite.models import InputError, case_files, load_cases

from .helpers import ROOT

CASES = ROOT / "cases"


class Registry(unittest.TestCase):

    def copy_cases(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp)
        shutil.copytree(CASES, tmp / "cases")
        shutil.copytree(ROOT / "data", tmp / "data")
        return tmp / "cases"

    def test_pl16_t1_every_sample_version_has_a_prompt_and_a_model(self):
        result, man = api.evaluate(CASES, with_manifest=True)
        graded = {g["version"] for g in result["groups"]}
        self.assertEqual(graded, {"examples", "v1", "v2"})
        for version in graded:
            with self.subTest(version=version):
                entry = man["versions"][version]
                self.assertTrue(entry["prompt_version"] and entry["model"])

    def test_pl16_r2_the_comparison_names_both_sides(self):
        found = api.compare(CASES, "v1", "v2")
        self.assertEqual(found["versions"], {
            "base": {"prompt_version": "disk-cleanup-prompt@1", "model": "assistant-model-2026-03"},
            "new": {"prompt_version": "disk-cleanup-prompt@2", "model": "assistant-model-2026-03"}})
        text = compare.markdown(found)
        self.assertIn("| v1 | disk-cleanup-prompt@1 | assistant-model-2026-03 |", text)

    def test_the_map_is_not_a_case_and_changes_no_grading(self):
        folder = self.copy_cases()
        self.assertNotIn(registry.REGISTRY_FILE, [p.name for p in case_files(folder)])
        with_map, man_with = api.evaluate(folder, with_manifest=True)
        compared_with = api.compare(folder, "v1", "v2")
        (folder / "versions.json").unlink()
        without, man_without = api.evaluate(folder, with_manifest=True)
        compared_without = api.compare(folder, "v1", "v2")
        self.assertEqual(json.dumps(with_map, sort_keys=True), json.dumps(without, sort_keys=True))
        self.assertEqual(man_with.pop("versions")["v2"]["prompt_version"],
                         "disk-cleanup-prompt@2")
        self.assertEqual(man_with, man_without, "the manifest has versions only with a map")
        self.assertEqual(manifest.case_set_hash(load_cases(folder)),
                         man_without["case_set_hash"])
        compared_with.pop("versions")
        self.assertEqual(compared_with, compared_without)
        self.assertNotIn("Prompt version", compare.markdown(compared_without))

    def test_a_version_without_an_entry_is_not_recorded(self):
        found = api.version_pair({"v1": {"prompt_version": "p", "model": "m"}}, "v1", "v9")
        self.assertEqual(found, {"base": {"prompt_version": "p", "model": "m"}, "new": None})
        self.assertIsNone(api.version_pair(None, "v1", "v2"))
        result = dict(api.compare(CASES, "v1", "v2"), versions=found)
        self.assertIn("| v2 | not recorded | not recorded |", compare.markdown(result))

    def test_a_bad_map_is_refused(self):
        good = {"prompt_version": "p@1", "model": "m"}
        for bad in ([], {}, {"v1": "p@1"}, {"v1": {"prompt_version": "p@1"}},
                    {"v1": dict(good, extra="x")}, {"v1": dict(good, model=" ")},
                    {"v1": dict(good, model=3)}, {"": good}):
            with self.subTest(bad=bad), self.assertRaises(InputError):
                api.parse_versions(bad)
        self.assertEqual(api.parse_versions({"v2": good, "v1": good}), {"v1": good, "v2": good})

    def test_the_command_line_refuses_a_broken_map(self):
        folder = self.copy_cases()
        (folder / "versions.json").write_text("{not json", encoding="utf-8")
        err, out = io.StringIO(), io.StringIO()
        with redirect_stderr(err), redirect_stdout(out):
            code = main(["run", "--cases", str(folder), "--out", str(folder.parent / "out")])
        self.assertEqual(code, 2)
        self.assertIn("versions.json", err.getvalue())
        self.assertFalse((folder.parent / "out").exists())


if __name__ == "__main__":
    unittest.main()
