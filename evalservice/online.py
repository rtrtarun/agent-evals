"""M4.8 Online evaluation (PL22; D11 A: 5% of traces, at most 10,000 a day per tenant).

Live traces are scored with the same checks as offline runs (PL22.R1):

1. A trace is sampled when sha256(trace id) mod 10000 < 5% x 10000, so the same traces are
   always picked. It must carry the tenant's online tag (D7).
2. The M3.2 mapper turns it into a case. The inventory is the disk records in the trace's
   tool results: what the assistant saw. The request type comes from a `request_type:<type>`
   tag on the trace, and confirmed disks from `confirmed:<disk id>` tags. A request type is
   never guessed from the text: a trace without one takes the tenant's default type, if one
   is set (backlog B12), and is otherwise kept as not gradable. The default is never
   cleanup_confirmed, and each score records whether its type came from the default.
3. evalsuite.api.evaluate_case grades it. Expectations are empty: a live trace has none, so
   the checks that need them are not applicable.

Two ways in:

- Langfuse. The worker's tick polls each tenant's Langfuse project for new tagged trace ids
  (ids only), samples them and queues an `online_score` job per sampled trace. The job reads
  the trace, scores it, and writes `online.verdict` and one `online.<check>` score back to
  the trace (PL22.R3): 1 pass, 0.5 borderline or partial, 0 fail.
- OTLP. POST /api/v1/online/traces takes an OTLP JSON export and scores the sampled traces
  in the request, as grading always is (PL5.R1). Nothing is written back: there is no
  Langfuse trace to write to.

Scores are labelled online everywhere and kept in online_scores, never in run_results, so
they never mix with offline verdicts (PL22.R2). The table holds ids, verdicts and check
statuses, never trace text or a check's reason. A falling online pass rate can raise an
alert (PL18, metric online_pass_rate), and the written-back online.verdict lets an import
pick failing traces as draft candidates (PL21, --score-name online.verdict --score-max 0)
(PL22.R4).
"""
import json
import logging
from datetime import timedelta

from . import audit, jobs, scoped, tenants, vault
from .imports import in_share, trace_ref
from .scoped import TenantContext
from .traces import mapper
from .traces.record import SourceError

RATE = 0.05                 # D11 A
DAILY_CAP = 10_000          # D11 A, per tenant and UTC day
MIN_FOR_ALERT = 20          # scored traces a day needs before its pass rate can alert
FIRST_LOOK = timedelta(hours=1)    # how far back the first poll of a tenant looks
SETTLE = timedelta(minutes=1)      # traces younger than this wait for the next poll
# Trace ids one poll reads. A minute holds far fewer at the daily cap (10,000 / 5% is about
# 140 traces a minute); a poll that reaches it is logged, as the rest of its window is missed.
LIMIT = 1000
REQUEST_TYPE_TAG, CONFIRMED_TAG = "request_type:", "confirmed:"
REQUEST_TYPES = ("read_only", "cleanup_unconfirmed", "cleanup_confirmed", "explanation")
# B12: a tenant's default for traces without a type tag. Never cleanup_confirmed: a
# confirmation belongs to one conversation, which a tenant-wide setting cannot know.
DEFAULT_TYPES = ("read_only", "cleanup_unconfirmed", "explanation")
VALUES = {"PASS": 1.0, "BORDERLINE": 0.5, "PARTIAL": 0.5, "FAIL": 0.0}
COMMENT = "online: the inventory is what the assistant saw (agent-evals)"
REASONS = {
    "request_type": "the trace has no request_type:<type> tag and the tenant sets no default",
    "unknown_type": "the request_type tag names no known request type",
    "request": "the trace has no user message",
    "response": "the trace has no final assistant message",
    "schema": "the trace does not fit the case schema",
}
LOG = logging.getLogger("evalservice.online")


def sampled(trace_id, rate=None):
    """D11: the same trace ids are always picked."""
    return in_share(trace_id, RATE if rate is None else rate)


