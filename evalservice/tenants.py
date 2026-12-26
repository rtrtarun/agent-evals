"""Tenants: create, list, delete, export and limits (PL1.R5, R6, M2.2).

The only module that leaves the tenant scope (scoped.platform_tx, as evals_platform); a
test checks that no other module does.

    GET    /api/v1/tenants                     service admin
    POST   /api/v1/tenants                     service admin: tenant + its first admin
    DELETE /api/v1/tenants/{id}?confirm={id}   service admin: every row but the audit log
    PUT    /api/v1/tenants/{id}/limits         service admin (PL1.R5): evaluations an hour,
                                               judge spend a day, storage
    GET    /api/v1/tenants/{id}/export         that tenant's admin, or a service admin

Every one of these writes an audit row in the tenant's own chain, which outlives the tenant.
"""
import io
import json
import tarfile
from datetime import datetime, timedelta, timezone

from . import audit, scoped
from .scoped import TenantContext

# Every table that holds tenant rows. Export reads them all; delete removes all but the
# audit tables, children before parents. A test compares both lists with the catalogue.
KEPT_ON_DELETE = ("audit_events", "audit_heads", "siem_cursors")
DELETE_ORDER = ("alert_events", "alerts", "alert_mutes", "alert_rules", "online_scores",
                "online_settings",
                "draft_cases", "job_errors", "judge_spend", "jobs", "draft_changes", "reviews",
                "comparisons", "alignment_results", "judge_alignments", "judge_criteria",
                "judge_results", "judge_inputs", "export_inputs", "check_results", "run_results",
                "manifests", "evaluations",
                "dataset_versions", "datasets", "api_keys", "scim_users", "memberships", "tenant_secrets",
                "tenant_storage", "tenant_limits", "tenant_redaction", "tenants")
EXPORT = {   # table: columns (secrets and hashes of credentials are never exported)
    "tenants": "*", "memberships": "*", "datasets": "*", "dataset_versions": "*",
    "evaluations": "*", "manifests": "*", "run_results": "*", "check_results": "*",
    "judge_results": "*", "comparisons": "*", "reviews": "*", "draft_changes": "*", "jobs": "*",
    "draft_cases": "*", "job_errors": "*", "judge_inputs": "*", "export_inputs": "*",
    "judge_spend": "*",
    "judge_criteria": "*", "judge_alignments": "*", "alignment_results": "*",
    "alert_rules": "tenant_id, rule_id, name, metric, threshold, channel, target_summary, "
                   "window_minutes, created_by, created_at, deleted_at",
    "alert_mutes": "*", "alerts": "*", "alert_events": "*", "online_scores": "*",
    "online_settings": "*", "scim_users": "*",
    "api_keys": "key_id, tenant_id, name, role, created_by, created_at, expires_at, revoked_at",
    "tenant_secrets": "tenant_id, name, summary, updated_by, updated_at",
    "tenant_limits": "*", "tenant_redaction": "*", "audit_events": "*", "audit_heads": "*",
    "tenant_storage": "*", "siem_cursors": "*",
}
MIB = 1024 * 1024
MEASURE_EVERY = timedelta(hours=1)
ORDER = {"audit_events": "seq", "jobs": "created_at, job_id", "reviews": "created_at, review_id",
         "draft_changes": "draft_id", "draft_cases": "created_at, draft_id",
         "run_results": "evaluation_id, case_id, version, run_id",
         "check_results": "evaluation_id, case_id, version, run_id, check_id",
         "job_errors": "job_id, error_id", "judge_spend": "spend_id",
         "judge_criteria": "created_at, version", "judge_alignments": "created_at, alignment_id",
         "alignment_results": "alignment_id, criteria_version, case_id, version, run_id",
         "judge_inputs": "evaluation_id, case_id, version, run_id",
         "export_inputs": "evaluation_id, case_id",
         "alert_rules": "created_at, rule_id", "alert_mutes": "mute_id",
         "alerts": "opened_at, alert_id", "alert_events": "rule_id, event_key",
         "online_scores": "scored_at, source_kind, trace_ref"}


def _as(principal, tenant):
    return TenantContext(tenant, "admin", principal.actor, principal.user_id,
                         principal.service_admin)


