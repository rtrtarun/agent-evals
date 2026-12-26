"""The service: a JSON API over the Postgres store, on 127.0.0.1:8001 by default.

Every route is guarded by auth.require(action), which turns the caller's credential into a
TenantContext (PL1.R2, PL2.R3). Queries run through scoped.py under row-level security
(PL1.R1). Each route's action is in its OpenAPI operation as x-action, so the route tables
of the tests and of the docs come from the app itself. Errors have one shape:
{"error": text, "code": "not_found" | "invalid" | "unauthorized" | "forbidden" | "conflict"
| "too_large" | "unavailable"}.
"""
import json
import logging
import re
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional

import psycopg
from fastapi import Depends, FastAPI, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

from evalsuite import api
from evalsuite.models import InputError

from . import (accounts, alerts, alignment, audit, config, db, drafts, exports, imports,
               ingest, jobs, judging, metrics, online, redaction, reviews, schemas, scim, store,
               synth, tenants, tracing, vault)
from .auth import permissions
from .auth.guard import Authenticator

FEATURES = Path(__file__).with_name("features.json")
_CODES = {401: "unauthorized", 403: "forbidden", 404: "not_found", 409: "conflict",
          413: "too_large", 429: "rate_limited", 503: "unavailable", 507: "storage_full"}


def _error(status, message, headers=None):
    return JSONResponse({"error": message, "code": _CODES.get(status, "invalid")}, status,
                        headers=headers)


def _missing(what):
    raise HTTPException(404, f"no {what}")


action = permissions.openapi


