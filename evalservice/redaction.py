"""M3.1 each tenant's redaction settings (PL19.R4, R5, R8).

    GET /api/v1/redaction    the settings, or the defaults
    PUT /api/v1/redaction    replace them (admin; audited as redaction.set)

The settings shape what the import worker (M3.2) passes to traces.redact.redact_draft.
Turning on patterns_only turns the model pass off; it is an admin action in the audit log.
"""
import json

from . import audit, scoped
from .traces.redact import Rules

DEFAULTS = {"patterns_only": False, "allow_terms": [], "patterns": [],
            "updated_by": None, "updated_at": None}


def get(conn, ctx):
    found = scoped.row(conn, ctx, "SELECT patterns_only, allow_terms, patterns, updated_by, "
                       "updated_at FROM tenant_redaction WHERE tenant_id = %s", (ctx.tenant_id,))
    return dict(found) if found else dict(DEFAULTS)


def rules(conn, ctx):
    """The tenant's settings as redact.Rules."""
    return Rules.from_settings(get(conn, ctx))


def put(conn, ctx, settings):
    with scoped.tx(conn, ctx):
        conn.execute(
            "INSERT INTO tenant_redaction (tenant_id, patterns_only, allow_terms, patterns, "
            "updated_by) VALUES (%s, %s, %s, %s, %s) ON CONFLICT (tenant_id) DO UPDATE SET "
            "patterns_only = excluded.patterns_only, allow_terms = excluded.allow_terms, "
            "patterns = excluded.patterns, updated_by = excluded.updated_by, updated_at = now()",
            (ctx.tenant_id, settings["patterns_only"], json.dumps(settings["allow_terms"]),
             json.dumps(settings["patterns"]), ctx.actor))
        audit.record(conn, ctx, "redaction.set", f"tenant:{ctx.tenant_id}", settings)
    return get(conn, ctx)


def register(app, auth, conn):
    from fastapi import Depends

    from . import schemas
    from .auth.permissions import openapi as action

    @app.get("/api/v1/redaction", response_model=schemas.RedactionSettings,
             **action("redaction.manage"))
    def redaction(c=Depends(conn), ctx=Depends(auth.require("redaction.manage"))):
        return get(c, ctx)

    @app.put("/api/v1/redaction", response_model=schemas.RedactionSettings,
             **action("redaction.manage"))
    def set_redaction(body: schemas.RedactionSettingsRequest, c=Depends(conn),
                      ctx=Depends(auth.require("redaction.manage"))):
        return put(c, ctx, body.model_dump())
