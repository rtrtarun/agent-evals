"""The audit log (PL3, M2.4): one append-only hash chain per tenant.

    record(conn, ctx, action, target, data)   inside the caller's transaction (PL3.R1)
    events(conn, ctx, ...)                    GET /api/v1/audit
    verify(conn, ctx)                         POST /api/v1/audit/verify, audit-verify (PL3.R4)

Each row holds actor, action, target, tenant, time, input_hash and prev_hash (PL3.R2).
hash = sha256 of the canonical JSON of every field, prev_hash included, so changing any
stored row, or removing or reordering one, breaks the chain at that row (PL3.T2). The
chain's head (audit_heads) is locked while a row is added, so concurrent writers line up.
The row is written in the same transaction as the change it records: if the audit insert
fails, the change is rolled back.
"""
import hashlib
import json
from datetime import datetime, timezone

from . import scoped

GENESIS = "0" * 64
FIELDS = ("tenant_id", "seq", "at", "actor", "action", "target", "input_hash", "prev_hash")
SECRET_FIELDS = {"key", "secret", "secret_key", "private_key", "password", "token"}


def _canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                      default=str)


def _masked(value):
    """The input with secret values replaced, so input_hash cannot be used to guess them."""
    if isinstance(value, dict):
        return {k: "[secret]" if k in SECRET_FIELDS else _masked(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_masked(v) for v in value]
    return value


def input_hash(data):
    return hashlib.sha256(_canonical(_masked(data)).encode("utf-8")).hexdigest()


def row_hash(row):
    return hashlib.sha256(_canonical({k: row[k] for k in FIELDS}).encode("utf-8")).hexdigest()


def _now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def record(conn, ctx, action, target, data=None):
    """Append one event to ctx's tenant chain. Call it inside scoped.tx(conn, ctx), in the
    same transaction as the change. Returns the row."""
    with scoped.tx(conn, ctx):   # a savepoint of the caller's transaction
        tenant = ctx.tenant_id
        conn.execute("INSERT INTO audit_heads (tenant_id, seq, hash) VALUES (%s, 0, %s) "
                     "ON CONFLICT DO NOTHING", (tenant, GENESIS))
        head = conn.execute("SELECT seq, hash FROM audit_heads WHERE tenant_id = %s FOR UPDATE",
                            (tenant,)).fetchone()
        row = {"tenant_id": tenant, "seq": head["seq"] + 1, "at": _now(), "actor": ctx.actor,
               "action": action, "target": target, "input_hash": input_hash(data or {}),
               "prev_hash": head["hash"]}
        row["hash"] = row_hash(row)
        conn.execute("INSERT INTO audit_events (tenant_id, seq, at, actor, action, target, "
                     "input_hash, prev_hash, hash) VALUES (%(tenant_id)s, %(seq)s, %(at)s, "
                     "%(actor)s, %(action)s, %(target)s, %(input_hash)s, %(prev_hash)s, "
                     "%(hash)s)", row)
        conn.execute("UPDATE audit_heads SET seq = %s, hash = %s WHERE tenant_id = %s",
                     (row["seq"], row["hash"], tenant))
    return row


def events(conn, ctx, actor=None, action=None, since=None, until=None, before=None, limit=200):
    """Newest first. since and until compare the ISO time text, so '2026-12' works too."""
    where, params = ["tenant_id = %s"], [ctx.tenant_id]
    for clause, value in (("actor = %s", actor), ("action = %s", action), ("at >= %s", since),
                          ("at < %s", until), ("seq < %s", before)):
        if value is not None:
            where.append(clause)
            params.append(value)
    return scoped.rows(conn, ctx, "SELECT tenant_id, seq, at, actor, action, target, "
                       f"input_hash, prev_hash, hash FROM audit_events WHERE {' AND '.join(where)} "
                       "ORDER BY seq DESC LIMIT %s", [*params, limit])


def verify(conn, ctx):
    """Walk ctx's chain from its first row. Returns {valid, checked, first_seq, head_seq,
    broken: {seq, reason} or None}. Rows removed by D6 retention leave the chain starting
    above seq 1; that is reported in first_seq, not as a break."""
    report = {"valid": True, "checked": 0, "first_seq": None, "head_seq": 0, "broken": None}
    previous = None
    with scoped.tx(conn, ctx):
        head = conn.execute("SELECT seq, hash FROM audit_heads WHERE tenant_id = %s",
                            (ctx.tenant_id,)).fetchone()
        cursor = conn.execute(f"SELECT {', '.join(FIELDS)}, hash FROM audit_events "
                              "WHERE tenant_id = %s ORDER BY seq", (ctx.tenant_id,))
        for row in cursor:
            problem = _problem(row, previous)
            report["checked"] += 1
            if report["first_seq"] is None:
                report["first_seq"] = row["seq"]
            if problem:
                return {**report, "valid": False, "broken": {"seq": row["seq"], "reason": problem}}
            previous = row
    report["head_seq"] = head["seq"] if head else 0
    last = previous["seq"] if previous else 0
    if head and (head["seq"] != last or (previous and head["hash"] != previous["hash"])):
        report.update(valid=False, broken={"seq": last + 1, "reason":
                      f"the chain ends at {last} but its head says {head['seq']}: "
                      "rows were removed from the end"})
    return report


def _problem(row, previous):
    if previous is None:
        if row["seq"] == 1 and row["prev_hash"] != GENESIS:
            return "the first row does not start the chain"
    elif row["seq"] != previous["seq"] + 1:
        return f"rows {previous['seq'] + 1} to {row['seq'] - 1} are missing"
    elif row["prev_hash"] != previous["hash"]:
        return f"prev_hash does not match row {previous['seq']}"
    if row_hash(row) != row["hash"]:
        return "the row was changed after it was written"
    return None



def register(app, auth, conn):
    """GET /api/v1/audit and POST /api/v1/audit/verify (maintainer, PL3.T3)."""
    from typing import Optional

    from fastapi import Depends, Query

    from . import schemas
    from .auth.permissions import openapi as action

    @app.get("/api/v1/audit", response_model=list[schemas.AuditEvent], **action("audit.read"))
    def audit_events(actor: Optional[str] = None, action_: Optional[str] = Query(None, alias="action"),
                     from_: Optional[str] = Query(None, alias="from", description="ISO time"),
                     to: Optional[str] = Query(None, description="ISO time, exclusive"),
                     before: Optional[int] = Query(None, description="seq, for the next page"),
                     limit: int = Query(200, ge=1, le=1000), c=Depends(conn),
                     ctx=Depends(auth.require("audit.read"))):
        return events(c, ctx, actor, action_, from_, to, before, limit)

    @app.post("/api/v1/audit/verify", response_model=schemas.AuditVerification,
              **action("audit.read"))
    def audit_verify(c=Depends(conn), ctx=Depends(auth.require("audit.read"))):
        """Walk this tenant's chain and report the first broken row. Reads only."""
        return verify(c, ctx)
