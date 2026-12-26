"""Backlog B3: the Langfuse export as a job (PL5.R1).

    POST /api/v1/evaluations/{id}/export    queue one langfuse_export job for the evaluation
    POST /api/v1/evaluations/{id}/review-queue/mirror   queue a langfuse_annotation job (B8.2)

The worker runs the CLI's own export (evalsuite.api.export_langfuse, as `run --langfuse`)
with the tenant's Langfuse integration from Settings. The stored report gives the graded
runs, and export_inputs (stored at ingest) gives each case's inventory and acceptable
answers, so the payload is the evaluation id only.

- Idempotent (PL5.R3): the job key is the evaluation and the Langfuse host, and the export
  skips dataset runs that already exist, so running it twice adds nothing.
- SR-7: the host must be https and resolve to public addresses, unless the operator listed
  it in EVALS_PRIVATE_SOURCE_HOSTS, as for trace imports.
- An error from Langfuse is stored as its type name only: its text could quote a key.
- Judge results stored by judge jobs are sent with their runs, as the CLI sends its own.

The mirror (backlog B8.2, PL11.R6) adds the traces of the evaluation's review queue to a
Langfuse annotation queue the tenant made, so reviewers can score them there too. It finds
each run's trace through the export's stable item ids, so the evaluation must be exported
first; runs without a trace are counted as not_exported. Reviews in the service are not
changed, and nothing comes back from Langfuse.
"""
import hashlib
import json

from evalsuite import api

from . import audit, jobs, scoped, vault

KIND = "langfuse_export"
MIRROR = "langfuse_annotation"


class NotExportable(Exception):
    """The evaluation cannot be exported as asked: the message says why."""


def key(tenant_id, eid, host):
    material = json.dumps([KIND, tenant_id, eid, host.rstrip("/")])
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


def _keys(conn, ctx, settings):
    try:
        keys = vault.read(conn, ctx, settings, "langfuse")
    except (vault.SecretsOff, vault.SecretUnreadable) as error:
        raise NotExportable(f"the Langfuse keys cannot be read ({type(error).__name__})") \
            from error
    if keys is None:
        raise NotExportable("no Langfuse integration is set for this tenant (Settings)")
    return keys


def queue(conn, ctx, settings, eid):
    """Queue the export of evaluation eid and audit it, together. Returns (job, queued), or
    None if there is no such evaluation. Raises NotExportable."""
    with scoped.tx(conn, ctx):
        if conn.execute("SELECT 1 FROM evaluations WHERE tenant_id = %s AND evaluation_id = %s",
                        (ctx.tenant_id, eid)).fetchone() is None:
            return None
        host = _keys(conn, ctx, settings)["host"]
        job, queued = jobs.enqueue(conn, ctx, KIND, {"evaluation_id": eid},
                                   key=key(ctx.tenant_id, eid, host))
        if queued:
            audit.record(conn, ctx, "export.queue", f"evaluation:{eid}",
                         {"target": "langfuse", "host": host})
    return job, queued


def queue_mirror(conn, ctx, settings, eid, queue_name):
    """Queue the mirror of evaluation eid's review queue into the Langfuse annotation queue
    queue_name, and audit it. Returns (job, queued), or None. Raises NotExportable."""
    with scoped.tx(conn, ctx):
        if conn.execute("SELECT 1 FROM evaluations WHERE tenant_id = %s AND evaluation_id = %s",
                        (ctx.tenant_id, eid)).fetchone() is None:
            return None
        host = _keys(conn, ctx, settings)["host"]
        material = json.dumps([MIRROR, ctx.tenant_id, eid, host.rstrip("/"), queue_name])
        job, queued = jobs.enqueue(conn, ctx, MIRROR, {"evaluation_id": eid, "queue": queue_name},
                                   key=hashlib.sha256(material.encode("utf-8")).hexdigest())
        if queued:
            audit.record(conn, ctx, "review.mirror", f"evaluation:{eid}",
                         {"target": "langfuse", "host": host, "queue": queue_name})
    return job, queued


def review_queue(conn, ctx, eid):
    with scoped.tx(conn, ctx):
        found = conn.execute("SELECT report->'human_review_queue' AS q FROM evaluations WHERE "
                             "tenant_id = %s AND evaluation_id = %s",
                             (ctx.tenant_id, eid)).fetchone()
    return None if found is None else (found["q"] or [])


def inputs(conn, ctx, eid):
    """(case data, groups) of a stored evaluation, as the export reads them, or None."""
    with scoped.tx(conn, ctx):
        found = conn.execute("SELECT report FROM evaluations WHERE tenant_id = %s AND "
                             "evaluation_id = %s", (ctx.tenant_id, eid)).fetchone()
        if found is None:
            return None
        cases = {r["case_id"]: r["item"] for r in conn.execute(
            "SELECT case_id, item FROM export_inputs WHERE tenant_id = %s AND "
            "evaluation_id = %s", (ctx.tenant_id, eid)).fetchall()}
        judged = {(r["case_id"], r["version"], r["run_id"]): r["judge"] for r in conn.execute(
            "SELECT case_id, version, run_id, judge FROM judge_results WHERE tenant_id = %s "
            "AND evaluation_id = %s", (ctx.tenant_id, eid)).fetchall()}
    groups = []
    for group in found["report"]["groups"]:
        runs = []
        for run in group["runs"]:
            judge = judged.get((group["case_id"], group["version"], run["run_id"]))
            runs.append({**run, "judge": judge} if judge and "judge" not in run else run)
        groups.append({**group, "runs": runs})
    return cases, groups


