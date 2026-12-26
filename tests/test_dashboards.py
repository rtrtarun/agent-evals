"""M4.2 dashboards as code (PL6.R3), offline: the JSON is valid, every panel uses the one
provisioned data source, and every metric a query names is one the service exports.

The live check, that Grafana loads them with no missing data source (PL6.T2), is
deploy/grafana/check.py, run in CI against a Grafana container.
"""
import json
import re
import unittest

from .helpers import ROOT

GRAFANA = ROOT / "deploy" / "grafana"
# What evalservice/metrics.py exports, with the suffixes Prometheus adds.
EXPORTED = {"evals_runs_total", "evals_check_results_total", "evals_label_mismatches",
            "evals_regressions", "evals_judge_agreement_ratio", "evals_judge_flags",
            "evals_jobs", "evals_dead_letters", "evals_request_seconds_bucket",
            "evals_request_seconds_count", "evals_request_seconds_sum"}


class Dashboards(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.boards = {p.stem: json.loads(p.read_text(encoding="utf-8"))
                      for p in sorted((GRAFANA / "dashboards").glob("*.json"))}
        source = (GRAFANA / "provisioning" / "datasources" / "prometheus.yml").read_text(
            encoding="utf-8")
        cls.uid = re.search(r"^\s*uid:\s*(\S+)", source, re.M).group(1)

    def test_pl6_r3_quality_judge_and_operations_are_shipped(self):
        self.assertEqual(set(self.boards), {"quality", "judge", "operations"})
        self.assertEqual(len({b["uid"] for b in self.boards.values()}), 3)
        for board in self.boards.values():
            self.assertFalse(board["editable"], "change them in the repository")

    def test_every_panel_uses_the_provisioned_data_source(self):
        for name, board in self.boards.items():
            for panel in board["panels"]:
                for where in [panel, *panel["targets"]]:
                    self.assertEqual(where["datasource"]["uid"], self.uid, (name, panel["title"]))
            for variable in board["templating"]["list"]:
                self.assertEqual(variable["datasource"]["uid"], self.uid)

    def test_every_query_names_an_exported_metric(self):
        named = set()
        for board in self.boards.values():
            for panel in board["panels"]:
                for target in panel["targets"]:
                    named |= set(re.findall(r"\bevals_[a-z_]+", target["expr"]))
            for variable in board["templating"]["list"]:
                named |= set(re.findall(r"\bevals_[a-z_]+", variable["definition"]))
        self.assertTrue(named <= EXPORTED, named - EXPORTED)
        self.assertIn("evals_runs_total", named)

    def test_no_query_groups_by_an_unbounded_label(self):
        for board in self.boards.values():
            for panel in board["panels"]:
                for target in panel["targets"]:
                    for labels in re.findall(r"by \(([^)]*)\)", target["expr"]):
                        used = {x.strip() for x in labels.split(",")}
                        self.assertTrue(used <= {"tenant", "version", "verdict", "check",
                                                 "status", "kind", "model", "le"}, used)


if __name__ == "__main__":
    unittest.main()
