"""Backlog B3: the Langfuse export as a job (PL5.R1, PL5.R3, SR-7).

The first class needs only the standard library. The Export class runs the job against a
fake Langfuse client, and is skipped like test_service.py unless the service packages are
installed and EVALS_TEST_DATABASE_URL is set.
"""
import json
import tempfile
import unittest
from pathlib import Path

from evalsuite import api, langfuse_export

from .helpers import ROOT
from .test_langfuse_export import FakeClient
from .test_service import NEEDS_DB, TempDatabase, write_reports

PUBLIC = [(2, 1, 6, "", ("93.184.215.14", 443))]
PRIVATE = [(2, 1, 6, "", ("10.0.0.7", 443))]
KEYS = {"host": "https://langfuse.example.com", "public_key": "pk-lf-test",
        "secret_key": "sk-lf-" + "s" * 30}


class CaseData(unittest.TestCase):
    def test_b3_the_plan_from_stored_case_data_equals_the_plan_from_cases(self):
        cases = api.load(ROOT / "cases")
        groups = api.evaluate_cases(cases)["groups"]
        stored = json.loads(json.dumps(api.export_case_data(cases)))   # as Postgres returns it
        self.assertEqual(json.dumps(langfuse_export.plan(stored, groups), sort_keys=True),
                         json.dumps(langfuse_export.plan(cases, groups), sort_keys=True))


@NEEDS_DB
class Export(unittest.TestCase):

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
        cls.result, _ = write_reports(reports)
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
        for table in ("job_errors", "jobs", "tenant_secrets"):
            self.owner(f"DELETE FROM {table}")

    def connect(self):
        from evalservice import db
        conn = db.connect(self.database.url)
        self.addCleanup(conn.close)
        return conn

    def integrate(self):
        from evalservice import scoped, vault
        vault.put(self.connect(), scoped.cli("local"), self.settings, "langfuse", KEYS)

    def run_jobs(self, client=None, resolve=PUBLIC):
        from evalservice import exports, jobs
        self.built = []

        def make(host, public_key, secret_key):
            self.built.append((host, public_key, secret_key))
            if isinstance(client, Exception):
                raise client
            return client
        handler = exports.install(self.settings, make=make, resolve=lambda *a: resolve)
        return jobs.work(self.connect(), once=True, handlers={"langfuse_export": handler},
                         sleep=self.fail)

    def job(self):
        return self.owner("SELECT status, result, last_error, payload FROM jobs "
                          "WHERE kind = 'langfuse_export'")

    def test_b3_every_stored_case_has_its_export_input(self):
        rows = self.owner("SELECT case_id, item FROM export_inputs WHERE evaluation_id = %s",
                          (self.eid,))
        self.assertEqual({r["case_id"] for r in rows},
                         {g["case_id"] for g in self.result["groups"]})
        self.assertEqual(sorted(rows[0]["item"]), ["expected_output", "input"])

    def test_b3_queueing_needs_the_integration_and_is_audited_once(self):
        audited = self.owner("SELECT count(*) AS n FROM audit_events "
                             "WHERE action = 'export.queue'")[0]["n"]
        refused = self.client.post(f"/api/v1/evaluations/{self.eid}/export")
        self.assertEqual(refused.status_code, 409, refused.text)
        self.assertIn("no Langfuse integration", refused.text)
        self.assertEqual(self.client.post("/api/v1/evaluations/nope/export").status_code, 404)
        self.integrate()
        first = self.client.post(f"/api/v1/evaluations/{self.eid}/export")
        self.assertEqual(first.status_code, 202, first.text)
        self.assertTrue(first.json()["queued"])
        again = self.client.post(f"/api/v1/evaluations/{self.eid}/export")
        self.assertEqual((again.status_code, again.json()["queued"]), (202, False))
        self.assertEqual(again.json()["job"]["job_id"], first.json()["job"]["job_id"])
        rows = self.owner("SELECT action, target FROM audit_events WHERE action = "
                          "'export.queue' ORDER BY seq")
        self.assertEqual(len(rows), audited + 1)
        self.assertEqual(rows[-1]["target"], f"evaluation:{self.eid}")
        self.assertEqual(self.job()[0]["payload"], {"evaluation_id": self.eid})

    def test_pl5_r3_the_job_sends_what_the_cli_sends_and_a_rerun_adds_nothing(self):
        self.integrate()
        self.client.post(f"/api/v1/evaluations/{self.eid}/export")
        client = FakeClient()
        self.run_jobs(client)
        job, = self.job()
        self.assertEqual(job["status"], "done", job["last_error"])
        self.assertEqual(self.built, [(KEYS["host"], KEYS["public_key"], KEYS["secret_key"])])
        cli = FakeClient()
        expected = api.export_langfuse(api.load(ROOT / "cases"), self.result, client=cli)
        self.assertEqual(client.items, cli.items)
        self.assertEqual(sorted(client.runs), sorted(cli.runs))
        self.assertEqual(job["result"]["datasets"],
                         {n: {"sent": len(d["sent"]), "skipped": 0}
                          for n, d in sorted(expected.items())})
        # The same export again, as a retried job would run it: every run is skipped.
        from evalservice import exports, scoped
        cases, groups = exports.inputs(self.connect(), scoped.cli("local"), self.eid)
        again = api.export_langfuse(cases, {"groups": groups}, client=client)
        self.assertTrue(all(not d["sent"] and d["skipped"] for d in again.values()))

    def test_b3_an_evaluation_stored_before_b3_is_a_dead_letter_that_says_why(self):
        self.integrate()
        self.client.post(f"/api/v1/evaluations/{self.eid}/export")
        saved = self.owner("SELECT case_id, item FROM export_inputs WHERE evaluation_id = %s",
                           (self.eid,))
        self.owner("DELETE FROM export_inputs")
        self.addCleanup(self.restore, saved)
        self.run_jobs(FakeClient())
        job, = self.job()
        self.assertEqual(job["status"], "dead")
        self.assertIn("ingest the same reports again", job["last_error"])
        self.assertEqual(self.built, [])

    def restore(self, saved):
        from evalservice import db, ingest
        with db.connect(self.database.url) as conn:
            self.assertEqual(ingest.store(conn, self.loaded)[1], "exists")
        self.assertEqual(len(self.owner("SELECT 1 FROM export_inputs")), len(saved))

    def test_sr7_a_private_langfuse_host_is_refused(self):
        self.integrate()
        self.client.post(f"/api/v1/evaluations/{self.eid}/export")
        self.run_jobs(FakeClient(), resolve=PRIVATE)
        job, = self.job()
        self.assertEqual(job["status"], "dead")
        self.assertIn("EVALS_PRIVATE_SOURCE_HOSTS", job["last_error"])
        self.assertEqual(self.built, [])

    def test_b3_a_langfuse_error_is_retried_and_stored_by_type_only(self):
        self.integrate()
        self.client.post(f"/api/v1/evaluations/{self.eid}/export")
        self.run_jobs(ConnectionError(f"refused with key {KEYS['secret_key']}"))
        job, = self.job()
        self.assertEqual(job["status"], "queued")
        self.assertEqual(job["last_error"], "the Langfuse export failed (ConnectionError)")
        seen = json.dumps(self.owner("SELECT * FROM job_errors"), default=str)
        self.assertNotIn(KEYS["secret_key"], seen)


if __name__ == "__main__":
    unittest.main()
