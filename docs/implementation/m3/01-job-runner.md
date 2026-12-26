# M3.0 Minimal job runner (D18, PL5)

**Status: built, then extended by M4.1.** A job runs once and ends `done` or `failed`. [M4.1](../m4/01-job-queue.md) adds leases, retries with backoff and dead letters to the same table.

| | |
|---|---|
| Code | [jobs.py](../../../evalservice/jobs.py), [`__main__.py`](../../../evalservice/__main__.py) (`worker`), [tenants.py](../../../evalservice/tenants.py) and [retention.py](../../../evalservice/retention.py) (the new table) |
| Migration | [0010_jobs.sql](../../../evalservice/migrations/0010_jobs.sql) |
| Deploy | [deploy/vm/docker-compose.yml](../../../deploy/vm/docker-compose.yml): a `worker` container |
| Tests | [tests/test_jobs.py](../../../tests/test_jobs.py) `Jobs` (9 tests) |
| Plan | [m3-data-loop.md M3.0](../../milestones/m3-data-loop.md#m30-minimal-job-runner-d18) |

## Why

Trace imports (M3.2) and synthetic drafts (M3.4) read remote sources and call models. They take longer than a request should, and they fail for reasons outside the service. Without a job runner, they would either run inside the request (and time out) or leave no record when they fail.

D18 chose a minimal runner at the start of M3, so M3 need not wait for M4's full job queue. This stage builds it with PL5's columns in full. M4 can then add leases and retries without changing what a row means.

## High-level design

```mermaid
sequenceDiagram
    participant R as route or CLI
    participant DB as Postgres (jobs)
    participant W as worker
    participant H as handler
    R->>DB: enqueue(kind, payload, key) in the tenant's scope
    Note over DB: unique (tenant, kind, key): the same work twice gives one job
    W->>DB: evals_claim_job(kinds it handles)
    DB-->>W: oldest ready job, now running (SKIP LOCKED)
    W->>H: handler(conn, ctx of the job's tenant, payload)
    alt the handler returns
        H-->>W: result
        W->>DB: the handler's writes and status done, in one transaction
    else the handler raises
        W->>DB: roll back its writes, then status failed and last_error
    end
```

## Low-level design

### The table (migration 0010)

| Column | Meaning |
|---|---|
| `tenant_id`, `job_id` | Key. `job_id` is `j_` plus 16 random hex digits |
| `kind` | One of PL5.R1's: `judge`, `langfuse_export`, `trace_import`, `online_score`, `synthetic_drafts`. Grading is never a job |
| `status` | `queued`, `running`, `done` or `failed`. M4 adds `dead` |
| `idempotency_key` | Unique per tenant and kind (PL5.R3) |
| `payload` | What to do: filters and ids, never trace text |
| `result` | A short summary from the handler |
| `attempts`, `last_error`, `next_attempt_at` | PL5's retry columns. Here `attempts` reaches 1, and `next_attempt_at` is the time the job was queued |
| `created_by` | The actor who queued it |
| `created_at`, `started_at`, `finished_at` | Times |

**Access:**

- Row-level security uses the same `tenant_isolation` policy as every other tenant table.
- `evals_app` may select and insert. It may update only `status`, `result`, `last_error` and `finished_at`.
- `evals_platform` may delete, for tenant delete. Tenant export includes jobs.
- `evals_retention` may delete jobs finished more than a year ago, the same limit as runs (D6). Queued and running jobs are never swept.

**`evals_claim_job(kinds)`** is a `SECURITY DEFINER` function, like the credential lookups of migration 0004. A worker serves every tenant, but `evals_app` sees one tenant at a time, so this function is the worker's only way across. It:

1. takes the oldest ready job of the given kinds (`FOR UPDATE SKIP LOCKED`, so two workers never take the same row);
2. marks it `running`, adds one to `attempts` and sets `started_at`;
3. returns the job's tenant, id, kind, payload, creator and attempts.

Everything after that runs scoped to the job's tenant.

### `jobs.py`

| Function | Does |
|---|---|
| `handler(kind)` | A decorator that registers the function for one kind. M3.2 registers `trace_import`, and M3.4 `synthetic_drafts` |
| `enqueue(conn, ctx, kind, payload, key=None)` | Inserts in ctx's tenant, or returns the job already there with that key. A **failed** job with that key is set back to `queued` instead, keeping its attempts and last error, so work can be retried once its cause is fixed. The default key is the sha256 of the kind and the canonical JSON payload. It runs in the caller's transaction, so a route can queue a job and write its audit row together. The caller audits |
| `get(conn, ctx, job_id)` | One job, in ctx's tenant |
| `run_one(conn, handlers)` | Claims one job of a kind it has a handler for, and runs it as `TenantContext(tenant, "admin", "job:<id>")`. The handler's writes and the `done` mark commit together. On an exception the transaction rolls back, and a new one marks the job `failed`. It also logs one JSON `job.failed` line with ids and the exception type |
| `JobError` | A failure whose message the handler wrote and knows to be safe. Only its message is stored. Any other exception is stored and logged as its type name alone, because its text could quote the input, such as an unredacted trace |
| `Incomplete(result, message)` | What a handler returns for work done in part, such as an import that held drafts back because the model could not run. Its writes are kept, and the job ends `failed` with the message, so it can be queued again |
| `work(conn, once, poll)` | Calls `run_one` until it finds nothing, then sleeps `poll` seconds. With `once`, it returns how many ran |

**A worker takes only the kinds it handles.** So a worker from an older release never takes, and fails, a kind added later.

### Command

```
python -m evalservice worker [--once] [--poll 5]
```

It starts like `serve`: as the owner it migrates; as `evals_service` it refuses an old schema (SR-1). No handlers are registered yet, so for now it says so and runs nothing. In `deploy/vm` it runs as its own container, as `evals_service`, on the internal database network and the outbound network.

## Alternatives

| Option | Why not |
|---|---|
| A queue product (Redis, RabbitMQ, a cloud queue) | One more service to run and back up. A job must also be audited and tenant-scoped, and Postgres does both already |
| A Python task library (Celery, RQ, Dramatiq) | Needs a broker, and adds a dependency for the owner to approve. `SKIP LOCKED` covers one VM's load |
| Postgres `LISTEN`/`NOTIFY` to wake the worker | A poll every few seconds is enough for imports. It can be added in M4 without a schema change |
| Let `evals_app` see every tenant's queued jobs | Breaks the rule that a request sees one tenant. One narrow function is easier to review |
| Commit the handler's writes as they happen | A failure would leave a half-done import. One transaction keeps a failed job without side effects in the database. External calls, such as opening a pull request, still cannot be undone, so handlers must be idempotent (PL5.R3) |

## Verification

| Test | Shows |
|---|---|
| `test_m3_0_queueing_the_same_key_twice_gives_one_job` | The same payload in another key order gives the same job. An explicit key wins over the payload. Keys are per tenant |
| `test_an_unknown_kind_is_refused` | `enqueue` and `handler` refuse a kind outside PL5.R1 |
| `test_a_job_runs_once_in_its_tenant_and_ends_done` | The handler sees only its tenant's rows. Its audit row has the actor `job:<id>`. The job ends `done` with one attempt and its result, and is not run again |
| `test_m3_0_a_failing_job_ends_failed_with_its_error_and_no_writes` | `failed`, one attempt, the `JobError` message kept, the handler's audit row rolled back, and no rerun |
| `test_an_unexpected_error_keeps_no_input_text` | A `KeyError` quoting a name and an email is stored as `KeyError`, and neither appears in the log |
| `test_a_failed_job_can_be_queued_again` | Queueing the same key after a failure sets the job back to `queued`, keeping its last error. It then runs as attempt 2 and ends `done`, and a done job is not queued again |
| `test_an_incomplete_job_keeps_its_writes_and_can_be_queued_again` | The writes stay, the job is `failed` with the message and result, and it can be queued again |
| `test_two_workers_never_take_the_same_job` | While one worker holds a claimed job uncommitted, a second takes the other job, then finds none |
| `test_only_kinds_with_a_handler_are_taken` | A job without a handler stays `queued` |
| `test_work_once_runs_every_ready_job` | Three jobs, three runs, no sleep |
| `test_pl1_a_tenant_sees_only_its_own_jobs` | Another tenant gets nothing from `get` or a select, and cannot insert into the first tenant |
| `test_retention_sweeps_only_jobs_finished_over_a_year_ago` | A job finished 13 months ago goes. A recent failure and an old queued job stay |

The M2 tests also cover the new table: row-level security on every tenant table, and tenant delete matching the catalogue.

**The Status screen** (`features.json`) now shows PL5 as "in progress". `tests/test_features.py` counts M3 as started, and allows PL5, an M4 feature, to be "in progress" but not "built", naming D18 as the reason.

**Totals at M3.0:** 230 tests pass with Postgres (2 skip: DeepEval). Without the optional packages, 96 skip: 87 are service tests, and 81 of those need Postgres.

**Smoke test:** `python -m evalservice worker --once` on a new database applies 0001–0010, prints "no job kinds are handled yet", and exits 0. (Since M3.2 the worker registers `trace_import`, so that line no longer prints.)

## Changes for users

- New command: `python -m evalservice worker`.
- `deploy/vm` runs a `worker` container.
- Tenant export has a `jobs.jsonl` file.

## Differences from the plan, and limits

- **One attempt.** A job held by a worker that dies stays `running` until M4 adds leases (PL5.R7).
- **No `GET /jobs` yet.** The route table puts it in M4. M3.2 adds what an import needs to report its progress.
- **Finished jobs are kept for a year.** D6 does not name jobs, so this follows runs. It is set in one policy and easy to change.
- **The claim function is callable by `evals_app`.** So any code in the service could take a job from any tenant, and see its payload. Payloads hold filters and ids only. A separate worker login would close this. It is the same trade-off as SR-6.
