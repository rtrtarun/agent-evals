"""M4.1 Job queue, retry and dead letters (D18, PL5), on M3.0's job runner.

    python -m evalservice worker [--once] [--poll SECONDS]

Trace imports, synthetic drafts and the advisory judge are too slow for a request, so a
route queues a job and a worker runs it.

- Queueing is idempotent (PL5.R3): a job has a key, by default the sha256 of its kind and
  payload, and queueing the same key again returns the job already there. A job that ended
  failed, dead or discarded is the exception: queueing it again sets it back to `queued`
  with its attempts reset, so work can run again once its cause is fixed.
- A worker takes the oldest ready job through evals_claim_job, the one function that sees
  every tenant. The claim holds a lease for the kind's lease time and a fresh lease token.
  The handler then runs scoped to the job's tenant, with the actor `job:<id>`.
- The handler's writes and the `done` mark commit together, and only if the job still
  carries this claim's lease token. A worker whose lease ran out, and whose job another
  worker took, rolls its writes back (LeaseLost), so a job's work lands once (PL5.T1).
- A lease that runs out (the worker died) counts as a failed attempt: evals_expire_leases
  logs it and queues the job again, or makes it dead after its last attempt (PL5.R7).
- If the handler raises, its writes roll back, the error is added to job_errors, and the
  job is queued again after a backoff of min(cap, base x 2^attempts) x random(0.5, 1.0)
  seconds. After max_attempts, or at once for JobError(retry=False), the job is dead: a
  dead letter a maintainer can retry or discard (PL5.R4, PL5.R5).
- A handler may instead return Incomplete(result, message): its writes are kept, the message
  is added to job_errors, and the job is queued again after the same backoff, so held work
  is retried (an import that held drafts back, PL19.R8). After its last attempt it ends
  `failed`: partly done, and a maintainer can retry it.
- A handler may raise Deferred(message, until) for a limit that resets: its writes roll
  back and the job is queued for `until` with the attempt not counted, so waiting for the
  next day never makes a job dead (a tenant's daily judge spend, PL15.R3).
- An error message is stored only if the handler chose it (JobError, Incomplete). Any other
  exception is stored and logged as its type name alone, because its text could quote the
  input, such as an unredacted trace.
- Grading is never a job (PL5.R1): it stays in the request.
"""
import hashlib
import json
import logging
import random
import secrets
import time
from dataclasses import dataclass

from . import audit, scoped, tracing
from .scoped import TenantContext

KINDS = ("judge", "langfuse_export", "trace_import", "online_score", "synthetic_drafts",
         "alert", "langfuse_annotation")
HANDLERS = {}   # kind -> handler(conn, ctx, payload) -> a small JSON-able result
ERROR_LIMIT = 2000
STATUSES = ("queued", "running", "done", "failed", "dead", "discarded")
RETRYABLE = ("failed", "dead", "discarded")   # what retry and enqueue set back to queued
DISCARDABLE = ("queued", "failed", "dead")
LOG = logging.getLogger("evalservice.jobs")


@dataclass(frozen=True)
class Policy:
    """How one kind of job runs (PL5.R4): lease seconds, attempts, and backoff in seconds."""
    lease: int = 300
    attempts: int = 6
    base: float = 2.0
    cap: float = 300.0


POLICIES = {"judge": Policy(), "langfuse_export": Policy(), "online_score": Policy(),
            "trace_import": Policy(lease=900), "synthetic_drafts": Policy(lease=900),
            "alert": Policy(lease=60, cap=600.0), "langfuse_annotation": Policy()}


def backoff(policy, attempts, rand=random.random):
    """Seconds to wait before the next attempt, after `attempts` attempts."""
    return min(policy.cap, policy.base * 2 ** attempts) * (0.5 + 0.5 * rand())


class JobError(Exception):
    """A failure whose message is safe to store and show: it names no input text. With
    retry=False the job is dead at once: trying again cannot help (a missing integration)."""

    def __init__(self, message, retry=True):
        super().__init__(message)
        self.retry = retry


class LeaseLost(Exception):
    """This worker's lease ran out and the job moved on; its writes are rolled back."""


class Deferred(Exception):
    """Not now: run the job again at `until` (a timestamp), and do not count this attempt.
    For a limit that resets, such as a tenant's daily judge spend (PL15.R3). The handler's
    writes roll back; the message, safe to show, becomes the job's last_error."""

    def __init__(self, message, until):
        super().__init__(message)
        self.until = until