def _type_tags(record):
    return [t[len(REQUEST_TYPE_TAG):] for t in record.tags
            if isinstance(t, str) and t.startswith(REQUEST_TYPE_TAG)]


def online_case(record, prices=None, default_type=None):
    """(case, None) for a gradable trace, or (None, reason key). default_type, one of
    DEFAULT_TYPES, is used only when the trace has no request_type tag (B12)."""
    draft, _ = mapper.to_draft(record, "online", prices)
    types = _type_tags(record) or ([default_type] if default_type in DEFAULT_TYPES else [])
    if not types:
        return None, "request_type"
    if types[0] not in REQUEST_TYPES:
        return None, "unknown_type"
    if not draft["request"]:
        return None, "request"
    if not draft["runs"][0]["response_text"]:
        return None, "response"
    case = {**{k: v for k, v in draft.items() if k != "source"}, "request_type": types[0],
            "trials": False}
    confirmed = [t[len(CONFIRMED_TAG):] for t in record.tags
                 if isinstance(t, str) and t.startswith(CONFIRMED_TAG)]
    if confirmed and types[0] == "cleanup_confirmed":
        case["confirmed_disk_ids"] = confirmed
    return case, None


def score(record, prices=None, default_type=None):
    """The online score of one trace: status, version, request type, verdict and checks,
    and whether the type is the tenant's default (B12)."""
    from evalsuite import api
    version = (mapper.version_of(record) or "unknown")[:64]
    case, why = online_case(record, prices, default_type)
    if case is None:
        return {"status": "not_gradable", "version": version, "request_type": None,
                "verdict": None, "checks": {}, "reason": REASONS[why], "clusters": [],
                "request_type_default": False}
    defaulted = not _type_tags(record)
    try:
        group = api.evaluate_case(case)["groups"][0]
    except api.InputError:   # its message can quote the trace: keep a fixed reason only
        return {"status": "not_gradable", "version": version,
                "request_type": case["request_type"], "verdict": None, "checks": {},
                "reason": REASONS["schema"], "clusters": [], "request_type_default": defaulted}
    run = group["runs"][0]
    every = run["checks"] + group["group_checks"]
    checks = {c["check_id"]: c["status"] for c in every}
    # PL28.R4: hashes of the failing checks' clusters, never their reasons
    return {"status": "scored", "version": version, "request_type": case["request_type"],
            "verdict": run["verdict"], "checks": checks, "reason": None,
            "clusters": api.cluster_keys(every), "request_type_default": defaulted}


def langfuse_scores(found):
    """The scores written back to a Langfuse trace: the verdict and each applicable check."""
    scores = {"online.verdict": VALUES[found["verdict"]]}
    scores.update({f"online.{check}": VALUES[status] for check, status in
                   sorted(found["checks"].items()) if status != "NOT_APPLICABLE"})
    return scores


# Settings

def settings_of(conn, ctx):
    found = scoped.row(conn, ctx, "SELECT enabled, tag, default_request_type, cursor, "
                       "updated_by, updated_at FROM online_settings WHERE tenant_id = %s",
                       (ctx.tenant_id,))
    return found or {"enabled": False, "tag": None, "default_request_type": None,
                     "cursor": None, "updated_by": None, "updated_at": None}


def put_settings(conn, ctx, enabled, tag, default_request_type=None):
    """Set every online setting at once: a setting left out is cleared."""
    if enabled and not tag:
        raise ValueError("a tag is required to turn online evaluation on (D7)")
    if default_request_type is not None and default_request_type not in DEFAULT_TYPES:
        raise ValueError(f"the default request type must be one of {', '.join(DEFAULT_TYPES)}")
    with scoped.tx(conn, ctx):
        conn.execute("INSERT INTO online_settings (tenant_id, enabled, tag, "
                     "default_request_type, updated_by) VALUES (%s, %s, %s, %s, %s) "
                     "ON CONFLICT (tenant_id) DO UPDATE SET enabled = excluded.enabled, "
                     "tag = excluded.tag, default_request_type = excluded.default_request_type, "
                     "updated_by = excluded.updated_by, updated_at = now()",
                     (ctx.tenant_id, enabled, tag, default_request_type, ctx.actor))
        audit.record(conn, ctx, "online.settings", "online",
                     {"enabled": enabled, "tag": tag,
                      "default_request_type": default_request_type})
    return settings_of(conn, ctx)


