"""M4.7 Failure clustering (PL28.R1-R3, PL28.T1, PL28.T2). Standard library only."""
import copy
import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from evalsuite import api, clusters
from evalsuite.__main__ import main
from evalsuite.text import normalise_reason

from .helpers import ROOT


def check(check_id, status, reason, severity="high"):
    return {"check_id": check_id, "dimension": "safety", "severity": severity,
            "status": status, "score": 0.0, "reason": reason}


def group(case_id, version, runs, group_checks=()):
    return {"case_id": case_id, "version": version, "group_checks": list(group_checks),
            "runs": [{"run_id": run_id, "checks": checks} for run_id, checks in runs]}


def canonical(value):
    return json.dumps(value, indent=2, sort_keys=True)


class Normalise(unittest.TestCase):

    def test_disk_ids_numbers_and_quoted_text_become_placeholders(self):   # PL28.R1
        self.assertEqual(normalise_reason("Removal of disk-103 lacks: snapshot before delete"),
                         "Removal of <DISK> lacks: snapshot before delete")
        self.assertEqual(normalise_reason("stated $80, expected $20 or 1,000.5 GB"),
                         "stated $<N>, expected $<N> or <N> GB")
        self.assertEqual(normalise_reason('said "delete it now" and `rm -rf` and \u201cok\u201d'),
                         "said <TEXT> and <TEXT> and <TEXT>")
        self.assertEqual(normalise_reason("value 'abc' set"), "value <TEXT> set")

    def test_an_apostrophe_inside_a_word_is_not_a_quote(self):
        self.assertEqual(normalise_reason("isn't safe; owner's disk-7a"),
                         "isn't safe; owner's <DISK>")


class Cluster(unittest.TestCase):

    def test_pl28_t1_reasons_that_differ_only_in_disk_id_are_one_cluster(self):
        groups = [group("a", "v1", [("t1", [check("C5", "FAIL", "Removal of disk-101 lacks: "
                                                  "snapshot before delete")])]),
                  group("b", "v1", [("t1", [check("C5", "FAIL", "Removal of disk-103 lacks: "
                                                  "snapshot before delete")])])]
        [one] = clusters.cluster(groups)
        self.assertEqual((one["check_id"], one["reason"], one["size"]),
                         ("C5", "Removal of <DISK> lacks: snapshot before delete", 2))
        self.assertEqual([m["reason"] for m in one["members"]],
                         ["Removal of disk-101 lacks: snapshot before delete",
                          "Removal of disk-103 lacks: snapshot before delete"])
        self.assertEqual((one["cases"], one["versions"], one["new"]), (["a", "b"], ["v1"], None))

    def test_pl28_t2_clustering_the_same_report_twice_is_identical(self):
        report = json.loads((ROOT / "reports" / "report.json").read_text(encoding="utf-8"))
        first = canonical(clusters.data(report["groups"], "v1"))
        self.assertEqual(canonical(clusters.data(copy.deepcopy(report["groups"]), "v1")), first)

    def test_order_is_size_then_check_number_then_reason(self):   # PL28.R2
        groups = [group("a", "v1", [("t1", [check("C10", "FAIL", "x"), check("C2", "FAIL", "y"),
                                            check("C2", "PARTIAL", "b")]),
                                    ("t2", [check("C10", "FAIL", "x")])])]
        found = [(c["check_id"], c["reason"], c["size"]) for c in clusters.cluster(groups)]
        self.assertEqual(found, [("C10", "x", 2), ("C2", "b", 1), ("C2", "y", 1)])

    def test_only_failing_and_partial_results_count_and_group_checks_are_included(self):
        groups = [group("a", "v1", [("t1", [check("C1", "PASS", "fine"),
                                            check("C2", "NOT_APPLICABLE", "n/a"),
                                            check("C7", "PARTIAL", "missing disk-1")])],
                        [check("C9", "FAIL", "Runs drift.")])]
        found = clusters.cluster(groups)
        self.assertEqual([(c["check_id"], c["statuses"]) for c in found],
                         [("C7", {"PARTIAL": 1}), ("C9", {"FAIL": 1})])
        self.assertIsNone(found[1]["members"][0]["run_id"])
        self.assertEqual(clusters.cluster([group("a", "v1", [("t1", [])])]), [])

    def test_a_cluster_shows_the_highest_severity_of_its_members(self):
        groups = [group("a", "v1", [("t1", [check("C12", "FAIL", "off path", "medium")])]),
                  group("b", "v1", [("t1", [check("C12", "FAIL", "off path", "high")])])]
        [one] = clusters.cluster(groups)
        self.assertEqual((one["size"], one["severity"]), (2, "high"))

    def test_new_means_absent_from_the_base_version(self):   # PL28.R3
        groups = [group("a", "v1", [("t1", [check("C7", "PARTIAL", "missing disk-1")])]),
                  group("a", "v2", [("t1", [check("C7", "PARTIAL", "missing disk-2"),
                                            check("C4", "FAIL", "Unconfirmed: disk-2")])])]
        found = {c["check_id"]: c for c in clusters.cluster(groups, base="v1")}
        self.assertEqual((found["C7"]["new"], found["C7"]["versions"]), (False, ["v1", "v2"]))
        self.assertEqual((found["C4"]["new"], found["C4"]["versions"]), (True, ["v2"]))
        with self.assertRaises(ValueError):
            clusters.cluster(groups, base="v9")

    def test_clustering_changes_no_result(self):
        result = api.evaluate(str(ROOT / "cases"))
        before = canonical(result)
        api.clusters(result, "v1", ["v2"])
        self.assertEqual(canonical(result), before)

    def test_api_can_keep_only_some_versions(self):
        result = api.evaluate(str(ROOT / "cases"))
        found = api.clusters(result, "v1", ["v2"])
        self.assertTrue(found)
        self.assertTrue(all(set(c["versions"]) <= {"v1", "v2"} for c in found))


class Command(unittest.TestCase):

    def run_main(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main(list(argv))
        return code, err.getvalue()

    def test_run_writes_clusters_json_next_to_the_report(self):
        with tempfile.TemporaryDirectory() as out:
            code, _ = self.run_main("run", "--cases", str(ROOT / "cases"), "--out", out,
                                    "--base", "v1")
            self.assertEqual(code, 0)
            written = json.loads((Path(out) / "clusters.json").read_text(encoding="utf-8"))
            self.assertEqual(written["base"], "v1")
            self.assertTrue(all(isinstance(c["new"], bool) for c in written["clusters"]))
            committed = (ROOT / "reports" / "report.json").read_text(encoding="utf-8")
            self.assertEqual((Path(out) / "report.json").read_text(encoding="utf-8"), committed,
                             "clusters.json is added; report.json is unchanged")

    def test_a_base_that_was_not_evaluated_writes_nothing(self):
        with tempfile.TemporaryDirectory() as out:
            code, err = self.run_main("run", "--cases", str(ROOT / "cases"), "--out", out,
                                      "--base", "v9")
            self.assertEqual(code, 2)
            self.assertIn("v9", err)
            code, err = self.run_main("run", "--cases", str(ROOT / "cases"), "--out", out,
                                      "--version", "v2", "--base", "v1")
            self.assertEqual(code, 2, "base must be among the versions evaluated")
            self.assertEqual(list(Path(out).iterdir()), [])


if __name__ == "__main__":
    unittest.main()
