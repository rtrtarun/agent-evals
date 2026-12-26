# M4.3 OpenTelemetry tracing (PL7)

**Status: built.** The service and the worker send OpenTelemetry traces over OTLP when an endpoint is set. Each evaluation is one trace, and judging an evaluation is one trace with a span per judge call. Tracing is off by default.

| | |
|---|---|
| Code | [tracing.py](../../../evalservice/tracing.py); the hook in [engine.py](../../../evalsuite/engine.py), [judge/base.py](../../../evalsuite/judge/base.py) and [api.py](../../../evalsuite/api.py); spans in [app.py](../../../evalservice/app.py), [jobs.py](../../../evalservice/jobs.py) and [judging.py](../../../evalservice/judging.py) |
| Deploy | `OTEL_EXPORTER_OTLP_ENDPOINT` and `OTEL_EXPORTER_OTLP_HEADERS` on `service` and `worker` in [docker-compose.yml](../../../deploy/vm/docker-compose.yml), and in `vm.env.example` |
| Dependencies | `opentelemetry-sdk==1.46.2` and `opentelemetry-exporter-otlp-proto-http==1.46.2` in `requirements-service.txt` (owner approval, 2026-12-26). The core suite needs neither |
| Tests | [test_tracing.py](../../../tests/test_tracing.py) (11: 7 run on the standard library, 4 need the SDK and the test database) |

## Why

The metrics from M4.2 say how many runs failed. They do not say where one slow evaluation or one stuck judge request spent its time. A trace does, without putting any recorded text into telemetry.

## High-level design

```mermaid
flowchart LR
    R["POST /evaluations"] -->|"on_event"| E["evaluation span<br/>check_group spans"]
    Q["POST /evaluations/{id}/judge<br/>judge.queue span"] -->|"traceparent in<br/>the job payload"| J[("jobs")]
    J --> W["worker: job judge span<br/>judge span"]
    E & W -->|"OTLP/HTTP"| C["collector or Langfuse"]
```

**A hook in the core, spans in the service.** `evalsuite` stays standard library only. `engine.evaluate`, `judge.apply` and `api.evaluate_cases` take an optional `on_event(event, phase, info)`. The default does nothing. `info` holds the case id, the version, the judge model and, at the end of a check group, its verdict. The hook sees no recorded text, and it cannot change a result: it gets a copy of ids, not the group. The service turns the events into spans.

**A job joins the trace that queued it.** `jobs.enqueue` stores the current W3C `traceparent` in the job's payload, under `_traceparent`, after the idempotency key is computed. So the same work queued with tracing on and off is still one job. `run_one` takes `_traceparent` out of the payload before the handler sees it, and starts the `job <kind>` span under that parent. A job queued with tracing off has no parent and starts its own trace.

**Off by default (PL7.R2).** `tracing.setup` starts a tracer only when `OTEL_EXPORTER_OTLP_ENDPOINT` or `OTEL_EXPORTER_OTLP_TRACES_ENDPOINT` is set, and `OTEL_SDK_DISABLED` is not `true`. The OTLP exporter reads the standard variables itself, including `OTEL_EXPORTER_OTLP_HEADERS`. Spans are batched and flushed when the process exits. The tracer provider is kept in `tracing.py`, not set globally, so tests can start and stop it.

## Low-level design

### Spans (PL7.R1)

| Span | Where | Parent | Attributes |
|---|---|---|---|
| `evaluation` | `POST /api/v1/evaluations` | none (a new trace) | `tenant`, `evaluation.id` |
| `check_group` | `on_event`, one per case and version | `evaluation` | `case.id`, `version`, `verdict` |
| `judge.queue` | `POST /api/v1/evaluations/{id}/judge` | none (a new trace) | `evaluation.id`, `tenant` |
| `job <kind>` | `jobs.run_one`, every job kind | the request that queued it | `job.kind`, `job.id`, `tenant` |
| `judge` | the judge handler, around the model call | `job judge` | `evaluation.id`, `case.id`, `version`, `judge.provider`, `judge.model` |

