"""M3.2 Trace import (PL21): traces in, redacted draft cases out.

    POST /api/v1/imports       maintainer: queue a Langfuse import, a trace_import job
    GET  /api/v1/jobs/{id}     viewer: a job's status and result
    python -m evalservice import-traces ...   the operator's command (files or Langfuse)

Every source goes through the same steps (PL21.R8):

1. The source adapter reads traces into TraceRecords, in memory (traces/sources/).
2. The mapper turns each into a draft case and its to_confirm list (traces/mapper.py).
3. Redaction runs on the whole draft, both passes, before anything is written (PL21.R3,
   PL19). The map from original values to placeholders lives in the Redactor, in memory,
   and is dropped with it.
4. The draft is stored in draft_cases, keyed by (source_kind, trace_ref), so importing a
   trace twice adds nothing (PL21.R6). An existing draft is never changed, except one held
   as redaction_pending, which a later import completes.

If the model pass cannot run (PL19.R8), each draft is stored as redaction_pending with no
body: the trace id and nothing else. The handler returns jobs.Incomplete, so the job is
retried after a backoff (M4.1) and the next run fills in the held drafts. After its last
attempt it ends failed, and a maintainer can retry it.

Sampling (PL21.R7, PL28.R4, backlog B6). A request may narrow what is read and what is kept:

- score: traces with a numeric score in range (low feedback, failing online.verdict);
- cluster: traces whose online score fell in a failure cluster, by the cluster's key;
- sample: of the traces read, keep those that call a tool the checks do not know, or fall in
  a share. The share hashes the trace id, so the same traces are always kept.

One audit row per import (traces.import), with counts only.
"""
import hashlib
import json
import logging
import re
import secrets

from . import audit, jobs, redaction, scoped, tenants, vault
from .traces import model as ner
from .traces.mapper import to_draft
from .traces.record import SourceError
from .traces.redact import redact_draft

SAFE_REF = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
LOG = logging.getLogger("evalservice.imports")


def trace_ref(trace_id):
    """The source's id when it has a plain id shape, which links the draft back to the
    trace; else its sha256, so free text is never stored as an id."""
    trace_id = str(trace_id)
    if SAFE_REF.match(trace_id) and not trace_id.startswith("sha256:"):
        return trace_id
    return "sha256:" + hashlib.sha256(trace_id.encode("utf-8")).hexdigest()


def in_share(trace_id, share):
    """True for about `share` of trace ids, always the same ones: sha256(id) mod 10000."""
    digest = int(hashlib.sha256(str(trace_id).encode("utf-8")).hexdigest(), 16)
    return digest % 10000 < round(share * 10000)


def kept(record, sample):
    """PL21.R7: whether a read trace is kept. No sample keeps every trace."""
    if not sample:
        return True
    from evalsuite import api
    if sample.get("new_tools") and api.unknown_tools(s.name for s in record.tool_spans):
        return True
    return sample.get("share") is not None and in_share(record.trace_id, sample["share"])


def cluster_traces(conn, ctx, key, limit):
    """PL28.R4: the Langfuse trace ids whose online score fell in the cluster, newest first.
    A hashed reference cannot be read back from Langfuse, so it is left out."""
    rows = conn.execute(
        "SELECT trace_ref FROM online_scores WHERE tenant_id = %s AND source_kind = 'langfuse' "
        "AND clusters @> ARRAY[%s]::text[] AND trace_ref NOT LIKE 'sha256:%%' "
        "ORDER BY scored_at DESC, trace_ref LIMIT %s", (ctx.tenant_id, key, limit)).fetchall()
    return [r["trace_ref"] for r in rows]


def _model(rules, load_model):
    """The model for pass 2, or None: off by the tenant's choice, or unable to load."""
    if rules.patterns_only:
        return None
    try:
        return load_model()
    except Exception as error:   # fail closed: drafts are held, never stored unredacted
        LOG.warning(json.dumps({"event": "redaction.model_unavailable",
                                "error": type(error).__name__}))
        return None


