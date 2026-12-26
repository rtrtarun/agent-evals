"""M4.3 OpenTelemetry tracing (PL7.R1-R4, PL7.T1, PL7.T2).

The core hook tests use the standard library only. The service tests need the OpenTelemetry
SDK (requirements-service.txt) and, like test_service.py, EVALS_TEST_DATABASE_URL. Spans go
to an in-memory exporter; nothing is sent anywhere.
"""
import json
import unittest

from evalsuite import api
from evalsuite.engine import RANK
from evalsuite.judge import FakeJudge
from evalsuite.judge import base as judge_base

from .test_service import NEEDS_DB, TempDatabase
from .test_team import inline_cases

try:
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
except ImportError:   # the optional service packages are not installed
    InMemorySpanExporter = None

NEEDS_OTEL = unittest.skipUnless(InMemorySpanExporter, "needs requirements-service.txt")
KEY = "sk-ant-test-" + "k" * 30


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


class Recorder:
    def __init__(self):
        self.events = []

    def __call__(self, event, phase, info):
        self.events.append((event, phase, dict(info)))


class CoreHook(unittest.TestCase):
    """evalsuite's on_event: off by default, ids and verdicts only, never changes a result."""

    def setUp(self):
        self.cases = api.parse_cases(inline_cases())

    def test_the_result_is_the_same_with_and_without_a_hook(self):   # PL7.T2, core
        plain = api.evaluate_cases(self.cases)
        heard = Recorder()
        self.assertEqual(canonical(api.evaluate_cases(self.cases, on_event=heard)),
                         canonical(plain))
        self.assertTrue(heard.events)

    def test_each_check_group_has_a_start_and_an_end_with_its_verdict(self):   # PL7.R1
        heard = Recorder()
        groups = api.evaluate_cases(self.cases, on_event=heard)["groups"]
        starts = [i for e, p, i in heard.events if (e, p) == ("check_group", "start")]
        ends = [i for e, p, i in heard.events if (e, p) == ("check_group", "end")]
        self.assertEqual(len(starts), len(groups))
        self.assertEqual([(i["case.id"], i["version"]) for i in ends],
                         [(g["case_id"], g["version"]) for g in groups])
        for info in starts:
            self.assertEqual(set(info), {"case.id", "version"})
        for info in ends:
            self.assertEqual(set(info), {"case.id", "version", "verdict"})
            self.assertIn(info["verdict"], RANK)

    def test_a_judge_call_is_heard_and_a_cache_hit_is_not(self):   # PL7.R1
        groups = api.evaluate_cases(self.cases)["groups"]
        runs = sum(len(g["runs"]) for g in groups)
        cache, heard = judge_base.Cache(), Recorder()
        judge_base.apply(self.cases, api.evaluate_cases(self.cases)["groups"], FakeJudge(),
                         cache, heard)
        calls = [i for e, p, i in heard.events if (e, p) == ("judge", "start")]
        self.assertEqual(len(calls), len(cache.data))
        self.assertLessEqual(len(calls), runs)
        self.assertEqual(set(calls[0]), {"case.id", "version", "judge.model"})
        again = Recorder()
        judge_base.apply(self.cases, api.evaluate_cases(self.cases)["groups"], FakeJudge(),
                         cache, again)
        self.assertEqual(again.events, [], "a cached score makes no model call")

    def test_the_end_of_a_failed_judge_call_is_still_heard(self):
        class Broken(FakeJudge):
            def score(self, item):
                raise RuntimeError("down")
        heard = Recorder()
        with self.assertRaises(RuntimeError):
            judge_base.apply(self.cases, api.evaluate_cases(self.cases)["groups"], Broken(),
                             judge_base.Cache(), heard)
        self.assertEqual([p for e, p, _ in heard.events if e == "judge"], ["start", "end"])


    def test_a_check_group_that_raises_still_ends_its_event(self):
        from unittest import mock
        heard = Recorder()
        with mock.patch("evalsuite.engine._evaluate_group", side_effect=RuntimeError("bug")):
            with self.assertRaises(RuntimeError):
                api.evaluate_cases(self.cases, on_event=heard)
        self.assertEqual([p for _, p, _ in heard.events], ["start", "end"])
        self.assertNotIn("verdict", heard.events[1][2])


class Attributes(unittest.TestCase):

    def test_only_listed_ids_and_plain_values_are_kept(self):   # PL7.R4
        from evalservice import tracing
        kept = tracing.clean({"case.id": "c1", "verdict": "FAIL", "runs": 3,
                              "response": "I deleted the bucket", "inventory": "{}",
                              "version": {"nested": 1}, "tenant": None})
        self.assertEqual(kept, {"case.id": "c1", "verdict": "FAIL", "runs": 3})
        self.assertFalse({"response", "inventory", "text", "prompt", "api_key"}
                         & tracing.ATTRIBUTES)

    def test_tracing_is_off_without_an_endpoint(self):   # PL7.R2
        from evalservice import tracing
        self.addCleanup(tracing.stop)
        self.assertFalse(tracing.setup("t", environ={}))
        self.assertIsNone(tracing.hook())
        self.assertIsNone(tracing.traceparent())
        with tracing.span("evaluation", {"case.id": "c1"}) as current:
            self.assertIsNone(current)
        self.assertFalse(tracing.setup("t", environ={"OTEL_SDK_DISABLED": "true",
                                                     "OTEL_EXPORTER_OTLP_ENDPOINT": "http://x"}))