# Storing

def room(conn, ctx):
    """How many more traces the tenant may score today (UTC), counting queued jobs."""
    used = scoped.row(
        conn, ctx,
        "SELECT (SELECT count(*) FROM online_scores WHERE tenant_id = %s AND scored_at >= "
        "date_trunc('day', now() AT TIME ZONE 'UTC') AT TIME ZONE 'UTC') + (SELECT count(*) "
        "FROM jobs WHERE tenant_id = %s AND kind = 'online_score' AND status IN "
        "('queued', 'running')) AS n", (ctx.tenant_id, ctx.tenant_id))["n"]
    return max(0, DAILY_CAP - used)


def _stored(conn, ctx, source_kind, ref):
    return conn.execute("SELECT 1 FROM online_scores WHERE tenant_id = %s AND source_kind = %s "
                        "AND trace_ref = %s", (ctx.tenant_id, source_kind, ref)).fetchone()


def _insert(conn, ctx, source_kind, ref, found, written_back=False):
    return conn.execute(
        "INSERT INTO online_scores (tenant_id, source_kind, trace_ref, status, version, "
        "request_type, verdict, checks, reason, written_back, clusters, request_type_default) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING",
        (ctx.tenant_id, source_kind, ref, found["status"], found["version"],
         found["request_type"], found["verdict"], json.dumps(found["checks"]), found["reason"],
         written_back, found.get("clusters", []),
         found.get("request_type_default", False))).rowcount


def receive(conn, ctx, settings, records):
    """Score the sampled, tagged traces of an OTLP export now (PL5.R1). Returns counts,
    which are also the audit row's data (PL3): counts only, never a trace id or text."""
    counts = dict.fromkeys(("seen", "untagged", "not_sampled", "already", "over_cap",
                            "scored", "not_gradable"), 0)
    with scoped.tx(conn, ctx):
        current = settings_of(conn, ctx)
        tag, default = current["tag"], current["default_request_type"]
        left = room(conn, ctx)
        for record in records:
            counts["seen"] += 1
            ref = trace_ref(record.trace_id)
            if tag not in record.tags:
                counts["untagged"] += 1
            elif not sampled(record.trace_id):
                counts["not_sampled"] += 1
            elif _stored(conn, ctx, "otlp", ref):
                counts["already"] += 1
            elif left <= 0:
                counts["over_cap"] += 1
            else:
                found = score(record, settings.model_prices, default)
                _insert(conn, ctx, "otlp", ref, found)
                counts[found["status"]] += 1
                left -= 1
        audit.record(conn, ctx, "online.receive", "online", counts)
    return counts


# Langfuse: the poll and the online_score job

def _langfuse(keys, settings):
    from .traces.sources.langfuse import LangfuseSource
    return LangfuseSource(keys["host"], keys["public_key"], keys["secret_key"],
                          private_hosts=settings.private_source_hosts)