def create_app(database_url=None, migrate_on_start=True, web_dir=None, settings=None,
               http=None):
    """http: an httpx.Client for the identity provider and GitHub; tests pass a fake."""
    settings = settings or config.from_env(database_url=database_url)
    url = db.database_url(settings.database_url or database_url)

    @asynccontextmanager
    async def lifespan(_app):
        if migrate_on_start:
            db.start(url)   # migrate as the owner; as evals_service, only check (SR-1)
        yield

    app = FastAPI(title="Infra agent evals service", version="2.0.0", lifespan=lifespan,
                  openapi_url="/api/v1/openapi.json", docs_url=None, redoc_url=None,
                  responses={400: {"model": schemas.Error}, 401: {"model": schemas.Error},
                             403: {"model": schemas.Error}, 404: {"model": schemas.Error}})
    app.state.settings = settings

    def conn():
        try:
            connection = db.connect(url)
        except psycopg.OperationalError as error:
            raise HTTPException(503, f"database unavailable: {type(error).__name__}") from error
        try:
            yield connection
        finally:
            connection.close()

    if http is None:
        import httpx
        http = httpx.Client(timeout=10, follow_redirects=False)
    app.state.http = http
    auth = Authenticator(settings, conn, http)
    app.state.auth = auth

    @app.exception_handler(HTTPException)
    async def http_error(_request: Request, exc: HTTPException):
        return _error(exc.status_code, str(exc.detail), getattr(exc, "headers", None))

    @app.exception_handler(tenants.StorageFull)
    async def storage_full(_request: Request, exc: tenants.StorageFull):
        return _error(507, str(exc))   # PL1.R5: the tenant's storage limit

    @app.exception_handler(RequestValidationError)
    async def invalid(_request: Request, exc: RequestValidationError):
        problems = "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors())
        return _error(400, problems)

    def evaluation_or_404(c, ctx, eid):
        found = store.evaluation(c, ctx, eid)
        return found if found is not None else _missing(f"evaluation {eid}")

    @app.get("/api/v1/health", response_model=schemas.Health, **action(permissions.PUBLIC))
    def health():
        return {"status": "ok", "auth": settings.auth}

    @app.get("/api/v1/evaluations", response_model=list[schemas.EvaluationSummary],
             **action("read"))
    def list_evaluations(c=Depends(conn), ctx=Depends(auth.require("read"))):
        return store.evaluations(c, ctx)

    @app.post("/api/v1/evaluations", response_model=schemas.EvaluationStarted, status_code=201,
              responses={200: {"model": schemas.EvaluationStarted,
                                "description": "already stored"}},
              **action("evaluation.start"))
    def start_evaluation(body: schemas.EvaluationRequest, c=Depends(conn),
                         ctx=Depends(auth.require("evaluation.start"))):
        """Grade the cases now, in the request (jobs come in M4), and store the result.
        The same cases and code give the same evaluation id, so a repeat stores nothing."""
        try:
            tenants.check_limits(c, ctx, default=settings.default_evaluations_per_hour)
        except tenants.LimitReached as error:
            raise HTTPException(429, str(error), headers={"Retry-After": "3600"}) from error
        tenants.check_storage(c, ctx)
        with tracing.span("evaluation", {"tenant": ctx.tenant_id}) as current:
            eid, outcome = _evaluate(body, c, ctx)
            if current is not None:
                current.set_attributes(tracing.clean({"evaluation.id": eid}))
        return JSONResponse({"evaluation_id": eid, "outcome": outcome},
                            201 if outcome == "stored" else 200)

    def _evaluate(body, c, ctx):
        try:
            loaded = ingest.from_cases(body.cases, version=body.version,
                                       versions=body.model_dump()["versions"],
                                       on_event=tracing.hook())
        except (InputError, ValueError, KeyError, TypeError) as error:
            raise HTTPException(400, f"cases: {type(error).__name__}: {error}") from error
        def audited(conn, eid, outcome):
            audit.record(conn, ctx, "evaluation.start", f"evaluation:{eid}",
                         {**body.model_dump(), "outcome": outcome})
        try:
            return ingest.store(c, loaded, body.dataset_id, ctx=ctx, on_stored=audited)
        except ingest.IngestError as error:
            raise HTTPException(409, str(error)) from error

    @app.get("/api/v1/evaluations/{eid}", response_model=schemas.Evaluation, **action("read"))
    def get_evaluation(eid: str, c=Depends(conn), ctx=Depends(auth.require("read"))):
        found = evaluation_or_404(c, ctx, eid)
        report = found.pop("report")
        return {**found, **{k: report.get(k) for k in (
            "summary", "reliability", "human_review_queue", "label_mismatches", "by_split")}}

    @app.get("/api/v1/evaluations/{eid}/manifest", response_model=dict, **action("read"))
    def get_manifest(eid: str, c=Depends(conn), ctx=Depends(auth.require("read"))):
        return evaluation_or_404(c, ctx, eid)["manifest"]

    @app.get("/api/v1/evaluations/{eid}/runs", response_model=list[schemas.RunRow],
             **action("read"))
    def list_runs(eid: str, version: Optional[str] = None,
                  verdict: Optional[schemas.Verdict] = None, check: Optional[str] = None,
                  split: Optional[str] = None, label_mismatch: Optional[bool] = None,
                  case_id: Optional[str] = None,
                  tag: Optional[str] = Query(None, description="runs of cases with this tag"),
                  c=Depends(conn), ctx=Depends(auth.require("read"))):
        evaluation_or_404(c, ctx, eid)
        return store.runs(c, ctx, eid, version, verdict, check, split, label_mismatch, case_id,
                          tag)

    @app.get("/api/v1/evaluations/{eid}/runs/{case_id}/{version}/{run_id}",
             response_model=schemas.RunDetail, **action("read"))
    def get_run(eid: str, case_id: str, version: str, run_id: str, c=Depends(conn),
                ctx=Depends(auth.require("read"))):
        found = store.run(c, ctx, eid, case_id, version, run_id)
        return found if found is not None else _missing(f"run {case_id}/{version}/{run_id}")

    @app.get("/api/v1/evaluations/{eid}/clusters", response_model=list[schemas.Cluster],
             **action("read"))
    def get_clusters(eid: str, base: Optional[str] = None,
                     version: Optional[list[str]] = Query(None, description="only these "
                                                          "versions; base is always kept"),
                     c=Depends(conn), ctx=Depends(auth.require("read"))):
        """Failure clusters (PL28), largest first, computed from the stored report."""
        report = evaluation_or_404(c, ctx, eid)["report"]
        try:
            return api.clusters(report, base, version)
        except ValueError as error:
            raise HTTPException(400, str(error)) from error

    @app.get("/api/v1/evaluations/{eid}/checks", response_model=list[schemas.CheckStat],
             **action("read"))
    def get_checks(eid: str, c=Depends(conn), ctx=Depends(auth.require("read"))):
        evaluation_or_404(c, ctx, eid)
        return store.check_stats(c, ctx, eid)

    @app.get("/api/v1/evaluations/{eid}/costs", response_model=list[schemas.VersionCost],
             **action("read"))
    def get_costs(eid: str, c=Depends(conn), ctx=Depends(auth.require("read"))):
        """PL15: the assistant's recorded cost and latency per version (backlog B9)."""
        evaluation_or_404(c, ctx, eid)
        return store.cost_summary(c, ctx, eid)

    @app.get("/api/v1/evaluations/{eid}/compare", response_model=schemas.Comparison,
             **action("read"))
    def compare(eid: str, base: str, new: str,
                against: Optional[str] = Query(None, description="take base from this "
                                               "evaluation; checks must match (PL4.R2)"),
                allow_check_change: bool = False, c=Depends(conn),
                ctx=Depends(auth.require("read"))):
        new_eval = evaluation_or_404(c, ctx, eid)
        base_eval = evaluation_or_404(c, ctx, against) if against else new_eval
        try:
            changed = api.check_comparable(base_eval["manifest"], new_eval["manifest"],
                                           allow_check_change)
        except ValueError as error:
            raise HTTPException(409, str(error)) from error
        for result, version in ((base_eval["report"], base), (new_eval["report"], new)):
            if version not in {g["version"] for g in result["groups"]}:
                _missing(f"version {version}")
        try:
            result = api.compare_results(base_eval["report"], new_eval["report"], base, new)
        except ValueError as error:
            raise HTTPException(400, str(error)) from error
        maps = [base_eval["manifest"].get("versions"), new_eval["manifest"].get("versions")]
        pair = None if maps == [None, None] else {
            "base": (maps[0] or {}).get(base), "new": (maps[1] or {}).get(new)}
        return {**result, "against": against, "changed_checks": changed, "versions": pair}

    @app.get("/api/v1/versions/{name}/prompt", response_model=schemas.VersionPrompt,
             **action("read"))
    def version_prompt(name: str,
                       evaluation: Optional[str] = Query(None, description="take the entry "
                                                         "from this evaluation; default newest"),
                       c=Depends(conn), ctx=Depends(auth.require("read"))):
        """PL16: the prompt version and model a version name maps to, and any stored
        evaluation that maps it differently (PL16.R3)."""
        found = store.version_entries(c, ctx, name)
        chosen = next((e for e in found if evaluation in (None, e["evaluation_id"])), None)
        if chosen is None:
            _missing(f"a version map entry for {name}")
        mine = (chosen["prompt_version"], chosen["model"])
        conflicts = [e for e in found if (e["prompt_version"], e["model"]) != mine]
        return {"version": name, **chosen, "conflicts": conflicts}

    @app.get("/api/v1/evaluations/{eid}/bisect", response_model=list[schemas.BisectEntry],
             **action("read"))
    def bisect(eid: str, versions: str = Query(..., description="oldest first: v1,v2,v3"),
               case: Optional[str] = None, c=Depends(conn), ctx=Depends(auth.require("read"))):
        report = evaluation_or_404(c, ctx, eid)["report"]
        try:
            return api.bisect_result(report, [v for v in versions.split(",") if v], case)
        except ValueError as error:
            raise HTTPException(400, str(error)) from error

    @app.get("/api/v1/datasets", response_model=list[schemas.Dataset], **action("read"))
    def list_datasets(c=Depends(conn), ctx=Depends(auth.require("read"))):
        return store.datasets(c, ctx)

    @app.get("/api/v1/datasets/{dataset_id}/versions", response_model=list[schemas.DatasetVersion],
             **action("read"))
    def list_versions(dataset_id: str, c=Depends(conn), ctx=Depends(auth.require("read"))):
        found = store.dataset_versions(c, ctx, dataset_id)
        return found if found is not None else _missing(f"dataset {dataset_id}")

    @app.get("/api/v1/datasets/{dataset_id}/diff", response_model=schemas.DatasetDiff,
             **action("read"))
    def diff(dataset_id: str, from_: str = Query(..., alias="from"), to: str = Query(...),
             c=Depends(conn), ctx=Depends(auth.require("read"))):
        old, new = (store.members(c, ctx, dataset_id, v) for v in (from_, to))
        if old is None or new is None:
            _missing(f"version {from_ if old is None else to} of dataset {dataset_id}")
        return api.diff_members(old, new)

    @app.get("/api/v1/platform/features", response_model=list[schemas.Feature],
             **action("read"))
    def features(_ctx=Depends(auth.require("read"))):
        return json.loads(FEATURES.read_text(encoding="utf-8"))["features"]

    for register in _ROUTERS:
        register(app, auth, conn)

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        if response.status_code in (401, 403):
            refused(request, response.status_code)
        response.headers.update(SECURITY_HEADERS)
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"   # credentials and tenant data
        return response

    app.add_middleware(BodyLimit, limit=settings.max_body_bytes)
    app.add_middleware(KnownHost, hosts=settings.allowed_hosts)

    if web_dir and Path(web_dir, "index.html").is_file():
        _serve_web(app, Path(web_dir).resolve())
    return app


