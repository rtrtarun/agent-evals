"""Browser sessions (PL2.R1, M2.3).

After OIDC sign-in the service sets one cookie that holds a random token; the React app
never sees a token from the identity provider. The database keeps only the token's sha256.

    cookie   __Host-evals_session (evals_session over plain http on a laptop)
             HttpOnly; Secure (https); SameSite=Lax; Path=/
    expiry   8 hours without a request, and 7 days at most (config.Settings)
    CSRF     a second random value per session, returned by GET /me and sent back by the app
             in X-CSRF-Token on every write
"""
import hashlib
import secrets
from datetime import datetime, timedelta, timezone

from .. import scoped

TOUCH_AFTER = timedelta(seconds=60)   # write last_seen at most once a minute


def cookie_name(settings):
    return "__Host-evals_session" if settings.cookie_secure else "evals_session"


def digest(token):
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def create(conn, user_id):
    """A new session for user_id. Returns the token for the cookie. With exactly one
    membership the tenant is chosen; with more, the person picks one (S9)."""
    token, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    with scoped.user_tx(conn, user_id):
        tenants = conn.execute("SELECT tenant_id FROM memberships WHERE user_id = %s "
                               "ORDER BY tenant_id", (user_id,)).fetchall()
        active = tenants[0]["tenant_id"] if len(tenants) == 1 else None
        conn.execute("INSERT INTO sessions (token_sha256, user_id, active_tenant, csrf_token) "
                     "VALUES (%s, %s, %s, %s)", (digest(token), user_id, active, csrf))
        if active:
            seen(conn, user_id, active, datetime.now(timezone.utc))
    return token


def seen(conn, user_id, tenant_id, at):
    """Backlog B10: the member's last_seen_at in that tenant (migration 0030)."""
    conn.execute("SELECT evals_member_seen(%s, %s, %s)", (user_id, tenant_id, at))


def lookup(conn, token, settings, now=None):
    """The live session for a cookie token, with the person's role in the active tenant.
    None if unknown or expired (an expired one is deleted)."""
    if not token or len(token) > 100:
        return None
    hashed = digest(token)
    found = conn.execute("SELECT * FROM evals_session(%s)", (hashed,)).fetchone()
    if found is None:
        return None
    now = now or datetime.now(timezone.utc)
    idle = now - found["last_seen"] > timedelta(seconds=settings.session_idle_seconds)
    old = now - found["created_at"] > timedelta(seconds=settings.session_max_seconds)
    with scoped.user_tx(conn, found["user_id"]):
        if idle or old:
            conn.execute("DELETE FROM sessions WHERE token_sha256 = %s", (hashed,))
            return None
        role = None
        if found["active_tenant"]:
            member = conn.execute("SELECT role FROM memberships WHERE tenant_id = %s AND "
                                  "user_id = %s", (found["active_tenant"], found["user_id"]))
            role = (member.fetchone() or {}).get("role")
        if now - found["last_seen"] > TOUCH_AFTER:
            conn.execute("UPDATE sessions SET last_seen = %s WHERE token_sha256 = %s",
                         (now, hashed))
            if role:
                seen(conn, found["user_id"], found["active_tenant"], now)
    return {**found, "token_sha256": hashed, "role": role,
            "active_tenant": found["active_tenant"] if role else None}


def end(conn, user_id, token_sha256):
    with scoped.user_tx(conn, user_id):
        conn.execute("DELETE FROM sessions WHERE token_sha256 = %s", (token_sha256,))


def switch(conn, user_id, token_sha256, tenant_id):
    """Make tenant_id the session's tenant. False if the person is not a member of it."""
    with scoped.user_tx(conn, user_id):
        member = conn.execute("SELECT 1 FROM memberships WHERE tenant_id = %s AND user_id = %s",
                              (tenant_id, user_id)).fetchone()
        if member is None:
            return False
        conn.execute("UPDATE sessions SET active_tenant = %s WHERE token_sha256 = %s",
                     (tenant_id, token_sha256))
        seen(conn, user_id, tenant_id, datetime.now(timezone.utc))
    return True


def tenants_of(conn, user_id):
    """[{tenant_id, name, role}] for every membership of the person."""
    with scoped.user_tx(conn, user_id):
        return conn.execute(
            "SELECT m.tenant_id, t.name, m.role FROM memberships m JOIN tenants t USING "
            "(tenant_id) WHERE m.user_id = %s ORDER BY m.tenant_id", (user_id,)).fetchall()