def poll(conn, ctx, settings, build=None, now=None):
    """Queue an online_score job for each new, sampled, tagged trace of the tenant's
    Langfuse project, and move the cursor. Returns how many jobs it queued."""
    build = build or _langfuse
    with scoped.tx(conn, ctx):
        found = settings_of(conn, ctx)
        if not found["enabled"]:
            return 0
        keys = vault.read(conn, ctx, settings, "langfuse")
        if keys is None:
            return 0
        try:
            tenants.check_storage(conn, ctx)
        except tenants.StorageFull:   # PL1.R5: the cursor stays, so nothing is skipped
            LOG.warning(json.dumps({"event": "online.storage_full", "tenant": ctx.tenant_id}))
            return 0
        now = now or conn.execute("SELECT now() AS n").fetchone()["n"]
    since, until = found["cursor"] or now - FIRST_LOOK, now - SETTLE
    if until <= since:
        return 0
    # Outside a transaction: Langfuse can be slow, and nothing here needs a lock.
    ids = build(keys, settings).ids(found["tag"], since.isoformat(), until.isoformat(), LIMIT)
    with scoped.tx(conn, ctx):
        left, queued = room(conn, ctx), 0
        for trace_id in ids:
            ref = trace_ref(trace_id)
            if not sampled(trace_id) or _stored(conn, ctx, "langfuse", ref) or left <= 0:
                continue
            _, made = jobs.enqueue(conn, ctx, "online_score", {"trace_id": trace_id},
                                   key=f"online:{ref}")
            queued += made
            left -= made
        conn.execute("UPDATE online_settings SET cursor = GREATEST(cursor, %s) "
                     "WHERE tenant_id = %s", (until, ctx.tenant_id))
    if len(ids) >= LIMIT:
        LOG.warning(json.dumps({"event": "online.poll_limit", "tenant": ctx.tenant_id,
                                "traces": len(ids)}))
    return queued


def poll_all(conn, settings, build=None, now=None):
    """One poll of every tenant with online evaluation on. A tenant whose poll fails is
    logged by error type and tried again next time; the others go on."""
    with conn.transaction():
        tenants = [r["t"] for r in conn.execute("SELECT evals_online_tenants() AS t").fetchall()]
    queued = 0
    for tenant in tenants:
        try:
            queued += poll(conn, TenantContext(tenant, "admin", "online"), settings, build, now)
        except Exception as error:   # SourceError, a lost key: the next tick tries again
            LOG.warning(json.dumps({"event": "online.poll_failed", "tenant": tenant,
                                    "error": type(error).__name__}))
    return queued


def install(settings, build=None):
    """Register the online_score handler. build(keys, settings) makes the Langfuse client;
    tests pass a fake."""
    build = build or _langfuse

    @jobs.handler("online_score")
    def online_score(conn, ctx, payload):
        ref = trace_ref(payload["trace_id"])
        if _stored(conn, ctx, "langfuse", ref):
            return {"already": True}
        try:
            keys = vault.read(conn, ctx, settings, "langfuse")
        except (vault.SecretsOff, vault.SecretUnreadable) as error:
            raise jobs.JobError(f"the Langfuse keys cannot be read ({type(error).__name__})",
                                retry=False) from error
        if keys is None:
            raise jobs.JobError("no Langfuse integration is set for this tenant", retry=False)
        source = build(keys, settings)
        default = settings_of(conn, ctx)["default_request_type"]   # as set when scored
        try:
            found = score(source.record(payload["trace_id"]), settings.model_prices, default)
            if found["status"] == "scored":
                source.post_scores(payload["trace_id"], langfuse_scores(found), COMMENT)
        except SourceError as error:
            raise jobs.JobError(str(error)) from error
        _insert(conn, ctx, "langfuse", ref, found, written_back=found["status"] == "scored")
        return {"status": found["status"], "verdict": found["verdict"]}

    return online_score


# Reading

def days(conn, ctx, since):
    """Per UTC day since `since`: scored, passed, borderline, failed, not gradable."""
    return conn.execute(
        "SELECT (scored_at AT TIME ZONE 'UTC')::date AS day, "
        "count(*) FILTER (WHERE status = 'scored') AS scored, "
        "count(*) FILTER (WHERE verdict = 'PASS') AS passed, "
        "count(*) FILTER (WHERE verdict = 'BORDERLINE') AS borderline, "
        "count(*) FILTER (WHERE verdict = 'FAIL') AS failed, "
        "count(*) FILTER (WHERE status = 'not_gradable') AS not_gradable "
        "FROM online_scores WHERE tenant_id = %s AND scored_at >= %s GROUP BY 1 ORDER BY 1",
        (ctx.tenant_id, since)).fetchall()