def install(settings, make=None, resolve=None):
    """Register the langfuse_export handler. make(host, public_key, secret_key) builds the
    client; tests pass a fake. resolve replaces DNS in the SR-7 check."""
    from .traces.sources.langfuse import SourceError, check_host

    def client(host, public_key, secret_key):
        from evalsuite.langfuse_export import make_client
        return make_client(host, public_key, secret_key)

    build = make or client

    @jobs.handler(KIND)
    def export(conn, ctx, payload):
        eid = payload["evaluation_id"]
        try:
            keys = _keys(conn, ctx, settings)
        except NotExportable as error:
            raise jobs.JobError(str(error), retry=False) from error
        found = inputs(conn, ctx, eid)
        if found is None:
            raise jobs.JobError(f"no evaluation {eid}", retry=False)
        cases, groups = found
        missing = sorted({g["case_id"] for g in groups} - set(cases))
        if missing:
            raise jobs.JobError(f"evaluation {eid} was stored without export inputs (before "
                                "backlog B3); ingest the same reports again to add them",
                                retry=False)
        try:
            check_host(keys["host"], settings.private_source_hosts,
                       **({"resolve": resolve} if resolve else {}))
        except SourceError as error:
            raise jobs.JobError(str(error), retry="does not resolve" in str(error)) from error
        try:
            sent = api.export_langfuse(cases, {"groups": groups},
                                       client=build(keys["host"], keys["public_key"],
                                                    keys["secret_key"]))
        except ImportError as error:
            raise jobs.JobError("the worker has no Langfuse SDK: install "
                                "requirements-langfuse.txt", retry=False) from error
        except Exception as error:   # SDK and network errors; the text could quote a key
            raise jobs.JobError(f"the Langfuse export failed ({type(error).__name__})") \
                from error
        return {"datasets": {name: {"sent": len(d["sent"]), "skipped": len(d["skipped"])}
                             for name, d in sorted(sent.items())}}

    @jobs.handler(MIRROR)
    def mirror(conn, ctx, payload):
        eid = payload["evaluation_id"]
        try:
            keys = _keys(conn, ctx, settings)
        except NotExportable as error:
            raise jobs.JobError(str(error), retry=False) from error
        found, items = inputs(conn, ctx, eid), review_queue(conn, ctx, eid)
        if found is None or items is None:
            raise jobs.JobError(f"no evaluation {eid}", retry=False)
        cases, groups = found
        if sorted({g["case_id"] for g in groups} - set(cases)):
            raise jobs.JobError(f"evaluation {eid} was stored without export inputs (before "
                                "backlog B3); ingest the same reports again to add them",
                                retry=False)
        try:
            check_host(keys["host"], settings.private_source_hosts,
                       **({"resolve": resolve} if resolve else {}))
        except SourceError as error:
            raise jobs.JobError(str(error), retry="does not resolve" in str(error)) from error
        from evalsuite.langfuse_export import ExportError
        try:
            return api.mirror_reviews(cases, {"groups": groups, "human_review_queue": items},
                                      payload["queue"], client=build(
                                          keys["host"], keys["public_key"], keys["secret_key"]))
        except ExportError as error:   # our own text: no queue, too many pages
            raise jobs.JobError(str(error), retry=False) from error
        except ImportError as error:
            raise jobs.JobError("the worker has no Langfuse SDK: install "
                                "requirements-langfuse.txt", retry=False) from error
        except Exception as error:   # SDK and network errors; the text could quote a key
            raise jobs.JobError(f"the annotation-queue mirror failed ({type(error).__name__})") \
                from error

    return export


def register(app, auth, conn):
    from fastapi import Depends, Response
    from starlette.exceptions import HTTPException

    from . import schemas
    from .auth.permissions import openapi as action

    @app.post("/api/v1/evaluations/{eid}/export", response_model=schemas.ImportQueued,
              status_code=202, **action("export.start"))
    def start_export(eid: str, response: Response, c=Depends(conn),
                     ctx=Depends(auth.require("export.start"))):
        """Queue a langfuse_export job: the evaluation's datasets, dataset runs and scores
        go to the tenant's Langfuse project, as the CLI's --langfuse sends them. Audited."""
        try:
            found = queue(c, ctx, app.state.settings, eid)
        except NotExportable as error:
            raise HTTPException(409, str(error)) from error
        if found is None:
            raise HTTPException(404, f"no evaluation {eid}")
        job, queued = found
        response.headers["Location"] = f"/api/v1/jobs/{job['job_id']}"
        return {"job": job, "queued": queued}

    @app.post("/api/v1/evaluations/{eid}/review-queue/mirror",
              response_model=schemas.ImportQueued, status_code=202, **action("export.start"))
    def start_mirror(eid: str, body: schemas.MirrorRequest, response: Response,
                     c=Depends(conn), ctx=Depends(auth.require("export.start"))):
        """Queue a langfuse_annotation job: the traces of the review queue's runs go into a
        Langfuse annotation queue (PL11.R6). Export the evaluation first. Audited."""
        try:
            found = queue_mirror(c, ctx, app.state.settings, eid, body.queue)
        except NotExportable as error:
            raise HTTPException(409, str(error)) from error
        if found is None:
            raise HTTPException(404, f"no evaluation {eid}")
        job, queued = found
        response.headers["Location"] = f"/api/v1/jobs/{job['job_id']}"
        return {"job": job, "queued": queued}
