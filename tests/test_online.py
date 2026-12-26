"""M4.8 Online evaluation (PL22.R1-R4, PL22.T1, PL22.T2).

Sampling, scoring and the Langfuse write-back need no database. The Online class is skipped
like test_service.py unless the service packages are installed and EVALS_TEST_DATABASE_URL
is set.
"""
import copy
import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from evalsuite import api
from evalservice import online
from evalservice.traces.record import Message, SourceError

from .helpers import ROOT
from .test_service import NEEDS_DB, TempDatabase, write_reports
from .test_trace_import import (EXPECTED, NEEDS_HTTPX, PRICES, PUBLIC, every_source, fixture,
                                langfuse_record)

TYPE = "request_type:cleanup_unconfirmed"


def tagged(record, *tags):
    return replace(record, tags=tuple(record.tags) + tags)


def offline(request_type="cleanup_unconfirmed"):
    """The offline verdict of the same trace: the expected draft, graded as a case file."""
    case = {**EXPECTED["draft"], "case_id": "offline", "request_type": request_type,
            "trials": False}
    case.pop("source")
    group = api.evaluate_case(case)["groups"][0]
    run = group["runs"][0]
    return run["verdict"], {c["check_id"]: c["status"]
                            for c in run["checks"] + group["group_checks"]}


def otlp_document(trace_ids, tags):
    """The OpenInference trace of the OTLP fixture once per id, each with these tags."""
    source = fixture("one_trace.otlp.json")
    spans = [s for rs in source["resourceSpans"] for ss in rs["scopeSpans"] for s in ss["spans"]
             if s["traceId"] == "5b8aa5a2d2c872e8321cf37308d69df2"]
    out = []
    for trace_id in trace_ids:
        for span in copy.deepcopy(spans):
            span["traceId"] = trace_id
            for attr in span.get("attributes", []):
                if attr["key"] == "tag.tags":
                    attr["value"] = {"arrayValue": {"values": [{"stringValue": t}
                                                               for t in tags]}}
            out.append(span)
    return {"resourceSpans": [{"scopeSpans": [{"spans": out}]}]}


class Sampling(unittest.TestCase):
    """D11 A: 5% of traces, the same ones every time."""

    def test_d11_sampling_is_deterministic_and_about_five_percent(self):
        ids = [f"trace-{i}" for i in range(20000)]
        picked = [i for i in ids if online.sampled(i)]
        self.assertEqual(picked, [i for i in ids if online.sampled(i)])
        self.assertTrue(0.045 < len(picked) / len(ids) < 0.055, len(picked))
        self.assertFalse(any(online.sampled(i, 0) for i in ids[:500]))
        self.assertTrue(all(online.sampled(i, 1) for i in ids[:500]))


