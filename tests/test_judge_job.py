"""M4.1 The advisory judge as a job (PL5.R6, PL5.T1, PL5.T3).

The worker runs evalsuite's judge through evalsuite.api; here the judge is FakeJudge, so no
model is called. Skipped like test_service.py unless the service packages are installed and
EVALS_TEST_DATABASE_URL is set.
"""
import dataclasses
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from evalsuite.judge import FakeJudge, JudgeError

from .helpers import ROOT
from .test_service import NEEDS_DB, TempDatabase, write_reports

KEY = "sk-ant-test-" + "k" * 30

# A worker that takes one judge job and is killed while the judge scores it (PL5.T1).
SLOW_WORKER = """
import sys, time
from evalservice import config, db, jobs, judging
from evalsuite.judge import FakeJudge

class Slow(FakeJudge):
    def score(self, item):
        print("scoring", flush=True)
        time.sleep(120)

settings = config.Settings(database_url=sys.argv[1], secret_key=sys.argv[2])
handler = judging.install(settings, make=lambda provider, model, key: Slow())
with db.connect(sys.argv[1]) as conn:
    jobs.run_one(conn, {"judge": handler}, policies={"judge": jobs.Policy(lease=2)})
"""


@NEEDS_DB
class JudgeJob(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        from cryptography.fernet import Fernet

        from evalservice import app, config, db, ingest
        from fastapi.testclient import TestClient
        cls.database = TempDatabase()
        cls.addClassCleanup(cls.database.drop)
        holder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(holder.cleanup)
        reports = Path(holder.name) / "reports"
        write_reports(reports)
        db.migrate(cls.database.url)
        cls.loaded = ingest.load(reports, ROOT / "cases")
        with db.connect(cls.database.url) as conn:
            cls.eid, _ = ingest.store(conn, cls.loaded)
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
        for table in ("judge_results", "job_errors", "jobs", "tenant_secrets"):
            self.owner(f"DELETE FROM {table}")
        self.calls = []

    def connect(self):
        from evalservice import db
        conn = db.connect(self.database.url)
        self.addCleanup(conn.close)
        return conn

    @property
    def ctx(self):
        from evalservice import scoped
        return scoped.cli("local")

    def integrate(self):
        from evalservice import vault
        vault.put(self.connect(), self.ctx, self.settings, "model",
                  {"provider": "anthropic", "model": None, "api_key": KEY})

    def handler(self, judge=None):
        from evalservice import judging

        def make(provider, model, key, base_url=None):
            self.calls.append((provider, model, key) + ((base_url,) if base_url else ()))
            if isinstance(judge, Exception):
                raise judge
            return judge or FakeJudge()
        return {"judge": judging.install(self.settings, make)}

    def run_all(self, handlers):
        from evalservice import jobs
        return jobs.work(self.connect(), once=True, handlers=handlers, sleep=self.fail)

    def run_path(self, row):
        return (f"/api/v1/evaluations/{self.eid}/runs/{row['case_id']}/{row['version']}/"
                f"{row['run_id']}")

    def first_run(self):
        return self.owner("SELECT case_id, version, run_id FROM judge_inputs "
                          "ORDER BY case_id, version, run_id LIMIT 1")[0]

    def test_every_stored_run_has_its_judge_input(self):
        rows = self.owner("SELECT case_id, version, run_id, item FROM judge_inputs")
        self.assertEqual(len(rows), 55)
        self.assertEqual(sorted(rows[0]["item"]), ["inventory", "request", "response",
                                                   "tool_calls"])

    def test_pl5_r6_judging_an_evaluation_queues_one_job_per_run_once(self):
        audited = self.owner("SELECT count(*) AS n FROM audit_events "
                             "WHERE action = 'judge.queue'")[0]["n"]
        refused = self.client.post(f"/api/v1/evaluations/{self.eid}/judge")
        self.assertEqual(refused.status_code, 409, refused.text)
        self.assertIn("no model integration", refused.json()["error"])
        self.integrate()
        started = self.client.post(f"/api/v1/evaluations/{self.eid}/judge")
        self.assertEqual(started.status_code, 202, started.text)
        body = started.json()
        self.assertEqual((body["queued"], body["existing"], body["provider"], body["model"]),
                         (55, 0, "anthropic", "claude-opus-5-6"))
        again = self.client.post(f"/api/v1/evaluations/{self.eid}/judge").json()
        self.assertEqual((again["queued"], again["existing"]), (0, 55), "PL5.R3")
        self.assertEqual(sorted(again["jobs"]), sorted(body["jobs"]))
        listed = self.client.get("/api/v1/jobs", params={"kind": "judge"}).json()
        self.assertEqual({j["status"] for j in listed}, {"queued"})
        self.assertEqual(len(listed), 55)
        payload = self.owner("SELECT payload FROM jobs LIMIT 1")[0]["payload"]
        self.assertEqual(sorted(payload), ["case_id", "evaluation_id", "model", "provider",
                                           "run_id", "version"], "ids only, no recorded text")
        self.assertEqual(self.owner("SELECT count(*) AS n FROM audit_events "
                                    "WHERE action = 'judge.queue'"), [{"n": audited + 1}])
        missing = self.client.post("/api/v1/evaluations/nope/judge")
        self.assertEqual(missing.status_code, 404)

    def test_the_worker_runs_the_judge_with_the_tenant_key_and_stores_one_result_per_run(self):
        from evalservice import judging
        self.integrate()
        judging.queue(self.connect(), self.ctx, self.settings, self.eid)
        report = self.owner("SELECT report::text AS r FROM evaluations")[0]["r"]
        self.assertEqual(self.run_all(self.handler()), 55)
        self.assertEqual(set(self.calls), {("anthropic", "claude-opus-5-6", KEY)})
        self.assertEqual(self.owner("SELECT count(*) AS n FROM judge_results"), [{"n": 55}])
        run = self.client.get(self.run_path(self.first_run())).json()
        self.assertEqual((run["judge_status"], run["judge"]["check_id"]), ("done", "J1"))
        self.assertEqual(self.owner("SELECT report::text AS r FROM evaluations")[0]["r"], report,
                         "the judge never changes the stored report")
        self.assertEqual(judging.queue(self.connect(), self.ctx, self.settings,
                                       self.eid)["queued"], 0, "every run is judged")

    def test_b11_a_judge_job_scores_with_a_saved_criteria_version(self):
        from evalsuite.judge import criteria
        self.integrate()
        rubric = criteria.load(ROOT / "judge-criteria" / "suggested-lookup.json")
        saved = self.client.post("/api/v1/judge/criteria", json={
            k: rubric[k] for k in ("name", "steps", "by_request_type")})
        self.assertIn(saved.status_code, (200, 201), saved.text)
        self.assertEqual(saved.json()["version"], rubric["version"])
        unknown = self.client.post(f"/api/v1/evaluations/{self.eid}/judge",
                                   json={"criteria_version": "c000000000000"})
        self.assertEqual(unknown.status_code, 400, unknown.text)
        self.assertEqual(self.owner("SELECT count(*) AS n FROM jobs"), [{"n": 0}])
        started = self.client.post(f"/api/v1/evaluations/{self.eid}/judge",
                                   json={"criteria_version": rubric["version"]})
        self.assertEqual(started.status_code, 202, started.text)
        self.assertEqual((started.json()["queued"], started.json()["criteria_version"]),
                         (55, rubric["version"]))
        self.assertEqual(self.owner("SELECT DISTINCT payload->>'criteria_version' AS v FROM jobs"),
                         [{"v": rubric["version"]}])
        seen = []

        class Steps(FakeJudge):
            def score(self, item, steps=None):
                seen.append((item["request"], steps))
                return super().score(item)
        self.assertEqual(self.run_all(self.handler(Steps())), 55)
        self.assertEqual(self.owner("SELECT DISTINCT criteria_version FROM judge_results"),
                         [{"criteria_version": rubric["version"]}])
        types = {r["request"]: r["request_type"] for r in self.owner(
            "SELECT DISTINCT i.item->>'request' AS request, r.request_type FROM judge_inputs i "
            "JOIN run_results r USING (tenant_id, evaluation_id, case_id, version, run_id)")}
        self.assertEqual(len(seen), 55)
        for request, steps in seen:
            self.assertEqual(steps, criteria.steps_for(rubric, types[request]))
        again = self.client.post(f"/api/v1/evaluations/{self.eid}/judge").json()
        self.assertEqual((again["queued"], again["criteria_version"]), (0, "1"),
                         "a run keeps one judge result")

    def test_b4_openai_and_ollama_judge_with_the_integration_model(self):
        from evalservice import jobs, judging, scoped, vault
        settings = dataclasses.replace(self.settings, ollama_hosts=("ollama",))
        for config, call in (
                ({"provider": "openai", "model": "gpt-5.4", "api_key": KEY},
                 ("openai", "gpt-5.4", KEY)),
                ({"provider": "ollama", "model": "llama3.1:8b", "api_key": None,
                  "base_url": "http://ollama:11434"},
                 ("ollama", "llama3.1:8b", None, "http://ollama:11434"))):
            with self.subTest(provider=config["provider"]):
                self.setUp()
                vault.put(self.connect(), scoped.cli("local"), self.settings, "model", config)
                found = judging.queue(self.connect(), self.ctx, settings, self.eid)
                self.assertEqual((found["provider"], found["model"]), call[:2])
                done = jobs.run_one(self.connect(), {"judge": judging.install(
                    settings, lambda *a, **k: self.calls.append(
                        a + tuple(k.values())) or FakeJudge())})
                self.assertEqual(done["status"], "done", done.get("last_error"))
                self.assertEqual(self.calls[-1], call)

    def test_b4_an_ollama_server_on_a_private_address_is_refused(self):
        from evalservice import jobs, judging, scoped, vault
        vault.put(self.connect(), scoped.cli("local"), self.settings, "model",
                  {"provider": "ollama", "model": "llama3.1:8b", "api_key": None,
                   "base_url": "http://ollama:11434"})
        judging.queue(self.connect(), self.ctx, self.settings, self.eid)
        with self.assertLogs("evalservice.jobs", "WARNING"):
            dead = jobs.run_one(self.connect(), self.handler())
        self.assertEqual(dead["status"], "dead")
        self.assertIn("EVALS_OLLAMA_HOSTS", dead["last_error"])
        self.assertEqual(self.calls, [])

    def test_b4_a_job_queued_for_another_provider_is_refused(self):
        from evalservice import jobs, judging, scoped, vault
        self.integrate()
        judging.queue(self.connect(), self.ctx, self.settings, self.eid)
        vault.put(self.connect(), scoped.cli("local"), self.settings, "model",
                  {"provider": "openai", "model": "gpt-5.4", "api_key": KEY})
        with self.assertLogs("evalservice.jobs", "WARNING"):
            dead = jobs.run_one(self.connect(), self.handler())
        self.assertEqual(dead["status"], "dead")
        self.assertIn("queue the judge again", dead["last_error"])
        self.assertEqual(self.calls, [])

    def test_pl5_r3_a_judge_job_run_twice_calls_the_judge_once(self):
        from evalservice import jobs, judging
        self.integrate()
        judging.queue(self.connect(), self.ctx, self.settings, self.eid)
        handlers = self.handler()
        conn = self.connect()
        done = jobs.run_one(conn, handlers)
        self.owner("UPDATE jobs SET status = 'queued', next_attempt_at = now() - interval '1h' "
                   "WHERE job_id = %s", (done["job_id"],))   # as if a worker ran it again
        again = jobs.run_one(conn, handlers)
        self.assertEqual((again["job_id"], again["result"]["already_stored"]),
                         (done["job_id"], True))
        self.assertEqual(len(self.calls), 1)

    def test_pl5_t1_a_worker_killed_during_a_judge_job_loses_nothing_and_it_finishes_once(self):
        from evalservice import jobs, judging
        self.integrate()
        judging.queue(self.connect(), self.ctx, self.settings, self.eid)
        env = dict(os.environ, PYTHONPATH=str(ROOT))
        worker = subprocess.Popen([sys.executable, "-c", SLOW_WORKER, self.database.url,
                                   self.settings.secret_key], cwd=ROOT, env=env,
                                  stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        self.addCleanup(worker.wait)
        self.addCleanup(worker.kill)
        self.assertEqual(worker.stdout.readline().strip(), "scoring")
        [held] = self.owner("SELECT job_id, status, attempts FROM jobs WHERE status = 'running'")
        worker.kill()
        worker.wait()
        worker.stdout.close()
        for _ in range(100):   # the 2 s lease runs out
            if self.owner("SELECT lease_until < now() AS over FROM jobs WHERE job_id = %s",
                          (held["job_id"],))[0]["over"]:
                break
            time.sleep(0.1)
        with self.assertLogs("evalservice.jobs", "WARNING"):
            self.assertEqual(self.run_all(self.handler()), 55)
        after = self.owner("SELECT status, attempts FROM jobs WHERE job_id = %s",
                           (held["job_id"],))[0]
        self.assertEqual((after["status"], after["attempts"]), ("done", 2))
        errors = jobs.errors(self.connect(), self.ctx, held["job_id"])
        self.assertEqual([e["error"] for e in errors],
                         ["the worker stopped before the job ended (its lease ran out)"])
        counts = self.owner("SELECT count(*) AS n, count(DISTINCT (case_id, version, run_id)) "
                            "AS runs FROM judge_results")[0]
        self.assertEqual((counts["n"], counts["runs"]), (55, 55), "each run judged once")

    def test_pl5_t3_a_dead_judge_job_shows_missing_and_changes_no_verdict(self):
        from evalservice import judging
        self.integrate()
        row = self.first_run()
        before = self.client.get(self.run_path(row)).json()
        self.assertIsNone(before["judge_status"], "never asked for")
        report = self.client.get(f"/api/v1/evaluations/{self.eid}").json()
        stored = self.owner("SELECT report::text AS r FROM evaluations")[0]["r"]
        judging.queue(self.connect(), self.ctx, self.settings, self.eid)
        self.assertEqual(self.client.get(self.run_path(row)).json()["judge_status"], "pending")
        unavailable = JudgeError("the model judge needs DeepEval")
        unavailable.__cause__ = ImportError("deepeval")
        with self.assertLogs("evalservice.jobs", "WARNING"):
            self.assertEqual(self.run_all(self.handler(unavailable)), 55)
        self.assertEqual({r["status"] for r in self.owner("SELECT status FROM jobs")}, {"dead"})
        after = self.client.get(self.run_path(row)).json()
        self.assertEqual((after["judge_status"], after["judge"]), ("missing", None))
        for key in ("verdict", "checks", "label_mismatch", "expected_label"):
            self.assertEqual(after[key], before[key], key)
        self.assertEqual(self.client.get(f"/api/v1/evaluations/{self.eid}").json(), report)
        self.assertEqual(self.owner("SELECT report::text AS r FROM evaluations")[0]["r"], stored,
                         "the stored report is byte-identical")
        dead = self.owner("SELECT last_error FROM jobs LIMIT 1")[0]["last_error"]
        self.assertEqual(dead, "the anthropic judge could not score the run (ImportError)")

    def test_a_judge_call_that_fails_is_retried_and_its_text_is_not_stored(self):
        from evalservice import jobs, judging
        self.integrate()
        judging.queue(self.connect(), self.ctx, self.settings, self.eid)
        leaky = JudgeError("anthropic judge call failed: RateLimitError: quoted run text")
        leaky.__cause__ = RuntimeError("quoted run text")
        with self.assertLogs("evalservice.jobs", "WARNING"):
            failed = jobs.run_one(self.connect(), self.handler(leaky))
        self.assertEqual((failed["status"], failed["last_error"]),
                         ("queued", "the anthropic judge could not score the run "
                                    "(RuntimeError)"))
        self.assertNotIn("quoted", json.dumps(self.owner("SELECT * FROM job_errors"),
                                              default=str))

    def test_an_evaluation_stored_before_m4_1_is_judged_once_stored_again(self):
        from evalservice import db, ingest
        self.integrate()
        self.owner("DELETE FROM judge_inputs")
        refused = self.client.post(f"/api/v1/evaluations/{self.eid}/judge")
        self.assertEqual(refused.status_code, 409)
        self.assertIn("store it again", refused.json()["error"])
        with db.connect(self.database.url) as conn:
            self.assertEqual(ingest.store(conn, self.loaded), (self.eid, "exists"))
        self.assertEqual(self.owner("SELECT count(*) AS n FROM judge_inputs"), [{"n": 55}])
        started = self.client.post(f"/api/v1/evaluations/{self.eid}/judge")
        self.assertEqual(started.json()["queued"], 55)

    def test_pl5_r5_the_jobs_routes_show_errors_and_retry_or_discard(self):
        from evalservice import judging
        self.integrate()
        found = judging.queue(self.connect(), self.ctx, self.settings, self.eid)
        job_id = found["jobs"][0]
        one = self.client.get(f"/api/v1/jobs/{job_id}").json()
        self.assertEqual((one["status"], one["errors"], one["max_attempts"]), ("queued", [], 6))
        retried = self.client.post(f"/api/v1/jobs/{job_id}/retry")
        self.assertEqual(retried.status_code, 409)
        self.assertIn("only a failed, dead, discarded job can be retried", retried.text)
        gone = self.client.post(f"/api/v1/jobs/{job_id}/discard")
        self.assertEqual((gone.status_code, gone.json()["status"]), (200, "discarded"))
        back = self.client.post(f"/api/v1/jobs/{job_id}/retry")
        self.assertEqual((back.status_code, back.json()["status"]), (200, "queued"))
        self.assertEqual(self.client.post("/api/v1/jobs/j_none/discard").status_code, 404)
        listed = self.client.get("/api/v1/jobs", params={"status": "queued"}).json()
        self.assertEqual(len(listed), 55)
        self.assertEqual(self.client.get("/api/v1/jobs", params={"status": "x"}).status_code,
                         400)


if __name__ == "__main__":
    unittest.main()
