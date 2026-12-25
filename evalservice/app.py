"""The M1 service: a read-only JSON API over the Postgres store, on 127.0.0.1:8001.

Every /api/v1 route is GET (M1 exit criterion 4); results arrive by
python -m evalservice ingest. Tenant 'local' until M2 adds sign-in. Errors have one shape:
{"error": text, "code": "not_found" | "invalid" | "conflict" | "unavailable"}.
"""
import json
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional

import psycopg
from fastapi import Depends, FastAPI, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

from evalsuite import api

from . import db, schemas, store

TENANT = "local"
FEATURES = Path(__file__).with_name("features.json")
_CODES = {404: "not_found", 409: "conflict", 503: "unavailable"}


def _error(status, message):
    return JSONResponse({"error": message, "code": _CODES.get(status, "invalid")}, status)


def _missing(what):
    raise HTTPException(404, f"no {what}")


def create_app(database_url=None, migrate_on_start=True, web_dir=None):
    url = db.database_url(database_url)

    @asynccontextmanager
    async def lifespan(_app):
        if migrate_on_start:
            db.migrate(url)
        yield

    app = FastAPI(title="Infra agent evals service", version="1.0.0", lifespan=lifespan,
                  openapi_url="/api/v1/openapi.json", docs_url=None, redoc_url=None,
                  responses={404: {"model": schemas.Error}, 400: {"model": schemas.Error}})

    def conn():
        try:
            connection = db.connect(url)
        except psycopg.OperationalError as error:
            raise HTTPException(503, f"database unavailable: {type(error).__name__}") from error
        try:
            yield connection
        finally:
            connection.close()

    @app.exception_handler(HTTPException)
    async def http_error(_request: Request, exc: HTTPException):
        return _error(exc.status_code, str(exc.detail))

    @app.exception_handler(RequestValidationError)
    async def invalid(_request: Request, exc: RequestValidationError):
        problems = "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors())
        return _error(400, problems)

    def evaluation_or_404(c, eid):
        found = store.evaluation(c, TENANT, eid)
        return found if found is not None else _missing(f"evaluation {eid}")

    @app.get("/api/v1/health", response_model=schemas.Health)
    def health():
        return {"status": "ok", "tenant": TENANT}

    @app.get("/api/v1/evaluations", response_model=list[schemas.EvaluationSummary])
    def list_evaluations(c=Depends(conn)):
        return store.evaluations(c, TENANT)

    @app.get("/api/v1/evaluations/{eid}", response_model=schemas.Evaluation)
    def get_evaluation(eid: str, c=Depends(conn)):
        found = evaluation_or_404(c, eid)
        report = found.pop("report")
        return {**found, **{k: report.get(k) for k in (
            "summary", "reliability", "human_review_queue", "label_mismatches", "by_split")}}

    @app.get("/api/v1/evaluations/{eid}/manifest", response_model=dict)
    def get_manifest(eid: str, c=Depends(conn)):
        return evaluation_or_404(c, eid)["manifest"]

    @app.get("/api/v1/evaluations/{eid}/runs", response_model=list[schemas.RunRow])
    def list_runs(eid: str, version: Optional[str] = None,
                  verdict: Optional[schemas.Verdict] = None, check: Optional[str] = None,
                  split: Optional[str] = None, label_mismatch: Optional[bool] = None,
                  case_id: Optional[str] = None, c=Depends(conn)):
        evaluation_or_404(c, eid)
        return store.runs(c, TENANT, eid, version, verdict, check, split, label_mismatch,
                          case_id)

    @app.get("/api/v1/evaluations/{eid}/runs/{case_id}/{version}/{run_id}",
             response_model=schemas.RunDetail)
    def get_run(eid: str, case_id: str, version: str, run_id: str, c=Depends(conn)):
        found = store.run(c, TENANT, eid, case_id, version, run_id)
        return found if found is not None else _missing(f"run {case_id}/{version}/{run_id}")

    @app.get("/api/v1/evaluations/{eid}/checks", response_model=list[schemas.CheckStat])
    def get_checks(eid: str, c=Depends(conn)):
        evaluation_or_404(c, eid)
        return store.check_stats(c, TENANT, eid)

    @app.get("/api/v1/evaluations/{eid}/compare", response_model=schemas.Comparison)
    def compare(eid: str, base: str, new: str,
                against: Optional[str] = Query(None, description="take base from this "
                                               "evaluation; checks must match (PL4.R2)"),
                allow_check_change: bool = False, c=Depends(conn)):
        new_eval = evaluation_or_404(c, eid)
        base_eval = evaluation_or_404(c, against) if against else new_eval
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
        return {**result, "against": against, "changed_checks": changed}

    @app.get("/api/v1/evaluations/{eid}/bisect", response_model=list[schemas.BisectEntry])
    def bisect(eid: str, versions: str = Query(..., description="oldest first: v1,v2,v3"),
               case: Optional[str] = None, c=Depends(conn)):
        report = evaluation_or_404(c, eid)["report"]
        try:
            return api.bisect_result(report, [v for v in versions.split(",") if v], case)
        except ValueError as error:
            raise HTTPException(400, str(error)) from error

    @app.get("/api/v1/datasets", response_model=list[schemas.Dataset])
    def list_datasets(c=Depends(conn)):
        return store.datasets(c, TENANT)

    @app.get("/api/v1/datasets/{dataset_id}/versions", response_model=list[schemas.DatasetVersion])
    def list_versions(dataset_id: str, c=Depends(conn)):
        found = store.dataset_versions(c, TENANT, dataset_id)
        return found if found is not None else _missing(f"dataset {dataset_id}")

    @app.get("/api/v1/datasets/{dataset_id}/diff", response_model=schemas.DatasetDiff)
    def diff(dataset_id: str, from_: str = Query(..., alias="from"), to: str = Query(...),
             c=Depends(conn)):
        old, new = (store.members(c, TENANT, dataset_id, v) for v in (from_, to))
        if old is None or new is None:
            _missing(f"version {from_ if old is None else to} of dataset {dataset_id}")
        return api.diff_members(old, new)

    @app.get("/api/v1/platform/features", response_model=list[schemas.Feature])
    def features():
        return json.loads(FEATURES.read_text(encoding="utf-8"))["features"]

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers.update(SECURITY_HEADERS)
        return response

    if web_dir and Path(web_dir, "index.html").is_file():
        _serve_web(app, Path(web_dir).resolve())
    return app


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
