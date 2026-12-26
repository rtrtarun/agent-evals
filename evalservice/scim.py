"""Backlog B8.3: SCIM 2.0 provisioning of members (PL2.R5, RFC 7643 and 7644).

    GET    /api/v1/scim/v2/ServiceProviderConfig
    GET    /api/v1/scim/v2/ResourceTypes
    GET    /api/v1/scim/v2/Schemas
    GET    /api/v1/scim/v2/Users?filter=userName eq "a@b.c"&startIndex=1&count=100
    POST   /api/v1/scim/v2/Users
    GET    /api/v1/scim/v2/Users/{scim_id}
    PUT    /api/v1/scim/v2/Users/{scim_id}
    PATCH  /api/v1/scim/v2/Users/{scim_id}
    DELETE /api/v1/scim/v2/Users/{scim_id}

The identity provider calls these with an admin API key of one tenant (members.manage), so
one SCIM app in the provider serves one tenant. A pushed user gets a membership with a role
while active; deactivating or deleting the user removes it. The role is the user's first
(or primary) `roles` value, one of viewer, author, maintainer and admin; viewer if none.

Users are still created only by signing in (PL2.R1). A pushed user who has signed in before
is bound at once, by email. Otherwise the row waits and evals_scim_claim binds it at their
first sign-in. The email is the primary `emails` value, else userName.

Each write is one transaction with one audit row: scim.user_create, scim.user_replace,
scim.user_patch, scim.user_delete, and scim.claim at sign-in. The last-admin rule holds:
a change that would leave the tenant without an admin is refused with 409. Attributes this
service does not keep (name parts, phone numbers, title) are accepted and dropped. Groups
are not offered: roles come from the `roles` attribute.
"""
import re
import uuid

from fastapi import Body, Depends, Query, Response
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

from . import accounts, audit, scoped
from .auth.permissions import ROLES
from .auth.permissions import openapi as action

BASE = "/api/v1/scim/v2"
MEDIA = "application/scim+json"
USER = "urn:ietf:params:scim:schemas:core:2.0:User"
LIST = "urn:ietf:params:scim:api:messages:2.0:ListResponse"
ERROR = "urn:ietf:params:scim:api:messages:2.0:Error"
PATCH = "urn:ietf:params:scim:api:messages:2.0:PatchOp"
DEFAULT_ROLE = "viewer"
MAX_COUNT = 200
_FILTER = re.compile(r'^\s*(userName|externalId)\s+eq\s+"((?:[^"\\]|\\.)*)"\s*$', re.I)
_COLUMNS = "scim_id, user_name, email, external_id, display_name, role, active, user_id, " \
           "created_at, updated_at"


class ScimError(Exception):
    def __init__(self, status, detail, scim_type=None):
        super().__init__(detail)
        self.status, self.detail, self.scim_type = status, detail, scim_type


def error_response(status, detail, scim_type=None):
    body = {"schemas": [ERROR], "status": str(status), "detail": detail}
    if scim_type:
        body["scimType"] = scim_type
    return JSONResponse(body, status, media_type=MEDIA)


def scim_json(body, status=200, headers=None):
    return JSONResponse(body, status, headers=headers, media_type=MEDIA)


# -- the resource ------------------------------------------------------------------------

def resource(row):
    found = {"schemas": [USER], "id": row["scim_id"], "userName": row["user_name"],
             "active": row["active"], "emails": [{"value": row["email"], "primary": True}],
             "roles": [{"value": row["role"], "primary": True}],
             "meta": {"resourceType": "User", "created": row["created_at"].isoformat(),
                      "lastModified": row["updated_at"].isoformat(),
                      "location": f"{BASE}/Users/{row['scim_id']}"}}
    if row["external_id"] is not None:
        found["externalId"] = row["external_id"]
    if row["display_name"] is not None:
        found["displayName"] = row["display_name"]
    return found


def _text(value, field, limit, empty=False):
    if value is None and empty:
        return None
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > limit:
        raise ScimError(400, f"{field} must be text of 1 to {limit} characters", "invalidValue")
    return value.strip()


def _bool(value):
    if isinstance(value, bool):
        return value
    if isinstance(value, str) and value.lower() in ("true", "false"):
        return value.lower() == "true"   # some providers send "False"
    raise ScimError(400, "active must be true or false", "invalidValue")


def _pick(value, field):
    """The primary (else first) value of a multi-valued attribute: a list of {value} or of
    text, one such item, or bare text."""
    if isinstance(value, list):
        if not value:
            return None
        value = next((v for v in value if isinstance(v, dict) and v.get("primary") in
                      (True, "true", "True")), value[0])
    if isinstance(value, dict):
        value = value.get("value")
    return None if value is None else _text(value, field, 320)