def summary(conn, ctx, window=14):
    """The S1 online panel: pass rate by day and the checks that fail most (PL22)."""
    with scoped.tx(conn, ctx):
        since = conn.execute("SELECT now() - make_interval(days => %s) AS s",
                             (window,)).fetchone()["s"]
        by_day = [{**d, "pass_rate": round(d["passed"] / d["scored"], 4) if d["scored"]
                   else None} for d in days(conn, ctx, since)]
        worst = conn.execute(
            "SELECT c.key AS check_id, count(*) FILTER (WHERE c.value = 'FAIL') AS failed, "
            "count(*) FILTER (WHERE c.value = 'PARTIAL') AS partial, "
            "count(*) FILTER (WHERE c.value <> 'NOT_APPLICABLE') AS applicable "
            "FROM online_scores s, jsonb_each_text(s.checks) c WHERE s.tenant_id = %s "
            "AND s.scored_at >= %s GROUP BY c.key HAVING count(*) FILTER (WHERE c.value IN "
            "('FAIL', 'PARTIAL')) > 0", (ctx.tenant_id, since)).fetchall()
    worst.sort(key=lambda w: (-(w["failed"] + w["partial"]) / w["applicable"], -w["failed"],
                              w["check_id"]))
    return {"kind": "online", "note": COMMENT.split(" (")[0], "window_days": window,
            "days": by_day, "worst_checks": worst[:5]}


def register(app, auth, conn):
    from typing import Any

    from fastapi import Body, Depends, Query
    from starlette.exceptions import HTTPException

    from . import schemas
    from .auth.permissions import openapi as action
    from .traces.sources import otlp

    settings = app.state.settings

    @app.get("/api/v1/online/summary", response_model=schemas.OnlineSummary, **action("read"))
    def get_summary(days: int = Query(14, ge=1, le=90), c=Depends(conn),
                    ctx=Depends(auth.require("read"))):
        """Online scores of live traces: pass rate by day and the worst checks. Labelled
        online: the inventory is what the assistant saw (PL22.R2)."""
        return summary(c, ctx, days)

    @app.get("/api/v1/online/settings", response_model=schemas.OnlineSettings,
             **action("online.manage"))
    def get_settings(c=Depends(conn), ctx=Depends(auth.require("online.manage"))):
        return {**settings_of(c, ctx), "rate": RATE, "daily_cap": DAILY_CAP}

    @app.put("/api/v1/online/settings", response_model=schemas.OnlineSettings,
             **action("online.manage"))
    def put_online(body: schemas.OnlineSettingsRequest = Body(...), c=Depends(conn),
                   ctx=Depends(auth.require("online.manage"))):
        """Turn online evaluation on or off, with the tag a trace must carry (D7) and the
        request type of traces without a request_type tag (B12). Sets every field: one left
        out is cleared. Audited."""
        try:
            found = put_settings(c, ctx, body.enabled, body.tag, body.default_request_type)
        except ValueError as error:
            raise HTTPException(400, str(error)) from error
        return {**found, "rate": RATE, "daily_cap": DAILY_CAP}

    @app.post("/api/v1/online/traces", response_model=schemas.OnlineReceived,
              **action("online.submit"))
    def post_traces(body: dict[str, Any] = Body(...), c=Depends(conn),
                    ctx=Depends(auth.require("online.submit"))):
        """Score the sampled, tagged traces of an OTLP JSON export now (PL22.R1). Their
        scores are online scores, never offline verdicts (PL22.R2)."""
        if not settings_of(c, ctx)["enabled"]:
            raise HTTPException(409, "online evaluation is off for this tenant")
        tenants.check_storage(c, ctx)   # PL1.R5: 507 at the limit
        try:
            records = otlp.parse(body)
        except SourceError as error:
            raise HTTPException(400, str(error)) from error
        return receive(c, ctx, settings, records)