class Incomplete:
    """A handler's result for work done in part: keep the writes, and try the rest again
    after a backoff; `failed` once the attempts run out."""

    def __init__(self, result, message):
        self.result, self.message = result, message


def safe_error(error):
    if isinstance(error, JobError):
        return str(error)[:ERROR_LIMIT]
    return type(error).__name__


def handler(kind):
    """Register the function that runs jobs of one kind."""
    if kind not in KINDS:
        raise ValueError(f"unknown job kind {kind!r}")

    def register(function):
        HANDLERS[kind] = function
        return function
    return register


def default_key(kind, payload):
    text = json.dumps({"kind": kind, "payload": payload}, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


_AGAIN = ("status = 'queued', attempts = 0, result = NULL, finished_at = NULL, "
          "next_attempt_at = now(), lease_until = NULL, lease_token = NULL")


def enqueue(conn, ctx, kind, payload, key=None):
    """Queue a job in ctx's tenant. Returns (job, queued): queued is False when a job with
    the same key is already queued, running or done, which is returned unchanged. A failed,
    dead or discarded one is queued again with its attempts reset (its errors are kept).

    Runs inside the caller's transaction if there is one, so a route can queue a job and
    write its audit row together. The caller audits; enqueue does not."""
    if kind not in KINDS:
        raise ValueError(f"unknown job kind {kind!r}")
    key = key or default_key(kind, payload)
    parent = tracing.traceparent()   # outside the key, so it never splits a job (M4.3)
    stored = {**payload, tracing.CONTEXT_KEY: parent} if parent else payload
    with scoped.tx(conn, ctx):
        made = conn.execute(
            "INSERT INTO jobs (tenant_id, job_id, kind, idempotency_key, payload, created_by, "
            "max_attempts) VALUES (%s, %s, %s, %s, %s, %s, %s) "
            "ON CONFLICT (tenant_id, kind, idempotency_key) DO NOTHING RETURNING *",
            (ctx.tenant_id, f"j_{secrets.token_hex(8)}", kind, key, json.dumps(stored),
             ctx.actor, POLICIES[kind].attempts)).fetchone()
        if made:
            return made, True
        again = conn.execute(
            f"UPDATE jobs SET {_AGAIN} WHERE tenant_id = %s AND kind = %s "
            "AND idempotency_key = %s AND status = ANY(%s) RETURNING *",
            (ctx.tenant_id, kind, key, list(RETRYABLE))).fetchone()
        if again:
            return again, True
        return conn.execute(
            "SELECT * FROM jobs WHERE tenant_id = %s AND kind = %s AND idempotency_key = %s",
            (ctx.tenant_id, kind, key)).fetchone(), False


def get(conn, ctx, job_id):
    return scoped.row(conn, ctx, "SELECT * FROM jobs WHERE tenant_id = %s AND job_id = %s",
                      (ctx.tenant_id, job_id))


def errors(conn, ctx, job_id):
    """Every error of the job, oldest first (PL5.R4)."""
    return scoped.rows(conn, ctx, "SELECT attempt, error, at FROM job_errors "
                       "WHERE tenant_id = %s AND job_id = %s ORDER BY error_id",
                       (ctx.tenant_id, job_id))


def listing(conn, ctx, kind=None, status=None, limit=200):
    """The tenant's jobs, newest first, optionally of one kind and status (S12)."""
    return scoped.rows(
        conn, ctx, "SELECT * FROM jobs WHERE tenant_id = %s "
        "AND (%s::text IS NULL OR kind = %s) AND (%s::text IS NULL OR status = %s) "
        "ORDER BY created_at DESC, job_id LIMIT %s",
        (ctx.tenant_id, kind, kind, status, status, limit))


def retry(conn, ctx, job_id):
    """Queue a failed, dead or discarded job again with its attempts reset, and audit it.
    Returns (job, changed); job is None if there is no such job."""
    return _act(conn, ctx, job_id, RETRYABLE, _AGAIN, "job.retry")


def discard(conn, ctx, job_id):
    """Give up on a queued, failed or dead job, and audit it. Returns (job, changed)."""
    return _act(conn, ctx, job_id, DISCARDABLE,
                "status = 'discarded', finished_at = now(), lease_until = NULL, "
                "lease_token = NULL", "job.discard")


def _act(conn, ctx, job_id, allowed, assignments, action):
    with scoped.tx(conn, ctx):
        moved = conn.execute(f"UPDATE jobs SET {assignments} WHERE tenant_id = %s "
                             "AND job_id = %s AND status = ANY(%s) RETURNING *",
                             (ctx.tenant_id, job_id, list(allowed))).fetchone()
        if moved:
            audit.record(conn, ctx, action, f"job:{job_id}", {"kind": moved["kind"]})
            return moved, True
    return get(conn, ctx, job_id), False


def run_one(conn, handlers=None, policies=None, rand=random.random):
    """Bring back jobs whose lease ran out, then take one ready job and run it. Returns the
    job as it ended this attempt, or None if none was ready. Only kinds this worker has a
    handler for are taken, so an older worker never fails a newer kind of job."""
    handlers = HANDLERS if handlers is None else handlers
    policies = POLICIES if policies is None else policies
    if not handlers:
        return None
    leases = {kind: policies[kind].lease for kind in handlers}
    with conn.transaction():
        expired = conn.execute("SELECT evals_expire_leases() AS n").fetchone()["n"]
        claimed = conn.execute("SELECT * FROM evals_claim_job(%s, %s)",
                               (sorted(handlers), json.dumps(leases))).fetchone()
    if expired:
        LOG.warning(json.dumps({"event": "job.lease_expired", "jobs": expired}))
    if claimed is None:
        return None
    ctx = TenantContext(claimed["tenant_id"], "admin", f"job:{claimed['job_id']}")
    payload = dict(claimed["payload"])
    parent = payload.pop(tracing.CONTEXT_KEY, None)
    with tracing.span(f"job {claimed['kind']}", {"job.kind": claimed["kind"],
                      "job.id": claimed["job_id"], "tenant": ctx.tenant_id}, parent=parent):
        return _attempt(conn, ctx, claimed, payload, handlers, policies, rand)


def _attempt(conn, ctx, claimed, payload, handlers, policies, rand):
    try:
        with scoped.tx(conn, ctx):
            result = handlers[claimed["kind"]](conn, ctx, payload)
            part = isinstance(result, Incomplete)
            _finish(conn, ctx, claimed, result.result if part else result,
                    result.message if part else None, policies[claimed["kind"]], rand)
    except LeaseLost:
        LOG.warning(json.dumps({"event": "job.lease_lost", "tenant": ctx.tenant_id,
                                "job": claimed["job_id"], "kind": claimed["kind"]}))
        return get(conn, ctx, claimed["job_id"])
    except Deferred as wait:
        with scoped.tx(conn, ctx):
            _owned(conn, ctx, claimed, "status = 'queued', attempts = attempts - 1, "
                   "next_attempt_at = %s, last_error = %s", (wait.until, str(wait)[:ERROR_LIMIT]))
        LOG.warning(json.dumps({"event": "job.deferred", "tenant": ctx.tenant_id,
                                "job": claimed["job_id"], "kind": claimed["kind"]}))
        return get(conn, ctx, claimed["job_id"])
    except Exception as error:   # any failure ends the attempt; the worker carries on
        _failed(conn, ctx, claimed, error, policies[claimed["kind"]], rand)
        return get(conn, ctx, claimed["job_id"])
    if isinstance(result, Incomplete):
        LOG.warning(json.dumps({"event": "job.incomplete", "tenant": ctx.tenant_id,
                                "job": claimed["job_id"], "kind": claimed["kind"]}))
    return get(conn, ctx, claimed["job_id"])


def _owned(conn, ctx, claimed, assignments, params):
    """Update the job only while it still holds this claim's lease token."""
    return conn.execute(
        f"UPDATE jobs SET {assignments}, lease_until = NULL, lease_token = NULL "
        "WHERE tenant_id = %s AND job_id = %s AND status = 'running' AND lease_token = %s "
        "RETURNING job_id", (*params, ctx.tenant_id, claimed["job_id"], claimed["lease_token"])
    ).fetchone()


def _log_error(conn, ctx, claimed, message):
    conn.execute("INSERT INTO job_errors (tenant_id, job_id, attempt, error) "
                 "VALUES (%s, %s, %s, %s)",
                 (ctx.tenant_id, claimed["job_id"], claimed["attempts"], message))


def _finish(conn, ctx, claimed, result, message, policy, rand):
    """Done, or for work done in part (a message), queued again after a backoff while
    attempts remain, else failed. The handler's writes commit with this either way."""
    message = message[:ERROR_LIMIT] if message else None
    later = message is not None and claimed["attempts"] < claimed["max_attempts"]
    status = "done" if message is None else ("queued" if later else "failed")
    wait = backoff(policy, claimed["attempts"], rand) if later else 0.0
    if not _owned(conn, ctx, claimed,
                  "status = %s, result = %s, last_error = %s, "
                  "finished_at = CASE WHEN %s THEN NULL ELSE now() END, next_attempt_at = "
                  "CASE WHEN %s THEN now() + make_interval(secs => %s::float8) "
                  "ELSE next_attempt_at END",
                  (status, json.dumps(result), message, later, later, wait)):
        raise LeaseLost(claimed["job_id"])
    if message:
        _log_error(conn, ctx, claimed, message)


def _failed(conn, ctx, claimed, error, policy, rand):
    message = safe_error(error)
    dead = not getattr(error, "retry", True) or claimed["attempts"] >= claimed["max_attempts"]
    wait = 0.0 if dead else backoff(policy, claimed["attempts"], rand)
    with scoped.tx(conn, ctx):
        moved = _owned(conn, ctx, claimed,
                       "status = %s, last_error = %s, finished_at = CASE WHEN %s THEN now() END, "
                       "next_attempt_at = now() + make_interval(secs => %s::float8)",
                       ("dead" if dead else "queued", message, dead, wait))
        if moved:
            _log_error(conn, ctx, claimed, message)
    LOG.warning(json.dumps({"event": "job.dead" if dead else "job.retry_later",
                            "tenant": ctx.tenant_id, "job": claimed["job_id"],
                            "kind": claimed["kind"], "attempt": claimed["attempts"],
                            "error": type(error).__name__, "lease_lost": not moved}))


def work(conn, once=False, poll=5.0, handlers=None, sleep=time.sleep, tick=None, every=60.0,
         clock=time.monotonic):
    """Run jobs until stopped. With once, run every ready job and return how many ran.
    tick(conn), if given, runs first and then every `every` seconds between jobs: the alert
    evaluator (M4.4). A tick that fails is logged by error type and tried next time."""
    ran, due = 0, clock()
    while True:
        if tick is not None and clock() >= due:
            due = clock() + every
            try:
                tick(conn)
            except Exception as error:   # the worker keeps running jobs
                LOG.warning(json.dumps({"event": "tick.failed", "error": type(error).__name__}))
        job = run_one(conn, handlers)
        if job is not None:
            ran += 1
            continue
        if once:
            return ran
        sleep(poll)


def register(app, auth, conn):
    """S12 and the dead-letter actions: list jobs, read one with its errors, retry, discard."""
    from typing import Literal, Optional

    from fastapi import Depends, Query
    from starlette.exceptions import HTTPException

    from . import schemas
    from .auth.permissions import openapi as action

    def found(c, ctx, job_id):
        job = get(c, ctx, job_id)
        if job is None:
            raise HTTPException(404, f"no job {job_id}")
        return {**job, "errors": errors(c, ctx, job_id)}

    @app.get("/api/v1/jobs", response_model=list[schemas.Job], **action("jobs.read"))
    def jobs_list(kind: Optional[Literal[KINDS]] = None,
                  status: Optional[Literal[STATUSES]] = None,
                  limit: int = Query(200, ge=1, le=1000),
                  c=Depends(conn), ctx=Depends(auth.require("jobs.read"))):
        """The tenant's jobs, newest first (S12)."""
        return listing(c, ctx, kind, status, limit)

    @app.get("/api/v1/jobs/{job_id}", response_model=schemas.Job, **action("read"))
    def job(job_id: str, c=Depends(conn), ctx=Depends(auth.require("read"))):
        """One job with every error of every attempt (PL5.R4)."""
        return found(c, ctx, job_id)

    def move(name, act, allowed, done):
        @app.post(f"/api/v1/jobs/{{job_id}}/{name}", response_model=schemas.Job,
                  name=f"job_{name}", **action("jobs.act"))
        def route(job_id: str, c=Depends(conn), ctx=Depends(auth.require("jobs.act"))):
            moved, changed = act(c, ctx, job_id)
            if moved is None:
                raise HTTPException(404, f"no job {job_id}")
            if not changed:
                raise HTTPException(409, f"job {job_id} is {moved['status']}; only a "
                                         f"{', '.join(allowed)} job can be {done}")
            return found(c, ctx, job_id)
        route.__doc__ = {"retry": "Queue a failed, dead or discarded job again, its attempts "
                                  "reset (PL5.R5). Audited.",
                         "discard": "Give up on a queued, failed or dead job (PL5.R5). "
                                    "Audited."}[name]

    move("retry", retry, RETRYABLE, "retried")
    move("discard", discard, DISCARDABLE, "discarded")
