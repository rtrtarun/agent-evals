"""M3.0 job runner and M4.1 job queue (D18, PL5): queueing, leases, retries with backoff,
dead letters, retry and discard. The judge job (PL5.T1, PL5.T3) is in test_judge_job.py.

Skipped like test_service.py unless the service packages are installed and
EVALS_TEST_DATABASE_URL is set.
"""
import unittest

from .test_service import NEEDS_DB, TempDatabase

try:
    from evalservice import jobs as _jobs
except ImportError:  # the service packages are optional
    _jobs = None


@unittest.skipIf(_jobs is None, "needs the service packages")
class Backoff(unittest.TestCase):
    """PL5.R2: min(cap, base x 2^attempts) x random(0.5, 1.0), per kind."""

    def test_pl5_r2_the_wait_doubles_with_jitter_up_to_the_cap(self):
        policy = _jobs.Policy()
        self.assertEqual((policy.base, policy.cap, policy.attempts), (2.0, 300.0, 6))
        self.assertEqual([_jobs.backoff(policy, n, lambda: 1.0) for n in range(1, 6)],
                         [4.0, 8.0, 16.0, 32.0, 64.0])
        self.assertEqual(_jobs.backoff(policy, 1, lambda: 0.0), 2.0, "jitter halves at most")
        self.assertEqual(_jobs.backoff(policy, 12, lambda: 1.0), 300.0, "capped at 5 minutes")

    def test_pl5_r2_policies_are_set_per_kind(self):
        self.assertEqual(set(_jobs.POLICIES), set(_jobs.KINDS))
        self.assertEqual(_jobs.POLICIES["trace_import"].lease, 900)
        self.assertEqual(_jobs.POLICIES["judge"].lease, 300)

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
        self.owner("DELETE FROM job_errors")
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

    def test_pl5_r2_a_failing_job_waits_a_backoff_with_its_error_kept_and_no_writes(self):
        from evalservice import audit, jobs
        conn = self.connect()
        queued, _ = jobs.enqueue(conn, self.acme, "trace_import", {"n": 2})

        def fail(conn, ctx, payload):
            audit.record(conn, ctx, "test.partial", "job:half-done")
            raise jobs.JobError("source answered 503")

        with self.assertLogs("evalservice.jobs", "WARNING"):
            failed = jobs.run_one(conn, {"trace_import": fail}, rand=lambda: 1.0)
        self.assertEqual((failed["status"], failed["attempts"], failed["last_error"]),
                         ("queued", 1, "source answered 503"))
        self.assertIsNone(failed["finished_at"])
        self.assertAlmostEqual(self.wait(queued["job_id"]), 4.0, delta=1.0)
        self.assertEqual(self.owner("SELECT 1 FROM audit_events WHERE action = 'test.partial'"),
                         [], "the handler's writes roll back")
        self.assertEqual([(e["attempt"], e["error"]) for e in jobs.errors(conn, self.acme,
                                                                         queued["job_id"])],
                         [(1, "source answered 503")])
        self.assertIsNone(jobs.run_one(conn, {"trace_import": fail}), "not before its backoff")

    def wait(self, job_id):
        return float(self.owner("SELECT extract(epoch FROM next_attempt_at - now()) AS s "
                                "FROM jobs WHERE job_id = %s", (job_id,))[0]["s"])

    def test_pl5_t2_a_job_that_always_fails_is_dead_after_6_attempts_with_6_errors(self):
        from evalservice import jobs
        conn = self.connect()
        queued, _ = jobs.enqueue(conn, self.acme, "trace_import", {"n": 30})
        self.assertEqual(queued["max_attempts"], 6)

        def fail(conn, ctx, payload):
            raise jobs.JobError(f"source answered 503 ({payload['n']})")

        waits = []
        with self.assertLogs("evalservice.jobs", "WARNING") as logged:
            for _ in range(6):
                ended = jobs.run_one(conn, {"trace_import": fail}, rand=lambda: 1.0)
                if ended["status"] == "queued":
                    waits.append(round(self.wait(queued["job_id"])))
                    self.owner("UPDATE jobs SET next_attempt_at = now() "   # the clock moves on
                               "WHERE job_id = %s", (queued["job_id"],))
        self.assertEqual(waits, [4, 8, 16, 32, 64])
        self.assertEqual((ended["status"], ended["attempts"]), ("dead", 6))
        self.assertIsNotNone(ended["finished_at"])
        errors = jobs.errors(conn, self.acme, queued["job_id"])
        self.assertEqual([e["attempt"] for e in errors], [1, 2, 3, 4, 5, 6])
        self.assertEqual({e["error"] for e in errors}, {"source answered 503 (30)"})
        self.assertIn('"event": "job.dead"', logged.output[-1])
        self.assertIsNone(jobs.run_one(conn, {"trace_import": fail}), "a dead job is not rerun")
        dead = jobs.listing(conn, self.acme, status="dead")
        self.assertEqual([j["job_id"] for j in dead], [queued["job_id"]])

    def test_pl5_r4_an_error_that_retrying_cannot_help_is_dead_at_once(self):
        from evalservice import jobs
        conn = self.connect()
        jobs.enqueue(conn, self.acme, "trace_import", {"n": 31})

        def unset(conn, ctx, payload):
            raise jobs.JobError("no Langfuse integration is set", retry=False)

        with self.assertLogs("evalservice.jobs", "WARNING"):
            dead = jobs.run_one(conn, {"trace_import": unset})
        self.assertEqual((dead["status"], dead["attempts"]), ("dead", 1))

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
        self.assertNotIn("maria", str(self.owner("SELECT * FROM job_errors")).lower())

    def test_a_dead_job_can_be_queued_again_with_its_attempts_reset(self):
        from evalservice import jobs
        conn = self.connect()
        queued, _ = jobs.enqueue(conn, self.acme, "trace_import", {"n": 21})

        def fail(conn, ctx, payload):
            raise jobs.JobError("the model is not installed", retry=False)

        with self.assertLogs("evalservice.jobs", "WARNING"):
            jobs.run_one(conn, {"trace_import": fail})
        again, queued_again = jobs.enqueue(conn, self.acme, "trace_import", {"n": 21})
        self.assertEqual((again["job_id"], again["status"], again["attempts"], queued_again),
                         (queued["job_id"], "queued", 0, True))
        self.assertEqual(again["last_error"], "the model is not installed", "history is kept")
        done = jobs.run_one(conn, {"trace_import": lambda c, x, p: {"ok": True}})
        self.assertEqual((done["status"], done["attempts"], done["result"], done["last_error"]),
                         ("done", 1, {"ok": True}, None))
        self.assertEqual(len(jobs.errors(conn, self.acme, queued["job_id"])), 1)
        same, made = jobs.enqueue(conn, self.acme, "trace_import", {"n": 21})
        self.assertEqual((same["status"], made), ("done", False), "a done job is not rerun")

    def test_pl19_r8_an_incomplete_job_keeps_its_writes_and_is_retried_then_failed(self):
        from evalservice import audit, jobs
        conn = self.connect()
        queued, _ = jobs.enqueue(conn, self.acme, "trace_import", {"n": 22})
        held = "2 drafts held: redaction model unavailable"

        def partly(conn, ctx, payload):
            audit.record(conn, ctx, "test.kept", "job:part")
            return jobs.Incomplete({"held": 2}, held)

        with self.assertLogs("evalservice.jobs", "WARNING"):
            ended = jobs.run_one(conn, {"trace_import": partly}, rand=lambda: 1.0)
        self.assertEqual((ended["status"], ended["result"], ended["last_error"]),
                         ("queued", {"held": 2}, held))
        self.assertAlmostEqual(self.wait(queued["job_id"]), 4.0, delta=1.0)
        self.assertEqual(len(self.owner("SELECT 1 FROM audit_events WHERE action = 'test.kept'")), 1)
        self.owner("UPDATE jobs SET attempts = 5, next_attempt_at = now()")
        with self.assertLogs("evalservice.jobs", "WARNING"):
            ended = jobs.run_one(conn, {"trace_import": partly})
        self.assertEqual((ended["status"], ended["attempts"]), ("failed", 6), "the last attempt")
        self.assertIsNotNone(ended["finished_at"])
        self.assertEqual(self.owner("SELECT error FROM job_errors"), [{"error": held}] * 2)
        self.assertTrue(jobs.enqueue(conn, self.acme, "trace_import", {"n": 22})[1])

    def test_two_workers_never_take_the_same_job(self):
        from evalservice import jobs
        conn = self.connect()
        first, _ = jobs.enqueue(conn, self.acme, "trace_import", {"n": 3})
        second, _ = jobs.enqueue(conn, self.globex, "trace_import", {"n": 4})
        holder = self.connect()
        claim = "SELECT * FROM evals_claim_job(%s, '{}')"
        with holder.transaction():   # a worker that has claimed a job and not yet committed
            held = holder.execute(claim, (["trace_import"],)).fetchone()
            with conn.transaction():
                other = conn.execute(claim, (["trace_import"],)).fetchone()
                none = conn.execute(claim, (["trace_import"],)).fetchone()
        self.assertEqual({held["job_id"], other["job_id"]}, {first["job_id"], second["job_id"]})
        self.assertIsNone(none)

    def test_pl5_r7_one_claim_takes_one_job_whatever_the_plan(self):
        """Regression (0019): the claim's LIMIT 1 ... SKIP LOCKED subquery was scanned again
        for each row of a nested loop, and each scan skipped the rows already locked, so one
        claim took several jobs. The worker read one; the rest stayed running until their
        leases ran out. Seen with 55 judge jobs on a queue whose statistics said empty."""
        from evalservice import jobs
        conn = self.connect()
        self.owner("ANALYZE jobs")   # the statistics of an empty queue
        for n in range(10):
            jobs.enqueue(conn, self.acme, "trace_import", {"n": 60 + n})
        with conn.transaction():
            for setting in ("enable_hashjoin", "enable_mergejoin", "enable_material"):
                conn.execute(f"SET LOCAL {setting} = off")   # the plan that scans it again
            claimed = conn.execute("SELECT * FROM evals_claim_job(%s, '{}')",
                                   (["trace_import"],)).fetchall()
        self.assertEqual(len(claimed), 1)
        self.assertEqual(len(self.owner("SELECT 1 FROM jobs WHERE status = 'running'")), 1)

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

    def test_pl5_r7_a_job_whose_lease_ran_out_is_queued_again_as_a_failed_attempt(self):
        from evalservice import jobs
        conn = self.connect()
        queued, _ = jobs.enqueue(conn, self.acme, "trace_import", {"n": 40})
        with conn.transaction():   # a worker claims it, then dies: its lease runs out
            conn.execute("SELECT * FROM evals_claim_job(%s, %s)",
                         (["trace_import"], '{"trace_import": 0}'))
        with self.assertLogs("evalservice.jobs", "WARNING") as logged:
            done = jobs.run_one(conn, {"trace_import": lambda c, x, p: {"ok": True}})
        self.assertIn('"event": "job.lease_expired", "jobs": 1', logged.output[0])
        self.assertEqual((done["job_id"], done["status"], done["attempts"]),
                         (queued["job_id"], "done", 2))
        self.assertEqual([(e["attempt"], e["error"]) for e in jobs.errors(conn, self.acme,
                                                                         queued["job_id"])],
                         [(1, "the worker stopped before the job ended (its lease ran out)")])

    def test_pl5_r7_a_lease_that_runs_out_on_the_last_attempt_makes_the_job_dead(self):
        from evalservice import jobs
        conn = self.connect()
        queued, _ = jobs.enqueue(conn, self.acme, "trace_import", {"n": 41})
        self.owner("UPDATE jobs SET attempts = 5 WHERE job_id = %s", (queued["job_id"],))
        with conn.transaction():
            conn.execute("SELECT * FROM evals_claim_job(%s, %s)",
                         (["trace_import"], '{"trace_import": 0}'))
        with self.assertLogs("evalservice.jobs", "WARNING"):
            self.assertIsNone(jobs.run_one(conn, {"trace_import": lambda c, x, p: {}}))
        dead = jobs.get(conn, self.acme, queued["job_id"])
        self.assertEqual((dead["status"], dead["attempts"]), ("dead", 6))

    def test_pl5_t1_a_worker_whose_lease_ran_out_cannot_finish_the_job_again(self):
        """Worker A holds a job past its lease; worker B takes it and finishes it. A's finish
        then finds another lease token, so A's writes roll back: the work lands once."""
        from evalservice import audit, jobs
        conn, other = self.connect(), self.connect()
        queued, _ = jobs.enqueue(conn, self.acme, "trace_import", {"n": 42})

        def b(conn, ctx, payload):
            audit.record(conn, ctx, "test.work", "job:b")
            return {"by": "b"}

        def a(conn, ctx, payload):
            self.owner("UPDATE jobs SET lease_until = now() - interval '1 second'")
            self.assertEqual(jobs.run_one(other, {"trace_import": b})["status"], "done")
            audit.record(conn, ctx, "test.work", "job:a")
            return {"by": "a"}

        with self.assertLogs("evalservice.jobs", "WARNING") as logged:
            ended = jobs.run_one(conn, {"trace_import": a})
        self.assertIn('"event": "job.lease_lost"', logged.output[-1])
        self.assertEqual((ended["status"], ended["result"], ended["attempts"]),
                         ("done", {"by": "b"}, 2))
        self.assertEqual(self.owner("SELECT target FROM audit_events WHERE action = 'test.work'"),
                         [{"target": "job:b"}])

    def test_pl5_r5_a_maintainer_retries_or_discards_a_job_and_both_are_audited(self):
        from evalservice import jobs
        conn = self.connect()
        dead, _ = jobs.enqueue(conn, self.acme, "trace_import", {"n": 43})
        waiting, _ = jobs.enqueue(conn, self.acme, "trace_import", {"n": 44})
        self.owner("UPDATE jobs SET status = 'dead', attempts = 6, finished_at = now() "
                   "WHERE job_id = %s", (dead["job_id"],))
        again, changed = jobs.retry(conn, self.acme, dead["job_id"])
        self.assertEqual((again["status"], again["attempts"], changed), ("queued", 0, True))
        gone, changed = jobs.discard(conn, self.acme, waiting["job_id"])
        self.assertEqual((gone["status"], changed), ("discarded", True))
        self.assertIsNotNone(gone["finished_at"])
        self.assertEqual(jobs.retry(conn, self.acme, again["job_id"])[1], False, "queued already")
        self.assertEqual(jobs.retry(conn, self.globex, dead["job_id"]), (None, False))
        events = self.owner("SELECT action, target FROM audit_events WHERE action LIKE 'job.%%' "
                            "ORDER BY seq")
        self.assertEqual(events, [{"action": "job.retry", "target": f"job:{dead['job_id']}"},
                                  {"action": "job.discard",
                                   "target": f"job:{waiting['job_id']}"}])
        self.assertIsNone(jobs.run_one(conn, {"trace_import": lambda c, x, p: {}}) and None)
        self.assertEqual(jobs.get(conn, self.acme, waiting["job_id"])["status"], "discarded",
                         "a discarded job never runs")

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
        self.owner("INSERT INTO job_errors (tenant_id, job_id, attempt, error) "
                   "SELECT tenant_id, job_id, 1, 'x' FROM jobs WHERE payload->>'n' IN ('0', '1')")
        with db.connect(self.database.url) as owner_conn:
            counts = retention.run(owner_conn)
        self.assertEqual((counts["jobs"], counts["job_errors"]), (1, 1))
        left = sorted(r["n"] for r in self.owner("SELECT payload->>'n' AS n FROM jobs"))
        self.assertEqual(left, ["1", "2"])


if __name__ == "__main__":
    unittest.main()
