# M4 Operations: implementation plan

**Status: built.** M4.1 to M4.8 are built. The owner approved the Langfuse SDK in the service image. Then the last job kind, `langfuse_export`, got its handler in [backlog B3](../implementation/backlog/03-langfuse-export-job.md), so PL5 is built.

See [implementation/m4](../implementation/m4/README.md). What each feature must do is in [platform-spec.md section 8](../platform-spec.md#8-m4-operations-jobs-telemetry-alerts). This page says how to build it.

| | |
|---|---|
| Goal | Slow or networked work (judge, export, import, online scoring) is retried, visible when it fails, and measured. Teams are told when quality drops. |
| Features | PL5, PL6, PL7, PL18, PL15, PL14 (with R4–R6), PL28 and PL22. D14 A moved PL22 here. |
| Screens | S12, S13, the S5 judge tab, the S2 cluster view and the S1 online panel |
| Runs where | The M2 service on the VM, plus Prometheus and Grafana |
| New runtime dependencies | `evalservice/` only: `prometheus-client` and the OpenTelemetry SDK with its OTLP exporter |
| Rough size | 10 engineer-weeks |

---

## 1. Entry gate

| Item | Needed for | Status |
|---|---|---|
| Owner signs off M2 (and M3, or runs M4 alongside it) | Everything | **Done:** M3 merged as pull request #8 (2026-12-25) |
| D9 Alert channels | M4.4 | **Decided: A, email and one generic webhook** |
| D10 A judge rubric per request type | M4.6 | **Decided: A, each rubric a new criteria version** |
| D14 Move online evaluation (PL22) to M4 | M4.8 | **Decided: A** |
| D11 Online sampling rate | M4.8 | **Decided: A, 5% of traces, at most 10,000 a day per tenant** |
| Dependencies: `prometheus-client`, `opentelemetry-sdk`, `opentelemetry-exporter-otlp` | M4.2, M4.3 | **Approved** (2026-12-26): `prometheus-client==0.27.0`, `opentelemetry-sdk==1.46.2`, `opentelemetry-exporter-otlp-proto-http==1.46.2`; pinned with M4.2 and M4.3 |
| The judge job's runtime | M4.1 | **Decided** (2026-12-26): DeepEval in the worker; the image installs `requirements-judge.txt` |

**Carried over from M3** (owner decisions at the M3 close-out, 2026-12-25):

- **OpenAI and Ollama for synthetic drafts (PL17).** Built in [backlog B4](../implementation/backlog/04-model-providers.md). Each needs its own structured-output call. Ollama must not get a general exception to the private-address check (SR-7). The worker can call only one endpoint that the operator configures. Examples are an `OLLAMA_BASE_URL` pinned to `127.0.0.1`, or a Compose service name. It never calls a host that a tenant supplies.
- **Langfuse prompt management for the version map (PL16.R1).** `versions.json` meets PL16.R1 and works offline. Built in [backlog B5](../implementation/backlog/05-langfuse-prompts.md): a command writes `versions.json` from Langfuse prompt labels.

---

## 2. Design choices

- **Grading is never queued.** It stays in the request, because it needs no network (PL5.R1). Only judge, export, import, online scoring and draft generation are jobs.
- **Randomness only where it cannot touch results.** Retry jitter uses randomness. Nothing random reaches a verdict, a report or a cluster.
- **The core gets one optional hook.** `evalsuite.api.evaluate_cases` takes `on_event=None`, a callback called at the start and end of each check group and judge call. The default does nothing, so the core stays standard library only and its output is unchanged. The service uses the hook for spans and metrics.
- **The cluster code is core code.** `evalsuite/clusters.py` is deterministic and standard library only, so the CLI, the service and the pytest plugin share it. Its output goes to `clusters.json` next to the report, never into `report.json`.
- **An absent advisory result is `missing`.** A dead judge job shows the judge as `missing`, never as a pass or a fail (PL5.R6).

---

## 3. Work packages

### M4.1 Job queue, retry and dead letters (PL5)

**Covers** PL5.R1–R7, PL5.T1–T3. **Size** 6 days. **Builds on** M3.0's job table. **Status: built** ([01-job-queue.md](../implementation/m4/01-job-queue.md)). The judge key also names the evaluation and provider. The `langfuse_export` handler came in backlog B3.

**Build**

1. Leases: a worker claims a job with `SELECT … FOR UPDATE SKIP LOCKED` and sets `lease_until = now() + lease`. A sweeper returns jobs whose lease has passed to `queued` (PL5.R7).
2. Retry: on error, `attempts += 1`, and `next_attempt_at = now() + min(cap, base × 2^attempts) × random(0.5, 1.0)`.
   - Defaults: base 2 s, cap 5 min, 6 tries, set for each job kind (PL5.R2).
   - Every error is appended to `job_errors` (PL5.R4).
3. Idempotency: every job kind declares how its key is built (PL5.R3).
   - judge: case, run, model and criteria version, which matches the current judge cache key;
   - export: version and results hash, which matches the current Langfuse run name;
   - import: source and trace id.
4. After the last try the job becomes `dead`. `POST /jobs/{id}/retry` sets it back to `queued` and sets its tries to zero; `POST /jobs/{id}/discard` sets it to `discarded`. Both are maintainer actions and are audited (PL5.R5).
5. The judge moves from the request to a `judge` job. Until the job finishes, the run shows the judge as `pending`, and after it dies, as `missing` (PL5.R6).
6. Screen S12 lists jobs by kind and status, and dead letters with every error. Retry and discard buttons are shown to maintainers.

**Tests:**

- PL5.T1: start a worker as a subprocess. Kill it during a judge job (the fake judge sleeps). Then check that a second worker finishes the job exactly one time.
- PL5.T2: a job that always fails is `dead` after 6 tries, with 6 errors kept. Time is faked so the test runs in seconds.
- PL5.T3: with the judge job dead, the run's judge is `missing` and the stored report is byte-identical.

### M4.2 Metrics and Grafana (PL6)

**Covers** PL6.R1–R4, PL6.T1–T2. **Size** 4 days. **Status: built** ([02-metrics.md](../implementation/m4/02-metrics.md)), except R4 (lower priority). Counts are read from the store at scrape time, through one aggregate-only function.

**Build**

1. `/metrics` on the service, behind a scraper token: every metric listed in PL6.R1.
2. Labels are bounded: tenant, version, verdict, check, status, kind and model only. A test fails if any label value looks like a case or run id (PL6.R2).
3. `deploy/grafana/` holds three dashboards as JSON (Quality, Judge, Operations) and a provision file. Prometheus and Grafana are added to `deploy/vm/` compose, bound to localhost (PL6.R3).
4. Lower priority: Langfuse's ClickHouse as a second data source for score trends (PL6.R4).

**Tests:**

- PL6.T1: after grading the samples, `evals_runs_total` sums to 55, split 34, 14 and 7.
- PL6.T2: a CI job starts Grafana in Docker and provisions the dashboards. Then it checks that the API reports no absent data source.

### M4.3 OpenTelemetry tracing (PL7)

**Covers** PL7.R1–R4, PL7.T1–T2. **Size** 3 days. **Status: built** ([03-tracing.md](../implementation/m4/03-tracing.md)). A job carries the trace context of the request that queued it, so the judge work for an evaluation is one trace.

**Build**

1. In the service, the `on_event` hook makes one span for each evaluation (PL7.R1). It has child spans for each check group, judge call, export and import.
2. Attributes are `case.id`, `version`, `verdict` and `tenant`. Response text and inventory are never span attributes (PL7.R4); a test inspects every attribute key.
3. Export goes over OTLP to the configured collector, and Langfuse's OTLP endpoint can be that collector (PL7.R2).

**Tests:**

- PL7.T1: an in-memory exporter sees one trace with a span per judge call.
- PL7.T2: `report.json` is byte-identical with tracing on and off.

### M4.4 Alerts (PL18)

**Covers** PL18.R1–R3, PL18.T1–T2. **Size** 4 days. **Needs** D9. **Status: built** ([04-alerts.md](../implementation/m4/04-alerts.md)).

The evaluator runs in the worker, not in a separate scheduler process. Each send is a job. Because of this, the worker tries a failed send again, and it ends as a dead letter. The five-minute check on the VM is not done.

**Build**

1. `alert_rules` for each tenant (PL18.R1). A rule watches one of these:
   - a new regression;
   - a pass rate below a threshold;
   - a label mismatch above zero;
   - a new unknown tool in imports;
   - dead letters above zero;
   - a decrease in judge agreement;
   - a new failure cluster (from PL28).
2. An evaluator runs every minute in the scheduler process. It reads the stored data, not Prometheus, so rules work per tenant.
3. Channels are email (SMTP) and a webhook. The webhook covers chat tools. Each alert links to the screen that explains it, such as S4 for a regression (PL18.R2).
4. Alerts are grouped by rule and subject in a window. Mutes have an end time and are audited (PL18.R3).
5. Screen S13 shows rules, recent alerts and mutes.

**Tests:**

- PL18.T1: grade a fixture version with a planted regression. One alert fires in one evaluator cycle, with a link to S4. The exit criterion permits five minutes. A check on the VM also examines this.
- PL18.T2: a muted rule fires nothing until the mute ends; time is faked.

### M4.5 Cost and latency (PL15)

**Covers** PL15.R1–R3, PL15.T1–T2. **Size** 3 days. **Status: built** ([05-cost-latency.md](../implementation/m4/05-cost-latency.md)). The judge limit is a per-tenant setting next to the hourly evaluation limit.

**Build**

1. The trace mapper from M3.2 reads cost and latency into the run result's `cost_usd` and `latency_ms`. The sources are OpenTelemetry `gen_ai.usage.*` and Langfuse cost fields. They are *verdict-free* (PL15.R1).
2. S2 and S3 show them next to the verdict, never inside it (PL15.R2).
3. Judge jobs record token usage times a price table in configuration. The worker checks the tenant's daily judge limit before each call. At the limit, it moves the job to the next day. It does not fail the job (PL15.R3).

**Tests:**

- PL15.T1: verdicts are identical with and without cost data.
- PL15.T2: at the limit, judge jobs wait and run after midnight in the tenant's time zone; time is faked.

### M4.6 Judge calibration and alignment (PL14)

**Covers** PL14.R1–R6, PL14.T1–T2. **Size** 5 days. **Decided** D10 A for R3. **Status: built** ([06-calibration.md](../implementation/m4/06-calibration.md)). Calibration is computed from the stored, insert-only judge results rather than copied into a table. Alignment results are kept apart from the run's own judge result.

**Build**

1. Store the calibration table of every judged evaluation, keyed by model and criteria version. An importer loads the committed `reports/judge-ollama/report.json` (PL14.R1).
2. The S5 Judge tab charts agreement over time (PL14.R2). It lists the runs where the judge disagrees, with reasons.
3. Alignment workflow (PL14.R4):
   - A maintainer picks labelled runs and enters a candidate criteria text.
   - That is saved as a new criteria version, never edited in place (PL14.R5).
   - Judge jobs run the candidate.
   - The "Align" view shows agreement, precision and recall for `fail`, and the runs each version gets wrong, side by side.
4. `CRITERIA_VERSION` in `evalsuite/judge/base.py` becomes a lookup from stored criteria versions. The cache key already includes it.
5. Nothing in alignment touches verdicts (PL14.R6). The Align view repeats the "advisory" label.
6. A rubric per request type, each saved as its own criteria version (PL14.R3; D10 A makes this part of M4).

**Tests:**

- PL14.T1: an import of the Ollama run shows 18 of 23 agreements and the same 5 disagreements as [judge-results.md](../judge-results.md).
- PL14.T2: two criteria versions on the same set give two agreement tables, and the run verdicts are identical. The judge is a fake.

### M4.7 Failure clustering (PL28)

**Covers** PL28.R1–R4, PL28.T1–T2. **Size** 3 days. **Status: built** ([07-clustering.md](../implementation/m4/07-clustering.md)). R4 (lower priority): the new-cluster alert is built in M4.4; sampling from clusters was left to M4.8 and built in [backlog B6](../implementation/backlog/06-sampling.md).

**Build**

1. `evalsuite/clusters.py`, `cluster(groups, base=None)`:
   - Normalise each failed or partial reason: disk ids become `<DISK>`, numbers become `<N>`, and quoted text becomes `<TEXT>`.
   - Group by check id and normalised reason. Sort by size (largest first), then check id, then reason (PL28.R1, R2).
2. Each cluster lists its size, the versions it appears in, and `new: true` when it is absent from `base` (PL28.R3).
3. `python -m evalsuite run` writes `reports/clusters.json`. That changes the committed reports folder one time: it adds one file. `report.json` and `report.md` stay as they are.
4. The service exposes `GET /evaluations/{id}/clusters`. S2 gets "Group by failure", and S1 shows the top three clusters.
5. Lower priority: feed PL18's "new cluster" rule and PL21's sampling (PL28.R4).

**Tests:**

- PL28.T1: a fixture with `disk-101` and `disk-103` reasons gives one cluster.
- PL28.T2: two cluster runs on the same report are byte-identical.
- Run the safety-guard subagent; this touches `evalsuite/`.

### M4.8 Online evaluation (PL22)

**Covers** PL22.R1–R4, PL22.T1–T2. **Size** 6 days. **Needs** M4.1 and M3.2. Moved here by D14 A. **Status: built** ([08-online.md](../implementation/m4/08-online.md)). The poll runs in the worker's tick, as M4.4's evaluator does, not in a scheduler process.

The OTLP receiver scores in the request, so only Langfuse traces become `online_score` jobs. A trace needs a `request_type:<type>` tag before the platform grades it.

**Build**

1. **Sampling is deterministic.** A trace is in the sample when `sha256(trace_id) mod 10000 < rate × 10000`. Because of this, the sample always has the same traces. D11 A sets 5%, at most 10,000 a day for each tenant.
2. A scheduler process polls new traces per tenant, from Langfuse or from an OTLP receiver. It applies that rate and queues `online_score` jobs.
3. The job maps the trace with M3.2's mapper. The inventory comes from the tool results recorded in the trace, then the job calls `evalsuite.api.evaluate_case` (PL22.R1).
4. Scores go to an `online_scores` table (PL22.R3). The worker also writes them back to the trace in Langfuse: `online.verdict` and one score for each check.
5. Failed traces feed PL18's alerts and PL21's sampling as draft candidates (PL22.R4).
6. Online scores are labelled `online` everywhere and kept in their own table, never mixed into offline verdict counts (PL22.R2).
7. The S1 online panel shows the online pass rate by day and the worst checks, labelled "online: the inventory is what the assistant saw".

**Tests:**

- PL22.T1: a replayed live trace gets the same check results as the same content graded offline.
- PL22.T2: plant a drop in a fixture stream and see one alert.
- Sampling picks the same trace ids on two runs.

---

## 4. Order and pull requests

| PR | Work packages | Merge after |
|---|---|---|
| 1 | M4.1 jobs, retry, dead letters, S12; judge becomes a job | Entry gate |
| 2 | M4.7 failure clusters (core) | none |
| 3 | `on_event` hook in the core, M4.3 tracing | none |
| 4 | M4.2 metrics and dashboards | PR 1 |
| 5 | M4.5 cost and latency | PR 1 |
| 6 | M4.6 calibration and alignment, S5 judge tab | PR 1, D10 |
| 7 | M4.4 alerts, S13 | PRs 2, 4, D9 |
| 8 | M4.8 online evaluation, S1 online panel | PRs 1, 7; M3's trace import |
| 9 | Docs and close-out | All |

## 5. Exit checklist

| Exit criterion ([spec](../platform-spec.md#8-m4-operations-jobs-telemetry-alerts)) | How it is shown |
|---|---|
| 1. A killed worker loses no job | PL5.T1 |
| 2. A job that always fails reaches dead letters, shows in S12 and retries by hand | PL5.T2, plus a manual retry on the VM |
| 3. Grafana shows verdicts by check per tenant | PL6.T1, PL6.T2, plus a screenshot from the VM |
| 4. A planted regression alerts in five minutes | PL18.T1 on the VM |
| 5. Clusters identical across two runs | PL28.T2 |
| 6. Online scores appear, labelled "online", and a planted drop alerts | PL22.T1, PL22.T2 |
| Core rules | `report.json` byte-identical with tracing, jobs and cost data on or off (PL7.T2, PL15.T1, PL5.T3) |

## 6. Risks

| Risk | Effect | Mitigation |
|---|---|---|
| Duplicate work after a lease expires | A judge call is paid for twice | Idempotency keys and the judge cache; the second run finds the cached result |
| High-cardinality metric labels | Prometheus memory grows | Bounded label list and a test |
| Alert storms | People mute everything | Grouping windows, mutes with an end time, one alert per rule and subject |
| Judge spend runs away during alignment | Cost overrun | The daily limit from PL15.R3 applies to alignment jobs too |
| The `on_event` hook changes core output | Determinism breaks | The default does nothing; PL7.T2 compares reports with and without it |
| Online inventory is wrong | Live scores mislead | The "online" label everywhere; online scores never count as verdicts |

## 7. Not in M4

Kubernetes and automatic scale (M5).