def import_records(conn, ctx, source_kind, records, job_id=None, load_model=ner.load,
                   prices=None, sample=None):
    """Store each record as a redacted draft in ctx's tenant. Returns counts: seen,
    not_sampled (left out by sample, PL21.R7), added, completed (a held draft now redacted),
    skipped (already imported) and held. prices (config.Settings.model_prices) turn a
    trace's token counts into its cost (PL15.R1)."""
    counts = {"seen": 0, "not_sampled": 0, "added": 0, "completed": 0, "skipped": 0,
              "held": 0}
    with scoped.tx(conn, ctx):
        rules = redaction.rules(conn, ctx)
        model = _model(rules, load_model)
        for record in records:
            counts["seen"] += 1
            if not kept(record, sample):
                counts["not_sampled"] += 1
                continue
            ref = trace_ref(record.trace_id)
            found = conn.execute("SELECT status FROM draft_cases WHERE tenant_id = %s AND "
                                 "source_kind = %s AND trace_ref = %s",
                                 (ctx.tenant_id, source_kind, ref)).fetchone()
            if found and found["status"] != "redaction_pending":
                counts["skipped"] += 1
                continue
            draft, to_confirm = to_draft(record, source_kind, prices)
            try:
                body, report = redact_draft(draft, rules, model)
            except Exception as error:   # RedactionPending, or the model failed on this text
                LOG.warning(json.dumps({"event": "redaction.held", "tenant": ctx.tenant_id,
                                        "error": type(error).__name__}))
                body, report, to_confirm = None, {}, []
            status = "draft" if body is not None else "redaction_pending"
            counts["held" if body is None else "completed" if found else "added"] += 1
            if found and body is None:
                continue   # still held; nothing new to write
            conn.execute(
                "INSERT INTO draft_cases (tenant_id, draft_id, source, source_kind, trace_ref, "
                "status, body, redactions, to_confirm, job_id, created_by) VALUES "
                "(%s, %s, 'trace', %s, %s, %s, %s, %s, %s, %s, %s) "
                "ON CONFLICT (tenant_id, source_kind, trace_ref) DO UPDATE SET "
                "status = excluded.status, body = excluded.body, "
                "redactions = excluded.redactions, to_confirm = excluded.to_confirm, "
                "job_id = excluded.job_id, updated_at = now() "
                "WHERE draft_cases.status = 'redaction_pending'",
                (ctx.tenant_id, f"d_{secrets.token_hex(8)}", source_kind, ref, status,
                 None if body is None else json.dumps(body), json.dumps(report),
                 json.dumps(to_confirm), job_id, ctx.actor))
        audit.record(conn, ctx, "traces.import", f"job:{job_id}" if job_id else
                     f"import:{source_kind}", {"source_kind": source_kind, **counts})
    return counts


def held_message(counts):
    return (f"{counts['held']} of {counts['seen']} drafts held as redaction pending: the "
            "model pass could not run. Queue the import again once it can.")


def install(settings, source=None, load_model=ner.load):
    """Register the trace_import handler. source(keys, settings) builds the Langfuse
    client; tests pass a fake."""

    def langfuse(keys, settings):
        from .traces.sources.langfuse import LangfuseSource
        return LangfuseSource(keys["host"], keys["public_key"], keys["secret_key"],
                              private_hosts=settings.private_source_hosts)

    build = source or langfuse

    @jobs.handler("trace_import")
    def trace_import(conn, ctx, payload):
        if payload.get("source") != "langfuse":
            raise jobs.JobError("a queued import reads Langfuse only; import files with "
                                "python -m evalservice import-traces", retry=False)
        try:
            keys = vault.read(conn, ctx, settings, "langfuse")
        except (vault.SecretsOff, vault.SecretUnreadable) as error:
            raise jobs.JobError(f"the Langfuse keys cannot be read ({type(error).__name__})",
                                retry=False) from error
        if keys is None:
            raise jobs.JobError("no Langfuse integration is set for this tenant", retry=False)
        limit, ids = payload.get("limit", 100), None
        if payload.get("cluster"):
            ids = cluster_traces(conn, ctx, payload["cluster"], limit)
        try:
            records = [] if ids == [] else build(keys, settings).fetch(
                payload.get("tag"), payload.get("since"), payload.get("until"),
                payload.get("score"), limit, ids=ids)
        except SourceError as error:
            raise jobs.JobError(str(error)) from error
        counts = import_records(conn, ctx, "langfuse", records, ctx.actor.split(":", 1)[1],
                                load_model, settings.model_prices, payload.get("sample"))
        return jobs.Incomplete(counts, held_message(counts)) if counts["held"] else counts

    return trace_import


