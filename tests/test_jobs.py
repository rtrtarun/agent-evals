"""M3.0 Minimal job runner (D18, PL5): queueing, one run per job, failures kept.

Skipped like test_service.py unless the service packages are installed and
EVALS_TEST_DATABASE_URL is set.
"""
import unittest

from .test_service import NEEDS_DB, TempDatabase

try:
    from evalservice import scoped
except ImportError:  # the service packages are optional
    scoped = None


@NEEDS_DB
class Jobs(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        from evalservice import db
        cls.database = TempDatabase()
        cls.addClassCleanup(cls.database.drop)
        db.migrate(cls.database.url)
        cls.owner("INSERT INTO tenants (tenant_id, name) VALUES ('acme', 'Acme'), "
                  "('globex', 'Globex')")
        cls.acme = scoped.TenantContext("acme", "author", "user:u_ann", "u_ann")
        cls.globex = scoped.TenantContext("globex", "author", "user:u_bob", "u_bob")

    @classmethod
    def owner(cls, sql, params=()):
        import psycopg
        from psycopg.rows import dict_row
        with psycopg.connect(cls.database.url, row_factory=dict_row) as conn:
            cur = conn.execute(sql, params)
            return cur.fetchall() if cur.description else None

    def setUp(self):
        self.owner("DELETE FROM jobs")

    def connect(self):
        from evalservice import db
        conn = db.connect(self.database.url)
        self.addCleanup(conn.close)
        return conn

    def test_m3_0_queueing_the_same_key_twice_gives_one_job(self):
        from evalservice import jobs
        conn = self.connect()
        first, made = jobs.enqueue(conn, self.acme, "trace_import", {"tag": "prod", "days": 7})
        again, made_again = jobs.enqueue(conn, self.acme, "trace_import", {"days": 7, "tag": "prod"})
        self.assertEqual((made, made_again), (True, False))
        self.assertEqual(again["job_id"], first["job_id"])
        self.assertEqual((first["status"], first["attempts"], first["created_by"]),
                         ("queued", 0, "user:u_ann"))
        keyed, _ = jobs.enqueue(conn, self.acme, "trace_import", {"tag": "other"}, key="k1")
        same, made_keyed = jobs.enqueue(conn, self.acme, "trace_import", {"tag": "x"}, key="k1")
        self.assertEqual((same["job_id"], made_keyed), (keyed["job_id"], False))
        other, made_other = jobs.enqueue(conn, self.globex, "trace_import",
                                         {"tag": "prod", "days": 7})
        self.assertTrue(made_other, "keys are per tenant")
        self.assertEqual(len(self.owner("SELECT 1 FROM jobs")), 3)

    def test_an_unknown_kind_is_refused(self):
        from evalservice import jobs
        with self.assertRaises(ValueError):
            jobs.enqueue(self.connect(), self.acme, "grade", {})
        with self.assertRaises(ValueError):
            jobs.handler("grade")

    def test_a_job_runs_once_in_its_tenant_and_ends_done(self):
        from evalservice import audit, jobs
        conn = self.connect()
        queued, _ = jobs.enqueue(conn, self.acme, "trace_import", {"n": 1})
        seen = {}

        def handle(conn, ctx, payload):
            seen.update(ctx=ctx, payload=payload, tenants=[r["tenant_id"] for r in conn.execute(
                "SELECT tenant_id FROM tenants ORDER BY 1")])
            audit.record(conn, ctx, "test.job", f"job:{payload['n']}")
            return {"drafts": 0}

        done = jobs.run_one(conn, {"trace_import": handle})
        self.assertEqual((done["job_id"], done["status"], done["attempts"], done["result"]),
                         (queued["job_id"], "done", 1, {"drafts": 0}))
        self.assertIsNotNone(done["finished_at"])
        self.assertEqual(seen["ctx"].actor, f"job:{queued['job_id']}")
        self.assertEqual((seen["payload"], seen["tenants"]), ({"n": 1}, ["acme"]))
        actors = self.owner("SELECT actor FROM audit_events WHERE action = 'test.job'")
        self.assertEqual(actors, [{"actor": f"job:{queued['job_id']}"}])
        self.assertIsNone(jobs.run_one(conn, {"trace_import": handle}), "nothing left to run")

    def test_m3_0_a_failing_job_ends_failed_with_its_error_and_no_writes(self):
        from evalservice import audit, jobs
        conn = self.connect()
        queued, _ = jobs.enqueue(conn, self.acme, "trace_import", {"n": 2})

        def fail(conn, ctx, payload):
            audit.record(conn, ctx, "test.partial", "job:half-done")
            raise jobs.JobError("source answered 503")

        with self.assertLogs("evalservice.jobs", "WARNING"):
            failed = jobs.run_one(conn, {"trace_import": fail})
        self.assertEqual((failed["status"], failed["attempts"], failed["last_error"]),
                         ("failed", 1, "source answered 503"))
        self.assertEqual(self.owner("SELECT 1 FROM audit_events WHERE action = 'test.partial'"),
                         [], "the handler's writes roll back")
        self.assertIsNone(jobs.run_one(conn, {"trace_import": fail}), "a failed job is not rerun")

    def test_an_unexpected_error_keeps_no_input_text(self):
        """Only a JobError's message is stored; any other exception could quote the input."""
        from evalservice import jobs
        conn = self.connect()
        jobs.enqueue(conn, self.acme, "trace_import", {"n": 20})

        def leak(conn, ctx, payload):
            raise KeyError("Maria Gonzalez <maria@example.com>")

        with self.assertLogs("evalservice.jobs", "WARNING") as logged:
            failed = jobs.run_one(conn, {"trace_import": leak})
        self.assertEqual(failed["last_error"], "KeyError")
        self.assertNotIn("maria", "".join(logged.output).lower())

    def test_a_failed_job_can_be_queued_again(self):
        from evalservice import jobs
        conn = self.connect()
        queued, _ = jobs.enqueue(conn, self.acme, "trace_import", {"n": 21})

        def fail(conn, ctx, payload):
            raise jobs.JobError("the model is not installed")

        with self.assertLogs("evalservice.jobs", "WARNING"):
            jobs.run_one(conn, {"trace_import": fail})
        again, queued_again = jobs.enqueue(conn, self.acme, "trace_import", {"n": 21})
        self.assertEqual((again["job_id"], again["status"], queued_again),
                         (queued["job_id"], "queued", True))
        self.assertEqual(again["last_error"], "the model is not installed", "history is kept")
        done = jobs.run_one(conn, {"trace_import": lambda c, x, p: {"ok": True}})
        self.assertEqual((done["status"], done["attempts"], done["result"]), ("done", 2, {"ok": True}))
        same, made = jobs.enqueue(conn, self.acme, "trace_import", {"n": 21})
        self.assertEqual((same["status"], made), ("done", False), "a done job is not rerun")

    def test_an_incomplete_job_keeps_its_writes_and_can_be_queued_again(self):
        from evalservice import audit, jobs
        conn = self.connect()
        jobs.enqueue(conn, self.acme, "trace_import", {"n": 22})

        def partly(conn, ctx, payload):
            audit.record(conn, ctx, "test.kept", "job:part")
            return jobs.Incomplete({"held": 2}, "2 drafts held: redaction model unavailable")

        with self.assertLogs("evalservice.jobs", "WARNING"):
            ended = jobs.run_one(conn, {"trace_import": partly})
        self.assertEqual((ended["status"], ended["result"], ended["last_error"]),
                         ("failed", {"held": 2}, "2 drafts held: redaction model unavailable"))
        self.assertEqual(len(self.owner("SELECT 1 FROM audit_events WHERE action = 'test.kept'")), 1)
        self.assertTrue(jobs.enqueue(conn, self.acme, "trace_import", {"n": 22})[1])

    def test_two_workers_never_take_the_same_job(self):
        from evalservice import jobs
        conn = self.connect()
        first, _ = jobs.enqueue(conn, self.acme, "trace_import", {"n": 3})
        second, _ = jobs.enqueue(conn, self.globex, "trace_import", {"n": 4})
        holder = self.connect()
        with holder.transaction():   # a worker that has claimed a job and not yet committed
            held = holder.execute("SELECT * FROM evals_claim_job(%s)",
                                  (["trace_import"],)).fetchone()
            with conn.transaction():
                other = conn.execute("SELECT * FROM evals_claim_job(%s)",
                                     (["trace_import"],)).fetchone()
                none = conn.execute("SELECT * FROM evals_claim_job(%s)",
                                    (["trace_import"],)).fetchone()
        self.assertEqual({held["job_id"], other["job_id"]}, {first["job_id"], second["job_id"]})
        self.assertIsNone(none)

    def test_only_kinds_with_a_handler_are_taken(self):
        from evalservice import jobs
        conn = self.connect()
        jobs.enqueue(conn, self.acme, "synthetic_drafts", {"n": 5})
        self.assertIsNone(jobs.run_one(conn, {"trace_import": lambda *a: {}}))
        self.assertIsNone(jobs.run_one(conn, {}))
        self.assertEqual(self.owner("SELECT status FROM jobs"), [{"status": "queued"}])

    def test_work_once_runs_every_ready_job(self):
        from evalservice import jobs
        conn = self.connect()
        for n in range(3):
            jobs.enqueue(conn, self.acme, "trace_import", {"n": n})
        ran = jobs.work(conn, once=True, handlers={"trace_import": lambda c, x, p: p},
                        sleep=self.fail)
        self.assertEqual(ran, 3)
        self.assertEqual({r["status"] for r in self.owner("SELECT status FROM jobs")}, {"done"})

    def test_pl1_a_tenant_sees_only_its_own_jobs(self):
        from evalservice import jobs
        conn = self.connect()
        mine, _ = jobs.enqueue(conn, self.acme, "trace_import", {"n": 6})
        self.assertIsNone(jobs.get(conn, self.globex, mine["job_id"]))
        self.assertEqual(scoped.rows(conn, self.globex, "SELECT * FROM jobs"), [])
        with self.assertRaises(Exception):   # row-level security refuses a foreign insert
            with scoped.tx(conn, self.globex):
                conn.execute("INSERT INTO jobs (tenant_id, job_id, kind, idempotency_key, "
                             "payload, created_by) VALUES ('acme', 'j_x', 'judge', 'k', '{}', 'x')")

    def test_retention_sweeps_only_jobs_finished_over_a_year_ago(self):
        from evalservice import db, jobs, retention
        conn = self.connect()
        for n in range(3):
            jobs.enqueue(conn, self.acme, "trace_import", {"n": n})
        self.owner("UPDATE jobs SET status = 'done', finished_at = now() - interval '13 months' "
                   "WHERE payload->>'n' = '0'")
        self.owner("UPDATE jobs SET status = 'failed', finished_at = now() - interval '1 month' "
                   "WHERE payload->>'n' = '1'")
        self.owner("UPDATE jobs SET created_at = now() - interval '2 years' "
                   "WHERE payload->>'n' = '2'")
        with db.connect(self.database.url) as owner_conn:
            counts = retention.run(owner_conn)
        self.assertEqual(counts["jobs"], 1)
        left = sorted(r["n"] for r in self.owner("SELECT payload->>'n' AS n FROM jobs"))
        self.assertEqual(left, ["1", "2"])


if __name__ == "__main__":
    unittest.main()
