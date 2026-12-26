"""M4.2 dashboards as code (PL6.R3), offline: the JSON is valid, every panel uses a
provisioned data source, and every metric a query names is one the service exports.
Backlog B9 (PL6.R4) adds Langfuse's ClickHouse: its dashboard reads the scores table only,
of the chosen project only.

The live check, that Grafana loads them with no missing data source and that the ClickHouse
queries return rows (PL6.T2), is deploy/grafana/check.py, run in CI against Grafana and
ClickHouse containers.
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
            "evals_request_seconds_count", "evals_request_seconds_sum",
            "evals_judge_spend_usd_total", "evals_judge_spend_today_usd", "evals_judge_limit_usd"}
PROMETHEUS_BOARDS = {"quality", "judge", "operations"}


class Dashboards(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.boards = {p.stem: json.loads(p.read_text(encoding="utf-8"))
                      for p in sorted((GRAFANA / "dashboards").glob("*.json"))}
        cls.sources = {}
        for path in (GRAFANA / "provisioning" / "datasources").glob("*.yml"):
            text = path.read_text(encoding="utf-8")
            cls.sources[path.stem] = (re.search(r"^\s*uid:\s*(\S+)", text, re.M).group(1),
                                      re.search(r"^\s*type:\s*(\S+)", text, re.M).group(1))
        cls.uid = cls.sources["prometheus"][0]

    def test_pl6_r3_quality_judge_and_operations_are_shipped(self):
        self.assertEqual(set(self.boards), PROMETHEUS_BOARDS | {"langfuse"})
        self.assertEqual(len({b["uid"] for b in self.boards.values()}), 4)
        for board in self.boards.values():
            self.assertFalse(board["editable"], "change them in the repository")

    def test_every_panel_uses_the_provisioned_data_source(self):
        wanted = {name: self.uid for name in PROMETHEUS_BOARDS}
        wanted["langfuse"] = self.sources["langfuse-clickhouse"][0]
        for name, board in self.boards.items():
            for panel in board["panels"]:
                for where in [panel, *panel["targets"]]:
                    self.assertEqual(where["datasource"]["uid"], wanted[name],
                                     (name, panel["title"]))
            for variable in board["templating"]["list"]:
                self.assertEqual(variable["datasource"]["uid"], wanted[name])

    def test_pl6_r4_clickhouse_queries_read_scores_of_one_project_only(self):
        board = self.boards["langfuse"]
        self.assertEqual(self.sources["langfuse-clickhouse"][1], "grafana-clickhouse-datasource")
        sqls = [t["rawSql"] for p in board["panels"] for t in p["targets"]]
        self.assertEqual(len(sqls), 5)
        for sql in sqls:
            with self.subTest(sql=sql):
                self.assertTrue(sql.startswith("SELECT "))
                self.assertEqual(re.findall(r"\bFROM\s+(\w+)", sql), ["scores"])
                self.assertIn("project_id = ${project:sqlstring}", sql, "quoted by Grafana")
                self.assertIn("is_deleted = 0", sql)
                self.assertIn("$__timeFilter(timestamp)", sql)
                self.assertNotRegex(sql.upper(), r"\b(INSERT|ALTER|DROP|CREATE|SYSTEM)\b")
        [variable] = board["templating"]["list"]
        self.assertEqual(variable["query"]["rawSql"],
                         "SELECT DISTINCT project_id FROM scores ORDER BY project_id")

    def test_every_query_names_an_exported_metric(self):
        named = set()
        for name, board in self.boards.items():
            if name not in PROMETHEUS_BOARDS:
                continue
            for panel in board["panels"]:
                for target in panel["targets"]:
                    named |= set(re.findall(r"\bevals_[a-z_]+", target["expr"]))
            for variable in board["templating"]["list"]:
                named |= set(re.findall(r"\bevals_[a-z_]+", variable["definition"]))
        self.assertTrue(named <= EXPORTED, named - EXPORTED)
        self.assertIn("evals_runs_total", named)

    def test_no_query_groups_by_an_unbounded_label(self):
        for name, board in self.boards.items():
            if name not in PROMETHEUS_BOARDS:
                continue
            for panel in board["panels"]:
                for target in panel["targets"]:
                    for labels in re.findall(r"by \(([^)]*)\)", target["expr"]):
                        used = {x.strip() for x in labels.split(",")}
                        self.assertTrue(used <= {"tenant", "version", "verdict", "check",
                                                 "status", "kind", "model", "le"}, used)


if __name__ == "__main__":
    unittest.main()
