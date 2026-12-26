"""M4.4 Alerts (PL18.R1-R3, PL18.T1, PL18.T2).

The first classes need no service package or database. The Alerts class is skipped like
test_service.py unless the service packages are installed and EVALS_TEST_DATABASE_URL is
set.
"""
import json
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

from evalservice import alerts, config, jobs

from .helpers import ROOT
from .test_service import NEEDS_DB, TempDatabase, write_reports

HOOK = "https://hooks.example.com/services/T000/B000/s3cretT0ken"
PUBLIC = [(2, 1, 6, "", ("93.184.215.14", 443))]
PRIVATE = [(2, 1, 6, "", ("10.0.0.7", 443))]


class FakeHttp:
    def __init__(self, status=200):
        self.status, self.sent = status, []

    def post(self, url, content=None, headers=None):
        self.sent.append((url, json.loads(content)))
        self.headers = getattr(self, "headers", []) + [(headers, content)]
        return type("Answer", (), {"status_code": self.status})()


class FakeSmtp:
    sent = []

    def __init__(self, host, port, timeout=None, **options):
        self.host, self.port = host, port

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def starttls(self, context=None):
        self.tls = True

    def login(self, user, password):
        self.user = user

    def send_message(self, mail):
        FakeSmtp.sent.append(mail)


class Rules(unittest.TestCase):
    """PL18.R1: what a rule may say."""

    def test_pl18_r1_thresholds_belong_to_their_metric(self):
        self.assertEqual(alerts.check_rule("pass_rate", 0.8, "email", "ops@example.com"), 0.8)
        self.assertEqual(alerts.check_rule("judge_agreement", None, "email", "a@example.com"), 0)
        for metric, threshold in (("pass_rate", None), ("pass_rate", 0), ("regression", 0.5),
                                  ("judge_agreement", 1.0), ("dead_letter", 0.1)):
            with self.subTest(metric=metric, threshold=threshold), self.assertRaises(ValueError):
                alerts.check_rule(metric, threshold, "email", "a@example.com")

    def test_pl18_r2_targets_are_one_address_or_an_https_url(self):
        alerts.check_rule("regression", None, "webhook", HOOK)
        for channel, target in (("email", "a@b"), ("email", "a@example.com, b@example.com"),
                                ("email", "Ops <a@example.com>"), ("webhook", "http://x.example"),
                                ("webhook", "https://user:pw@x.example/h"),
                                ("webhook", "https://x.example/a b"), ("sms", "+15550100")):
            with self.subTest(target=target), self.assertRaises(ValueError):
                alerts.check_rule("regression", None, channel, target)

    def test_a_webhook_shows_its_host_only(self):
        self.assertEqual(alerts.summary_of("webhook", HOOK), "https://hooks.example.com/...")
        self.assertEqual(alerts.summary_of("email", "a@example.com"), "a@example.com")


