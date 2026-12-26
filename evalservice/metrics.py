"""M4.2 Prometheus metrics (PL6): GET /metrics, behind a scraper token.

    EVALS_METRICS_TOKEN=...   # 24 or more characters; unset, /metrics answers 404

Every number but the request histogram comes from the store at scrape time, through
evals_metrics() (migration 0017), so the service and the worker need no shared memory and
a restart loses nothing. Stored results are counted as they are: a run stored twice is one
row, and retention lowers the counts (Prometheus reads that as a counter reset).

Labels are bounded (PL6.R2): tenant, version, verdict, check, status, kind and model, plus
base and new (version names) on regressions. No case id, run id or recorded text is a
label; a test scans the output for every stored id.
"""
import hmac
import time

LABELS = ("tenant", "version", "verdict", "check", "status", "kind", "model", "base", "new")
BUCKETS = (0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0, 30.0)
_HISTOGRAM = None


def histogram():
    """evals_request_seconds{status}: one per process, created on first use."""
    global _HISTOGRAM
    if _HISTOGRAM is None:
        from prometheus_client import Histogram
        _HISTOGRAM = Histogram("evals_request_seconds", "Time to answer an HTTP request, by "
                               "status class (2xx, 4xx, 5xx)", ["status"], registry=None,
                               buckets=BUCKETS)
    return _HISTOGRAM


def families(rows):
    """Prometheus metric families from evals_metrics() rows."""
    from prometheus_client.core import CounterMetricFamily, GaugeMetricFamily
    made = {
        "runs": CounterMetricFamily("evals_runs", "Stored runs by verdict",
                                    labels=["tenant", "version", "verdict"]),
        "checks": CounterMetricFamily("evals_check_results", "Stored check results by status",
                                      labels=["tenant", "check", "status"]),
        "label_mismatches": GaugeMetricFamily(
            "evals_label_mismatches", "Runs whose verdict differs from their label, in the "
            "tenant's newest evaluation", labels=["tenant"]),
        "regressions": GaugeMetricFamily(
            "evals_regressions", "Regressions in the comparisons of the tenant's newest "
            "evaluation", labels=["tenant", "base", "new"]),
        "judge_agreement": GaugeMetricFamily(
            "evals_judge_agreement_ratio", "Advisory judge pass or fail against good and bad "
            "labels of labelled examples", labels=["tenant", "model"]),
        "judge_flags": GaugeMetricFamily(
            "evals_judge_flags", "Stored runs the rules passed and the advisory judge failed",
            labels=["tenant", "model"]),
        "jobs": GaugeMetricFamily("evals_jobs", "Jobs by kind and status",
                                  labels=["kind", "status"]),
        "dead": GaugeMetricFamily("evals_dead_letters", "Dead jobs waiting for a maintainer",
                                  labels=["kind"]),
        "judge_spend": CounterMetricFamily(
            "evals_judge_spend_usd", "Judge spend in USD of the stored judge calls (B9)",
            labels=["tenant", "model"]),
        "judge_spend_today": GaugeMetricFamily(
            "evals_judge_spend_today_usd", "Judge spend in USD since the tenant's local "
            "midnight, as the daily limit counts it", labels=["tenant"]),
        "judge_limit": GaugeMetricFamily(
            "evals_judge_limit_usd", "The tenant's daily judge limit in USD, where set",
            labels=["tenant"]),
    }
    for row in rows:
        values = {"runs": (row["tenant_id"], row["a"], row["b"]),
                  "checks": (row["tenant_id"], row["a"], row["b"]),
                  "label_mismatches": (row["tenant_id"],),
                  "regressions": (row["tenant_id"], row["a"], row["b"]),
                  "judge_agreement": (row["tenant_id"], row["a"] or "unknown"),
                  "judge_flags": (row["tenant_id"], row["a"] or "unknown"),
                  "jobs": (row["a"], row["b"]),
                  "judge_spend": (row["tenant_id"], row["a"] or "unknown"),
                  "judge_spend_today": (row["tenant_id"],),
                  "judge_limit": (row["tenant_id"],)}[row["metric"]]
        made[row["metric"]].add_metric(list(values), row["value"])
        if row["metric"] == "jobs" and row["b"] == "dead":
            made["dead"].add_metric([row["a"]], row["value"])
    return list(made.values())


def read(conn):
    """The rows of evals_metrics(), outside any tenant."""
    with conn.transaction():
        return conn.execute("SELECT * FROM evals_metrics() "
                            "ORDER BY metric, tenant_id, a, b").fetchall()


def exposition(conn):
    """The /metrics body in the Prometheus text format."""
    from prometheus_client import CollectorRegistry, generate_latest

    class Snapshot:
        def __init__(self, found):
            self.found = found

        def collect(self):
            return self.found

    registry = CollectorRegistry(auto_describe=False)
    registry.register(Snapshot(families(read(conn))))
    registry.register(histogram())
    return generate_latest(registry)


def allowed(settings, header):
    token = getattr(settings, "metrics_token", None)
    if not token:
        return None   # metrics are off
    sent = header[7:] if header.lower().startswith("bearer ") else ""
    return hmac.compare_digest(sent.encode(), token.encode())


def register(app, auth, conn):
    """The /metrics route and the request timer. Not under /api/v1, and not in the OpenAPI
    description: it is for Prometheus, not for people."""
    from fastapi import Depends, Request
    from fastapi.responses import Response
    from starlette.exceptions import HTTPException

    settings = app.state.settings
    timer = histogram()

    @app.middleware("http")
    async def time_requests(request: Request, call_next):
        start = time.perf_counter()
        response = await call_next(request)
        if request.url.path != "/metrics":
            timer.labels(f"{response.status_code // 100}xx").observe(time.perf_counter() - start)
        return response

    @app.get("/metrics", include_in_schema=False)
    def metrics(request: Request, c=Depends(conn)):
        ok = allowed(settings, request.headers.get("authorization", ""))
        if ok is None:
            raise HTTPException(404, "metrics are off; set EVALS_METRICS_TOKEN")
        if not ok:
            raise HTTPException(401, "send the scraper token as a bearer token",
                                headers={"WWW-Authenticate": "Bearer"})
        from prometheus_client import CONTENT_TYPE_LATEST
        return Response(exposition(c), media_type=CONTENT_TYPE_LATEST)