def create(conn, principal, tenant_id, name, admin_email):
    """A new tenant with its first admin, who must have signed in once. Returns the row."""
    with scoped.platform_tx(conn):
        if conn.execute("SELECT 1 FROM tenants WHERE tenant_id = %s", (tenant_id,)).fetchone():
            raise ValueError(f"tenant {tenant_id} exists")
        users = conn.execute("SELECT user_id FROM users WHERE lower(email) = lower(%s) "
                             "LIMIT 2", (admin_email,)).fetchall()
        if len(users) != 1:
            raise LookupError(f"{admin_email} has not signed in yet" if not users
                              else f"two accounts use {admin_email}")
        row = conn.execute("INSERT INTO tenants (tenant_id, name) VALUES (%s, %s) "
                           "RETURNING tenant_id, name, created_at", (tenant_id, name)).fetchone()
        conn.execute("INSERT INTO memberships (tenant_id, user_id, role) VALUES (%s, %s, 'admin')",
                     (tenant_id, users[0]["user_id"]))
        audit.record(conn, _as(principal, tenant_id), "tenant.create", f"tenant:{tenant_id}",
                     {"tenant_id": tenant_id, "name": name, "admin_email": admin_email})
    return row


def listing(conn):
    with scoped.platform_tx(conn):
        return conn.execute(
            "SELECT t.tenant_id, t.name, t.created_at, "
            "(SELECT count(*) FROM memberships m WHERE m.tenant_id = t.tenant_id) AS members, "
            "(SELECT count(*) FROM evaluations e WHERE e.tenant_id = t.tenant_id) AS evaluations, "
            "l.evaluations_per_hour, l.judge_usd_per_day::float8 AS judge_usd_per_day, "
            "COALESCE(l.time_zone, 'UTC') AS time_zone, l.storage_mb, "
            "s.bytes AS storage_bytes, s.measured_at AS storage_measured_at, "
            "COALESCE((SELECT sum(s.cost_usd) FROM judge_spend s WHERE s.tenant_id = t.tenant_id "
            "  AND s.at >= date_trunc('day', now() AT TIME ZONE COALESCE(l.time_zone, 'UTC')) "
            "  AT TIME ZONE COALESCE(l.time_zone, 'UTC')), 0)::float8 AS judge_spent_today_usd "
            "FROM tenants t LEFT JOIN tenant_limits l USING (tenant_id) "
            "LEFT JOIN tenant_storage s USING (tenant_id) "
            "ORDER BY t.tenant_id").fetchall()


def delete(conn, principal, tenant_id):
    """Remove every row of the tenant except its audit chain (PL1.R6, D6). The deletion is
    the chain's last row. Returns {table: rows deleted}, or None if there is no tenant."""
    counts = {}
    with scoped.platform_tx(conn):
        if not conn.execute("SELECT 1 FROM tenants WHERE tenant_id = %s",
                            (tenant_id,)).fetchone():
            return None
        audit.record(conn, _as(principal, tenant_id), "tenant.delete", f"tenant:{tenant_id}",
                     {"tenant_id": tenant_id})
        for table in DELETE_ORDER:
            counts[table] = conn.execute(f"DELETE FROM {table} WHERE tenant_id = %s",
                                         (tenant_id,)).rowcount
    return counts


def set_limits(conn, principal, tenant_id, evaluations_per_hour, judge_usd_per_day=None,
               time_zone="UTC", storage_mb=None):
    """Set all of a tenant's limits (PL1.R5): a null limit is none. Returns them, or None
    if there is no such tenant. Raises ValueError for a time zone Postgres does not know."""
    limits = {"evaluations_per_hour": evaluations_per_hour,
              "judge_usd_per_day": judge_usd_per_day, "time_zone": time_zone,
              "storage_mb": storage_mb}
    with scoped.platform_tx(conn):
        if not conn.execute("SELECT 1 FROM tenants WHERE tenant_id = %s", (tenant_id,)).fetchone():
            return None
        if not conn.execute("SELECT 1 FROM pg_timezone_names WHERE name = %s",
                            (time_zone,)).fetchone():
            raise ValueError(f"unknown time zone {time_zone!r}; use an IANA name such as "
                             "Europe/Berlin")
        conn.execute("INSERT INTO tenant_limits (tenant_id, evaluations_per_hour, "
                     "judge_usd_per_day, time_zone, storage_mb, updated_by) VALUES "
                     "(%s, %s, %s, %s, %s, %s) ON CONFLICT (tenant_id) DO UPDATE SET "
                     "evaluations_per_hour = excluded.evaluations_per_hour, "
                     "judge_usd_per_day = excluded.judge_usd_per_day, "
                     "time_zone = excluded.time_zone, storage_mb = excluded.storage_mb, "
                     "updated_by = excluded.updated_by, updated_at = now()",
                     (tenant_id, evaluations_per_hour, judge_usd_per_day, time_zone,
                      storage_mb, principal.actor))
        audit.record(conn, _as(principal, tenant_id), "tenant.limits", f"tenant:{tenant_id}",
                     limits)
    return {"tenant_id": tenant_id, **limits}