Trace imports and synthetic drafts are covered by their `job trace_import` and `job synthetic_drafts` spans. There is no export job handler yet (`langfuse_export` is a reserved kind), so there is no export span.

The CLI's `--judge` also calls `on_event` for each model call. The CLI does not trace; the event is there for the service and for callers of `evalsuite.api`.

### Attributes (PL7.R4)

`tracing.clean` keeps only keys in `tracing.ATTRIBUTES`:

`case.id`, `version`, `verdict`, `tenant`, `evaluation.id`, `job.id`, `job.kind`, `job.status`, `judge.model`, `judge.provider`, `runs`.

It also keeps only strings, numbers and booleans. Response text, inventory, prompts, keys and any other recorded value are dropped, whatever a caller passes. Every span goes through `clean`, including attributes set when a span ends.

### Report stays the same (PL7.R3)

Nothing in `tracing.py` writes to a report or a stored row other than the job payload. Trace ids and times are never in `report.json`, the stored report or a judge result. The job payload is not returned by the API.

### Langfuse as the backend (PL7.R2)

Langfuse accepts OTLP/HTTP at `https://LANGFUSE-HOST/api/public/otel`. Set:

```
OTEL_EXPORTER_OTLP_ENDPOINT=https://LANGFUSE-HOST/api/public/otel
OTEL_EXPORTER_OTLP_HEADERS=Authorization=Basic%20<base64 of public-key:secret-key>
```

The exporter adds `/v1/traces` to the endpoint.

## Tests

| Test | Shows |
|---|---|
| PL7.T2, core: `test_the_result_is_the_same_with_and_without_a_hook` | The evaluation result is byte-identical with a hook and without one |
| PL7.R1: `test_each_check_group_has_a_start_and_an_end_with_its_verdict` | One start and one end per group, in order. Start info is the case id and version; end adds the verdict |
| PL7.R1: `test_a_judge_call_is_heard_and_a_cache_hit_is_not` | An event per model call, none for a cached score |
| `test_the_end_of_a_failed_judge_call_is_still_heard` | A failed call still ends its event, so no span stays open |
| `test_a_check_group_that_raises_still_ends_its_event` | Added in M4.7 after the safety-guard review: a check that raises still ends its group's event, without a verdict |
| PL7.R4: `test_only_listed_ids_and_plain_values_are_kept` | `clean` drops response text, inventory, nested values and `None` |
| PL7.R2: `test_tracing_is_off_without_an_endpoint` | No endpoint, or `OTEL_SDK_DISABLED=true`: no tracer, no hook, no traceparent |
| PL7.T1: `test_an_evaluation_and_its_judging_are_traces_with_a_span_per_judge_call` | An in-memory exporter sees one `evaluation` trace with its `check_group` children. After queueing the judge and running the worker, every `job judge` and `judge` span is in the `judge.queue` trace, with one `judge` span per job |
| PL7.R4: `test_span_attributes_are_ids_names_and_verdicts_only` | Every attribute key of every exported span is in the list |
| PL7.T2, service: `test_the_stored_report_is_the_same_with_tracing_on_and_off` | The report built for storage is byte-identical with tracing on and off |
| PL7.R3: `test_the_trace_context_is_not_part_of_a_jobs_key_or_its_payload` | Queueing the same payload with tracing on, then off, is one job. The handler gets the payload without `_traceparent` |

A smoke test outside the suite started a local HTTP receiver and a traced process with `OTEL_EXPORTER_OTLP_ENDPOINT` set. It checked that the receiver got a protobuf `POST /v1/traces` with the decoded `Authorization` header and both spans, and that a `response` attribute was not in the body.

## Not verified

- Export to a live Langfuse or a real collector. The Langfuse endpoint and header format follow Langfuse's OTLP documentation; they were not tried against a running Langfuse.
- A trace from the VM stack.