def _role(value):
    role = _pick(value, "roles")
    role = role.lower() if role else DEFAULT_ROLE
    if role not in ROLES:
        raise ScimError(400, f"roles must be one of {', '.join(ROLES)}", "invalidValue")
    return role


def _email(value):
    email = _pick(value, "emails")
    if email is not None and not re.fullmatch(r"[^@\s]+@[^@\s]+", email):
        raise ScimError(400, "emails must be email addresses", "invalidValue")
    return email


def from_body(body):
    """The stored fields of a full User (POST and PUT)."""
    if USER not in (body.get("schemas") or [USER]):
        raise ScimError(400, f"schemas must include {USER}", "invalidSyntax")
    user_name = _text(body.get("userName"), "userName", 320)
    email = _email(body.get("emails")) if body.get("emails") else None
    if email is None:
        email = _email(user_name)
    name = body.get("name") if isinstance(body.get("name"), dict) else {}
    return {"user_name": user_name, "email": email,
            "external_id": _text(body.get("externalId"), "externalId", 200, empty=True),
            "display_name": _text(body.get("displayName") or name.get("formatted"),
                                  "displayName", 200, empty=True),
            "role": _role(body.get("roles")), "active": _bool(body.get("active", True))}


def patched(row, body):
    """row with a PatchOp's operations applied (RFC 7644 3.5.2), as providers send them:
    with a path, or a replace with no path and an object of attributes."""
    if PATCH not in (body.get("schemas") or [PATCH]):
        raise ScimError(400, f"schemas must include {PATCH}", "invalidSyntax")
    operations = body.get("Operations")
    if not isinstance(operations, list) or not operations:
        raise ScimError(400, "Operations must be a list of operations", "invalidSyntax")
    fields = {k: row[k] for k in ("user_name", "email", "external_id", "display_name", "role",
                                  "active")}
    for operation in operations:
        op = str(operation.get("op", "")).lower() if isinstance(operation, dict) else ""
        if op not in ("add", "replace", "remove"):
            raise ScimError(400, "op must be add, replace or remove", "invalidSyntax")
        path, value = operation.get("path"), operation.get("value")
        if path is None:
            if op == "remove" or not isinstance(value, dict):
                raise ScimError(400, "an operation without a path needs an object value",
                                "noTarget")
            for name, item in value.items():
                _set(fields, name, item)
        elif op == "remove":
            _remove(fields, str(path))
        else:
            _set(fields, str(path), value)
    return fields


def _set(fields, path, value):
    name = path.split("[")[0].split(".")[0].lower()
    if name == "username":
        fields["user_name"] = _text(value, "userName", 320)
    elif name == "emails":
        fields["email"] = _email(value) or fields["email"]
    elif name == "externalid":
        fields["external_id"] = _text(value, "externalId", 200, empty=True)
    elif name == "displayname":
        fields["display_name"] = _text(value, "displayName", 200, empty=True)
    elif name == "active":
        fields["active"] = _bool(value)
    elif name == "roles":
        fields["role"] = _role(value)
    # anything else is an attribute this service does not keep


def _remove(fields, path):
    name = path.split("[")[0].split(".")[0].lower()
    if name in ("username", "active", "emails"):
        raise ScimError(400, f"{path} cannot be removed", "mutability")
    if name in ("externalid", "displayname"):
        fields["external_id" if name == "externalid" else "display_name"] = None
    elif name == "roles":
        fields["role"] = DEFAULT_ROLE


# -- storage and memberships ---------------------------------------------------------------

def _one(conn, ctx, scim_id, lock=False):
    row = conn.execute(f"SELECT {_COLUMNS} FROM scim_users WHERE tenant_id = %s AND "
                       f"scim_id = %s" + (" FOR UPDATE" if lock else ""),
                       (ctx.tenant_id, scim_id)).fetchone()
    if row is None:
        raise ScimError(404, f"no user {scim_id}")
    return row


def _unique(conn, ctx, user_name, scim_id=None):
    taken = conn.execute("SELECT scim_id FROM scim_users WHERE tenant_id = %s AND "
                         "lower(user_name) = lower(%s)", (ctx.tenant_id, user_name)).fetchone()
    if taken and taken["scim_id"] != scim_id:
        raise ScimError(409, f"userName {user_name} is taken", "uniqueness")


def _account(conn, user_id, email):
    """The account a row is bound to: its own, else the one user with this email."""
    if user_id:
        return user_id
    users = conn.execute("SELECT * FROM evals_user_by_email(%s)", (email,)).fetchall()
    if len(users) > 1:
        raise ScimError(409, f"two accounts use {email}; ask the service admin", "uniqueness")
    return users[0]["user_id"] if users else None