def queue(conn, ctx, request):
    """Queue a Langfuse import and audit it, together. Returns (job, queued)."""
    payload = {"source": "langfuse", **{k: v for k, v in request.items() if v is not None}}
    with scoped.tx(conn, ctx):
        job, queued = jobs.enqueue(conn, ctx, "trace_import", payload)
        if queued:
            audit.record(conn, ctx, "import.queue", f"job:{job['job_id']}", payload)
    return job, queued


def register(app, auth, conn):
    from fastapi import Depends, Response

    from . import schemas
    from .auth.permissions import openapi as action

    @app.post("/api/v1/imports", response_model=schemas.ImportQueued, status_code=202,
              **action("imports.create"))
    def start_import(body: schemas.ImportRequest, response: Response, c=Depends(conn),
                     ctx=Depends(auth.require("imports.create"))):
        """Queue a trace_import job; a worker reads Langfuse and stores redacted drafts."""
        tenants.check_storage(c, ctx)   # PL1.R5: 507 at the limit
        job, queued = queue(c, ctx, body.model_dump(mode="json"))
        response.headers["Location"] = f"/api/v1/jobs/{job['job_id']}"
        return {"job": job, "queued": queued}


def when(text, now=None):
    """'7d' or '24h' before now, or an ISO 8601 time, as ISO 8601 text."""
    from datetime import datetime, timedelta, timezone
    if text is None:
        return None
    match = re.fullmatch(r"(\d{1,4})([dh])", text.strip())
    if match:
        delta = timedelta(**{"days" if match[2] == "d" else "hours": int(match[1])})
        moment = (now or datetime.now(timezone.utc)) - delta
        return moment.strftime("%Y-%m-%dT%H:%M:%SZ")
    try:
        datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as error:
        raise ValueError(f"{text!r} is not 7d, 24h or an ISO 8601 time") from error
    return text


def read_file(kind, path):
    """TraceRecords from an OTLP JSON or run export file."""
    from pathlib import Path

    from .traces.sources import otlp, run_export
    try:
        document = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise SourceError(f"{path}: cannot read JSON ({type(error).__name__})") from error
    return (otlp if kind == "otlp" else run_export).parse(document)


def cli(conn, ctx, args, settings, load_model=ner.load, source=None):
    """python -m evalservice import-traces: runs the import now, in the operator's shell.
    Returns the counts."""
    sample = sample_of(args)
    if args.langfuse:
        if not args.tag:
            raise ValueError("--tag is required for Langfuse (D7)")
        keys = vault.read(conn, ctx, settings, "langfuse")
        if keys is None:
            raise ValueError(f"tenant {ctx.tenant_id} has no Langfuse integration")
        score, ids = None, None
        if args.score_name and args.cluster:
            raise ValueError("give --score-name or --cluster, not both")
        if args.score_name:
            score = {"name": args.score_name, "min": args.score_min, "max": args.score_max}
        if args.cluster:
            if not re.fullmatch(r"[0-9a-f]{16}", args.cluster):
                raise ValueError("--cluster takes a cluster key: 16 hex characters")
            with scoped.tx(conn, ctx):
                ids = cluster_traces(conn, ctx, args.cluster, args.limit)
        if source is None:
            from .traces.sources.langfuse import LangfuseSource
            source = LangfuseSource(keys["host"], keys["public_key"], keys["secret_key"],
                                    private_hosts=settings.private_source_hosts)
        records = [] if ids == [] else source.fetch(args.tag, when(args.since),
                                                    when(args.until), score, args.limit, ids=ids)
        kind = "langfuse"
    else:
        if args.since or args.until or args.score_name or args.cluster:
            raise ValueError("--since, --until, --score-* and --cluster apply to Langfuse only")
        kind = "otlp" if args.otlp else "run_export"
        records = read_file(kind, args.otlp or args.run_export)
        if args.tag:
            records = [r for r in records if args.tag in r.tags]
        records = records[:args.limit]
    return import_records(conn, ctx, kind, records, load_model=load_model,
                          prices=settings.model_prices, sample=sample)


def sample_of(args):
    """The command's --share and --new-tools as a request's sample, or None."""
    if args.share is not None and not 0 < args.share <= 1:
        raise ValueError("--share must be above 0 and at most 1")
    if args.share is None and not args.new_tools:
        return None
    return {"share": args.share, "new_tools": bool(args.new_tools)}
