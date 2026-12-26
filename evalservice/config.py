"""Service settings, from the environment (or given directly in tests).

    EVALS_DATABASE_URL          Postgres: the owner for operator commands; for serve, the
                                evals_service login (SR-1) or the owner on a laptop
    EVALS_AUTH                  oidc (default when an issuer is set) or local
    EVALS_OIDC_ISSUER           the identity provider (D4), e.g. https://login.example.com
    EVALS_OIDC_CLIENT_ID        this service's client id there
    EVALS_OIDC_CLIENT_SECRET    and its secret
    EVALS_PUBLIC_URL            where people reach the service, e.g. https://evals.example.com
    EVALS_SECRET_KEY            Fernet key for tenant secrets (Langfuse, GitHub App)
    EVALS_MAX_BODY_BYTES        largest request body, default 5 MB
    EVALS_DEFAULT_EVALUATIONS_PER_HOUR   the limit for a tenant with no limit of its own
                                (SR-3); unset means none. A service admin can still set any
                                tenant's limit, or lift it, in Settings
    EVALS_ALLOWED_HOSTS         more Host names to accept, comma-separated (e.g. a health
                                check by container name); the public URL's host is always in
    EVALS_PRIVATE_SOURCE_HOSTS  trace source hosts (a self-hosted Langfuse) the worker may
                                call although they resolve to a private address (SR-7);
                                comma-separated host names, none by default
    EVALS_OLLAMA_HOSTS          Ollama servers (backlog B4) a tenant's model integration may
                                name although they are private or plain http (SR-7);
                                comma-separated host names, none by default. Kept apart from
                                the source hosts, so no tenant can aim "Ollama" at them
    EVALS_SYNTH_MODEL           the Claude model for synthetic drafts when a tenant's model
                                integration names none; default claude-sonnet-5-6
    EVALS_JUDGE_MODEL           the Claude model of the advisory judge job (M4.1); default
                                claude-opus-5-6, the CLI's --judge anthropic default
    EVALS_METRICS_TOKEN         the bearer token Prometheus sends to GET /metrics (M4.2), 24
                                or more characters; unset, /metrics answers 404
    EVALS_MODEL_PRICES          JSON, {"model": {"input": USD, "output": USD}} per million
                                tokens (M4.5, PL15), merged over DEFAULT_PRICES. Used for
                                judge spend and for trace token counts with no cost
    EVALS_SMTP_HOST             the mail server for email alerts (M4.4, PL18); unset, email
                                alerts end as dead letters saying email is off
    EVALS_SMTP_PORT             default 587
    EVALS_SMTP_TLS              starttls (default), ssl (port 465 style) or none
    EVALS_SMTP_USER, EVALS_SMTP_PASSWORD   sign-in, if the server needs one
    EVALS_SMTP_FROM             the sender address; required with EVALS_SMTP_HOST
    EVALS_PRIVATE_WEBHOOK_HOSTS alert webhook hosts the worker may call although they
                                resolve to a private address (SR-7); none by default

local mode serves loopback clients only, as admin of tenant 'local': a developer's laptop.
"""
import json
import os
import re
from dataclasses import dataclass, field, replace
from typing import Optional

# Anthropic's list prices in USD per million tokens, as published in December 2026, for
# prompts up to 100K tokens. They change: set EVALS_MODEL_PRICES to override or add models.
DEFAULT_PRICES = {
    "claude-fable-5-2": {"input": 8.0, "output": 40.0},
    "claude-opus-5-6": {"input": 4.0, "output": 20.0},
    "claude-opus-5-5": {"input": 4.0, "output": 20.0},
    "claude-sonnet-5-6": {"input": 2.0, "output": 10.0},
    "claude-sonnet-5-5": {"input": 2.0, "output": 10.0},
    "claude-haiku-5-5": {"input": 0.10, "output": 0.50},
}


