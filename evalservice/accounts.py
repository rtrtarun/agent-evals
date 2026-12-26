"""Sign-in, the caller, members and API keys (PL2, M2.3).

    GET    /api/v1/auth/login?return_to=/path   public: redirect to the identity provider
    GET    /api/v1/auth/callback                public: finish sign-in, set the session cookie
    POST   /api/v1/auth/logout                  signed in: end the session
    GET    /api/v1/me                           signed in: who, which tenant, which role
    PUT    /api/v1/me/tenant                    signed in (person): switch tenant
    GET/POST/DELETE /api/v1/members             admin
    GET/POST/DELETE /api/v1/api-keys            admin
"""
from dataclasses import replace
from datetime import datetime, timedelta, timezone

from fastapi import Depends, Query, Response
from fastapi.responses import JSONResponse, RedirectResponse
from starlette.exceptions import HTTPException

from . import audit, schemas, scim, scoped
from .auth import api_keys, oidc, permissions, sessions
from .auth.permissions import openapi as action


def register(app, auth, conn):
    settings = app.state.settings

    def provider():
        if auth.oidc is None or not settings.oidc_issuer:
            raise HTTPException(404, "sign-in is off: the service runs in local mode")
        return auth.oidc

    @app.get("/api/v1/auth/login", status_code=302, response_class=RedirectResponse,
             **action(permissions.PUBLIC))
    def login(return_to: str = Query("/", max_length=500), c=Depends(conn)):
        try:
            return RedirectResponse(provider().start(c, return_to), 302)
        except oidc.SignInError as error:
            raise HTTPException(503, str(error)) from error

    @app.get("/api/v1/auth/callback", status_code=302, response_class=RedirectResponse,
             **action(permissions.PUBLIC))
    def callback(code: str = Query("", max_length=2000), state: str = Query("", max_length=200),
                 c=Depends(conn)):
        try:
            who = provider().finish(c, code, state)
        except oidc.SignInError as error:
            return RedirectResponse(f"/signin?error={error.code}", 302)
        user_id = c.execute("SELECT evals_sign_in(%s, %s, %s) AS user_id",
                            (who["subject"], who["email"], who["name"])).fetchone()["user_id"]
        scim.claim(c, user_id, who["email"])   # memberships the identity provider pushed
        token = sessions.create(c, user_id)
        response = RedirectResponse(who["return_to"], 302)
        response.set_cookie(sessions.cookie_name(settings), token, httponly=True,
                            secure=settings.cookie_secure, samesite="lax", path="/",
                            max_age=settings.session_max_seconds)
        return response

    @app.post("/api/v1/auth/logout", status_code=204, **action(permissions.SIGNED_IN))
    def logout(c=Depends(conn), who=Depends(auth.authenticated())):
        if who.via == "session":
            sessions.end(c, who.user_id, who.session)
        response = Response(status_code=204)
        response.delete_cookie(sessions.cookie_name(settings), path="/",
                               secure=settings.cookie_secure, httponly=True, samesite="lax")
        return response

    def me_of(c, who):
        if who.via == "session":
            tenants = sessions.tenants_of(c, who.user_id)
        elif who.via == "local":
            tenants = [{"tenant_id": "local", "name": "Local", "role": "admin"}]
        else:
            tenants = [{"tenant_id": who.tenant_id, "name": who.tenant_id, "role": who.role}]
        allowed = [a for a in permissions.ACTIONS if who.role and permissions.allows(who.role, a)]
        if who.service_admin:
            allowed += list(permissions.SERVICE_ACTIONS)
        return {"auth": settings.auth, "via": who.via, "service_admin": who.service_admin,
                "user": ({"user_id": who.user_id, "email": who.email, "name": who.name}
                         if who.user_id else None),
                "tenant_id": who.tenant_id, "role": who.role, "tenants": tenants,
                "actions": allowed, "csrf_token": who.csrf}

    @app.get("/api/v1/me", response_model=schemas.Me, **action(permissions.SIGNED_IN))
    def me(c=Depends(conn), who=Depends(auth.authenticated())):
        return me_of(c, who)

    @app.put("/api/v1/me/tenant", response_model=schemas.Me, **action(permissions.SIGNED_IN))
    def switch_tenant(body: schemas.SwitchTenant, c=Depends(conn),
                      who=Depends(auth.authenticated())):
        if who.via != "session":
            raise HTTPException(400, f"a {who.via.replace('_', ' ')} credential has one tenant")
        if not sessions.switch(c, who.user_id, who.session, body.tenant_id):
            raise HTTPException(404, f"no tenant {body.tenant_id} for you")
        return me_of(c, replace(who, tenant_id=body.tenant_id,
                                role=_role_in(c, who.user_id, body.tenant_id)))

    # -- members (admin) ----------------------------------------------------------------

    @app.get("/api/v1/members", response_model=list[schemas.Member],
             **action("members.manage"))
    def list_members(c=Depends(conn), ctx=Depends(auth.require("members.manage"))):
        return scoped.rows(c, ctx, _MEMBERS + "ORDER BY u.email, m.user_id", (ctx.tenant_id,))

    @app.post("/api/v1/members", response_model=schemas.Member, status_code=201,
              responses={200: {"model": schemas.Member, "description": "role changed"}},
              **action("members.manage"))
    def add_member(body: schemas.MemberRequest, c=Depends(conn),
                   ctx=Depends(auth.require("members.manage"))):
        users = c.execute("SELECT * FROM evals_user_by_email(%s)", (body.email,)).fetchall()
        if not users:
            raise HTTPException(404, f"{body.email} has not signed in yet; ask them to sign in "
                                     "once, then add them")
        if len(users) > 1:
            raise HTTPException(409, f"two accounts use {body.email}; ask the service admin")
        user_id = users[0]["user_id"]
        with scoped.tx(c, ctx):
            old = c.execute("SELECT role FROM memberships WHERE tenant_id = %s AND user_id = %s "
                            "FOR UPDATE", (ctx.tenant_id, user_id)).fetchone()
            if old and old["role"] == "admin" and body.role != "admin":
                _keep_an_admin(c, ctx, user_id)
            c.execute("INSERT INTO memberships (tenant_id, user_id, role) VALUES (%s, %s, %s) "
                      "ON CONFLICT (tenant_id, user_id) DO UPDATE SET role = excluded.role",
                      (ctx.tenant_id, user_id, body.role))
            audit.record(c, ctx, "member.role" if old else "member.add", f"user:{user_id}",
                         body.model_dump())
            row = c.execute(_MEMBERS + "AND m.user_id = %s", (ctx.tenant_id, user_id)).fetchone()
        return JSONResponse(schemas.Member(**row).model_dump(mode="json"), 200 if old else 201)

    @app.delete("/api/v1/members/{user_id}", status_code=204, **action("members.manage"))
    def remove_member(user_id: str, c=Depends(conn),
                      ctx=Depends(auth.require("members.manage"))):
        with scoped.tx(c, ctx):
            old = c.execute("SELECT role FROM memberships WHERE tenant_id = %s AND user_id = %s "
                            "FOR UPDATE", (ctx.tenant_id, user_id)).fetchone()
            if old is None:
                raise HTTPException(404, f"no member {user_id}")
            if old["role"] == "admin":
                _keep_an_admin(c, ctx, user_id)
            c.execute("DELETE FROM memberships WHERE tenant_id = %s AND user_id = %s",
                      (ctx.tenant_id, user_id))
            audit.record(c, ctx, "member.remove", f"user:{user_id}", {"user_id": user_id})
        return Response(status_code=204)

    # -- API keys (admin) ---------------------------------------------------------------

    @app.get("/api/v1/api-keys", response_model=list[schemas.ApiKey], **action("keys.manage"))
    def list_keys(c=Depends(conn), ctx=Depends(auth.require("keys.manage"))):
        return api_keys.listing(c, ctx)

    @app.post("/api/v1/api-keys", response_model=schemas.ApiKeyCreated, status_code=201,
              **action("keys.manage"))
    def create_key(body: schemas.ApiKeyRequest, c=Depends(conn),
                   ctx=Depends(auth.require("keys.manage"))):
        expires = (datetime.now(timezone.utc) + timedelta(days=body.expires_in_days)
                   if body.expires_in_days else None)
        with scoped.tx(c, ctx):
            key, row = api_keys.create(c, ctx, body.name, body.role, expires)
            audit.record(c, ctx, "api_key.create", f"key:{row['key_id']}", body.model_dump())
        return {**row, "key": key}

    @app.delete("/api/v1/api-keys/{key_id}", status_code=204, **action("keys.manage"))
    def revoke_key(key_id: str, c=Depends(conn), ctx=Depends(auth.require("keys.manage"))):
        with scoped.tx(c, ctx):
            if not api_keys.revoke(c, ctx, key_id):
                raise HTTPException(404, f"no live API key {key_id}")
            audit.record(c, ctx, "api_key.revoke", f"key:{key_id}", {"key_id": key_id})
        return Response(status_code=204)


_MEMBERS = ("SELECT m.user_id, u.email, u.name, m.role, m.created_at, m.last_seen_at "
            "FROM memberships m "
            "JOIN users u USING (user_id) WHERE m.tenant_id = %s ")


def _keep_an_admin(c, ctx, leaving):
    """Refuse to demote or remove the last admin. Locks every admin row of the tenant, so
    two admins demoting each other at once cannot both succeed."""
    admins = c.execute("SELECT user_id FROM memberships WHERE tenant_id = %s AND role = 'admin' "
                       "FOR UPDATE", (ctx.tenant_id,)).fetchall()
    if not [a for a in admins if a["user_id"] != leaving]:
        raise HTTPException(409, "a tenant keeps at least one admin")


def _role_in(c, user_id, tenant_id):
    return next((t["role"] for t in sessions.tenants_of(c, user_id)
                 if t["tenant_id"] == tenant_id), None)
