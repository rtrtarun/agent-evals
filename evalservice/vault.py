"""Tenant secrets: Langfuse and GitHub App credentials, encrypted (PL1.R3, M2.2).

    EVALS_SECRET_KEY = key1[,key2,...]    Fernet keys; the first encrypts, all decrypt

Each value is a Fernet token (AES-128-CBC with HMAC-SHA256) of the JSON
{"tenant", "name", "values"}. Decrypting checks that tenant and name match the row, so a
ciphertext copied into another tenant's row is refused. The key lives outside the database
(the VM's secret store, D5); without it, the secret routes answer 503.

Only summary fields (a host, an app id) are stored in clear, for the settings screen.
read() decrypts, and only the code that calls the other service uses it (github_app.py).

    GET    /api/v1/integrations             admin: what is configured, never the secrets
    PUT    /api/v1/integrations/{name}      admin: set (replaces)
    DELETE /api/v1/integrations/{name}      admin: remove
"""
import json

from . import audit, scoped

KINDS = {
    "langfuse": {"summary": ("host", "public_key"), "secret": ("secret_key",)},
    "github": {"summary": ("app_id", "installation_id", "repository", "base_branch",
                           "cases_path"),
               "secret": ("private_key", "webhook_secret")},
    "model": {"summary": ("provider", "model"), "secret": ("api_key", "base_url")},
}


class SecretsOff(Exception):
    """EVALS_SECRET_KEY is not set or not a Fernet key."""


class SecretUnreadable(Exception):
    """The stored token does not decrypt with any key, or belongs to another row."""


def _fernet(settings):
    from cryptography.fernet import Fernet, MultiFernet
    keys = [k.strip() for k in (settings.secret_key or "").split(",") if k.strip()]
    if not keys:
        raise SecretsOff("secrets are off: set EVALS_SECRET_KEY to a Fernet key")
    try:
        return MultiFernet([Fernet(k) for k in keys])
    except ValueError as error:
        raise SecretsOff(f"EVALS_SECRET_KEY is not a Fernet key: {error}") from error


def encrypt(settings, tenant, name, values):
    plain = json.dumps({"tenant": tenant, "name": name, "values": values}, sort_keys=True)
    return _fernet(settings).encrypt(plain.encode("utf-8")).decode("ascii")


def decrypt(settings, tenant, name, token):
    from cryptography.fernet import InvalidToken
    try:
        sealed = json.loads(_fernet(settings).decrypt(token.encode("ascii")))
    except InvalidToken as error:
        raise SecretUnreadable(f"the {name} secret of {tenant} does not decrypt") from error
    if (sealed.get("tenant"), sealed.get("name")) != (tenant, name):
        raise SecretUnreadable(f"the {name} secret stored for {tenant} belongs elsewhere")
    return sealed["values"]


def put(conn, ctx, settings, name, values):
    """Store (or replace) one integration for ctx's tenant, with an audit row."""
    kind = KINDS[name]
    summary = {k: values.get(k) for k in kind["summary"]}
    token = encrypt(settings, ctx.tenant_id, name, values)
    with scoped.tx(conn, ctx):
        conn.execute("INSERT INTO tenant_secrets (tenant_id, name, summary, ciphertext, "
                     "updated_by) VALUES (%s, %s, %s, %s, %s) ON CONFLICT (tenant_id, name) "
                     "DO UPDATE SET summary = excluded.summary, ciphertext = excluded.ciphertext, "
                     "updated_by = excluded.updated_by, updated_at = now()",
                     (ctx.tenant_id, name, json.dumps(summary), token, ctx.actor))
        audit.record(conn, ctx, "integration.set", f"integration:{name}", values)
    return summary


def listing(conn, ctx):
    return scoped.rows(conn, ctx, "SELECT name, summary, updated_by, updated_at FROM "
                       "tenant_secrets WHERE tenant_id = %s ORDER BY name", (ctx.tenant_id,))


def remove(conn, ctx, name):
    with scoped.tx(conn, ctx):
        gone = conn.execute("DELETE FROM tenant_secrets WHERE tenant_id = %s AND name = %s",
                            (ctx.tenant_id, name)).rowcount
        if gone:
            audit.record(conn, ctx, "integration.remove", f"integration:{name}", {"name": name})
    return bool(gone)


def read(conn, ctx, settings, name):
    """The decrypted values of one integration, or None if it is not set."""
    found = scoped.row(conn, ctx, "SELECT ciphertext FROM tenant_secrets WHERE tenant_id = %s "
                       "AND name = %s", (ctx.tenant_id, name))
    return None if found is None else decrypt(settings, ctx.tenant_id, name, found["ciphertext"])


def register(app, auth, conn):
    from fastapi import Depends, Response
    from starlette.exceptions import HTTPException

    from . import schemas
    from .auth.permissions import openapi as action

    settings = app.state.settings

    @app.get("/api/v1/integrations", response_model=list[schemas.Integration],
             **action("integrations.manage"))
    def integrations(c=Depends(conn), ctx=Depends(auth.require("integrations.manage"))):
        return listing(c, ctx)

    @app.put("/api/v1/integrations/langfuse", response_model=schemas.Integration,
             **action("integrations.manage"))
    def set_langfuse(body: schemas.LangfuseSecret, c=Depends(conn),
                     ctx=Depends(auth.require("integrations.manage"))):
        return _set(c, ctx, "langfuse", body.model_dump())

    @app.put("/api/v1/integrations/github", response_model=schemas.Integration,
             **action("integrations.manage"))
    def set_github(body: schemas.GithubSecret, c=Depends(conn),
                   ctx=Depends(auth.require("integrations.manage"))):
        return _set(c, ctx, "github", body.model_dump())

    @app.put("/api/v1/integrations/model", response_model=schemas.Integration,
             **action("integrations.manage"))
    def set_model(body: schemas.ModelSecret, c=Depends(conn),
                  ctx=Depends(auth.require("integrations.manage"))):
        """The model that writes synthetic drafts (PL17). The key is stored encrypted."""
        return _set(c, ctx, "model", body.model_dump())

    @app.delete("/api/v1/integrations/{name}", status_code=204,
                **action("integrations.manage"))
    def remove_integration(name: schemas.IntegrationName, c=Depends(conn),
                           ctx=Depends(auth.require("integrations.manage"))):
        if not remove(c, ctx, name):
            raise HTTPException(404, f"no {name} integration")
        return Response(status_code=204)

    def _set(c, ctx, name, values):
        try:
            put(c, ctx, settings, name, values)
        except SecretsOff as error:
            raise HTTPException(503, str(error)) from error
        return next(i for i in listing(c, ctx) if i["name"] == name)