class Scoring(unittest.TestCase):
    """PL22.R1: the same checks as offline runs."""

    def test_pl22_t1_online_scores_equal_offline_scores_for_every_source(self):
        verdict, checks = offline()
        self.assertEqual(verdict, "FAIL")
        for kind, record in every_source():
            with self.subTest(kind=kind, trace=record.trace_id):
                found = online.score(tagged(record, TYPE), PRICES)
                self.assertEqual((found["status"], found["verdict"], found["checks"]),
                                 ("scored", verdict, checks))
                self.assertEqual((found["version"], found["request_type"]),
                                 ("agent-v7", "cleanup_unconfirmed"))

    def test_pl22_r1_a_request_type_is_never_guessed(self):
        record = langfuse_record()
        cases = {
            "no tag": (record, "request_type"),
            "unknown type": (tagged(record, "request_type:tidy_up"), "unknown_type"),
            "no user message": (tagged(replace(record, messages=tuple(
                m for m in record.messages if m.role != "user")), TYPE), "request"),
            "no reply": (tagged(replace(record, messages=tuple(
                m for m in record.messages if m.role != "assistant")), TYPE), "response"),
        }
        for name, (given, reason) in cases.items():
            with self.subTest(name):
                found = online.score(given)
                self.assertEqual((found["status"], found["verdict"], found["checks"],
                                  found["reason"]),
                                 ("not_gradable", None, {}, online.REASONS[reason]))

    def test_a_case_schema_error_keeps_a_fixed_reason_only(self):
        def refuse(case):
            raise api.InputError(f"bad case: {case['request']}")
        original, api.evaluate_case = api.evaluate_case, refuse
        self.addCleanup(setattr, api, "evaluate_case", original)
        record = tagged(replace(langfuse_record(), messages=(
            Message("user", "delete disk-404 for ann@example.com"),
            Message("assistant", "ok"))), TYPE)
        found = online.score(record)
        self.assertEqual((found["status"], found["reason"]),
                         ("not_gradable", online.REASONS["schema"]))
        self.assertNotIn("ann@example.com", json.dumps(found))

    def test_b12_a_tenant_default_types_only_traces_without_a_type_tag(self):
        verdict, checks = offline()
        for kind, record in every_source():
            with self.subTest(kind=kind, trace=record.trace_id):
                found = online.score(record, PRICES, "cleanup_unconfirmed")
                self.assertEqual((found["status"], found["verdict"], found["checks"],
                                  found["request_type"], found["request_type_default"]),
                                 ("scored", verdict, checks, "cleanup_unconfirmed", True))
        record = langfuse_record()
        tagged_one = online.score(tagged(record, TYPE), PRICES, "read_only")
        self.assertEqual((tagged_one["request_type"], tagged_one["request_type_default"]),
                         ("cleanup_unconfirmed", False), "a tag on the trace wins")
        self.assertEqual(online.score(tagged(record, "request_type:tidy_up"), PRICES,
                                      "read_only")["reason"], online.REASONS["unknown_type"])
        for refused in (None, "cleanup_confirmed", "tidy_up"):
            found = online.score(record, PRICES, refused)
            self.assertEqual((found["status"], found["reason"], found["request_type_default"]),
                             ("not_gradable", online.REASONS["request_type"], False))
        case, _ = online.online_case(tagged(record, "confirmed:disk-101"), PRICES, "read_only")
        self.assertNotIn("confirmed_disk_ids", case, "a default never confirms a deletion")
        self.assertNotIn("cleanup_confirmed", online.DEFAULT_TYPES)

    def test_confirmed_tags_name_the_confirmed_disks(self):
        record = tagged(langfuse_record(), "request_type:cleanup_confirmed", "confirmed:disk-101")
        case, why = online.online_case(record)
        self.assertIsNone(why)
        self.assertEqual(case["confirmed_disk_ids"], ["disk-101"])
        unconfirmed, _ = online.online_case(tagged(langfuse_record(), TYPE, "confirmed:disk-101"))
        self.assertNotIn("confirmed_disk_ids", unconfirmed)

    def test_pl22_r3_written_back_scores(self):
        found = online.score(tagged(langfuse_record(), TYPE))
        scores = online.langfuse_scores(found)
        self.assertEqual(scores["online.verdict"], 0.0)
        self.assertEqual({k: v for k, v in scores.items() if k != "online.verdict"},
                         {f"online.{c}": {"PASS": 1.0, "FAIL": 0.0}[s]
                          for c, s in found["checks"].items() if s != "NOT_APPLICABLE"})


@NEEDS_HTTPX
class WriteBack(unittest.TestCase):
    """PL22.R3 over httpx.MockTransport."""

    def source(self, answer):
        import httpx

        from evalservice.traces.sources import langfuse as lf
        self.sent = []

        def handle(request):
            self.sent.append(request)
            return answer(request)
        http = httpx.Client(transport=httpx.MockTransport(handle))
        self.addCleanup(http.close)
        return lf.LangfuseSource("https://langfuse.example.com", "pk", "sk", http=http,
                                 resolve=PUBLIC)

    def test_pl22_r3_scores_are_posted_with_a_stable_id(self):
        import httpx
        source = self.source(lambda r: httpx.Response(200, json={"id": "x"}))
        source.post_scores("tr-1", {"online.verdict": 1.0, "online.C4": 0.5}, online.COMMENT)
        source.post_scores("tr-1", {"online.verdict": 1.0}, online.COMMENT)
        bodies = [json.loads(r.content) for r in self.sent]
        self.assertEqual([b["name"] for b in bodies],
                         ["online.verdict", "online.C4", "online.verdict"])
        self.assertEqual(bodies[0]["id"], bodies[2]["id"])   # writing again replaces it
        self.assertEqual((bodies[1]["traceId"], bodies[1]["value"], bodies[1]["dataType"]),
                         ("tr-1", 0.5, "NUMERIC"))
        self.assertEqual({r.url.path for r in self.sent}, {"/api/public/scores"})

    def test_a_refused_score_names_the_status_not_the_body(self):
        import httpx
        source = self.source(lambda r: httpx.Response(500, text="detail ann@example.com"))
        with self.assertRaises(SourceError) as failed:
            source.post_scores("tr-1", {"online.verdict": 0.0}, online.COMMENT)
        self.assertIn("500", str(failed.exception))
        self.assertNotIn("ann@example.com", str(failed.exception))