SECURITY_LOG = logging.getLogger("evalservice.security")
logging.getLogger("evalservice").addHandler(logging.NullHandler())   # serve adds an output


def refused(request, status):
    """One JSON line per refused request (SR-4): who tried, never their secret. An API key
    is named by its public id; a session only by the fact that there was one."""
    header = request.headers.get("authorization", "")
    key = re.match(r"(?i)bearer\s+evk_([0-9a-f]{12})_", header)
    if key:
        credential = f"key:{key.group(1)}"
    elif header:
        credential = "malformed authorization header"
    elif any(name.endswith("evals_session") for name in request.cookies):
        credential = "session cookie"
    else:
        credential = "none"
    SECURITY_LOG.warning(json.dumps({
        "event": "request.refused", "status": status, "method": request.method,
        "path": request.url.path, "credential": credential,
        "client": request.client.host if request.client else None}, sort_keys=True))


# Route modules of later stages: register(app, auth, conn).
_ROUTERS = [accounts.register, audit.register, tenants.register, vault.register,
            reviews.register, redaction.register, imports.register, drafts.register,
            synth.register, jobs.register, judging.register, alignment.register,
            alerts.register, online.register, exports.register, metrics.register,
            scim.register]


class BodyLimit:
    """Refuse request bodies over limit bytes with 413, before FastAPI reads them whole."""

    def __init__(self, app, limit):
        self.app, self.limit = app, limit

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        declared = dict(scope.get("headers") or []).get(b"content-length")
        if declared is not None and (not declared.isdigit() or int(declared) > self.limit):
            return await _too_large(self.limit, scope, receive, send)
        seen = 0

        async def counted():
            nonlocal seen
            message = await receive()
            if message["type"] == "http.request":
                seen += len(message.get("body", b""))
                if seen > self.limit:
                    raise _TooLarge()
            return message
        try:
            return await self.app(scope, counted, send)
        except _TooLarge:
            return await _too_large(self.limit, scope, receive, send)


