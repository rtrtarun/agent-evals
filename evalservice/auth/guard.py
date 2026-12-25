"""Who is calling: the credential gives the user, the tenant and the role (PL1.R2, PL2).

    auth = Authenticator(settings)
    ctx: TenantContext = Depends(auth.require("read"))

Credentials, in the order they are tried:

    Authorization: Bearer evk_...   API key: one tenant, one role (api_keys.py, M2.3)
    cookie evals_session            a signed-in person (sessions.py, M2.3)
    local mode                      EVALS_AUTH=local, loopback clients only: a developer on
                                    their own machine acts as admin of tenant 'local'

Writes made with a cookie, or in local mode, also need the X-CSRF-Token header. A page on
another origin can neither read the token nor send the header without a CORS preflight,
which the service never allows.
"""
import hmac
import secrets
from dataclasses import dataclass
from typing import Optional

from fastapi import Depends, Request
from starlette.exceptions import HTTPException

from ..scoped import TenantContext
from . import api_keys, oidc, permissions, sessions

LOOPBACK = {"127.0.0.1", "::1", "localhost"}
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
CSRF_HEADER = "X-CSRF-Token"


@dataclass(frozen=True)
class Principal:
    actor: str                      # what the audit log records
    via: str                        # "local", "session" or "api_key"
    user_id: Optional[str]          # None for an API key
    tenant_id: Optional[str]        # None until a person picks a tenant
    role: Optional[str]
    service_admin: bool = False
    csrf: Optional[str] = None      # the token unsafe requests must send, when via a browser
    session: Optional[str] = None   # sha256 of the session token
    email: Optional[str] = None
    name: Optional[str] = None


class Authenticator:
    def __init__(self, settings, connect, http=None):
        self.settings = settings
        self.connect = connect        # the per-request connection dependency
        self.local_csrf = secrets.token_urlsafe(32)
        self.oidc = oidc.Provider(settings, http) if settings.auth == "oidc" else None

    # -- resolving the caller --------------------------------------------------------

    def principal(self, request, conn):
        """The caller, or None. Never trusts a tenant named in the body or the URL."""
        header = request.headers.get("authorization")
        if header:   # a presented key that fails is refused, not ignored
            scheme, _, value = header.partition(" ")
            key = api_keys.lookup(conn, value.strip()) if scheme.lower() == "bearer" else None
            if key is None:
                raise HTTPException(401, "unknown, revoked or expired API key",
                                    headers={"WWW-Authenticate": "Bearer"})
            return Principal(f"key:{key['key_id']}", "api_key", None, key["tenant_id"],
                             key["role"])
        token = request.cookies.get(sessions.cookie_name(self.settings))
        found = sessions.lookup(conn, token, self.settings) if token else None
        if found:
            return Principal(f"user:{found['user_id']}", "session", found["user_id"],
                             found["active_tenant"], found["role"], found["service_admin"],
                             csrf=found["csrf_token"], session=found["token_sha256"],
                             email=found["email"], name=found["name"])
        if self.settings.auth == "local":
            client = request.client.host if request.client else ""
            if client in LOOPBACK:
                return Principal("local", "local", "local", "local", "admin",
                                 service_admin=True, csrf=self.local_csrf,
                                 email="local", name="Local developer")
        return None

    # -- route guards ----------------------------------------------------------------

    def authenticated(self):
        """Any caller with a credential, with or without a tenant (GET /me, sign-out)."""
        def dependency(request: Request, conn=Depends(self.connect)) -> Principal:
            found = self.principal(request, conn)
            if found is None:
                raise HTTPException(401, "sign in, or send an API key")
            _check_csrf(request, found)
            return found
        return dependency

    def require(self, action):
        """A TenantContext for a caller whose role allows action, else 401 or 403."""
        def dependency(request: Request, conn=Depends(self.connect)) -> TenantContext:
            found = self.principal(request, conn)
            if found is None:
                raise HTTPException(401, "sign in, or send an API key")
            if action in permissions.SERVICE_ACTIONS:
                if not found.service_admin:
                    raise HTTPException(403, f"{action} needs a service admin")
            elif found.tenant_id is None:
                raise HTTPException(403, "choose a tenant first")
            elif not permissions.allows(found.role, action):
                raise HTTPException(403, f"{action} needs the {permissions.minimum(action)} "
                                         f"role; you are {found.role}")
            _check_csrf(request, found)
            return TenantContext(found.tenant_id or "", found.role or "", found.actor,
                                 found.user_id, found.service_admin)
        dependency.action = action
        return dependency


def _check_csrf(request, found):
    if request.method in SAFE_METHODS or found.csrf is None:
        return
    sent = request.headers.get(CSRF_HEADER, "")
    if not hmac.compare_digest(sent.encode(), found.csrf.encode()):
        raise HTTPException(403, f"missing or wrong {CSRF_HEADER} header")
