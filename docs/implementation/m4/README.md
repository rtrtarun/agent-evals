# M4 Operations: implementation notes

The plan is [milestones/m4-operations.md](../../milestones/m4-operations.md), and the requirements are in [platform-spec.md section 8](../../platform-spec.md#8-m4-operations-jobs-telemetry-alerts). These notes record what was built, stage by stage, and why.

The goal of M4: slow or networked work is retried, visible when it fails, and measured, and teams hear when quality drops.

| Stage | Note | Status |
|---|---|---|
| M4.1 Job queue, retry and dead letters (PL5) | [01-job-queue.md](01-job-queue.md) | Built: leases, backoff, dead letters, retry and discard, S12, and the judge as a job |
| M4.2 Metrics and Grafana (PL6) | [02-metrics.md](02-metrics.md) | Built: `/metrics` behind a scraper token, Prometheus and Grafana in the VM stack, three dashboards as code. ClickHouse (PL6.R4, lower priority) built later in backlog B9 |
| M4.3 OpenTelemetry tracing (PL7) | [03-tracing.md](03-tracing.md) | Built: an `on_event` hook in the core, spans for evaluations, check groups, jobs and judge calls, OTLP export off by default |
| M4.4 Alerts (PL18) | [04-alerts.md](04-alerts.md) | Built: per-tenant rules on seven metrics, with PL28.R4's new cluster (M4.8 added the online pass rate). An evaluator in the worker every minute, and one alert per subject in a window. Audited mutes, email and one webhook as retried jobs, and S13 |
| M4.5 Cost and latency (PL15) | [05-cost-latency.md](05-cost-latency.md) | Built: verdict-free `cost_usd` and `latency_ms` from traces, shown in S2 and S3; judge spend against a daily limit that defers jobs to the tenant's midnight |
| M4.6 Judge calibration and alignment (PL14) | [06-calibration.md](06-calibration.md) | Built: criteria versions named by their text, and an optional rubric per request type. Calibration per model and criteria version, and alignments run as judge jobs. The S5 Judge tab with an agreement chart and the Align view |
| M4.7 Failure clustering (PL28) | [07-clustering.md](07-clustering.md) | Built: `evalsuite/clusters.py`, `reports/clusters.json`, `GET /evaluations/{id}/clusters`, S2 "Group by failure" and the S1 top three |
| M4.8 Online evaluation (PL22) | [08-online.md](08-online.md) | Built: 5% of tagged live traces scored with the same checks (D11 A), from a Langfuse poll in the worker or an OTLP receiver; scores written back to Langfuse, kept apart from offline verdicts, alerted on by day, shown in the S1 online panel |

**M4 close-out (2026-12-26).** All eight stages are built, on pull request #9. Still open:
- `langfuse_export` had no job handler, so PL5 stayed "in progress". The owner approved the Langfuse SDK in the service image. Then [backlog B3](../backlog/03-langfuse-export-job.md) added the handler, and PL5 is built.
- Draft sampling from failure clusters (PL28.R4, lower priority) is not built. Done in [backlog B6](../backlog/06-sampling.md).
- Not checked on real systems:
  - Langfuse and OTLP sources;
  - the VM's Prometheus scrape;
  - DeepEval calls to a provider;
  - a mail server or chat webhook;
  - PL18.T1's five minutes on the VM.

  Each stage note lists what it did not check. Backlog B13 gathered them into one runbook, [real-system-checks.md](../../../deploy/vm/real-system-checks.md), with `deploy/vm/smoke.sh` for the automated part.

## Owner decisions at the start of M4 (2026-12-26)

- M3 is merged (pull request #8), which meets the entry gate's sign-off.
- **The judge job runs DeepEval in the worker.** The service image installs `requirements-judge.txt`, so the worker scores exactly as the CLI's `--judge` does.
- **Dependencies approved:** `prometheus-client==0.27.0`, `opentelemetry-sdk==1.46.2` and `opentelemetry-exporter-otlp-proto-http==1.46.2`. They are added to `requirements-service.txt` with the stages that use them (M4.2, M4.3).