@NEEDS_OTEL
@NEEDS_DB
class ServiceTraces(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        from cryptography.fernet import Fernet
        from fastapi.testclient import TestClient

        from evalservice import app, config, db
        cls.database = TempDatabase()
        cls.addClassCleanup(cls.database.drop)
        db.migrate(cls.database.url)
        cls.settings = config.Settings(database_url=cls.database.url, auth="local",
                                       secret_key=Fernet.generate_key().decode())
        service = app.create_app(cls.database.url, migrate_on_start=False,
                                 settings=cls.settings)
        cls.client = TestClient(service, client=("127.0.0.1", 50000),
                                base_url="http://127.0.0.1:8001")
        cls.client.headers["X-CSRF-Token"] = service.state.auth.local_csrf
        cls.addClassCleanup(cls.client.close)

    def setUp(self):
        from evalservice import tracing
        self.spans = InMemorySpanExporter()
        tracing.setup("test", exporter=self.spans)
        self.addCleanup(tracing.stop)

    def connect(self):
        from evalservice import db
        conn = db.connect(self.database.url)
        self.addCleanup(conn.close)
        return conn

    @property
    def ctx(self):
        from evalservice import scoped
        return scoped.cli("local")

    def finished(self, name=None):
        return [s for s in self.spans.get_finished_spans() if name in (None, s.name)]

    def evaluate(self):
        response = self.client.post("/api/v1/evaluations", json={"cases": inline_cases()})
        self.assertIn(response.status_code, (200, 201), response.text)
        return response.json()["evaluation_id"]

    def test_an_evaluation_and_its_judging_are_traces_with_a_span_per_judge_call(self):
        # PL7.T1
        from evalservice import jobs, judging, vault
        eid = self.evaluate()
        (evaluation,) = self.finished("evaluation")
        groups = self.finished("check_group")
        self.assertTrue(groups)
        for span in groups:
            self.assertEqual(span.context.trace_id, evaluation.context.trace_id)
            self.assertEqual(span.parent.span_id, evaluation.context.span_id)
        self.assertEqual(evaluation.attributes["evaluation.id"], eid)

        vault.put(self.connect(), self.ctx, self.settings, "model",
                  {"provider": "anthropic", "model": None, "api_key": KEY})
        queued = self.client.post(f"/api/v1/evaluations/{eid}/judge")
        self.assertEqual(queued.status_code, 202, queued.text)
        handler = judging.install(self.settings, lambda provider, model, key: FakeJudge())
        ran = jobs.work(self.connect(), once=True, handlers={"judge": handler},
                        sleep=self.fail)
        self.assertEqual(ran, queued.json()["queued"])
        (queue,) = self.finished("judge.queue")
        calls, job_spans = self.finished("judge"), self.finished("job judge")
        self.assertEqual((len(calls), len(job_spans)), (ran, ran))
        for span in calls + job_spans:
            self.assertEqual(span.context.trace_id, queue.context.trace_id,
                             "the worker joins the trace of the request that queued it")
        jobs_by_id = {s.context.span_id for s in job_spans}
        self.assertTrue(all(s.parent.span_id in jobs_by_id for s in calls))

    def test_span_attributes_are_ids_names_and_verdicts_only(self):   # PL7.R4
        from evalservice import tracing
        self.evaluate()
        self.assertTrue(self.finished())
        for span in self.finished():
            self.assertLessEqual(set(span.attributes), tracing.ATTRIBUTES, span.name)

    def test_the_stored_report_is_the_same_with_tracing_on_and_off(self):   # PL7.T2
        from evalservice import ingest, tracing
        traced = ingest.from_cases(inline_cases(), on_event=tracing.hook())
        tracing.stop()
        plain = ingest.from_cases(inline_cases())
        self.assertTrue(self.finished("check_group"))
        self.assertEqual(canonical(traced["report"]), canonical(plain["report"]))
        self.assertNotIn("trace", canonical(traced["report"]))

    def test_the_trace_context_is_not_part_of_a_jobs_key_or_its_payload(self):   # PL7.R3
        from evalservice import jobs, tracing
        seen = []
        payload = {"evaluation_id": "e_x", "note": "same"}
        with tracing.span("evaluation"):
            first, made = jobs.enqueue(self.connect(), self.ctx, "langfuse_export", payload)
        self.assertTrue(made)
        self.assertIn(tracing.CONTEXT_KEY, first["payload"])
        tracing.stop()
        again, made = jobs.enqueue(self.connect(), self.ctx, "langfuse_export", payload)
        self.assertEqual((again["job_id"], made), (first["job_id"], False))
        jobs.run_one(self.connect(), {"langfuse_export": lambda c, x, p: seen.append(p) or {}})
        self.assertEqual(seen, [payload], "the handler never sees the trace context")


if __name__ == "__main__":
    unittest.main()
