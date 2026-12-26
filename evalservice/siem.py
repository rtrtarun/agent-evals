"""Backlog B8.1: stream the audit log to an external log store (PL3.R5).

When the operator sets EVALS_SIEM_URL, the worker's tick sends every tenant's new audit rows,
in chain order, to that URL. Each row goes as one JSON object per line, in the event format
of Splunk's HTTP Event Collector, which Vector, Fluent Bit and Logstash HTTP inputs also read:

    {"time": 1766740800.123456, "source": "agent-evals", "sourcetype": "agent-evals:audit",
     "event": {"tenant_id": ..., "seq": ..., "at": ..., "actor": ..., "action": ...,
               "target": ..., "input_hash": ..., "prev_hash": ..., "hash": ...}}

A row holds no input, only its hash (PL3.R2), so nothing secret leaves. The SIEM holds a copy
of each chain that the database owner cannot rewrite (03-audit-log.md, limits).

Delivery is at least once. siem_cursors keeps the last row each tenant's SIEM accepted; it
moves only after a 2xx, so a failed post is sent again on the next tick. Rows in a chain
commit in seq order (the head is locked while one is added), so a cursor never skips a row.
The cursor outlives a tenant delete, like the chain, so its last rows are still sent.
"""
import json
import logging
from datetime import datetime

from . import audit, scoped
from .scoped import TenantContext

BATCH = 500      # rows in one post
LOG = logging.getLogger("evalservice.siem")


class SiemError(Exception):
    pass


def line(row):
    """One audit row as an HEC event."""
    event = {f: row[f] for f in audit.FIELDS + ("hash",)}
    at = datetime.fromisoformat(row["at"].replace("Z", "+00:00"))
    return json.dumps({"time": round(at.timestamp(), 6), "source": "agent-evals",
                       "sourcetype": "agent-evals:audit", "event": event},
                      sort_keys=True, separators=(",", ":"))


def _client():
    import httpx
    return httpx.Client(timeout=10.0, follow_redirects=False)


def post(http, settings, lines):
    """Send the lines; raise SiemError naming the status, never the reply."""
    import httpx
    headers = {"Content-Type": "application/json"}
    if settings.siem_authorization:
        headers["Authorization"] = settings.siem_authorization
    try:
        answer = http.post(settings.siem_url, content="\n".join(lines).encode("utf-8"),
                           headers=headers)
    except httpx.HTTPError as error:
        raise SiemError(f"could not reach the SIEM ({type(error).__name__})") from error
    if not 200 <= answer.status_code < 300:
        raise SiemError(f"the SIEM answered {answer.status_code}")


def forward(conn, ctx, settings, http):
    """Send the tenant's rows after its cursor, up to BATCH. Returns how many were sent."""
    with scoped.tx(conn, ctx):
        found = conn.execute("SELECT seq FROM siem_cursors WHERE tenant_id = %s",
                             (ctx.tenant_id,)).fetchone()
        after = found["seq"] if found else 0
        rows = conn.execute(f"SELECT {', '.join(audit.FIELDS)}, hash FROM audit_events "
                            "WHERE tenant_id = %s AND seq > %s ORDER BY seq LIMIT %s",
                            (ctx.tenant_id, after, BATCH)).fetchall()
    if not rows:
        return 0
    post(http, settings, [line(r) for r in rows])   # outside a transaction: it can be slow
    with scoped.tx(conn, ctx):
        conn.execute("INSERT INTO siem_cursors (tenant_id, seq) VALUES (%s, %s) "
                     "ON CONFLICT (tenant_id) DO UPDATE SET seq = GREATEST(siem_cursors.seq, "
                     "excluded.seq), updated_at = now()", (ctx.tenant_id, rows[-1]["seq"]))
    return len(rows)


def forward_all(conn, settings, http=None):
    """One pass over every audit chain, when a SIEM is set. A tenant whose post fails is
    logged by error and sent again next time; the others go on. Returns rows sent."""
    if not settings.siem_url:
        return 0
    with conn.transaction():
        tenants = [r["t"] for r in conn.execute("SELECT evals_audit_tenants() AS t").fetchall()]
    client = http or _client()
    sent = 0
    try:
        for tenant in tenants:
            try:
                sent += forward(conn, TenantContext(tenant, "admin", "siem"), settings, client)
            except SiemError as error:
                LOG.warning(json.dumps({"event": "siem.failed", "tenant": tenant,
                                        "error": str(error)}))
    finally:
        if http is None:
            client.close()
    return sent
