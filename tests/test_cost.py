"""M4.5 Cost and latency (PL15.R1-R3, PL15.T1, PL15.T2).

The core, mapping and price tests use the standard library only. The judge spend tests need
the service packages and EVALS_TEST_DATABASE_URL, like test_service.py.
"""
import copy
import json
import tempfile
import unittest
from pathlib import Path

from evalsuite import api, manifest
from evalsuite.judge import FakeJudge
from evalsuite.models import VERDICT_FREE, InputError

from .helpers import ROOT
from .test_service import NEEDS_DB, TempDatabase, write_reports
from .test_team import inline_cases

KEY = "sk-ant-test-" + "k" * 30
PRICES = {"model-x": {"input": 2.0, "output": 10.0}}


def with_cost(cases):
    """The sample cases with a cost and a latency on every run."""
    raw = copy.deepcopy(cases)
    for n, case in enumerate(raw):
        for m, run in enumerate(case["runs"]):
            run["cost_usd"], run["latency_ms"] = 0.001 * (n + m), 100.0 + n * 7 + m
    return raw


def without(groups):
    for group in groups:
        for run in group["runs"]:
            for key in VERDICT_FREE:
                run.pop(key, None)
    return groups


class VerdictFree(unittest.TestCase):

    def test_pl15_t1_verdicts_are_identical_with_and_without_cost_data(self):
        plain = api.evaluate_cases(api.parse_cases(inline_cases()))
        costed = api.evaluate_cases(api.parse_cases(with_cost(inline_cases())))
        runs = [r for g in costed["groups"] for r in g["runs"]]
        self.assertTrue(all("cost_usd" in r and "latency_ms" in r for r in runs))
        self.assertEqual(json.dumps(without(costed["groups"]), sort_keys=True),
                         json.dumps(plain["groups"], sort_keys=True))
        self.assertEqual(costed["summary"], plain["summary"])

    def test_a_run_without_cost_data_keeps_its_shape(self):   # PL15.R1, PL7.T2's rule
        result = api.evaluate_cases(api.parse_cases(inline_cases()))
        self.assertFalse(any(k in r for g in result["groups"] for r in g["runs"]
                             for k in VERDICT_FREE))

    def test_a_run_without_cost_hashes_as_before_and_recorded_cost_is_part_of_the_case(self):
        plain = api.parse_cases(inline_cases())
        golden = (ROOT / "tests" / "fixtures" / "sample_dataset_version.txt").read_text(
            encoding="utf-8").strip()
        self.assertEqual(manifest.case_set_hash(plain), golden)
        costed = api.parse_cases(with_cost(inline_cases()))
        self.assertNotEqual(manifest.case_set_hash(costed), manifest.case_set_hash(plain),
                            "the same cases recorded with a cost are a different recording")

    def test_cost_and_latency_must_be_numbers_of_zero_or_more(self):
        for bad in (-1, True, "5", [1]):
            raw = inline_cases()[:1]
            raw[0]["runs"][0]["cost_usd"] = bad
            with self.subTest(bad=bad), self.assertRaises(InputError):
                api.parse_cases(raw)


