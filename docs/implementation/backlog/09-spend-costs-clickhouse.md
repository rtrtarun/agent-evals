# B9 Spend metric, cost and latency per version, Langfuse's ClickHouse in Grafana (PL6.R4, PL15)

**Status: built.** Three leftovers of M4.2 and M4.5:

- `/metrics` reports judge spend: in total, from each tenant's local midnight, and the daily limit.
- `GET /api/v1/evaluations/{id}/costs` sums the assistant's recorded cost and latency per version. S2 shows the result under the runs.
- Grafana gains Langfuse's ClickHouse as a second data source (PL6.R4), with a score-trend dashboard. It reads as a ClickHouse user that can only read the `scores` table.

| | |
|---|---|
| Spend metric | Migration [0029_spend_metrics.sql](../../../evalservice/migrations/0029_spend_metrics.sql) (`evals_metrics()` gains three rows); three families in [metrics.py](../../../evalservice/metrics.py); two panels on the Judge dashboard |
| Cost and latency | `cost_summary` in [store.py](../../../evalservice/store.py); `VersionCost` in [schemas.py](../../../evalservice/schemas.py); the route in [app.py](../../../evalservice/app.py); `useCosts` and the table on S2 ([Runs.tsx](../../../web/src/pages/Runs.tsx)) |
| ClickHouse | [langfuse-clickhouse.yml](../../../deploy/grafana/provisioning/datasources/langfuse-clickhouse.yml) (data source); [langfuse.json](../../../deploy/grafana/dashboards/langfuse.json) (dashboard); [clickhouse-grafana-user.xml](../../../deploy/langfuse/clickhouse-grafana-user.xml) and [docker-compose.grafana.yml](../../../deploy/langfuse/docker-compose.grafana.yml) (the read-only user and the shared network); the pinned plugin and the variables in [docker-compose.yml](../../../deploy/vm/docker-compose.yml) and [vm.env.example](../../../deploy/vm/vm.env.example) |
| Checks | `--queries` in [check.py](../../../deploy/grafana/check.py); the seed [testdata/langfuse-scores.sql](../../../deploy/grafana/testdata/langfuse-scores.sql); the Grafana job in [evals.yml](../../../.github/workflows/evals.yml) |
| Tests | 1 in [test_metrics.py](../../../tests/test_metrics.py) and 1 in [test_team.py](../../../tests/test_team.py), both Postgres; 1 in [test_dashboards.py](../../../tests/test_dashboards.py); 2 web tests in [pages.test.tsx](../../../web/src/pages/pages.test.tsx) |

## 1. Why

- **Spend.** M4.5 capped judge spend per tenant per day. The cap was only visible in the admin list. An operator was not able to graph it or alert before a tenant hit it.
- **Cost and latency.** M4.5 stored the assistant's cost and latency on each run and showed them per run. To compare two prompt versions on cost, a person added them up by hand.
- **Score trends.** The Langfuse export (B3) and the annotation-queue mirror (B8.2) put scores in Langfuse. Langfuse keeps them in ClickHouse. PL6.R4 asks for Grafana to read them there, beside the service's own metrics.

## 2. Spend in `/metrics`

| Metric | Type | Labels | Value |
|---|---|---|---|
| `evals_judge_spend_usd_total` | counter | tenant, model | USD of every stored judge call. A call with no price adds 0 |
| `evals_judge_spend_today_usd` | gauge | tenant | USD from the tenant's local midnight, computed as the daily limit computes it (`spend.py`) |
| `evals_judge_limit_usd` | gauge | tenant | The daily limit, only where one is set |

- Like every other number, they come from `evals_metrics()` at scrape time. Migration 0029 replaces the function with the same body plus three `UNION ALL` parts. 0017 is not edited.
- Labels stay bounded (PL6.R2): tenant and model only.
- Retention deletes old `judge_spend` rows, so the counter can fall. Prometheus reads that as a reset, as it already does for the run counters.
- The Judge dashboard shows today's spend against the limit, and spend per day by model (`increase(…[1d])`).

## 3. Cost and latency per version

`GET /api/v1/evaluations/{eid}/costs` (`read`) returns one row per version:

| Field | Meaning |
|---|---|
| `runs` | Runs of the version |
| `cost_runs`, `cost_usd_total`, `cost_usd_mean` | Runs with a recorded cost, and their sum and mean (6 decimals) |
| `latency_runs`, `latency_ms_p50`, `latency_ms_p95`, `latency_ms_max` | Runs with a recorded latency, and the median, 95th percentile and maximum |

- The percentiles are `percentile_disc`: each is a value some run recorded, by nearest rank. No figure is interpolated.
- A run without a value is left out of that value's figures, and the counts say how many had one. With nothing recorded, the figures are null.
- **Still verdict-free (PL15.R1).** No check reads cost or latency, and `report.json` is unchanged. The summary is computed from stored runs at read time. That keeps the decision recorded in M4.5: the report's shape does not change.
- **S2** shows the table under the runs list only when some run has a cost or a latency. The numbers are the API's; the page formats them and computes nothing.

## 4. Langfuse's ClickHouse in Grafana (PL6.R4)

