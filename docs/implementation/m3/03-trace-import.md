# M3.2 Trace import, all sources (PL21)

**Status: built.** Traces from Langfuse, OTLP JSON files and run exports become redacted draft cases. A Langfuse import is queued by `POST /api/v1/imports` and run by the worker as a `trace_import` job. Files are imported by the operator's command. The inbox, approval and pull request are M3.3, in [04-drafts.md](04-drafts.md).

| | |
|---|---|
| Code | [traces/record.py](../../../evalservice/traces/record.py): `TraceRecord`. [traces/mapper.py](../../../evalservice/traces/mapper.py): record to draft. [traces/sources/](../../../evalservice/traces/sources/): `langfuse.py`, `otlp.py`, `run_export.py`. [imports.py](../../../evalservice/imports.py): storage, the job handler, the routes, the CLI. [schemas.py](../../../evalservice/schemas.py): `ImportRequest`, `ImportScore`, `Job`, `ImportQueued`. [config.py](../../../evalservice/config.py): `EVALS_PRIVATE_SOURCE_HOSTS` |
| Migration | [0012_drafts.sql](../../../evalservice/migrations/0012_drafts.sql) |
| Routes | `POST /api/v1/imports` (maintainer, `imports.create`), `GET /api/v1/jobs/{job_id}` (viewer) |
| Command | `python -m evalservice import-traces (--otlp FILE \| --run-export FILE \| --langfuse) [--tag T] [--since 7d] [--until ISO] [--score-name N --score-max X] [--cluster KEY] [--share F] [--new-tools] [--limit N] [--tenant T]`. [Backlog B6](../backlog/06-sampling.md) added the last three |
| Tests | [tests/test_trace_import.py](../../../tests/test_trace_import.py) (33 tests), with the fixtures `one_trace.*.json` in [tests/fixtures/traces/](../../../tests/fixtures/traces/) |
| Plan | [m3-data-loop.md M3.2](../../milestones/m3-data-loop.md#m32-trace-import-all-sources-pl21) |

## Why

The assistant's real traffic is the best source of new test cases, but a trace is not a case. It has no label, and its tool results show what the assistant saw, not what was true. PL21 turns a trace into a draft that a person must complete and approve. PL19 says that no personal data is stored on the way.

## High-level design

```mermaid
flowchart LR
    LF["Langfuse<br/>(tenant's keys)"] --> A1["sources/langfuse.py"]
    OT["OTLP JSON file"] --> A2["sources/otlp.py"]
    RE["run export file"] --> A3["sources/run_export.py"]
    A1 & A2 & A3 --> TR["TraceRecord<br/>(in memory)"]
    TR --> MAP["mapper.to_draft<br/>draft + to_confirm"]
    MAP --> RED["redact_draft<br/>patterns, then the model"]
    RED -->|"redacted"| DB[("draft_cases<br/>status draft")]
    RED -. "model cannot run" .-> HELD[("draft_cases<br/>redaction_pending, no body")]
```

1. **One record type.** Each adapter reads its format into `TraceRecord`s: messages in order, tool spans in order, tags and a version. Nothing is stored.
2. **One mapper** (PL21.R2, R8), so every source follows the same rules:

   | Trace | Draft case |
   |---|---|
   | First user message | `request` |
   | Tool spans, in start order | `runs[0].tool_calls`; the name is kept exactly, so an unknown tool stays unknown and counts as destructive |
   | Final assistant message | `runs[0].response_text` |
   | A `version:<v>` tag, else the source's version field | `runs[0].version` (`"unknown"` if neither) |
   | Records with a `disk_id` in successful tool results | `inventory`, first seen wins |
   | Tags | `tags` (the optional field approved under D3) |

   The draft has `source: "trace"`, no `expected_label`, `request_type: null` and empty `expectations` (PL21.R4). A separate `to_confirm` list names what a reviewer must fill in, each with a fixed reason. It never holds trace text.
3. **Redaction before storage** (PL21.R3). `redact_draft` walks every string in the draft: the request, the response, tool arguments, results and errors, tags and the version. The map from original values to placeholders is in the `Redactor`, in memory, and is dropped with it. There is no column for it.
4. **Deduplication** (PL21.R6). `(tenant_id, source_kind, trace_ref)` is unique. A current draft is skipped, unless it is `redaction_pending`, which a later import completes.
5. **Fail closed** (PL19.R8, T6). If the model cannot load, or fails on a text, the draft is stored as `redaction_pending`. It has only the trace reference: no body, no report and no `to_confirm`. The job then ends `failed` through `jobs.Incomplete`, with a message that counts the held drafts. A second queue request for the same import runs it again, and the held drafts are completed.

## Low-level design

### Sources

**Langfuse** (`sources/langfuse.py`). The calls follow the pinned SDK, `langfuse==5.3.0`, which has no call that lists traces:

| Step | Call |
|---|---|
| Score or feedback filter, optional | `GET api/public/v3/scores`, with `name`, `dataType=NUMERIC`, `valueMin` / `valueMax` and the time range, paged by `meta.cursor`. A score's `subject` gives the trace id (`kind: trace`, or `kind: observation` with `traceId`) |
| Find traces | `GET api/public/v2/observations`, with `isRootObservation=true`, `fields=core`, the time range, and `filter` = `[{"type": "arrayOptions", "column": "traceTags", "operator": "any of", "value": [tag]}]`, plus a `traceId` "any of" condition, 50 ids at a time, when scores were asked for |
| Read each trace | `GET api/public/v2/observations?traceId=…&fields=core,basic,io,trace_context`, every page, so a trace is never cut at a page boundary |

`TOOL` observations are the tool calls. `level: ERROR` marks a failure, and `statusMessage` is the error. `GENERATION` input and output give the messages. Input and output arrive as text, which is parsed as JSON when it is JSON. The root observation's input and output are the fallback. Tags and release come from the `trace_context` field group.

D7 is enforced: the tag is necessary, and the client uses the tenant's own keys from `vault.py`. **SR-7 is closed** for this caller. Before any request, the host must be `https`. Every address it resolves to must also be public (`ipaddress.is_global`, with IPv4-mapped IPv6 unwrapped), unless the operator lists the host in `EVALS_PRIVATE_SOURCE_HOSTS`. Redirects are not followed. Error messages give the HTTP status and the path, never the response body.

**OTLP JSON** (`sources/otlp.py`). This reads an `ExportTraceServiceRequest`: `resourceSpans[].scopeSpans[].spans[]`, with every `AnyValue` kind. Spans are grouped by `traceId` and sorted by `startTimeUnixNano`. The pinned conventions:

| Convention | What is read |
|---|---|
| OpenTelemetry GenAI, `semantic-conventions-genai` v0.1.0 (status: development) | Tool span: `gen_ai.operation.name = "execute_tool"`, `gen_ai.tool.name`, `gen_ai.tool.call.arguments` (an object, or JSON text), `gen_ai.tool.call.result` (`{"value": …}` is unwrapped); `error.type` or an error status marks it failed. Messages: `gen_ai.input.messages` and `gen_ai.output.messages`, lists of `{role, parts}` whose `text` parts carry `content`. Version: `gen_ai.agent.version` |
| OpenInference, `openinference-semantic-conventions` 0.1.48 | Tool span: `openinference.span.kind = "TOOL"`, `tool.name`, `input.value`, `output.value`. Messages: `llm.input_messages.<i>.message.role` / `.content`, and the same for `llm.output_messages`. Tags: `tag.tags` |
| Either | Resource `service.version` is the fallback version |

The GenAI names were checked against `opentelemetry-semantic-conventions` 0.67b2, installed with the pinned Langfuse SDK, and against the GenAI repository those names moved to. The OpenInference names were read from the 0.1.48 package. Message content is opt-in in both conventions. An export without it gives a draft with no request and no response, and both are marked to confirm.

**Run export** (`sources/run_export.py`) is a documented generic shape for other tools, `{"format": "agent-evals.run-export/1", "traces": [{id, version, tags, messages, tool_calls}]}`. The module's docstring has the full shape. Unknown fields, such as metadata, are ignored and never stored.

All three raise `SourceError` for bad input. The message names a place, such as `traces[3].messages[0].role`, or an HTTP status. It never quotes input text, so it is safe to store as a job's error.

### Storage: migration 0012

`draft_cases(tenant_id, draft_id, source, source_kind, trace_ref, status, body, redactions, to_confirm, job_id, created_by, created_at, updated_at)`:

- `source` is `trace`, `synthetic` or `adversarial`, so M3.4 and M3.5 use the same table. `status` is `draft`, `redaction_pending`, `proposed`, `merged` or `rejected`. A check constraint makes `body` NULL exactly when the status is `redaction_pending`.
- `trace_ref` is the source's trace id when it has a plain id shape (`[A-Za-z0-9][A-Za-z0-9._:-]{0,127}`). That is the link back to the source. Anything else is stored as its `sha256:`, so free text never becomes an id. `case_id` in the body is `trace_` and 16 hex characters of sha256(source kind, trace id).
- Row-level security as for every tenant table. `evals_app` can insert, and update only the status, body, report, to-confirm list and job id.
- D6: drafts unchanged for 90 days are deleted by `retention`. Tenant delete and export include the table.

### The job and the routes

`imports.install(settings)` registers the `trace_import` handler; `worker` calls it at start. The handler reads the tenant's Langfuse keys, fetches, and calls `import_records`. All of this happens inside the job's transaction, so the drafts and the `done` mark commit together. An absent integration, unreadable keys, a refused host or a Langfuse error each end the job with a `JobError` message that names no input. One `traces.import` audit row per import records the counts.

`POST /api/v1/imports` queues the job and writes an `import.queue` audit row in one transaction. It answers 202 with the job and a `Location` header. The same request again returns the same job (`queued: false`).

## Alternatives

| Option | Why not |
|---|---|
| Queue file imports as jobs | The job payload then holds the raw traces, and they are stored before redaction. File imports run in the operator's command instead, and only redacted drafts reach the database |
| Use the Langfuse SDK | It is an optional extra for `evalsuite` (Python 3.11+) and has no trace listing. Three plain `httpx` calls keep the service's dependencies as they are |
| List observations by tag and group them by trace | A trace can be cut at a page boundary or at the start of the date range. The import finds the root observations first, and then reads each trace whole. That avoids both |
| Store the raw trace id always | Ids are usually opaque hex, but a source can use anything. A safe shape is kept as the link back; anything else is hashed |
| Mark the draft as invalid and refuse to store it | A draft is meant to be incomplete. `to_confirm` says what is absent, and M3.3 makes sure that it is filled in before approval |

## Verification

| Test | Shows |
|---|---|
| `test_pl21_r8_every_source_maps_to_the_same_draft` | One trace in four forms: a run export, OTLP with GenAI conventions, OTLP with OpenInference conventions, and Langfuse observations. All map to the same draft and the same `to_confirm` ([one_trace.expected.json](../../../tests/fixtures/traces/one_trace.expected.json)) |
| `test_pl21_r2_mapping_rules`, `test_pl21_r4_*`, `test_inventory_*` | First user message, final reply, tool order, version precedence, an unlabelled draft, inventory from results (the first value seen wins, and failed calls are ignored) |
| `test_pl21_t1_an_unknown_tool_name_is_kept_exactly` | Four odd names, one with a space at the end, come through mapping and redaction byte for byte. A span with no name is marked to confirm |
| `test_pl21_t3_importing_the_same_traces_twice_adds_nothing` (Postgres) | A second import adds nothing and skips 4. A repeat in one batch is stored one time. Another source kind is a separate key. One audit row per import |
| `test_pl21_t2_drafts_are_never_graded` (Postgres) | Only `imports.py`, `retention.py` and `tenants.py` name `draft_cases`, and `evalsuite` never does. With drafts stored, an evaluation grades exactly the cases in its request |
| `test_review_point_2_no_planted_value_is_stored_anywhere` (Postgres) | 20 traces, 10 as run exports and 10 as OTLP, carry planted values in every field. That is request, response, tool arguments, results and errors, tags, and fields that the mapper drops (metadata, `user.id`, `session.id`). Every one of the 37 planted values and the planted names is absent from every string in `draft_cases`, `jobs`, `audit_events` and `audit_heads`. Every draft has a non-empty report from both passes |
| `test_review_point_2_the_placeholder_map_has_no_column` (Postgres) | The table's columns are exactly the ones listed above |
| `test_review_point_3_one_placeholder_for_a_value_everywhere_in_the_draft` | One email address in the request, response, arguments, result, error and a tag becomes `<EMAIL_1>` six times, with no `<EMAIL_2>` |
| `test_review_point_3_the_real_model_changes_only_the_personal_data` (the pinned model) | Both passes on each of the four fixture forms change only the email address. Tool names, `disk-101`, `eu-west-1`, `PermissionDenied` and `$50/month` are unchanged |
| `test_review_point_1_cloud_resource_ids_keep_their_shape` | `vol-0abc123def4567890` stays intact in the inventory and the request, and `inventory_ids` is added to `to_confirm`. With only `disk-N` ids it is not |
| `test_pl19_t6_held_without_the_model_then_completed` (Postgres) | Without the model, four drafts are held with no body, report or to-confirm list, and no trace text is stored. A model that fails on the text holds them too. With the model, all four are completed |
| `test_review_point_4_held_drafts_fail_the_job_and_a_requeue_completes_them` (Postgres) | The job ends `failed` with the counts and a safe message, even when the model's error text contains an address. Queueing again reuses the job, and the next run completes the drafts |
| `test_review_point_4_failures_store_a_safe_message`, `test_a_queued_import_runs_once_and_is_audited` (Postgres) | No integration and a non-Langfuse payload give fixed messages. A run stores drafts with the job id and writes `integration.set`, `import.queue` and `traces.import` |
| `test_post_imports_queues_one_job_for_a_maintainer` (Postgres) | 202 with `Location`. The same body gives the same job. `GET /api/v1/jobs/{id}` works, and an unknown id gives 404. Five bad bodies give 400. The stored payload holds only the request |
| `LangfuseClient` (5 tests, `httpx.MockTransport`) | Tag filter, date, Basic auth, field groups, both pages of a trace, score filter by `valueMax`, the limit, and the necessary tag. Errors give the status, not the body. SR-7: ten private, loopback, link-local, shared, documentation and mapped addresses are refused. A public name with one private address is refused, and so is an `http` URL. A permitted private host passes, and nothing is sent to a refused one |
| `Sources` (5 tests) | Each pinned convention, an export with no content, Langfuse fallback messages, and source errors that never quote the input |
| `test_optional_fields_leave_results_and_hashes_unchanged` | Review point 6, the evaluation baseline. The 11 sample cases with `tags` and `source` added give the same case hashes, the same case-set hash and a byte-identical report |
| `test_d6_*`, `test_drafts_are_per_tenant`, `test_pl19_r8_*` (Postgres) | Retention after 90 days unchanged. Tenant isolation. Patterns-only mode never loads the model |

The M2 suites now cover the new routes too. PL1.T1: another tenant's job is a 404. PL2.T1 covers every role. PL3.T1: one audit row per write, now also for `import.queue`.

**Smoke run.** A throwaway database ran `import-traces` with the real model. The OTLP fixture imported 2 drafts and the run export 1; the tool argument `{"to": "<EMAIL_1>"}` was stored redacted. A second OTLP import skipped both.

`--langfuse` without `--tag`, and `--since` with a file, were refused. `worker --once` started with the handler installed.

**Totals:** 293 tests pass with Postgres, and 3 skip. Two skips are DeepEval. One skips when the Langfuse SDK is installed, as it is in this machine's `.venv`. Without the optional packages, 126 skip: 117 need the service packages, and 99 of those also need Postgres. `web/openapi.json` and `src/api/schema.ts` are regenerated, and the typecheck is clean. `docker compose config` accepts the VM file with the new worker setting.

## Changes for users

- Maintainers can queue a Langfuse import with `POST /api/v1/imports` (`tag` necessary; optional `since`, `until`, `score` and `limit`), then follow it with `GET /api/v1/jobs/{id}`. The tenant needs a Langfuse integration (M2.2).
- Operators can run `python -m evalservice import-traces` with an OTLP JSON or run export file, or against Langfuse.
- VM operators can set `EVALS_PRIVATE_SOURCE_HOSTS` for a self-hosted Langfuse on a private network.

## Differences from the plan, and limits

- **The command is `python -m evalservice import-traces`,** not `evalsuite`, because import needs the database and the model. Only the command imports files. On the VM, the `tools` container has no route out. Because of this, Langfuse imports there go through the API and the worker.
- **Sampling rules (PL21.R7, lower priority) were partly done here.** Low feedback and score ranges work through the score filter. From M4.8, failed online scores (PL22) work through the same score filter: `--score-name online.verdict --score-max 0` ([08-online.md](../m4/08-online.md)). A random share, new tool names and failure clusters came in [backlog B6](../backlog/06-sampling.md).
- **DNS rebinding is not fully closed.** The host is checked when the import starts, and `httpx` resolves it again when it connects. Because of this, a host that changes its answer between the two can get through. A pinned-address transport is left for M4.
- **The fetch runs inside the job's transaction,** which holds a database connection for the whole import. That is fine at one try per job. M4's leases will move the fetch out of the transaction.
- **A trace is mapped as one run.** `trials` is not set. Several traces of the same request are separate drafts; if they are trials, a reviewer combines them by hand in the pull request. M3.3 does not merge drafts.
- **Retention can bring a trace back.** A draft deleted after 90 days is no longer a duplicate. An import window that covers it again imports it again. Import windows are usually days, not months.
- **Inventory records keep only the case model's disk fields.** Other fields in a result, such as tags or owners, are not in the inventory. They stay in the redacted tool result.
- **The real-model check of a whole import is in the smoke run, not the Postgres tests.** The Postgres tests use the fake model so they run in seconds. The real model is tested on the shared fixture, without the database.