class TraceCost(unittest.TestCase):

    def record(self, **fields):
        from evalservice.traces.record import Message, TraceRecord
        return TraceRecord("t1", (Message("user", "hi"), Message("assistant", "ok")), **fields)

    def test_pl15_r1_source_cost_plus_priced_token_counts(self):
        from evalservice.traces import mapper
        record = self.record(cost_usd=0.5, usage=(("model-x", 1000, 200),), latency_ms=12.3456)
        draft, _ = mapper.to_draft(record, "run_export", PRICES)
        self.assertEqual((draft["runs"][0]["cost_usd"], draft["runs"][0]["latency_ms"]),
                         (0.504, 12.346))

    def test_an_unpriced_or_uncounted_call_makes_the_cost_unknown(self):
        from evalservice.traces import mapper
        for usage in ((("model-y", 1000, 200),), (("model-x", None, 200),)):
            with self.subTest(usage=usage):
                self.assertIsNone(mapper.cost(self.record(cost_usd=0.5, usage=usage), PRICES))
        draft, _ = mapper.to_draft(self.record(), "run_export", PRICES)
        self.assertNotIn("cost_usd", draft["runs"][0])
        self.assertNotIn("latency_ms", draft["runs"][0])

    def test_langfuse_token_counts_without_a_cost_are_priced(self):
        from evalservice.traces.sources import langfuse
        record = langfuse.to_record("t1", [
            {"type": "GENERATION", "model": "model-x", "startTime": "2026-12-01T10:00:00.000Z",
             "endTime": "2026-12-01T10:00:02.500Z", "usageDetails": {"input": 1000, "output": 200},
             "input": "\"hi\"", "output": "\"ok\""}])
        self.assertEqual((record.cost_usd, record.usage, record.latency_ms),
                         (None, (("model-x", 1000, 200),), 2500.0))

    def test_otlp_spans_without_end_times_give_no_latency(self):
        from evalservice.traces.sources import otlp
        [record] = otlp.parse({"resourceSpans": [{"scopeSpans": [{"spans": [
            {"traceId": "t1", "startTimeUnixNano": "1000000"}]}]}]})
        self.assertIsNone(record.latency_ms)

    def test_a_run_export_with_a_negative_cost_is_refused(self):
        from evalservice.traces.record import SourceError
        from evalservice.traces.sources import run_export
        with self.assertRaises(SourceError):
            run_export.parse({"format": run_export.FORMAT,
                              "traces": [{"id": "t1", "cost_usd": -1}]})