def check_limits(conn, ctx, now=None, default=None):
    """Raise LimitReached if ctx's tenant started its hourly quota of evaluations (PL1.R5).
    Counted from the audit log, so repeats of the same cases count too. A tenant without a
    limit row gets default (EVALS_DEFAULT_EVALUATIONS_PER_HOUR, SR-3); a row whose limit is
    null was lifted on purpose by a service admin."""
    found = scoped.row(conn, ctx, "SELECT evaluations_per_hour FROM tenant_limits "
                       "WHERE tenant_id = %s", (ctx.tenant_id,))
    found = found or {"evaluations_per_hour": default}
    if not found["evaluations_per_hour"]:
        return
    since = ((now or datetime.now(timezone.utc)) - timedelta(hours=1)).strftime(
        "%Y-%m-%dT%H:%M:%S.%fZ")
    used = scoped.row(conn, ctx, "SELECT count(*) AS n FROM audit_events WHERE tenant_id = %s "
                      "AND action = 'evaluation.start' AND at >= %s",
                      (ctx.tenant_id, since))["n"]
    if used >= found["evaluations_per_hour"]:
        raise LimitReached(f"tenant {ctx.tenant_id} may start {found['evaluations_per_hour']} "
                           "evaluations an hour; try again later")


class LimitReached(Exception):
    pass


class StorageFull(Exception):
    pass


def check_storage(conn, ctx):
    """Raise StorageFull if ctx's tenant keeps at least its storage limit (PL1.R5), by the
    last measurement. No limit, or no measurement yet, lets the write through."""
    found = scoped.row(conn, ctx, "SELECT l.storage_mb, s.bytes FROM tenant_limits l "
                       "LEFT JOIN tenant_storage s USING (tenant_id) WHERE l.tenant_id = %s",
                       (ctx.tenant_id,))
    if found and found["storage_mb"] and found["bytes"] is not None \
            and found["bytes"] >= found["storage_mb"] * MIB:
        raise StorageFull(f"tenant {ctx.tenant_id} keeps {found['bytes'] // MIB} MiB, at its "
                          f"limit of {found['storage_mb']} MiB; delete old data or ask a "
                          "service admin to raise the limit")


def measure_storage(conn, force=False):
    """Measure every tenant's stored bytes (PL1.R5): pg_column_size of each row in every
    tenant table, summed. At most once an hour unless force. Returns {tenant: bytes}, or
    None when the last measurement is recent."""
    tables = [t for t in DELETE_ORDER + KEPT_ON_DELETE if t != "tenant_storage"]
    with scoped.platform_tx(conn):
        last = conn.execute("SELECT min(measured_at) AS at FROM tenant_storage").fetchone()["at"]
        now = conn.execute("SELECT now() AS n").fetchone()["n"]
        fresh = conn.execute("SELECT count(*) = (SELECT count(*) FROM tenants) AS all_measured "
                             "FROM tenant_storage").fetchone()["all_measured"]
        if not force and fresh and last is not None and now - last < MEASURE_EVERY:
            return None
        sizes = {r["tenant_id"]: 0 for r in conn.execute("SELECT tenant_id FROM tenants")}
        for table in tables:
            for row in conn.execute(f"SELECT tenant_id, sum(pg_column_size(x.*))::bigint AS b "
                                    f"FROM {table} x GROUP BY tenant_id"):
                if row["tenant_id"] in sizes:
                    sizes[row["tenant_id"]] += row["b"]
        for tenant, size in sizes.items():
            conn.execute("INSERT INTO tenant_storage (tenant_id, bytes) VALUES (%s, %s) "
                         "ON CONFLICT (tenant_id) DO UPDATE SET bytes = excluded.bytes, "
                         "measured_at = now()", (tenant, size))
    return sizes


def export(conn, principal, tenant_id):
    """A .tar.gz of the tenant: one JSON-lines file per table, plus members' users and an
    index. Secrets and credential hashes are left out. The export is audited, and the
    archive includes that audit row. None if there is no tenant."""
    buffer = io.BytesIO()
    with scoped.platform_tx(conn):
        if not conn.execute("SELECT 1 FROM tenants WHERE tenant_id = %s",
                            (tenant_id,)).fetchone():
            return None
        audit.record(conn, _as(principal, tenant_id), "tenant.export", f"tenant:{tenant_id}",
                     {"tenant_id": tenant_id})
        files = {f"{table}.jsonl": conn.execute(
            f"SELECT {columns} FROM {table} WHERE tenant_id = %s ORDER BY "
            f"{ORDER.get(table, '1')}", (tenant_id,)).fetchall()
            for table, columns in EXPORT.items()}
        files["users.jsonl"] = conn.execute(
            "SELECT u.user_id, u.email, u.name, u.created_at FROM users u JOIN memberships m "
            "USING (user_id) WHERE m.tenant_id = %s ORDER BY u.user_id", (tenant_id,)).fetchall()
    index = {"tenant_id": tenant_id, "format": "agent-evals tenant export 1",
             "files": {name: len(rows) for name, rows in files.items()}}
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        for name, rows in [("index.json", None), *files.items()]:
            data = (json.dumps(index, indent=2) if rows is None else "".join(
                json.dumps(r, sort_keys=True, default=str) + "\n" for r in rows)).encode("utf-8")
            info = tarfile.TarInfo(f"{tenant_id}/{name}")
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return buffer.getvalue()