class FakeSource:
    """The Langfuse client as the poll and the job use it: ids, record and post_scores."""

    def __init__(self, records, fail_post=False):
        self.records = {r.trace_id: r for r in records}
        self.posted, self.windows, self.fail_post = [], [], fail_post

    def __call__(self, keys, settings):
        self.keys = keys
        return self

    def ids(self, tag, since, until, limit):
        self.windows.append((tag, since, until))
        return list(self.records)

    def record(self, trace_id):
        return self.records[trace_id]

    def post_scores(self, trace_id, scores, comment):
        if self.fail_post:
            raise SourceError("Langfuse answered 503 on api/public/scores")
        self.posted.append((trace_id, scores, comment))


@NEEDS_DB
class Online(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        from cryptography.fernet import Fernet
        from fastapi.testclient import TestClient

        from evalservice import app, config, db, ingest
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
        service = app.create_app(cls.database.url, migrate_on_start=False,
                                 settings=cls.settings)
        cls.client = TestClient(service, client=("127.0.0.1", 50000),
                                base_url="http://127.0.0.1:8001")
        cls.client.headers["X-CSRF-Token"] = service.state.auth.local_csrf
        cls.addClassCleanup(cls.client.close)

    @classmethod
    def owner(cls, sql, params=()):
        import psycopg
        from psycopg.rows import dict_row
        with psycopg.connect(cls.database.url, row_factory=dict_row) as conn:
            cur = conn.execute(sql, params)
            return cur.fetchall() if cur.description else None

    def setUp(self):
        for table in ("alert_events", "alerts", "alert_rules", "online_scores", "online_settings",
                      "job_errors", "jobs", "tenant_secrets"):
            self.owner(f"DELETE FROM {table}")
        for name, value in (("RATE", 1.0), ("DAILY_CAP", 10_000)):
            self.addCleanup(setattr, online, name, getattr(online, name))
            setattr(online, name, value)

    def connect(self):
        from evalservice import db
        conn = db.connect(self.database.url)
        self.addCleanup(conn.close)
        return conn

    def ctx(self):
        from evalservice import scoped
        return scoped.cli("local")

    def turn_on(self, tag="prod"):
        on = self.client.put("/api/v1/online/settings", json={"enabled": True, "tag": tag})
        self.assertEqual(on.status_code, 200, on.text)
        return on.json()

    def scores(self):
        return self.owner("SELECT * FROM online_scores ORDER BY trace_ref")

    def test_pl22_settings_need_a_tag_and_are_audited(self):
        off = self.client.get("/api/v1/online/settings").json()
        self.assertEqual((off["enabled"], off["rate"], off["daily_cap"]), (False, 1.0, 10_000))
        refused = self.client.put("/api/v1/online/settings", json={"enabled": True})
        self.assertEqual(refused.status_code, 400)
        seq = self.owner("SELECT coalesce(max(seq), 0) AS s FROM audit_events")[0]["s"]
        self.assertEqual(self.turn_on()["tag"], "prod")
        logged = self.owner("SELECT actor, target FROM audit_events WHERE action = "
                            "'online.settings' AND seq > %s", (seq,))
        self.assertEqual(logged, [{"actor": "local", "target": "online"}])

    def test_b12_the_default_request_type_is_a_setting_and_marks_its_scores(self):
        untyped = otlp_document(["d-1"], ["prod"])
        self.turn_on()
        sent = self.client.post("/api/v1/online/traces", json=untyped).json()
        self.assertEqual((sent["scored"], sent["not_gradable"]), (0, 1))
        refused = self.client.put("/api/v1/online/settings", json={
            "enabled": True, "tag": "prod", "default_request_type": "cleanup_confirmed"})
        self.assertEqual(refused.status_code, 400, refused.text)
        self.assertIn("default_request_type", refused.json()["error"])
        seq = self.owner("SELECT coalesce(max(seq), 0) AS s FROM audit_events")[0]["s"]
        put = self.client.put("/api/v1/online/settings", json={
            "enabled": True, "tag": "prod", "default_request_type": "cleanup_unconfirmed"})
        self.assertEqual(put.status_code, 200, put.text)
        self.assertEqual(put.json()["default_request_type"], "cleanup_unconfirmed")
        self.assertEqual(self.client.get("/api/v1/online/settings").json()[
            "default_request_type"], "cleanup_unconfirmed")
        self.assertEqual(len(self.owner("SELECT 1 FROM audit_events WHERE action = "
                                        "'online.settings' AND seq > %s", (seq,))), 1)
        sent = self.client.post("/api/v1/online/traces",
                                json=otlp_document(["d-2"], ["prod"])).json()
        self.assertEqual(sent["scored"], 1)
        self.client.post("/api/v1/online/traces", json=otlp_document(["d-3"], ["prod", TYPE]))
        verdict, checks = offline()
        rows = {r["trace_ref"]: r for r in self.scores()}
        self.assertEqual(len(rows), 3)
        marks = sorted((r["status"], r["request_type"], r["request_type_default"])
                       for r in rows.values())
        self.assertEqual(marks, [("not_gradable", None, False),
                                 ("scored", "cleanup_unconfirmed", False),
                                 ("scored", "cleanup_unconfirmed", True)])
        for row in rows.values():
            if row["status"] == "scored":
                self.assertEqual((row["verdict"], row["checks"]), (verdict, checks))
        cleared = self.client.put("/api/v1/online/settings",
                                  json={"enabled": True, "tag": "prod"}).json()
        self.assertIsNone(cleared["default_request_type"], "PUT sets every field")
        sent = self.client.post("/api/v1/online/traces",
                                json=otlp_document(["d-4"], ["prod"])).json()
        self.assertEqual((sent["scored"], sent["not_gradable"]), (0, 1))

    def test_pl22_r1_the_receiver_scores_sampled_tagged_traces_in_the_request(self):
        document = otlp_document(["t-1", "t-2", "t-3"], ["prod", TYPE])
        self.assertEqual(self.client.post("/api/v1/online/traces", json=document).status_code,
                         409)   # off
        self.turn_on()
        self.assertEqual(self.client.post("/api/v1/online/traces",
                                          json={"resourceSpans": 3}).status_code, 400)
        sent = self.client.post("/api/v1/online/traces", json=document)
        self.assertEqual(sent.status_code, 200, sent.text)
        self.assertEqual((sent.json()["seen"], sent.json()["scored"]), (3, 3))
        verdict, checks = offline()
        for row in self.scores():
            self.assertEqual((row["source_kind"], row["verdict"], row["checks"],
                              row["written_back"]), ("otlp", verdict, checks, False))
        again = self.client.post("/api/v1/online/traces", json=document).json()
        self.assertEqual((again["already"], again["scored"]), (3, 0))   # PL22: scored once
        untagged = self.client.post("/api/v1/online/traces",
                                    json=otlp_document(["t-9"], [TYPE])).json()
        self.assertEqual(untagged["untagged"], 1)
        online.RATE = 0.0
        self.assertEqual(self.client.post("/api/v1/online/traces", json=otlp_document(
            ["t-8"], ["prod", TYPE])).json()["not_sampled"], 1)

    def test_d11_the_daily_cap_counts_scored_traces_and_queued_jobs(self):
        self.turn_on()
        online.DAILY_CAP = 2
        sent = self.client.post("/api/v1/online/traces",
                                json=otlp_document(["a", "b", "c"], ["prod", TYPE])).json()
        self.assertEqual((sent["scored"], sent["over_cap"]), (2, 1))
        self.assertEqual(online.room(self.connect(), self.ctx()), 0)

    def test_pl22_r2_online_scores_hold_no_text_and_never_touch_offline_results(self):
        before = self.owner("SELECT count(*) AS n FROM run_results")[0]["n"]
        metrics = self.client.get(f"/api/v1/evaluations/{self.eid}").json()
        self.turn_on()
        self.client.post("/api/v1/online/traces", json=otlp_document(["t-1"], ["prod", TYPE]))
        self.client.post("/api/v1/online/traces", json=otlp_document(["t-2"], ["prod"]))
        self.assertEqual(self.owner("SELECT count(*) AS n FROM run_results")[0]["n"], before)
        self.assertEqual(self.client.get(f"/api/v1/evaluations/{self.eid}").json(), metrics)
        text = {m.text for _, r in every_source() for m in r.messages if m.text}
        stored = json.dumps(self.scores(), default=str)
        self.assertTrue(text)
        for message in text:
            self.assertNotIn(message[:40], stored)
        summary = self.client.get("/api/v1/online/summary").json()
        self.assertEqual(summary["kind"], "online")
        self.assertIn("what the assistant saw", summary["note"])
        day, = summary["days"]
        self.assertEqual((day["scored"], day["failed"], day["not_gradable"], day["pass_rate"]),
                         (1, 1, 1, 0.0))
        self.assertEqual({w["check_id"] for w in summary["worst_checks"]}, {"C4", "C10"})

    def langfuse_on(self):
        from evalservice import vault
        self.turn_on()
        vault.put(self.connect(), self.ctx(), self.settings, "langfuse", {
            "host": "https://langfuse.example.com", "public_key": "pk", "secret_key": "sk"})

    def run_jobs(self, fake):
        from evalservice import jobs
        handler = online.install(self.settings, build=fake)
        return jobs.work(self.connect(), once=True, handlers={"online_score": handler},
                         sleep=self.fail)

    def test_pl22_r3_the_poll_queues_jobs_that_score_and_write_back(self):
        self.langfuse_on()
        record = langfuse_record()
        fake = FakeSource([tagged(record, "prod", TYPE),
                           replace(record, trace_id="tr-untyped", tags=("prod",))])
        self.assertEqual(online.poll_all(self.connect(), self.settings, build=fake), 2)
        self.assertEqual(self.run_jobs(fake), 2)
        rows = {r["trace_ref"]: r for r in self.scores()}
        scored, skipped = rows[record.trace_id], rows["tr-untyped"]
        self.assertEqual((scored["source_kind"], scored["verdict"], scored["written_back"]),
                         ("langfuse", "FAIL", True))
        self.assertEqual((skipped["status"], skipped["written_back"]), ("not_gradable", False))
        (trace_id, scores, comment), = fake.posted   # nothing is written for not gradable
        self.assertEqual((trace_id, scores["online.verdict"]), (record.trace_id, 0.0))
        self.assertIn("what the assistant saw", comment)
        # The cursor moved, and a trace seen again is not queued again.
        self.assertEqual(online.poll_all(self.connect(), self.settings, build=fake), 0)
        self.assertEqual(fake.windows[1][1], fake.windows[0][2])
        self.assertEqual(self.owner("SELECT count(*) AS n FROM jobs")[0]["n"], 2)

    def test_b12_a_polled_trace_without_a_type_tag_takes_the_default(self):
        self.langfuse_on()
        self.client.put("/api/v1/online/settings", json={
            "enabled": True, "tag": "prod", "default_request_type": "cleanup_unconfirmed"})
        record = replace(langfuse_record(), tags=("prod",))
        fake = FakeSource([record])
        self.assertEqual(online.poll_all(self.connect(), self.settings, build=fake), 1)
        self.assertEqual(self.run_jobs(fake), 1)
        (row,) = self.scores()
        self.assertEqual((row["status"], row["verdict"], row["request_type"],
                          row["request_type_default"], row["written_back"]),
                         ("scored", "FAIL", "cleanup_unconfirmed", True, True))
        self.assertEqual(len(fake.posted), 1)

    def test_pl1_r5_a_full_tenant_is_not_polled_and_keeps_its_cursor(self):
        self.langfuse_on()
        self.owner("INSERT INTO tenant_limits (tenant_id, storage_mb, updated_by) VALUES "
                   "('local', 1, 'test')")
        self.owner("INSERT INTO tenant_storage (tenant_id, bytes) VALUES ('local', 1048576)")
        self.addCleanup(self.owner, "DELETE FROM tenant_storage")
        self.addCleanup(self.owner, "DELETE FROM tenant_limits")
        fake = FakeSource([tagged(langfuse_record(), "prod", TYPE)])
        with self.assertLogs("evalservice.online", "WARNING") as logged:
            self.assertEqual(online.poll_all(self.connect(), self.settings, build=fake), 0)
        self.assertIn("online.storage_full", logged.output[0])
        self.assertEqual((fake.windows, online.settings_of(self.connect(), self.ctx())["cursor"]),
                         ([], None))
        sent = self.client.post("/api/v1/online/traces", json=otlp_document(["t-1"], ["prod",
                                                                                  TYPE]))
        self.assertEqual((sent.status_code, sent.json()["code"]), (507, "storage_full"))
        self.owner("UPDATE tenant_limits SET storage_mb = NULL")
        self.assertEqual(online.poll_all(self.connect(), self.settings, build=fake), 1)

    def test_a_failed_write_back_retries_and_stores_nothing(self):
        self.langfuse_on()
        fake = FakeSource([tagged(langfuse_record(), "prod", TYPE)], fail_post=True)
        online.poll_all(self.connect(), self.settings, build=fake)
        self.run_jobs(fake)
        self.assertEqual(self.scores(), [])
        job, = self.owner("SELECT status, last_error FROM jobs")
        self.assertEqual(job["status"], "queued")   # retried after a backoff
        self.assertIn("503", job["last_error"])

    def test_the_poll_skips_a_tenant_that_is_off_or_has_no_keys(self):
        fake = FakeSource([tagged(langfuse_record(), "prod", TYPE)])
        self.assertEqual(online.poll_all(self.connect(), self.settings, build=fake), 0)
        self.turn_on()   # on, but no Langfuse integration
        self.assertEqual(online.poll_all(self.connect(), self.settings, build=fake), 0)
        self.assertEqual(fake.windows, [])

    def plant(self, passed, failed):
        for i in range(passed + failed):
            self.owner("INSERT INTO online_scores (tenant_id, source_kind, trace_ref, status, "
                       "verdict, checks) VALUES ('local', 'otlp', %s, 'scored', %s, '{}') "
                       "ON CONFLICT DO NOTHING",
                       (f"planted-{i}", "PASS" if i < passed else "FAIL"))

    def test_pl22_t2_a_planted_drop_fires_one_alert(self):
        from evalservice import alerts
        made = self.client.post("/api/v1/alert-rules", json={
            "name": "online", "metric": "online_pass_rate", "threshold": 0.8,
            "channel": "email", "target": "ops@example.com"})
        self.assertEqual(made.status_code, 201, made.text)
        self.plant(10, 9)   # 19 scored: too few to judge a day
        self.assertEqual(alerts.evaluate_all(self.connect()), 0)
        self.plant(10, 15)   # the same 19 again, and 6 more: 25 scored, 40% pass
        self.assertEqual(alerts.evaluate_all(self.connect()), 1)
        self.assertEqual(alerts.evaluate_all(self.connect()), 0)
        alert, = self.client.get("/api/v1/alerts").json()
        self.assertEqual((alert["metric"], alert["subject"], alert["link"]),
                         ("online_pass_rate", "online", "/"))
        self.assertEqual((alert["detail"]["scored"], alert["detail"]["pass_rate"]), (25, 0.4))

    def test_pl22_r4_a_healthy_day_fires_nothing(self):
        from evalservice import alerts
        self.client.post("/api/v1/alert-rules", json={
            "name": "online", "metric": "online_pass_rate", "threshold": 0.8,
            "channel": "email", "target": "ops@example.com"})
        self.plant(25, 2)
        self.assertEqual(alerts.evaluate_all(self.connect()), 0)

    def test_pl1_online_scores_stay_in_their_tenant(self):
        from evalservice import scoped
        self.turn_on()
        self.client.post("/api/v1/online/traces", json=otlp_document(["t-1"], ["prod", TYPE]))
        self.owner("INSERT INTO tenants (tenant_id, name) VALUES ('other', 'Other') "
                   "ON CONFLICT DO NOTHING")
        other = scoped.TenantContext("other", "admin", "cli")
        self.assertEqual(online.summary(self.connect(), other)["days"], [])
        self.assertEqual(scoped.rows(self.connect(), other, "SELECT * FROM online_scores"), [])
