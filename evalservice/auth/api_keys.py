"""API keys for CI and scripts (PL2.R2, M2.3).

    evk_<key_id>_<secret>     key_id: 12 hex characters, public; secret: 32 random bytes

The key is shown once, when it is created. The database keeps key_id and the sha256 of
the whole key. A request is looked up by key_id and the hash compared in constant time.
Each key belongs to one tenant with one role, and may expire. A revoked key is refused on
the next request: every request reads the key row, with no cache (PL2.T2).
"""
import hashlib
import hmac
import re
import secrets
from datetime import datetime, timezone

from .. import scoped

_SHAPE = re.compile(r"^evk_([0-9a-f]{12})_([A-Za-z0-9_-]{43})$")


def _hash(key):
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


def lookup(conn, key, now=None):
    """The key row for a presented key, or None if malformed, unknown, revoked or expired."""
    match = _SHAPE.match(key or "")
    if not match:
        return None
    found = conn.execute("SELECT * FROM evals_api_key(%s)", (match[1],)).fetchone()
    if found is None or not hmac.compare_digest(found["key_sha256"], _hash(key)):
        return None
    now = now or datetime.now(timezone.utc)
    if found["revoked_at"] is not None or (found["expires_at"] and found["expires_at"] <= now):
        return None
    return found


def create(conn, ctx, name, role, expires_at=None):
    """A new key in ctx's tenant. Returns (the key, its row); the key is never stored."""
    key_id = secrets.token_hex(6)
    key = f"evk_{key_id}_{secrets.token_urlsafe(32)}"
    with scoped.tx(conn, ctx):
        row = conn.execute(
            "INSERT INTO api_keys (key_id, tenant_id, name, role, key_sha256, created_by, "
            "expires_at) VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING key_id, name, role, "
            "created_by, created_at, expires_at, revoked_at",
            (key_id, ctx.tenant_id, name, role, _hash(key), ctx.actor, expires_at)).fetchone()
    return key, row


def listing(conn, ctx):
    with scoped.tx(conn, ctx):
        return conn.execute("SELECT key_id, name, role, created_by, created_at, expires_at, "
                            "revoked_at FROM api_keys WHERE tenant_id = %s "
                            "ORDER BY created_at, key_id", (ctx.tenant_id,)).fetchall()


def revoke(conn, ctx, key_id):
    """Revoke a key of ctx's tenant. False if there is no such live key."""
    with scoped.tx(conn, ctx):
        cursor = conn.execute("UPDATE api_keys SET revoked_at = now() WHERE tenant_id = %s "
                              "AND key_id = %s AND revoked_at IS NULL", (ctx.tenant_id, key_id))
        return cursor.rowcount == 1