def _sync(conn, ctx, user_id, role):
    """Make the membership of user_id what the row says: role, or none."""
    if user_id is None:
        return
    old = conn.execute("SELECT role FROM memberships WHERE tenant_id = %s AND user_id = %s "
                       "FOR UPDATE", (ctx.tenant_id, user_id)).fetchone()
    try:
        if old and old["role"] == "admin" and role != "admin":
            accounts._keep_an_admin(conn, ctx, user_id)
    except HTTPException as refused:
        raise ScimError(refused.status_code, refused.detail) from None
    if role is None and old:
        conn.execute("DELETE FROM memberships WHERE tenant_id = %s AND user_id = %s",
                     (ctx.tenant_id, user_id))
    elif role is not None:
        conn.execute("INSERT INTO memberships (tenant_id, user_id, role) VALUES (%s, %s, %s) "
                     "ON CONFLICT (tenant_id, user_id) DO UPDATE SET role = excluded.role",
                     (ctx.tenant_id, user_id, role))


def save(conn, ctx, fields, scim_id=None, data=None):
    """Create (scim_id None) or overwrite a row, and its membership. Returns the row."""
    with scoped.tx(conn, ctx):
        _unique(conn, ctx, fields["user_name"], scim_id)
        user_id = None
        if scim_id is not None:
            user_id = _one(conn, ctx, scim_id, lock=True)["user_id"]
        user_id = _account(conn, user_id, fields["email"])
        values = {**fields, "user_id": user_id, "tenant_id": ctx.tenant_id,
                  "scim_id": scim_id or "s_" + uuid.uuid4().hex[:16]}
        if scim_id is None:
            conn.execute("INSERT INTO scim_users (tenant_id, scim_id, user_name, email, "
                         "external_id, display_name, role, active, user_id) VALUES "
                         "(%(tenant_id)s, %(scim_id)s, %(user_name)s, %(email)s, "
                         "%(external_id)s, %(display_name)s, %(role)s, %(active)s, "
                         "%(user_id)s)", values)
        else:
            conn.execute("UPDATE scim_users SET user_name = %(user_name)s, email = %(email)s, "
                         "external_id = %(external_id)s, display_name = %(display_name)s, "
                         "role = %(role)s, active = %(active)s, user_id = %(user_id)s, "
                         "updated_at = now() WHERE tenant_id = %(tenant_id)s AND "
                         "scim_id = %(scim_id)s", values)
        _sync(conn, ctx, user_id, fields["role"] if fields["active"] else None)
        verb = "create" if scim_id is None else ("patch" if data is not None else "replace")
        audit.record(conn, ctx, f"scim.user_{verb}", f"scim:{values['scim_id']}",
                     data if data is not None else fields)
        return _one(conn, ctx, values["scim_id"])


def remove(conn, ctx, scim_id):
    with scoped.tx(conn, ctx):
        row = _one(conn, ctx, scim_id, lock=True)
        _sync(conn, ctx, row["user_id"], None)
        conn.execute("DELETE FROM scim_users WHERE tenant_id = %s AND scim_id = %s",
                     (ctx.tenant_id, scim_id))
        audit.record(conn, ctx, "scim.user_delete", f"scim:{scim_id}", {"scim_id": scim_id})


def claim(conn, user_id, email):
    """At sign-in: bind the waiting rows with this email in every tenant (one audit row per
    tenant). Returns the tenants granted."""
    with conn.transaction():
        granted = conn.execute("SELECT * FROM evals_scim_claim(%s, %s)",
                               (user_id, email)).fetchall()
        for grant in granted:
            ctx = scoped.TenantContext(grant["tenant_id"], "admin", f"user:{user_id}", user_id)
            with scoped.tx(conn, ctx):
                audit.record(conn, ctx, "scim.claim", f"user:{user_id}", dict(grant))
    return [g["tenant_id"] for g in granted]


def listing(conn, ctx, filter_, start, count):
    where, params = "", [ctx.tenant_id]
    if filter_:
        found = _FILTER.match(filter_)
        if not found:
            raise ScimError(400, 'filter must be userName eq "..." or externalId eq "..."',
                            "invalidFilter")
        column = "lower(user_name)" if found[1].lower() == "username" else "external_id"
        value = re.sub(r"\\(.)", r"\1", found[2])
        where, params = f" AND {column} = %s", params + [
            value.lower() if column.startswith("lower") else value]
    with scoped.tx(conn, ctx):
        total = conn.execute("SELECT count(*) AS n FROM scim_users WHERE tenant_id = %s" + where,
                             params).fetchone()["n"]
        rows = conn.execute(f"SELECT {_COLUMNS} FROM scim_users WHERE tenant_id = %s{where} "
                            "ORDER BY created_at, scim_id OFFSET %s LIMIT %s",
                            params + [start - 1, count]).fetchall()
    return {"schemas": [LIST], "totalResults": total, "startIndex": start,
            "itemsPerPage": len(rows), "Resources": [resource(r) for r in rows]}