def prices(raw):
    """DEFAULT_PRICES with EVALS_MODEL_PRICES (JSON text, or empty) merged over them."""
    merged = {k: dict(v) for k, v in DEFAULT_PRICES.items()}
    if not raw:
        return merged
    try:
        given = json.loads(raw)
    except ValueError as error:
        raise ValueError("EVALS_MODEL_PRICES must be JSON") from error
    ok = isinstance(given, dict) and all(
        isinstance(v, dict) and set(v) == {"input", "output"} and all(
            isinstance(n, (int, float)) and not isinstance(n, bool) and n >= 0
            for n in v.values()) for v in given.values())
    if not ok:
        raise ValueError('EVALS_MODEL_PRICES must map model ids to {"input": USD, '
                         '"output": USD} per million tokens, both zero or more')
    merged.update({k: {"input": float(v["input"]), "output": float(v["output"])}
                   for k, v in given.items()})
    return merged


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
    extra_hosts: tuple = ()
    default_evaluations_per_hour: Optional[int] = None
    private_source_hosts: tuple = ()
    synth_model: str = "claude-sonnet-5-6"
    judge_model: str = "claude-opus-5-6"
    metrics_token: Optional[str] = field(default=None, repr=False)
    model_prices: dict = field(default_factory=lambda: prices(None))
    smtp_host: Optional[str] = None
    smtp_port: int = 587
    smtp_tls: str = "starttls"
    smtp_user: Optional[str] = None
    smtp_password: Optional[str] = field(default=None, repr=False)
    smtp_from: Optional[str] = None
    private_webhook_hosts: tuple = ()
    ollama_hosts: tuple = ()
    siem_url: Optional[str] = None
    siem_authorization: Optional[str] = field(default=None, repr=False)

    def price(self, model):
        """{"input", "output"} USD per million tokens for the model, or None."""
        return self.model_prices.get(model)

    @property
    def allowed_hosts(self):
        """Host names the service answers to (SR-2): loopback in local mode, else the public
        URL's host, plus EVALS_ALLOWED_HOSTS."""
        from urllib.parse import urlparse
        named = {urlparse(self.public_url).hostname or ""}
        if self.auth == "local":
            named |= {"127.0.0.1", "localhost", "::1"}
        return frozenset(h.lower() for h in named | set(self.extra_hosts) if h)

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
        "default_evaluations_per_hour": int(env["EVALS_DEFAULT_EVALUATIONS_PER_HOUR"])
        if env.get("EVALS_DEFAULT_EVALUATIONS_PER_HOUR") else None,
        "extra_hosts": tuple(h.strip() for h in (env.get("EVALS_ALLOWED_HOSTS") or "").split(",")
                             if h.strip()),
        "private_source_hosts": tuple(
            h.strip().lower() for h in (env.get("EVALS_PRIVATE_SOURCE_HOSTS") or "").split(",")
            if h.strip()),
        "synth_model": env.get("EVALS_SYNTH_MODEL") or "claude-sonnet-5-6",
        "judge_model": env.get("EVALS_JUDGE_MODEL") or "claude-opus-5-6",
        "metrics_token": env.get("EVALS_METRICS_TOKEN") or None,
        "model_prices": prices(env.get("EVALS_MODEL_PRICES")),
        "smtp_host": env.get("EVALS_SMTP_HOST") or None,
        "smtp_port": int(env.get("EVALS_SMTP_PORT") or 587),
        "smtp_tls": env.get("EVALS_SMTP_TLS") or "starttls",
        "smtp_user": env.get("EVALS_SMTP_USER") or None,
        "smtp_password": env.get("EVALS_SMTP_PASSWORD") or None,
        "smtp_from": env.get("EVALS_SMTP_FROM") or None,
        "private_webhook_hosts": tuple(
            h.strip().lower() for h in (env.get("EVALS_PRIVATE_WEBHOOK_HOSTS") or "").split(",")
            if h.strip()),
        "ollama_hosts": tuple(
            h.strip().lower() for h in (env.get("EVALS_OLLAMA_HOSTS") or "").split(",")
            if h.strip()),
        "siem_url": env.get("EVALS_SIEM_URL") or None,
        "siem_authorization": env.get("EVALS_SIEM_AUTHORIZATION") or None,
    }
    values.update({k: v for k, v in overrides.items() if v is not None})
    if values["siem_url"] and not re.match(r"https?://[^/\s@]+(/\S*)?$", values["siem_url"]):
        raise ValueError("EVALS_SIEM_URL must be an http or https URL with no user name")
    if values["auth"] not in ("oidc", "local"):
        raise ValueError(f"EVALS_AUTH must be oidc or local, not {values['auth']!r}")
    if not re.fullmatch(r"[a-z0-9][a-z0-9.-]{0,99}", values["synth_model"]):
        raise ValueError("EVALS_SYNTH_MODEL must be a model id such as claude-sonnet-5-6")
    if not re.fullmatch(r"[a-z0-9][a-z0-9.-]{0,99}", values["judge_model"]):
        raise ValueError("EVALS_JUDGE_MODEL must be a model id such as claude-opus-5-6")
    if values["metrics_token"] is not None and len(values["metrics_token"]) < 24:
        raise ValueError("EVALS_METRICS_TOKEN must be 24 or more characters")
    if values["smtp_tls"] not in ("starttls", "ssl", "none"):
        raise ValueError("EVALS_SMTP_TLS must be starttls, ssl or none")
    if values["smtp_host"] and not values["smtp_from"]:
        raise ValueError("EVALS_SMTP_FROM is required with EVALS_SMTP_HOST")
    return Settings(**values)
