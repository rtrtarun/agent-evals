# M4.2 Metrics and Grafana (PL6)

**Status: built.** The service serves Prometheus metrics on `/metrics`, behind a scraper token. The VM stack runs Prometheus and Grafana, with three dashboards shipped as code. PL6.R4, Langfuse's ClickHouse as a second data source, was a "should" left out here; backlog B9 built it ([09-spend-costs-clickhouse.md](../backlog/09-spend-costs-clickhouse.md)).

| | |
|---|---|
| Code | [metrics.py](../../../evalservice/metrics.py), [config.py](../../../evalservice/config.py) (`EVALS_METRICS_TOKEN`) |
| Migration | [0017_metrics.sql](../../../evalservice/migrations/0017_metrics.sql) |
| Dashboards | [deploy/grafana/dashboards/](../../../deploy/grafana/dashboards/) (Quality, Judge, Operations), [provision files](../../../deploy/grafana/provisioning/), [check.py](../../../deploy/grafana/check.py) (PL6.T2) |
| Deploy | [docker-compose.yml](../../../deploy/vm/docker-compose.yml) (`prometheus`, `grafana`), [prometheus.yml](../../../deploy/vm/prometheus.yml), `vm.env.example` |
| Dependency | `prometheus-client==0.27.0` in `requirements-service.txt` (owner approval, 2026-12-26) |
| Tests | [test_metrics.py](../../../tests/test_metrics.py) (5), [test_dashboards.py](../../../tests/test_dashboards.py) (4), the `Grafana dashboards` CI job |

## Why

Before M4.2, the only way to see quality over time was to open each evaluation. Nothing showed a longer dead-letter list or slow requests.

## High-level design

```mermaid
flowchart LR
    P["Prometheus<br/>(every 30 s)"] -->|"GET /metrics<br/>Bearer token"| S["service"]
    S -->|"evals_metrics()<br/>aggregates only"| DB[("Postgres")]
    S -.->|"request timer<br/>in process"| S
    G["Grafana<br/>127.0.0.1:3000"] -->|PromQL| P
```

**Counts come from the store at scrape time.** The service and the worker are separate processes, and a restart loses in-memory counters. So every metric except the request histogram is read from Postgres when Prometheus scrapes. A stored run is counted one time, also if it is read many times. Retention lowers the counts, and Prometheus treats that as a counter reset.

**One way across tenants.** A scrape covers every tenant, but `evals_app` sees one tenant at a time, and only `tenants.py` can use the platform role (a test checks). So migration 0017 adds `evals_metrics()`, a `SECURITY DEFINER` function like the job claim. It returns aggregates only: a metric name, at most three bounded label values, and a number.

## Low-level design

### Metrics (PL6.R1)

| Metric | Type | Labels | From |
|---|---|---|---|
| `evals_runs_total` | counter | tenant, version, verdict | stored runs |
| `evals_check_results_total` | counter | tenant, check, status | stored check results, group checks included |
| `evals_label_mismatches` | gauge | tenant | the tenant's newest evaluation |
| `evals_regressions` | gauge | tenant, base, new | comparisons stored with the newest evaluation |
| `evals_judge_agreement_ratio` | gauge | tenant, model | judge results against `good` and `bad` labels of labelled examples. This is `evalsuite.judge.summary.calibration`'s rule: trials and borderline labels are not compared |
| `evals_judge_flags` | gauge | tenant, model | runs the rules passed and the judge failed. Added for the Judge dashboard's "flags" (PL6.R3) |
| `evals_jobs` | gauge | kind, status | every tenant's jobs |
| `evals_dead_letters` | gauge | kind | jobs with status `dead` |
| `evals_request_seconds` | histogram | status (`2xx`, `4xx`, `5xx`) | timed in the service process; `/metrics` itself is not timed |

A metric family with no rows is still declared, so a dashboard shows "no data" instead of an error.

**Bounded labels (PL6.R2).** The labels are tenant, version, verdict, check, status, kind and model, plus base and new (version names) on regressions. There is no case id, run id or text. The request histogram uses the status class, not the route, to stay in that list.

### The route

- `GET /metrics` lives outside `/api/v1` and outside the OpenAPI description.
- It needs `Authorization: Bearer <EVALS_METRICS_TOKEN>`, compared in constant time.
- If the token is unset the route answers 404, so metrics are off by default. A wrong or absent token gets 401, which the SR-4 refusal log records.
- A token shorter than 24 characters stops the service at start.

### Deploy

- **Prometheus** (`prom/prometheus:v3.17.0`):
  - sits on the internal `metrics` network only, with no published port and no route out;
  - scrapes `service:8001/metrics` every 30 s and keeps 90 days;
  - reads the token from a Compose secret built from `EVALS_METRICS_TOKEN`, so the token is in no file in the repository.
- **The service** now joins the `metrics` network. `EVALS_ALLOWED_HOSTS: service` lets the Host check (SR-2) accept Prometheus's requests.
- **Grafana** (`grafana/grafana:13.4.1`):
  - publishes only on `127.0.0.1:3000`; reach it with `ssh -L 3000:127.0.0.1:3000`;
  - is on the `metrics` network, plus a `grafana` network only so its port can be published;
  - has sign-up, anonymous access, analytics, update checks and plugin preinstall off;
  - its admin password is `GRAFANA_ADMIN_PASSWORD` in `vm.env`;
  - its data source and dashboards are provisioned read-only, so they are changed in the repository, not in Grafana.

### Dashboards (PL6.R3)

| Dashboard | Panels |
|---|---|
| Quality | stored runs by verdict; label mismatches; regressions; pass rate by version; check failure rate (FAIL or PARTIAL of applicable) |
| Judge | agreement with labels; judge flags on rule passes; judge jobs by status; dead judge jobs |
| Operations | jobs by kind and status; dead letters; request latency p50 and p95; requests by status class |

Quality and Judge have a tenant variable. Every panel names the data source by its fixed uid, `prometheus`.

## Tests

| Test | Shows |
|---|---|
| PL6.T1 `test_pl6_t1_runs_total_sums_to_55_split_34_14_7` | After the samples are stored, `evals_runs_total` sums to 55: 34 PASS, 14 FAIL, 7 BORDERLINE |
| `test_pl6_r1_every_metric_is_reported_from_the_store` | Mismatches 0; regressions equal the stored comparison's; FAIL check counts equal the store's |
| `test_pl6_r1_jobs_dead_letters_and_judge_agreement` | Job and dead-letter gauges; agreement 0.5 when the judge passes one good and one bad example; a trial run counts as a flag and not in agreement |
| PL6.R2 `test_pl6_r2_labels_are_bounded_and_name_no_case_or_run` | Label names stay in the list. No label value is a stored case id or run id |
| `test_metrics_need_the_scraper_token_and_are_off_without_one` | 401 without, or with a wrong, token; 404 when unset; not in OpenAPI; a short token refused |
| `test_dashboards.py` (standard library) | Three dashboards, one data source uid, only exported metrics, no group by an unbounded label |
| PL6.T2, CI job `Grafana dashboards` | A Grafana container loads the provision files, and `check.py` finds every dashboard and no absent data source |

## Not done

- PL6.R4 (lower priority): Langfuse's ClickHouse as a second data source. It needs a Grafana plugin and access to Langfuse's database, which the VM stack does not run. Built later in backlog B9, with a read-only ClickHouse user ([09-spend-costs-clickhouse.md](../backlog/09-spend-costs-clickhouse.md)).
- Grafana alerts: alerts are M4.4, in the service (PL18).
- No screenshot from a real VM yet; the exit checklist asks for one.