```mermaid
flowchart LR
    G["Grafana (VM stack)<br/>grafana-clickhouse-datasource 4.26.0"] -->|"network agent-evals-langfuse<br/>HTTP 8123, user grafana"| C[("Langfuse's ClickHouse<br/>scores table")]
    E["export (B3), mirror (B8.2),<br/>reviewers in Langfuse"] --> L["Langfuse"] --> C
```

- **The plugin** is pinned to `grafana-clickhouse-datasource@4.26.0` with `GF_PLUGINS_PREINSTALL_SYNC`. Grafana downloads it from grafana.com on the first start, into `grafana_data`.
  - `GF_PLUGINS_PREINSTALL` is empty, so none of Grafana's default plugins are fetched.
  - Auto-update is off.
  - The old `GF_PLUGINS_PREINSTALL_DISABLED=true` had to go: it also stops the pinned install. A test container showed this.
- **The user.** `clickhouse-grafana-user.xml` adds a `grafana` user to Langfuse's ClickHouse:
  - its password comes from `GRAFANA_CLICKHOUSE_PASSWORD`;
  - its only grant is `SELECT ON default.scores`;
  - its profile is `readonly = 2`. That permits query settings but no write or DDL, with 30 s and 100,000 rows per query.
- **The network.** `docker-compose.grafana.yml` mounts that file and joins ClickHouse to `agent-evals-langfuse`, a network the VM stack creates for Grafana. No port is published. Start the VM stack first.
- **The data source** has the fixed uid `langfuse-clickhouse` and reads `LANGFUSE_CLICKHOUSE_HOST`, `_PORT`, `_USER` and `_PASSWORD`. Unset, it exists and its panels say they cannot connect. The other dashboards are not affected.
- **The dashboard** "Langfuse score trends" has a project picker (the project ids in `scores`) and five panels:
  - run verdicts per interval;
  - the label match rate;
  - the mean score per check;
  - the advisory judge score;
  - reviewer scores from annotation queues (`source = 'ANNOTATION'`).
- **The queries.** Every query reads `scores FINAL`, with `is_deleted = 0`, the chosen project and the time range. Time is when the score reached Langfuse, not when the run was graded.

## 5. Alternatives

- **Pull the scores into the service's Postgres.** That is a second copy, with a sync job to keep current. PL6.R4 asks for a read in place.
- **Prometheus metrics from Langfuse.** Langfuse does not export scores as metrics.
- **Langfuse's default ClickHouse user.** It can write and drop tables. A read-only user limited to one table costs one XML file.
- **A cost summary in `report.json`.** Rejected in M4.5, and still rejected: it changes the report's shape and its hash.
- **Interpolated percentiles.** They show latencies that no run had.

## 6. Verification

| Test | Shows |
|---|---|
| `test_b9_judge_spend_today_and_the_daily_limit` (Postgres) | The counter sums every call by model (an unpriced call adds 0); today's gauge leaves out a call from two days ago; the limit gauge shows the limit |
| `test_pl15_b9_cost_and_latency_per_version` (Postgres) | For each version: the counts, sum and mean of the costs (one run has no cost). Also p50, p95 and max as the nearest-rank values of the runs listing. 404 for an unknown evaluation; nulls when nothing was recorded |
| `test_pl6_r4_clickhouse_queries_read_scores_of_one_project_only` | Every panel query is a `SELECT` from `scores` only, filters by the quoted project, `is_deleted = 0` and the time range; the variable lists project ids |
| The other `test_dashboards.py` tests | Four dashboards; each panel names its board's data source; every Prometheus metric named is exported, the new ones included |
| Web | The table shows the API's figures, formatted; it is hidden when nothing is recorded |
| PL1.T1, PL2.T1 in `test_team.py` | The new route is 404 for another tenant's evaluation and open to every role with `read` |
| CI, Grafana job | ClickHouse 26.3.62.3 (the image Langfuse v4.105.0 pins), with the read-only user and Langfuse's own `scores` DDL. The user reads `scores`, and its `INSERT` is refused. Grafana 13.4.1 installs the plugin and loads the four dashboards with no absent data source. `check.py --queries project=ci-project` runs all six ClickHouse queries through Grafana, and each returns rows |

Run by hand on the development machine before the push, with the same containers:

- the read-only user refuses `INSERT` and `CREATE TABLE`, and a wrong password;
- the verdict panel returns one series per verdict;
- another project returns nothing, and so does a project name with a quote;
- a crafted value with a backslash and a quote breaks the query with a syntax error and reads nothing;
- with the four variables unset, Grafana still loads all four dashboards, and the only plugin it downloads is ClickHouse.

## 7. Limits

- **Not run against a live Langfuse.** The table is Langfuse's own DDL at v4.105.0, and the rows are made up. Later Langfuse migrations only add columns.
- **Every project is visible.** Anyone signed in to Grafana can pick any project in Langfuse's ClickHouse. Grafana is the operator's tool, on the VM's loopback. The ClickHouse user is the boundary: it reads `scores` and nothing else.
- **Same machine only.** The network setup assumes Langfuse and the VM stack run on one Docker host. Elsewhere, point `LANGFUSE_CLICKHOUSE_HOST` at a reachable address and set up TLS. The data source is `secure: false`.
- **Internet on first start.** The plugin download needs access to grafana.com. An offline VM must copy the plugin into `grafana_data/plugins` by hand.
