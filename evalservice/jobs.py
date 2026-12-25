"""M3.0 Minimal job runner (D18, PL5): queue work, and run each job once in a worker.

    python -m evalservice worker [--once] [--poll SECONDS]

Trace imports and synthetic drafts (M3) are too slow for a request, so a route queues a job
and a worker runs it. This is the smallest form of PL5: a job runs once and ends `done` or
`failed`, with its error kept. M4 adds leases, retries with backoff and dead letters to the
same table (migration 0010).

- Queueing is idempotent (PL5.R3): a job has a key, by default the sha256 of its kind and
  payload, and queueing the same key again returns the job already there. A job that
  failed is the exception: queueing it again sets it back to `queued`, so work can be
  retried once its cause is fixed. M4's automatic retries build on the same move.
- A worker takes the oldest ready job through evals_claim_job, the one function that sees
  every tenant. The handler then runs scoped to the job's tenant, with the actor `job:<id>`.
- The handler's writes and the `done` mark commit together. If the handler raises, its
  writes roll back and the job is marked `failed` in a new transaction.
- A handler may instead return Incomplete(result, message): its writes are kept and the job
  ends `failed`, so it can be queued again (an import that held drafts back, PL19.R8).
- An error message is stored only if the handler chose it (JobError, Incomplete). Any other
  exception is stored and logged as its type name alone, because its text could quote the
  input, such as an unredacted trace.
- Grading is never a job (PL5.R1): it stays in the request.
"""
import hashlib
import json
import logging
import secrets
import time

from . import scoped
from .scoped import TenantContext

KINDS = ("judge", "langfuse_export", "trace_import", "online_score", "synthetic_drafts")
HANDLERS = {}   # kind -> handler(conn, ctx, payload) -> a small JSON-able result
ERROR_LIMIT = 2000
LOG = logging.getLogger("evalservice.jobs")


class JobError(Exception):
    """A failure whose message is safe to store and show: it names no input text."""


class Incomplete:
    """A handler's result for work done in part: keep the writes, end the job `failed`."""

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


def enqueue(conn, ctx, kind, payload, key=None):
    """Queue a job in ctx's tenant. Returns (job, queued): queued is False when a job with
    the same key is already queued, running or done, which is returned unchanged. A failed
    one is queued again (its attempts and last error are kept).

    Runs inside the caller's transaction if there is one, so a route can queue a job and
    write its audit row together. The caller audits; enqueue does not."""
    if kind not in KINDS:
        raise ValueError(f"unknown job kind {kind!r}")
    key = key or default_key(kind, payload)
    with scoped.tx(conn, ctx):
        made = conn.execute(
            "INSERT INTO jobs (tenant_id, job_id, kind, idempotency_key, payload, created_by) "
            "VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT (tenant_id, kind, idempotency_key) "
            "DO NOTHING RETURNING *",
            (ctx.tenant_id, f"j_{secrets.token_hex(8)}", kind, key, json.dumps(payload),
             ctx.actor)).fetchone()
        if made:
            return made, True
        again = conn.execute(
            "UPDATE jobs SET status = 'queued', result = NULL, finished_at = NULL "
            "WHERE tenant_id = %s AND kind = %s AND idempotency_key = %s AND status = 'failed' "
            "RETURNING *", (ctx.tenant_id, kind, key)).fetchone()
        if again:
            return again, True
        return conn.execute(
            "SELECT * FROM jobs WHERE tenant_id = %s AND kind = %s AND idempotency_key = %s",
            (ctx.tenant_id, kind, key)).fetchone(), False


def get(conn, ctx, job_id):
    return scoped.row(conn, ctx, "SELECT * FROM jobs WHERE tenant_id = %s AND job_id = %s",
                      (ctx.tenant_id, job_id))


def run_one(conn, handlers=None):
    """Take one ready job and run it. Returns the finished job, or None if none was ready.
    Only kinds this worker has a handler for are taken, so an older worker never fails a
    newer kind of job."""
    handlers = HANDLERS if handlers is None else handlers
    if not handlers:
        return None
    with conn.transaction():
        claimed = conn.execute("SELECT * FROM evals_claim_job(%s)",
                               (sorted(handlers),)).fetchone()
    if claimed is None:
        return None
    ctx = TenantContext(claimed["tenant_id"], "admin", f"job:{claimed['job_id']}")
    where = (ctx.tenant_id, claimed["job_id"])
    try:
        with scoped.tx(conn, ctx):
            result = handlers[claimed["kind"]](conn, ctx, claimed["payload"])
            if isinstance(result, Incomplete):
                conn.execute("UPDATE jobs SET status = 'failed', result = %s, last_error = %s, "
                             "finished_at = now() WHERE tenant_id = %s AND job_id = %s",
                             (json.dumps(result.result), result.message[:ERROR_LIMIT], *where))
            else:
                conn.execute("UPDATE jobs SET status = 'done', result = %s, finished_at = now() "
                             "WHERE tenant_id = %s AND job_id = %s",
                             (json.dumps(result), *where))
    except Exception as error:   # any failure ends the job; the worker carries on
        with scoped.tx(conn, ctx):
            conn.execute("UPDATE jobs SET status = 'failed', last_error = %s, "
                         "finished_at = now() WHERE tenant_id = %s AND job_id = %s",
                         (safe_error(error), *where))
        LOG.warning(json.dumps({"event": "job.failed", "tenant": ctx.tenant_id,
                                "job": claimed["job_id"], "kind": claimed["kind"],
                                "error": type(error).__name__}))
        return get(conn, ctx, claimed["job_id"])
    if isinstance(result, Incomplete):
        LOG.warning(json.dumps({"event": "job.incomplete", "tenant": ctx.tenant_id,
                                "job": claimed["job_id"], "kind": claimed["kind"]}))
    return get(conn, ctx, claimed["job_id"])


def work(conn, once=False, poll=5.0, handlers=None, sleep=time.sleep):
    """Run jobs until stopped. With once, run every ready job and return how many ran."""
    ran = 0
    while True:
        job = run_one(conn, handlers)
        if job is not None:
            ran += 1
            continue
        if once:
            return ran
        sleep(poll)