def grant_service_admin(owner_conn, email, granted=True):
    """Operator command, on an owner connection: let a signed-in person create and delete
    tenants. No service role can write users.service_admin."""
    with owner_conn.transaction():
        return owner_conn.execute("UPDATE users SET service_admin = %s WHERE lower(email) = "
                                  "lower(%s)", (granted, email)).rowcount


def rotate_secrets(conn, settings):
    """Operator command: re-encrypt every tenant secret with the first EVALS_SECRET_KEY."""
    from . import vault
    rotated = 0
    with scoped.platform_tx(conn):
        for row in conn.execute("SELECT tenant_id, name, ciphertext FROM tenant_secrets "
                                "FOR UPDATE").fetchall():
            values = vault.decrypt(settings, row["tenant_id"], row["name"], row["ciphertext"])
            conn.execute("UPDATE tenant_secrets SET ciphertext = %s WHERE tenant_id = %s AND "
                         "name = %s", (vault.encrypt(settings, row["tenant_id"], row["name"],
                                                     values), row["tenant_id"], row["name"]))
            rotated += 1
    return rotated


def register(app, auth, conn):
    from fastapi import Depends, Query, Request, Response
    from starlette.exceptions import HTTPException

    from . import schemas
    from .auth.permissions import openapi as action

    def service_admin(request: Request, c=Depends(conn)):
        auth.require("tenants.manage")(request, c)   # 401, 403 and CSRF as for any route
        return auth.principal(request, c)

    @app.get("/api/v1/tenants", response_model=list[schemas.TenantRow],
             **action("tenants.manage"))
    def tenants(c=Depends(conn), _who=Depends(service_admin)):
        return listing(c)

    @app.post("/api/v1/tenants", response_model=schemas.TenantCreated, status_code=201,
              **action("tenants.manage"))
    def create_tenant(body: schemas.TenantRequest, c=Depends(conn),
                      who=Depends(service_admin)):
        try:
            return create(c, who, body.tenant_id, body.name, body.admin_email)
        except ValueError as error:
            raise HTTPException(409, str(error)) from error
        except LookupError as error:
            raise HTTPException(404, str(error)) from error

    @app.delete("/api/v1/tenants/{tenant_id}", response_model=dict[str, int],
                **action("tenants.manage"))
    def delete_tenant(tenant_id: str, confirm: str = Query("", description="the tenant id again"),
                      c=Depends(conn), who=Depends(service_admin)):
        if confirm != tenant_id:
            raise HTTPException(400, f"add ?confirm={tenant_id} to delete it and all its data")
        counts = delete(c, who, tenant_id)
        return counts if counts is not None else _none(tenant_id)

    @app.put("/api/v1/tenants/{tenant_id}/limits", response_model=schemas.TenantLimits,
             **action("tenants.manage"))
    def limits(tenant_id: str, body: schemas.TenantLimitsRequest, c=Depends(conn),
               who=Depends(service_admin)):
        try:
            found = set_limits(c, who, tenant_id, body.evaluations_per_hour,
                               body.judge_usd_per_day, body.time_zone, body.storage_mb)
        except ValueError as error:
            raise HTTPException(400, str(error)) from error
        return found if found is not None else _none(tenant_id)

    @app.get("/api/v1/tenants/{tenant_id}/export", response_class=Response,
             responses={200: {"content": {"application/gzip": {}}}},
             **action("tenant.export"))
    def export_tenant(tenant_id: str, request: Request, c=Depends(conn)):
        """Your own tenant as its admin, or any tenant as a service admin."""
        who = auth.principal(request, c)
        if who is None:
            raise HTTPException(401, "sign in, or send an API key")
        if not who.service_admin:
            ctx = auth.require("tenant.export")(request, c)
            if ctx.tenant_id != tenant_id:
                _none(tenant_id)   # another tenant's id is a 404, never a 403 (PL1.T1)
        archive = export(c, who, tenant_id)
        if archive is None:
            _none(tenant_id)
        return Response(archive, media_type="application/gzip", headers={
            "Content-Disposition": f'attachment; filename="{tenant_id}-export.tar.gz"'})

    def _none(tenant_id):
        raise HTTPException(404, f"no tenant {tenant_id}")