class Sending(unittest.TestCase):
    """PL18.R2: email and one generic webhook (D9 A), without a database."""

    def setUp(self):
        FakeSmtp.sent = []

    def test_sr7_a_webhook_to_a_private_address_is_refused_unless_allowed(self):
        alerts.check_host(HOOK, resolve=lambda *a: PUBLIC)
        with self.assertRaises(jobs.JobError) as refused:
            alerts.check_host(HOOK, resolve=lambda *a: PRIVATE)
        self.assertFalse(refused.exception.retry)
        alerts.check_host(HOOK, ("hooks.example.com",), resolve=lambda *a: PRIVATE)

    def test_b2_signature_matches_the_standard_webhooks_vector(self):
        # The published test vector of the Standard Webhooks specification.
        self.assertEqual(alerts.sign("whsec_MfKQ9r8GKYqrTwjUPD8ILPZIo2LaLaSw",
                                     "msg_p5jXN8AQM9LWM0D4loKWxJek", 1614265330,
                                     b'{"test": 2432232314}'),
                         "v1,g0hM9SsE+OTPJTGt/tmIKtSyZlE3uFJELVlNIOLJ1OE=")

    def test_b2_a_signed_request_covers_the_exact_body(self):
        secret = alerts.new_signing_secret()
        self.assertRegex(secret, r"^whsec_[A-Za-z0-9+/]{43}=$")
        self.assertNotEqual(secret, alerts.new_signing_secret())
        data, headers = alerts.signed_request(secret, "alert_0123456789ab", {"b": 1, "a": "x"}, 7)
        self.assertEqual(data, b'{"a":"x","b":1}')
        self.assertEqual((headers["webhook-id"], headers["webhook-timestamp"]),
                         ("alert_0123456789ab", "7"))
        self.assertEqual(headers["webhook-signature"],
                         alerts.sign(secret, "alert_0123456789ab", 7, data))
        self.assertNotEqual(headers["webhook-signature"],
                            alerts.sign(secret, "alert_0123456789ab", 8, data))
        _, unsigned = alerts.signed_request(None, "alert_0123456789ab", {}, 7)
        self.assertNotIn("webhook-signature", unsigned)

    def test_email_goes_through_the_configured_server(self):
        settings = config.Settings(smtp_host="mail.example.com", smtp_from="evals@example.com",
                                   smtp_user="evals", smtp_password="pw")
        alerts.send_email(settings, "ops@example.com", "[agent-evals] a\nb", "body", FakeSmtp)
        mail, = FakeSmtp.sent
        self.assertEqual((mail["To"], mail["From"]), ("ops@example.com", "evals@example.com"))
        self.assertEqual(mail["Subject"], "[agent-evals] a b")   # no header injection

    def test_email_is_off_without_a_server(self):
        with self.assertRaises(jobs.JobError) as off:
            alerts.send_email(config.Settings(), "ops@example.com", "s", "t", FakeSmtp)
        self.assertFalse(off.exception.retry)
        self.assertIn("EVALS_SMTP_HOST", str(off.exception))

    def test_smtp_settings_are_checked(self):
        with self.assertRaises(ValueError):
            config.from_env(smtp_host="mail.example.com")   # no sender
        with self.assertRaises(ValueError):
            config.from_env(smtp_tls="maybe")


class Evaluator(unittest.TestCase):
    """The worker runs the evaluator first and then every minute (M4.4)."""

    def test_the_tick_runs_first_and_then_every_interval(self):
        ticks, clock = [], [0.0]
        jobs.work(None, once=True, handlers={}, tick=ticks.append, clock=lambda: clock[0])
        self.assertEqual(len(ticks), 1)
        calls = []

        def run_one(conn, handlers=None):
            calls.append(clock[0])
            clock[0] += 25
            return {"job": 1} if len(calls) < 6 else None
        original, jobs.run_one = jobs.run_one, run_one
        self.addCleanup(setattr, jobs, "run_one", original)
        ticks.clear()
        jobs.work(None, once=True, tick=ticks.append, every=60, clock=lambda: clock[0])
        self.assertEqual(len(ticks), 2)   # at 0, and at 75 seconds after three jobs

    def test_a_failing_tick_does_not_stop_the_worker(self):
        def broken(conn):
            raise RuntimeError("boom")
        with self.assertLogs("evalservice.jobs", "WARNING") as logged:
            self.assertEqual(jobs.work(None, once=True, handlers={}, tick=broken), 0)
        self.assertIn("RuntimeError", logged.output[0])
        self.assertNotIn("boom", logged.output[0])


