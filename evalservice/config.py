"""Service settings, from the environment (or given directly in tests).

    EVALS_DATABASE_URL          Postgres, as the owner user (migrations; requests SET ROLE)
    EVALS_AUTH                  oidc (default when an issuer is set) or local
    EVALS_OIDC_ISSUER           the identity provider (D4), e.g. https://login.example.com
    EVALS_OIDC_CLIENT_ID        this service's client id there
    EVALS_OIDC_CLIENT_SECRET    and its secret
    EVALS_PUBLIC_URL            where people reach the service, e.g. https://evals.example.com
    EVALS_SECRET_KEY            Fernet key for tenant secrets (Langfuse, GitHub App)
    EVALS_MAX_BODY_BYTES        largest request body, default 5 MB

local mode serves loopback clients only, as admin of tenant 'local': a developer's laptop.
"""
import os
from dataclasses import dataclass, field, replace
from typing import Optional


@dataclass(frozen=True)
class Settings:
    database_url: Optional[str] = None
    auth: str = "local"
    oidc_issuer: Optional[str] = None
    oidc_client_id: Optional[str] = None
    oidc_client_secret: Optional[str] = None
    public_url: str = "http://127.0.0.1:8001"
    secret_key: Optional[str] = field(default=None, repr=False)
    max_body_bytes: int = 5_000_000
    session_idle_seconds: int = 8 * 3600        # M2 plan: 8 hours of inactivity
    session_max_seconds: int = 7 * 24 * 3600    # and never longer than a week

    @property
    def cookie_secure(self):
        return self.public_url.startswith("https://")

    def with_(self, **changes):
        return replace(self, **changes)


def from_env(**overrides):
    env = os.environ
    issuer = env.get("EVALS_OIDC_ISSUER") or None
    values = {
        "database_url": env.get("EVALS_DATABASE_URL") or None,
        "auth": env.get("EVALS_AUTH") or ("oidc" if issuer else "local"),
        "oidc_issuer": issuer,
        "oidc_client_id": env.get("EVALS_OIDC_CLIENT_ID") or None,
        "oidc_client_secret": env.get("EVALS_OIDC_CLIENT_SECRET") or None,
        "public_url": (env.get("EVALS_PUBLIC_URL") or "http://127.0.0.1:8001").rstrip("/"),
        "secret_key": env.get("EVALS_SECRET_KEY") or None,
        "max_body_bytes": int(env.get("EVALS_MAX_BODY_BYTES") or 5_000_000),
    }
    values.update({k: v for k, v in overrides.items() if v is not None})
    if values["auth"] not in ("oidc", "local"):
        raise ValueError(f"EVALS_AUTH must be oidc or local, not {values['auth']!r}")
    return Settings(**values)
