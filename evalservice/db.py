"""Postgres access: migrations, and connections that work as the restricted role.

    migrate(url)               # apply new files in migrations/, in order, under a lock
    with connect(url) as conn: # autocommit, SET ROLE evals_app: SELECT and INSERT only
        ...
"""
import hashlib
import os
from pathlib import Path

import psycopg
from psycopg.rows import dict_row

MIGRATIONS = Path(__file__).with_name("migrations")
APP_ROLE = "evals_app"
LOCK_KEY = 0x65766C73  # "evls": one migrator at a time across processes


class MigrationError(Exception):
    """An applied migration file was changed, or the migrations cannot run."""


def database_url(url=None):
    url = url or os.environ.get("EVALS_DATABASE_URL")
    if not url:
        raise MigrationError("set EVALS_DATABASE_URL, for example "
                             "postgresql://evals:PASSWORD@127.0.0.1:5433/evals")
    return url


def _files():
    for path in sorted(MIGRATIONS.glob("*.sql")):
        sql = path.read_bytes().replace(b"\r\n", b"\n")
        yield path.stem, hashlib.sha256(sql).hexdigest(), sql.decode("utf-8")


def migrate(url=None, until=None):
    """Apply every migration not yet applied, in one transaction. Returns their names.
    With until (a file stem such as "0002_app_role"), stop after that file: tests use it to
    build an older database and upgrade it.

    Applied files are recorded with their sha256; a file changed after it was applied is
    refused, because the databases that already ran it would silently differ."""
    with psycopg.connect(database_url(url)) as conn, conn.transaction():
        conn.execute("SELECT pg_advisory_xact_lock(%s)", (LOCK_KEY,))
        conn.execute("CREATE TABLE IF NOT EXISTS schema_migrations ("
                     "name text PRIMARY KEY, sha256 text NOT NULL, "
                     "applied_at timestamptz NOT NULL DEFAULT now())")
        applied = dict(conn.execute("SELECT name, sha256 FROM schema_migrations").fetchall())
        done = []
        for name, digest, sql in _files():
            if until is not None and name > until:
                break
            if name in applied:
                if applied[name] != digest:
                    raise MigrationError(f"migration {name} changed after it was applied; "
                                         "add a new migration instead")
                continue
            conn.execute(sql)
            conn.execute("INSERT INTO schema_migrations (name, sha256) VALUES (%s, %s)",
                         (name, digest))
            done.append(name)
        return done


def owns_schema(url=None):
    """Whether this login owns the schema (migrations, operator commands), rather than being
    the service login evals_service (SR-1). True on an empty database."""
    with psycopg.connect(database_url(url)) as conn:
        found = conn.execute("SELECT pg_get_userbyid(relowner) = current_user FROM pg_class "
                             "WHERE relname = 'schema_migrations' AND relkind = 'r'").fetchone()
        return found is None or found[0]


def check_current(url=None):
    """For a service that cannot migrate: refuse to start on a schema with pending files."""
    with connect(url) as conn:
        applied = {r["name"] for r in conn.execute("SELECT name FROM schema_migrations")}
    pending = [name for name, _, _ in _files() if name not in applied]
    if pending:
        raise MigrationError(f"migrations {', '.join(pending)} are not applied; run "
                             "python -m evalservice migrate as the database owner")


def start(url=None):
    """What the service does on start: migrate as the owner, or check as evals_service."""
    if owns_schema(url):
        return migrate(url)
    check_current(url)
    return []


def set_service_password(owner_url, password):
    """Operator command (SR-1): let evals_service log in with this password."""
    from psycopg import sql
    if len(password) < 16:
        raise MigrationError("EVALS_SERVICE_PASSWORD must be at least 16 characters")
    with psycopg.connect(database_url(owner_url), autocommit=True) as conn:
        conn.execute(sql.SQL("ALTER ROLE evals_service LOGIN PASSWORD {}").format(
            sql.Literal(password)))


def connect(url=None):
    """A connection working as evals_app: it can read and insert, never update or delete."""
    conn = psycopg.connect(database_url(url), autocommit=True, row_factory=dict_row)
    try:
        conn.execute(f"SET ROLE {APP_ROLE}")
    except psycopg.Error:
        conn.close()
        raise
    return conn