class Prices(unittest.TestCase):

    def test_defaults_and_an_override(self):
        from evalservice import config
        merged = config.prices('{"claude-opus-5-6": {"input": 3, "output": 15}, '
                               '"model-x": {"input": 0, "output": 1.5}}')
        self.assertEqual(merged["claude-opus-5-6"], {"input": 3.0, "output": 15.0})
        self.assertEqual(merged["model-x"], {"input": 0.0, "output": 1.5})
        self.assertEqual(merged["claude-sonnet-5-6"], config.DEFAULT_PRICES["claude-sonnet-5-6"])
        self.assertEqual(config.Settings().price("claude-opus-5-6"), {"input": 4.0, "output": 20.0})
        for bad in ("not json", '{"m": {"input": -1, "output": 1}}', '{"m": {"input": 1}}', "[]"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                config.prices(bad)


class Spending(FakeJudge):
    """A judge that reports a fixed cost per call."""

    def score(self, item):
        self.usage = {"cost_usd": 0.006, "input_tokens": 1000, "output_tokens": 100}
        return super().score(item)


@NEEDS_DB
class JudgeSpend(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        from cryptography.fernet import Fernet

        from evalservice import config, db, ingest
        cls.database = TempDatabase()
        cls.addClassCleanup(cls.database.drop)
        holder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(holder.cleanup)
        reports = Path(holder.name) / "reports"
        write_reports(reports)
        db.migrate(cls.database.url)
        with db.connect(cls.database.url) as conn:
            cls.eid, _ = ingest.store(conn, ingest.load(reports, ROOT / "cases"))
        cls.settings = config.Settings(database_url=cls.database.url, auth="local",
                                       secret_key=Fernet.generate_key().decode())

    @classmethod
    def owner(cls, sql, params=()):
        import psycopg
        from psycopg.rows import dict_row
        with psycopg.connect(cls.database.url, row_factory=dict_row) as conn:
            cur = conn.execute(sql, params)
            return cur.fetchall() if cur.description else None

    def setUp(self):
        from evalservice import scoped, vault
        for table in ("judge_spend", "judge_results", "job_errors", "jobs", "tenant_secrets",
                      "tenant_limits"):
            self.owner(f"DELETE FROM {table}")
        self.ctx = scoped.cli("local")
        vault.put(self.connect(), self.ctx, self.settings, "model",
                  {"provider": "anthropic", "model": None, "api_key": KEY})

    def connect(self):
        from evalservice import db
        conn = db.connect(self.database.url)
        self.addCleanup(conn.close)
        return conn

    def limit(self, usd, zone="Asia/Kolkata"):
        from evalservice import tenants
        from evalservice.auth.guard import Principal
        who = Principal("user:root", "local", None, None, None, service_admin=True)
        return tenants.set_limits(self.connect(), who, "local", None, usd, zone)

    def run_jobs(self, settings=None, judge=Spending):
        from evalservice import jobs, judging
        handler = judging.install(settings or self.settings, lambda p, m, k: judge())
        return jobs.work(self.connect(), once=True, handlers={"judge": handler},
                         sleep=self.fail)

    def done(self):
        return self.owner("SELECT count(*) AS n FROM jobs WHERE status = 'done'")[0]["n"]

    def queue(self):
        from evalservice import judging
        return judging.queue(self.connect(), self.ctx, self.settings, self.eid)

    def test_pl15_t2_judge_jobs_wait_at_the_daily_limit_and_run_the_next_day(self):
        self.limit(0.01)
        queued = self.queue()["queued"]
        self.run_jobs()
        self.assertEqual(self.done(), 2, "0.006 + 0.006 reaches 0.01; the third waits")
        spent = self.owner("SELECT count(*) AS n, sum(cost_usd)::float8 AS usd, "
                           "sum(input_tokens) AS tokens FROM judge_spend")[0]
        self.assertEqual((spent["n"], spent["usd"], spent["tokens"]), (2, 0.012, 2000))
        waiting = self.owner(
            "SELECT attempts, last_error, next_attempt_at = (date_trunc('day', now() AT TIME "
            "ZONE 'Asia/Kolkata') + interval '1 day') AT TIME ZONE 'Asia/Kolkata' AS midnight "
            "FROM jobs WHERE status = 'queued'")
        self.assertEqual(len(waiting), queued - 2)
        self.assertTrue(all(w["midnight"] and w["attempts"] == 0 for w in waiting),
                        "deferred to the next local midnight, with no attempt used")
        self.assertIn("daily judge limit of $0.01", waiting[0]["last_error"])
        self.assertEqual(self.owner("SELECT count(*) AS n FROM job_errors")[0]["n"], 0)

        # The next day: yesterday's spend is before the new midnight, and the jobs are due.
        self.owner("UPDATE judge_spend SET at = at - interval '1 day'")
        self.owner("UPDATE jobs SET next_attempt_at = now() WHERE status = 'queued'")
        self.run_jobs()
        self.assertEqual(self.done(), 4)
        self.assertEqual(self.owner("SELECT count(*) AS n FROM judge_results")[0]["n"], 4)

    def test_without_a_limit_spend_is_recorded_and_nothing_waits(self):
        queued = self.queue()["queued"]
        self.assertEqual(self.run_jobs(), queued)
        self.assertEqual(self.owner("SELECT count(*) AS n FROM judge_spend")[0]["n"], queued)

    def test_a_limit_with_an_unpriced_model_is_refused_not_counted_as_free(self):
        self.limit(5)
        self.queue()
        self.run_jobs(self.settings.with_(model_prices={}))
        statuses = {r["status"] for r in self.owner("SELECT status FROM jobs")}
        self.assertEqual(statuses, {"dead"})
        error = self.owner("SELECT error FROM job_errors LIMIT 1")[0]["error"]
        self.assertIn("has no price", error)

    def test_a_judge_without_usage_records_no_spend(self):
        self.queue()
        self.run_jobs(judge=FakeJudge)
        self.assertEqual(self.owner("SELECT count(*) AS n FROM judge_spend")[0]["n"], 0)


if __name__ == "__main__":
    unittest.main()
