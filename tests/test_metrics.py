"""M4.2 Prometheus metrics (PL6.R1, PL6.R2, PL6.T1).

Skipped like test_service.py unless the service packages are installed and
EVALS_TEST_DATABASE_URL is set.
"""
import tempfile
import unittest
from pathlib import Path

from .helpers import ROOT
from .test_service import NEEDS_DB, TempDatabase, write_reports

TOKEN = "scrape-" + "s" * 30


def parse(text):
    """{(name, labels as a sorted tuple): value} from the Prometheus text format."""
    from prometheus_client.parser import text_string_to_metric_families
    return {(s.name, tuple(sorted(s.labels.items()))): s.value
            for family in text_string_to_metric_families(text) for s in family.samples}


@NEEDS_DB
class Metrics(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        from evalservice import config, db, ingest
        cls.database = TempDatabase()
        cls.addClassCleanup(cls.database.drop)
        holder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(holder.cleanup)
        reports = Path(holder.name) / "reports"
        cls.result, _ = write_reports(reports)
        db.migrate(cls.database.url)
        with db.connect(cls.database.url) as conn:
            cls.eid, _ = ingest.store(conn, ingest.load(reports, ROOT / "cases"))
        cls.client = cls.make_client(config.Settings(database_url=cls.database.url,
                                                     auth="local", metrics_token=TOKEN))

    @classmethod
    def make_client(cls, settings):
        from fastapi.testclient import TestClient

        from evalservice import app
        service = app.create_app(cls.database.url, migrate_on_start=False, settings=settings)
        client = TestClient(service, client=("127.0.0.1", 50000),
                            base_url="http://127.0.0.1:8001")
        cls.addClassCleanup(client.close)
        return client

    @classmethod
    def owner(cls, sql, params=()):
        import psycopg
        from psycopg.rows import dict_row
        with psycopg.connect(cls.database.url, row_factory=dict_row) as conn:
            cur = conn.execute(sql, params)
            return cur.fetchall() if cur.description else None

    def scrape(self):
        response = self.client.get("/metrics", headers={"Authorization": f"Bearer {TOKEN}"})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertTrue(response.headers["content-type"].startswith("text/plain"))
        return response.text

    def test_pl6_t1_runs_total_sums_to_55_split_34_14_7(self):
        found = parse(self.scrape())
        runs = {k: v for k, v in found.items() if k[0] == "evals_runs_total"}
        self.assertEqual(sum(runs.values()), 55)
        by_verdict = {}
        for (_, labels), value in runs.items():
            verdict = dict(labels)["verdict"]
            by_verdict[verdict] = by_verdict.get(verdict, 0) + value
        self.assertEqual(by_verdict, {"PASS": 34, "FAIL": 14, "BORDERLINE": 7})
        self.assertEqual({dict(k[1])["tenant"] for k in runs}, {"local"})

    def test_pl6_r1_every_metric_is_reported_from_the_store(self):
        text = self.scrape()
        found = parse(text)
        names = {name for name, _ in found}
        for wanted in ("evals_runs_total", "evals_check_results_total", "evals_label_mismatches",
                       "evals_regressions", "evals_request_seconds_count"):
            self.assertIn(wanted, names)
        for family in ("evals_judge_agreement_ratio", "evals_jobs", "evals_dead_letters"):
            self.assertIn(f"# TYPE {family} gauge", text, "declared even when empty")
        self.assertEqual(found[("evals_label_mismatches", (("tenant", "local"),))], 0)
        stored = self.owner("SELECT comparison FROM comparisons")[0]["comparison"]
        key = ("evals_regressions", (("base", "v1"), ("new", "v2"), ("tenant", "local")))
        self.assertEqual(found[key], len(stored["regressions"]))
        fails = sum(v for (name, labels), v in found.items()
                    if name == "evals_check_results_total" and dict(labels)["status"] == "FAIL")
        self.assertEqual(fails, self.owner("SELECT count(*) AS n FROM check_results "
                                           "WHERE status = 'FAIL'")[0]["n"])

    def test_pl6_r1_jobs_dead_letters_and_judge_agreement(self):
        from evalservice import db, jobs, scoped
        self.owner("DELETE FROM judge_results")
        ctx = scoped.cli("local")
        with db.connect(self.database.url) as conn:
            dead, _ = jobs.enqueue(conn, ctx, "judge", {"n": 1})
            jobs.enqueue(conn, ctx, "judge", {"n": 2})
        self.owner("UPDATE jobs SET status = 'dead' WHERE job_id = %s", (dead["job_id"],))
        good, bad = (self.owner("SELECT case_id, version, run_id FROM run_results "
                                "WHERE NOT trials AND expected_label = %s ORDER BY case_id "
                                "LIMIT 1", (label,))[0] for label in ("good", "bad"))
        for run in (good, bad):   # the judge passes both: it agrees with one label of two
            self.owner("INSERT INTO judge_results VALUES ('local', %s, %s, %s, %s, %s)",
                       (self.eid, run["case_id"], run["version"], run["run_id"],
                        '{"passed": true, "model": "fixed", "score": 1.0}'))
        flagged = self.owner("SELECT case_id, version, run_id FROM run_results "   # a trial:
                             "WHERE verdict = 'PASS' AND trials ORDER BY case_id LIMIT 1")[0]
        self.owner("INSERT INTO judge_results VALUES ('local', %s, %s, %s, %s, %s)",
                   (self.eid, flagged["case_id"], flagged["version"], flagged["run_id"],
                    '{"passed": false, "model": "fixed", "score": 0.1}'))
        found = parse(self.scrape())
        self.assertEqual(found[("evals_jobs", (("kind", "judge"), ("status", "dead")))], 1)
        self.assertEqual(found[("evals_jobs", (("kind", "judge"), ("status", "queued")))], 1)
        self.assertEqual(found[("evals_dead_letters", (("kind", "judge"),))], 1)
        agreement = ("evals_judge_agreement_ratio", (("model", "fixed"), ("tenant", "local")))
        self.assertEqual(found[agreement], 0.5, "trials are not compared with labels")
        flags = ("evals_judge_flags", (("model", "fixed"), ("tenant", "local")))
        self.assertEqual(found[flags], 1)
        self.owner("DELETE FROM jobs")
        self.owner("DELETE FROM judge_results")

    def test_b9_judge_spend_today_and_the_daily_limit(self):
        from evalservice import db, jobs, scoped
        with db.connect(self.database.url) as conn:
            job, _ = jobs.enqueue(conn, scoped.cli("local"), "judge", {"spend": 1})
        for usd, model, ago in ((0.25, "fixed", "0"), (0.5, "fixed", "2 days"),
                                (None, "unpriced", "0")):
            self.owner("INSERT INTO judge_spend (tenant_id, job_id, evaluation_id, model, "
                       "cost_usd, at) VALUES ('local', %s, %s, %s, %s, now() - %s::interval)",
                       (job["job_id"], self.eid, model, usd, ago))
        self.owner("INSERT INTO tenant_limits (tenant_id, judge_usd_per_day, updated_by) "
                   "VALUES ('local', 2, 'test')")
        try:
            text = self.scrape()
            found = parse(text)
            self.assertIn("# TYPE evals_judge_spend_usd_total counter", text)
            spend = ("evals_judge_spend_usd_total", (("model", "fixed"), ("tenant", "local")))
            self.assertEqual(found[spend], 0.75, "every stored call")
            self.assertEqual(found[("evals_judge_spend_usd_total",
                                    (("model", "unpriced"), ("tenant", "local")))], 0)
            self.assertEqual(found[("evals_judge_spend_today_usd", (("tenant", "local"),))],
                             0.25, "since local midnight only")
            self.assertEqual(found[("evals_judge_limit_usd", (("tenant", "local"),))], 2)
        finally:
            self.owner("DELETE FROM tenant_limits")
            self.owner("DELETE FROM judge_spend")
            self.owner("DELETE FROM jobs")

    def test_pl6_r2_labels_are_bounded_and_name_no_case_or_run(self):
        from evalservice import metrics
        found = parse(self.scrape())
        names = {name for _, labels in found for name, _ in labels}
        self.assertTrue(names <= set(metrics.LABELS) | {"le"}, names)
        values = {value for _, labels in found for _, value in labels}
        ids = {r["case_id"] for r in self.owner("SELECT DISTINCT case_id FROM run_results")}
        ids |= {r["run_id"] for r in self.owner("SELECT DISTINCT run_id FROM run_results")}
        self.assertEqual(values & ids, set())
        self.assertEqual(len(values & {"examples", "v1", "v2"}), 3, "versions are labels")

    def test_metrics_need_the_scraper_token_and_are_off_without_one(self):
        from evalservice import config
        for header in ({}, {"Authorization": "Bearer wrong"}, {"Authorization": TOKEN}):
            refused = self.client.get("/metrics", headers=header)
            self.assertEqual(refused.status_code, 401, header)
        off = self.make_client(config.Settings(database_url=self.database.url, auth="local"))
        self.assertEqual(off.get("/metrics").status_code, 404)
        self.assertNotIn("/metrics", self.client.get("/api/v1/openapi.json").text)
        with self.assertRaises(ValueError):
            config.from_env(metrics_token="short")


if __name__ == "__main__":
    unittest.main()