class KnownHost:
    """Refuse a request whose Host header names another site, with 400 (SR-2). Without it, a
    web page could rebind its own domain to 127.0.0.1 and read a local-mode service, which
    trusts loopback, from the developer's browser."""

    def __init__(self, app, hosts):
        self.app, self.hosts = app, frozenset(hosts)

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        header = dict(scope.get("headers") or []).get(b"host", b"").decode("latin-1").lower()
        host = header.rpartition(":")[0] if header.rpartition(":")[2].isdigit() else header
        if host.strip("[]") not in self.hosts:
            response = _error(400, "unknown host; use the service's own address")
            response.headers.update(SECURITY_HEADERS)
            return await response(scope, receive, send)
        return await self.app(scope, receive, send)


class _TooLarge(Exception):
    pass


async def _too_large(limit, scope, receive, send):
    response = _error(413, f"request body over {limit} bytes")
    response.headers.update({**SECURITY_HEADERS, "Cache-Control": "no-store"})
    await response(scope, receive, send)


# Scripts, styles, images and API calls from this origin only; no inline script, no
# framing, no plugins. Recorded responses are untrusted text (PL23.R2).
SECURITY_HEADERS = {
    "Content-Security-Policy": "default-src 'self'; script-src 'self'; style-src 'self'; "
                               "img-src 'self' data:; connect-src 'self'; object-src 'none'; "
                               "base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}


def _serve_web(app, root):
    """The built UI at /: a file if it exists under root, else index.html, so client routes
    such as /runs load the app. /api/... never falls through to it."""
    from fastapi.responses import FileResponse

    @app.get("/{path:path}", include_in_schema=False)
    def web(path: str):
        if path == "api" or path.startswith("api/"):
            raise HTTPException(404, f"no route /{path}")
        target = (root / path).resolve()
        if path and target.is_relative_to(root) and target.is_file():
            return FileResponse(target)
        return FileResponse(root / "index.html")