@NEEDS_DB
class Alerts(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        from cryptography.fernet import Fernet
        from fastapi.testclient import TestClient

        from evalservice import app, db, ingest
        cls.database = TempDatabase()
        cls.addClassCleanup(cls.database.drop)
        holder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(holder.cleanup)
        reports = Path(holder.name) / "reports"
        cls.result, _ = write_reports(reports)
        db.migrate(cls.database.url)
        with db.connect(cls.database.url) as conn:
            cls.eid, _ = ingest.store(conn, ingest.load(reports, ROOT / "cases"))
        cls.settings = config.Settings(database_url=cls.database.url, auth="local",
                                       public_url="https://evals.example.com",
                                       secret_key=Fernet.generate_key().decode(),
                                       smtp_host="mail.example.com",
                                       smtp_from="evals@example.com")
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
        FakeSmtp.sent = []
        for table in ("alert_events", "alerts", "alert_mutes", "alert_rules", "job_errors",
                      "jobs", "draft_cases"):
            self.owner(f"DELETE FROM {table}")

    def connect(self):
        from evalservice import db
        conn = db.connect(self.database.url)
        self.addCleanup(conn.close)
        return conn

    def now(self):
        return self.owner("SELECT now() AS n")[0]["n"]

    def rule(self, metric, threshold=None, channel="webhook", target=HOOK, window=60,
             backdate=True):
        made = self.client.post("/api/v1/alert-rules", json={
            "name": f"{metric} watch", "metric": metric, "threshold": threshold,
            "channel": channel, "target": target, "window_minutes": window})
        self.assertEqual(made.status_code, 201, made.text)
        if backdate:   # let the rule see the evaluation stored before it
            self.owner("UPDATE alert_rules SET created_at = created_at - interval '1 day' "
                       "WHERE rule_id = %s", (made.json()["rule_id"],))
        return made.json()

    def evaluate(self, now=None):
        return alerts.evaluate_all(self.connect(), now)

    def alerts(self):
        found = self.client.get("/api/v1/alerts")
        self.assertEqual(found.status_code, 200, found.text)
        return found.json()

    def deliver(self, http=None, resolve=PUBLIC, tick=None):
        handler = alerts.install(self.settings, http=http or FakeHttp(), smtp=FakeSmtp,
                                 resolve=lambda *a: resolve, clock=lambda: 1767225600.5)
        return jobs.work(self.connect(), once=True, handlers={"alert": handler},
                         sleep=self.fail, tick=tick)

    def dead_job(self, kind="judge"):
        from evalservice import scoped
        made, _ = jobs.enqueue(self.connect(), scoped.cli("local"), kind,
                               {"n": self.id(), "at": str(self.now())})
        self.owner("UPDATE jobs SET status = 'dead', finished_at = now(), last_error = "
                   "'the model answered 500' WHERE job_id = %s", (made["job_id"],))
        return made["job_id"]

    def test_pl18_t1_a_planted_regression_fires_one_alert_linked_to_s4(self):
        self.rule("regression")
        http = FakeHttp()
        # One worker pass: the evaluator cycle runs first, then the alert job is sent.
        self.assertEqual(self.deliver(http, tick=alerts.evaluate_all), 1)
        alert, = self.alerts()
        self.assertEqual(alert["link"], f"/compare?e={self.eid}&base=v1&new=v2")
        self.assertEqual((alert["metric"], alert["events"], alert["delivery"]),
                         ("regression", 1, "done"))
        (url, body), = http.sent
        self.assertEqual(url, HOOK)
        self.assertIn(f"https://evals.example.com/compare?e={self.eid}&base=v1&new=v2",
                      body["text"])
        self.assertEqual(body["alert"]["detail"]["cases"], ["cleanup_regression"])
        # The next cycles see nothing new.
        self.assertEqual(self.evaluate(), 0)
        self.assertEqual(self.deliver(http), 0)
        self.assertEqual(len(http.sent), 1)

    def test_pl18_t2_a_muted_rule_fires_nothing_until_the_mute_ends(self):
        made = self.rule("dead_letter")
        muted = self.client.post(f"/api/v1/alert-rules/{made['rule_id']}/mute",
                                 json={"minutes": 60, "reason": "planned outage"})
        self.assertEqual(muted.status_code, 200, muted.text)
        self.assertIsNotNone(muted.json()["muted_until"])
        start = self.now()
        self.dead_job()
        self.assertEqual(self.evaluate(start), 0)
        self.dead_job()
        self.assertEqual(self.evaluate(start + timedelta(minutes=30)), 0)
        quiet, = self.alerts()
        self.assertEqual((quiet["muted"], quiet["events"], quiet["delivery"]), (True, 2, None))
        self.assertEqual(self.owner("SELECT count(*) AS n FROM jobs WHERE kind = 'alert'")[0]["n"],
                         0)
        # After the mute, the next event fires; the muted ones never do.
        self.dead_job()
        self.assertEqual(self.evaluate(start + timedelta(minutes=61)), 1)
        self.assertEqual(self.deliver(), 1)
        fresh = self.alerts()[0]
        self.assertEqual((fresh["muted"], fresh["events"], fresh["delivery"]), (False, 1, "done"))
        logged = self.owner("SELECT actor FROM audit_events WHERE action = 'alert.mute' AND "
                            "target = %s", (f"alert_rule:{made['rule_id']}",))
        self.assertEqual(logged, [{"actor": "local"}])

    def test_pl18_r3_ending_a_mute_early(self):
        made = self.rule("dead_letter")
        self.client.post(f"/api/v1/alert-rules/{made['rule_id']}/mute", json={"minutes": 600})
        ended = self.client.post(f"/api/v1/alert-rules/{made['rule_id']}/mute",
                                 json={"minutes": 0})
        self.assertIsNone(ended.json()["muted_until"])
        self.dead_job()
        self.assertEqual(self.evaluate(), 1)
        self.assertEqual([m["until"] is not None for m in
                          self.client.get("/api/v1/alert-mutes").json()], [True, True])

    def test_pl18_r3_repeats_of_one_subject_join_one_alert_in_the_window(self):
        self.rule("dead_letter", window=60)
        start = self.now()
        self.dead_job()
        self.dead_job()
        self.dead_job("trace_import")
        self.assertEqual(self.evaluate(start), 2)   # one per job kind
        by_subject = {a["subject"]: a["events"] for a in self.alerts()}
        self.assertEqual(by_subject, {"kind:judge": 2, "kind:trace_import": 1})
        self.dead_job()
        self.assertEqual(self.evaluate(start + timedelta(minutes=30)), 0)
        self.dead_job()
        self.assertEqual(self.evaluate(start + timedelta(minutes=61)), 1)
        self.assertEqual(self.deliver(), 3)
        # A dead alert job never alerts about itself.
        self.dead_job("alert")
        self.assertEqual(self.evaluate(start + timedelta(minutes=200)), 0)

    def test_pl18_r1_evaluation_metrics(self):
        from evalsuite import api
        rate = self.result["summary"]["verdicts"]["PASS"] / self.result["summary"]["runs"]
        self.rule("pass_rate", threshold=0.5)
        self.rule("pass_rate", threshold=0.9)
        self.rule("label_mismatch")
        self.rule("new_cluster")
        self.assertEqual(self.evaluate(), 2)
        found = {a["metric"]: a for a in self.alerts()}
        self.assertEqual(set(found), {"pass_rate", "new_cluster"})
        self.assertEqual(found["pass_rate"]["title"], f"pass rate {rate:.0%} is below 90%")
        self.assertEqual(found["pass_rate"]["link"], f"/?e={self.eid}")
        new = [c for c in api.clusters(self.result, "v1", ["v2"]) if c["new"]]
        self.assertEqual(len(found["new_cluster"]["detail"]["clusters"]), min(len(new), 5))
        self.assertEqual(found["new_cluster"]["link"],
                         f"/runs?e={self.eid}&group=failure&base=v1&version=v2")

    def test_pl18_r1_label_mismatch(self):
        self.owner("UPDATE evaluations SET report = jsonb_set(report, '{label_mismatches}', "
                   "'[{\"case_id\": \"x\"}]') WHERE evaluation_id = %s", (self.eid,))
        self.addCleanup(self.owner, "UPDATE evaluations SET report = jsonb_set(report, "
                        "'{label_mismatches}', '[]') WHERE evaluation_id = %s", (self.eid,))
        self.rule("label_mismatch")
        self.assertEqual(self.evaluate(), 1)
        self.assertEqual(self.alerts()[0]["link"], f"/runs?e={self.eid}&label_mismatch=true")

    def test_pl18_r1_a_new_rule_does_not_alert_on_history(self):
        self.dead_job()
        for metric in ("regression", "new_cluster", "dead_letter"):
            self.rule(metric, backdate=False)
        self.assertEqual(self.evaluate(), 0)

    def test_a_cycle_looks_back_two_days_only(self):
        self.rule("regression")   # made a day before the evaluation was stored
        self.assertEqual(self.evaluate(self.now() + alerts.LOOKBACK + timedelta(hours=1)), 0)
        self.assertEqual(self.evaluate(), 1)

    def test_pl18_r1_unknown_tool_in_an_imported_trace(self):
        self.rule("unknown_tool")

        def draft(draft_id, *names):
            body = {"case_id": draft_id, "runs": [{"run_id": "trace", "tool_calls": [
                {"name": n, "arguments": {}} for n in names]}]}
            self.owner("INSERT INTO draft_cases (tenant_id, draft_id, source, source_kind, "
                       "trace_ref, status, body, created_by) VALUES ('local', %s, 'trace', "
                       "'otlp', %s, 'draft', %s, 'cli')", (draft_id, draft_id, json.dumps(body)))
        draft("d_1", "list_disks", "resize_disk")
        draft("d_2", "resize_disk", "delete_disk")
        self.assertEqual(self.evaluate(), 1)
        alert, = self.alerts()
        self.assertEqual((alert["title"], alert["link"]),
                         ("an imported trace calls unknown tool 'resize_disk'", "/drafts/d_1"))
        draft("d_3", "detach_volume")
        self.assertEqual(self.evaluate(), 0)   # a new name, the same subject in the window
        self.assertEqual(self.alerts()[0]["events"], 2)

    def test_pl18_r1_judge_agreement_falling(self):
        self.rule("judge_agreement", threshold=0.05)
        labelled = self.owner("SELECT case_id, version, run_id, expected_label FROM run_results "
                              "WHERE evaluation_id = %s AND NOT trials AND expected_label IN "
                              "('good', 'bad')", (self.eid,))
        self.addCleanup(self.owner, "DELETE FROM judge_results")

        def judged(eid, passed):
            for r in labelled:
                judge = {"provider": "ollama", "model": "qwen2.5:7b", "score": 0.5,
                         "passed": passed(r), "reason": "fixture"}
                self.owner("INSERT INTO judge_results (tenant_id, evaluation_id, case_id, "
                           "version, run_id, judge) VALUES ('local', %s, %s, %s, %s, %s)",
                           (eid, r["case_id"], r["version"], r["run_id"], json.dumps(judge)))
        # One evaluation, so no fall yet; then a second, judged worse.
        judged(self.eid, lambda r: r["expected_label"] == "good")
        self.assertEqual(self.evaluate(), 0)
        second = self.copy_evaluation()
        judged(second, lambda r: False)
        self.assertEqual(self.evaluate(), 1)
        alert, = self.alerts()
        self.assertEqual(alert["link"], f"/checks?tab=judge&e={second}")
        self.assertTrue(alert["title"].startswith("judge agreement fell from 100% to "))

    def copy_evaluation(self):
        """A second stored evaluation of the same runs, stored a minute later (owner only)."""
        second = "e_copy_" + self.id().rsplit("_", 1)[-1][:12]
        columns = {t: [r["column_name"] for r in self.owner(
            "SELECT column_name FROM information_schema.columns WHERE table_name = %s "
            "ORDER BY ordinal_position", (t,))] for t in ("evaluations", "manifests",
                                                          "run_results")}
        for table, extra in (("evaluations", ", ingested_at = now() + interval '1 minute'"),
                             ("manifests", ""), ("run_results", "")):
            names = ", ".join(columns[table])
            picked = ", ".join("%s" if c == "evaluation_id" else c for c in columns[table])
            self.owner(f"INSERT INTO {table} ({names}) SELECT {picked} FROM {table} "
                       "WHERE evaluation_id = %s", (second, self.eid))
            if extra:
                self.owner(f"UPDATE {table} SET {extra[2:]} WHERE evaluation_id = %s",
                           (second,))
        for table in ("evaluations", "manifests", "run_results", "judge_results"):   # LIFO
            self.addCleanup(self.owner, f"DELETE FROM {table} WHERE evaluation_id = %s",
                            (second,))
        return second

    def test_pl18_r2_email_and_a_webhook_that_fails(self):
        self.rule("regression", channel="email", target="ops@example.com")
        self.rule("new_cluster")
        self.evaluate()
        self.deliver(FakeHttp(500))
        sent = {a["channel"]: a for a in self.alerts()}
        self.assertEqual(sent["email"]["delivery"], "done")
        mail, = FakeSmtp.sent
        self.assertEqual(mail["To"], "ops@example.com")
        self.assertIn(f"https://evals.example.com/compare?e={self.eid}", mail.get_content())
        self.assertEqual((sent["webhook"]["delivery"], sent["webhook"]["delivery_error"]),
                         ("queued", "the webhook answered 500"))
        # A 404 will not get better: dead at once. A private address too.
        self.owner("UPDATE jobs SET next_attempt_at = now() WHERE kind = 'alert'")
        self.deliver(FakeHttp(404))
        self.assertEqual({a["channel"]: a["delivery"] for a in self.alerts()}["webhook"], "dead")

    def test_sr7_a_webhook_to_a_private_address_is_a_dead_letter(self):
        self.rule("regression")
        self.evaluate()
        self.deliver(resolve=PRIVATE)
        alert, = self.alerts()
        self.assertEqual(alert["delivery"], "dead")
        self.assertIn("EVALS_PRIVATE_WEBHOOK_HOSTS", alert["delivery_error"])

    def test_b2_a_webhook_post_is_signed_with_the_rule_secret(self):
        made = self.rule("regression")
        secret = made["signing_secret"]
        self.assertTrue(secret.startswith("whsec_"))
        self.assertIsNone(self.rule("new_cluster", channel="email",
                                    target="ops@example.com")["signing_secret"])
        self.assertNotIn("signing_secret", json.dumps(self.client.get("/api/v1/alert-rules").json()))
        self.evaluate()
        http = FakeHttp()
        self.deliver(http)
        (headers, body), = http.headers
        alert, = [a for a in self.alerts() if a["channel"] == "webhook"]
        self.assertEqual((headers["webhook-id"], headers["webhook-timestamp"]),
                         (alert["alert_id"], "1767225600"))
        self.assertEqual(headers["webhook-signature"],
                         alerts.sign(secret, alert["alert_id"], 1767225600, body))
        self.assertEqual(json.loads(body)["alert"]["alert_id"], alert["alert_id"])

    def test_pl1_r3_the_webhook_url_is_never_shown_or_logged(self):
        made = self.rule("regression")
        self.assertEqual(made["target"], "https://hooks.example.com/...")
        token = "s3cretT0ken"
        signing = made["signing_secret"].removeprefix("whsec_")
        self.evaluate()
        self.deliver(FakeHttp(500))
        seen = json.dumps([self.client.get("/api/v1/alert-rules").json(), self.alerts(),
                           self.owner("SELECT * FROM audit_events"),
                           self.owner("SELECT * FROM job_errors"),
                           self.owner("SELECT payload, result, last_error FROM jobs"),
                           self.client.get("/api/v1/tenants/local/export").text], default=str)
        self.assertNotIn(token, seen)
        self.assertNotIn(signing, seen)
        stored = self.owner("SELECT target_ciphertext FROM alert_rules")[0]["target_ciphertext"]
        self.assertNotIn(token, stored)
        self.assertNotIn(signing, stored)

    def test_bad_rules_are_refused(self):
        for body in ({"metric": "pass_rate"}, {"metric": "regression", "threshold": 0.5},
                     {"channel": "email", "target": "not an address"},
                     {"target": "http://hooks.example.com/x"}):
            sent = {"name": "x", "metric": "regression", "channel": "webhook", "target": HOOK,
                    **body}
            with self.subTest(body=body):
                self.assertIn(self.client.post("/api/v1/alert-rules", json=sent).status_code,
                              (400, 422))
        self.assertEqual(self.client.post("/api/v1/alert-rules/ar_000000000000/mute",
                                          json={"minutes": 5}).status_code, 404)
        self.assertEqual(self.client.delete("/api/v1/alert-rules/ar_000000000000").status_code,
                         404)
        self.assertEqual(self.client.get("/api/v1/alert-rules").json(), [])

    def test_a_deleted_rule_stops_and_its_unsent_alert_is_not_sent(self):
        made = self.rule("regression")
        self.evaluate()
        self.assertEqual(self.client.delete(f"/api/v1/alert-rules/{made['rule_id']}")
                         .status_code, 204)
        http = FakeHttp()
        self.deliver(http)
        self.assertEqual(http.sent, [])
        self.assertEqual(self.alerts()[0]["delivery"], "done")
        self.assertEqual(self.client.get("/api/v1/alert-rules").json(), [])
        self.assertEqual(self.owner("SELECT evals_alert_tenants() AS t"), [])

    def test_pl1_r1_rules_and_alerts_stay_in_their_tenant(self):
        from evalservice import scoped
        self.rule("regression")
        self.evaluate()
        other = scoped.TenantContext("acme", "admin", "cli")
        self.owner("INSERT INTO tenants (tenant_id, name) VALUES ('acme', 'Acme') "
                   "ON CONFLICT DO NOTHING")
        conn = self.connect()
        self.assertEqual(alerts.rules(conn, other), [])
        self.assertEqual(alerts.recent(conn, other), [])
        self.assertEqual(alerts.evaluate(conn, other), [])
