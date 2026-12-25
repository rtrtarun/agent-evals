"""Tenant scoping in one place (PL1.R1, M2.1).

Every query of the service runs inside tx(conn, ctx). It opens a transaction and sets
app.tenant_id and app.user_id for that transaction only, which the row-level security
policies of migration 0003 compare against. The store functions add tenant_id = %s to
their SQL as well, so a missing filter in one layer is still caught by the other.

The context comes from the credential (auth.py), never from a body or a URL (PL1.R2).
"""
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Optional

ROLES = ("viewer", "author", "maintainer", "admin")


@dataclass(frozen=True)
class TenantContext:
    """Who is acting, and in which tenant. actor is what the audit log records:
    "user:<id>", "key:<id>", "local" or "cli"."""
    tenant_id: str
    role: str
    actor: str
    user_id: Optional[str] = None
    service_admin: bool = False


def cli(tenant_id):
    """The context of a local operator command (ingest, audit-verify)."""
    return TenantContext(tenant_id, "admin", "cli")


@contextmanager
def tx(conn, ctx):
    """A transaction bound to ctx's tenant. Nested calls become savepoints of the outer one."""
    with conn.transaction():
        conn.execute("SELECT set_config('app.tenant_id', %s, true), "
                     "set_config('app.user_id', %s, true)", (ctx.tenant_id, ctx.user_id or ""))
        yield conn


@contextmanager
def user_tx(conn, user_id):
    """A transaction with a user but no tenant: the user's own memberships and sessions."""
    with conn.transaction():
        conn.execute("SELECT set_config('app.tenant_id', '', true), "
                     "set_config('app.user_id', %s, true)", (user_id,))
        yield conn


@contextmanager
def platform_tx(conn):
    """Every tenant's rows, as evals_platform. Only tenants.py may use it (a test checks)."""
    with conn.transaction():
        conn.execute("SET LOCAL ROLE evals_platform")
        yield conn


def rows(conn, ctx, sql, params=()):
    with tx(conn, ctx):
        return conn.execute(sql, params).fetchall()


def row(conn, ctx, sql, params=()):
    with tx(conn, ctx):
        return conn.execute(sql, params).fetchone()