# -- routes --------------------------------------------------------------------------------

def _scim(call):
    try:
        return call()
    except ScimError as error:
        return error_response(error.status, error.detail, error.scim_type)


SERVICE_PROVIDER = {
    "schemas": ["urn:ietf:params:scim:schemas:core:2.0:ServiceProviderConfig"],
    "patch": {"supported": True}, "bulk": {"supported": False, "maxOperations": 0,
                                           "maxPayloadSize": 0},
    "filter": {"supported": True, "maxResults": MAX_COUNT},
    "changePassword": {"supported": False}, "sort": {"supported": False},
    "etag": {"supported": False},
    "authenticationSchemes": [{"type": "oauthbearertoken", "name": "API key",
                               "description": "An admin API key of the tenant, as a bearer "
                                              "token", "primary": True}]}
RESOURCE_TYPES = {"schemas": [LIST], "totalResults": 1, "startIndex": 1, "itemsPerPage": 1,
                  "Resources": [{"schemas": ["urn:ietf:params:scim:schemas:core:2.0:"
                                             "ResourceType"],
                                 "id": "User", "name": "User", "endpoint": "/Users",
                                 "schema": USER, "meta": {"resourceType": "ResourceType",
                                                          "location": f"{BASE}/ResourceTypes/"
                                                                      "User"}}]}
_ATTRIBUTES = [("userName", "string", True, False), ("externalId", "string", False, False),
               ("displayName", "string", False, False), ("active", "boolean", False, False),
               ("emails", "complex", False, True), ("roles", "complex", False, True)]
SCHEMAS = {"schemas": [LIST], "totalResults": 1, "startIndex": 1, "itemsPerPage": 1,
           "Resources": [{"id": USER, "name": "User", "attributes": [
               {"name": n, "type": t, "required": r, "multiValued": m, "mutability":
                "readWrite", "returned": "default", "uniqueness": "server" if n == "userName"
                else "none"} for n, t, r, m in _ATTRIBUTES]}]}


def register(app, auth, conn):
    manage = auth.require("members.manage")
    kwargs = {**action("members.manage"), "response_class": JSONResponse, "tags": ["scim"]}

    @app.get(f"{BASE}/ServiceProviderConfig", **kwargs)
    def service_provider(_ctx=Depends(manage)):
        return scim_json(SERVICE_PROVIDER)

    @app.get(f"{BASE}/ResourceTypes", **kwargs)
    def resource_types(_ctx=Depends(manage)):
        return scim_json(RESOURCE_TYPES)

    @app.get(f"{BASE}/Schemas", **kwargs)
    def schemas(_ctx=Depends(manage)):
        return scim_json(SCHEMAS)

    @app.get(f"{BASE}/Users", **kwargs)
    def list_users(filter: str = Query("", max_length=500),   # noqa: A002 (the SCIM name)
                   startIndex: int = Query(1, ge=1),           # noqa: N803
                   count: int = Query(100, ge=0, le=MAX_COUNT), c=Depends(conn),
                   ctx=Depends(manage)):
        return _scim(lambda: scim_json(listing(c, ctx, filter, startIndex, count)))

    @app.post(f"{BASE}/Users", status_code=201, **kwargs)
    def create_user(body: dict = Body(...), c=Depends(conn), ctx=Depends(manage)):
        def run():
            row = save(c, ctx, from_body(body))
            return scim_json(resource(row), 201, {"Location": f"{BASE}/Users/{row['scim_id']}"})
        return _scim(run)

    @app.get(f"{BASE}/Users/{{scim_id}}", **kwargs)
    def get_user(scim_id: str, c=Depends(conn), ctx=Depends(manage)):
        def run():
            with scoped.tx(c, ctx):
                return scim_json(resource(_one(c, ctx, scim_id)))
        return _scim(run)

    @app.put(f"{BASE}/Users/{{scim_id}}", **kwargs)
    def replace_user(scim_id: str, body: dict = Body(...), c=Depends(conn),
                     ctx=Depends(manage)):
        return _scim(lambda: scim_json(resource(save(c, ctx, from_body(body), scim_id))))

    @app.patch(f"{BASE}/Users/{{scim_id}}", **kwargs)
    def patch_user(scim_id: str, body: dict = Body(...), c=Depends(conn), ctx=Depends(manage)):
        def run():
            with scoped.tx(c, ctx):
                fields = patched(_one(c, ctx, scim_id), body)
                return scim_json(resource(save(c, ctx, fields, scim_id, data=body)))
        return _scim(run)

    @app.delete(f"{BASE}/Users/{{scim_id}}", status_code=204, **kwargs)
    def delete_user(scim_id: str, c=Depends(conn), ctx=Depends(manage)):
        def run():
            remove(c, ctx, scim_id)
            return Response(status_code=204)
        return _scim(run)
