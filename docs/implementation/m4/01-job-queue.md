# M4.1 Job queue, retry and dead letters (PL5)

**Status: built.** Jobs run under a lease, failed tries retry with backoff, and jobs whose tries run out become dead letters. A maintainer can retry or discard a dead letter from S12. The advisory judge now runs as a job in the worker.

| | |
|---|---|
| Code | [jobs.py](../../../evalservice/jobs.py) (the queue and the `/jobs` routes), [judging.py](../../../evalservice/judging.py) (the judge job), [ingest.py](../../../evalservice/ingest.py) (judge inputs), [store.py](../../../evalservice/store.py) (`judge_status`), [evalsuite/api.py](../../../evalsuite/api.py) (`judge_items`, `make_judge`, `judge_item`) |
| Migration | [0016_job_queue.sql](../../../evalservice/migrations/0016_job_queue.sql); the claim fix in [0019_claim_once.sql](../../../evalservice/migrations/0019_claim_once.sql) |
| UI | [Jobs.tsx](../../../web/src/pages/Jobs.tsx) (S12), [RunDetail.tsx](../../../web/src/pages/RunDetail.tsx) (judge pending or absent) |
| Deploy | [deploy/vm/Dockerfile](../../../deploy/vm/Dockerfile) installs `requirements-judge.txt`; `EVALS_JUDGE_MODEL` |
| Tests | [test_jobs.py](../../../tests/test_jobs.py) (21), [test_judge_job.py](../../../tests/test_judge_job.py) (9), two in [test_judge.py](../../../tests/test_judge.py) and [test_judge_deepeval.py](../../../tests/test_judge_deepeval.py), the PL3.T1 audit test in [test_team.py](../../../tests/test_team.py), 4 web tests |
| Plan | [m4-operations.md M4.1](../../milestones/m4-operations.md#m41-job-queue-retry-and-dead-letters-pl5) |

## Why

M3.0 ran each job one time. A worker that died left its job `running` forever, and a provider outage of a few seconds failed an import for good. The judge was CLI-only, so a stored evaluation can never get judge results.

## High-level design

```mermaid
stateDiagram-v2
    [*] --> queued: enqueue (idempotent key)
    queued --> running: evals_claim_job (lease, token)
    running --> done: handler returns
    running --> queued: error, attempts left (backoff)
    running --> queued: lease ran out, attempts left
    running --> dead: error on the last attempt, or JobError(retry=False)
    running --> dead: lease ran out on the last attempt
    running --> queued: Incomplete, attempts left (writes kept)
    running --> failed: Incomplete on the last attempt
    dead --> queued: retry (maintainer, audited)
    failed --> queued: retry
    queued --> discarded: discard (maintainer, audited)
    dead --> discarded: discard
    failed --> discarded: discard
    discarded --> queued: retry
```

Every error, from a handler or from a lease that ran out, is a row in `job_errors`. `last_error` on the job is a copy of the newest one.

## Low-level design

### Migration 0016

| Change | Why |
|---|---|
| `status` adds `dead` and `discarded` | Dead letters (PL5.R4) and the maintainer's discard (PL5.R5) |
| `max_attempts` (default 6, 1 to 20), `lease_until`, `lease_token` | PL5.R2 and PL5.R7. The token is the claim's id: only its holder can finish the job |
| `evals_app` can also update `attempts`, `next_attempt_at`, `lease_until`, `lease_token` | Retry and discard run as the tenant, under row-level security |
| `job_errors (tenant, job, error_id, attempt, error, at)` | Every error of every try (PL5.R4) |
| `judge_inputs (tenant, evaluation, case, version, run, item)` | What the judge reads for each stored run, so a job's payload is ids only |
| `evals_claim_job(kinds, leases)` replaces `evals_claim_job(kinds)` | Sets `lease_until` from the kind's lease in seconds (default 300) and a fresh `lease_token` |
| `evals_expire_leases()` | Moves every active job with an expired lease back to `queued`, or to `dead` after its last try, and logs the lost try in `job_errors` |
| Retention | Jobs finished as `dead` or `discarded` are swept after a year like `done` and `failed`. Their errors go with them; judge inputs go with their evaluation |

Both new tables have the usual `tenant_isolation` and `platform` policies. Tenant export includes them, and tenant delete removes them before their parents.

### The worker loop (`jobs.run_one`)

1. In one transaction: `evals_expire_leases()`, then `evals_claim_job` for the kinds this worker handles, with each kind's lease.
2. The handler runs scoped to the job's tenant, as `job:<id>`.
3. The finish is an `UPDATE … WHERE lease_token = <this claim's token>`. If no row matches, another worker took the job after this lease ran out. `LeaseLost` rolls the handler's writes back, so the work lands one time.
4. On an exception, the writes roll back. In a new transaction, the job goes back to `queued` with `next_attempt_at = now() + backoff`, or becomes `dead`. The error goes into `job_errors`.

**Backoff** is `min(cap, base × 2^attempts) × random(0.5, 1.0)` seconds, and `attempts` includes the one that just failed. `Policy(lease, attempts, base, cap)` is set per kind in `jobs.POLICIES`:

| Kind | Lease | Tries | Base | Cap |
|---|---|---|---|---|
| `judge`, `langfuse_export`, `online_score` | 300 s | 6 | 2 s | 5 min |
| `trace_import`, `synthetic_drafts` | 900 s | 6 | 2 s | 5 min |

Jitter is the only randomness. It changes the schedule, never a result.

**Errors that a retry cannot help** are `JobError(message, retry=False)`. The job is dead immediately. Examples:

- no integration is set;
- the integration cannot be decrypted;
- the import names a source that the worker does not read;
- DeepEval is not installed.

Network and provider failures stay retryable.

**Work done in part** is `Incomplete`. An example is an import that held drafts because the redaction model did not run. The writes commit, the message is logged, and the job is retried after the backoff. This is PL19.R8's "retried as a job". After the last try it ends `failed`.

**Stored text.** A message is stored only if the handler wrote it (`JobError`, `Incomplete`). Any other exception is stored and logged as its type name alone, because its text can quote a trace or a recorded response. The judge job wraps its errors the same way: `the anthropic judge could not score the run (RateLimitError)`.

### Idempotency per kind (PL5.R3)

| Kind | Key | A second run |
|---|---|---|
| `judge` | sha256 of evaluation, case, version, run, provider, model and `CRITERIA_VERSION` | Finds the stored result and ends without a model call |
| `trace_import` | sha256 of kind and payload (source and filters) | Each trace is a draft keyed by `(source_kind, trace_ref)`, so it adds nothing |
| `synthetic_drafts` | sha256 of kind and brief | Drafts are keyed by the sha256 of the generated case |

The judge key adds the evaluation and the provider to the plan's "case, run, model and criteria version", because a judge result is stored per evaluation.

`enqueue` with a key already `queued`, `running` or `done` returns that job. A `failed`, `dead` or `discarded` one is queued again with its tries reset; its errors are kept.

### Routes

| Route | Role | Does |
|---|---|---|
| `GET /api/v1/jobs?kind=&status=&limit=` | author (`jobs.read`) | The tenant's jobs, newest first |
| `GET /api/v1/jobs/{id}` | viewer (`read`) | One job with `errors`, oldest first. Moved here from `imports.py` |
| `POST /api/v1/jobs/{id}/retry` | maintainer (`jobs.act`) | A `failed`, `dead` or `discarded` job back to `queued`, tries reset. Audited `job.retry`. Other statuses get 409 |
| `POST /api/v1/jobs/{id}/discard` | maintainer (`jobs.act`) | A `queued`, `failed` or `dead` job to `discarded`. Audited `job.discard`. An active job cannot be discarded |
| `POST /api/v1/evaluations/{id}/judge` | maintainer (`judge.start`) | One judge job per run that has a judge input and no result. Audited `judge.queue` one time, with counts. 409 without a model integration, or for an evaluation stored before M4.1. From backlog B11, an optional body `{"criteria_version"}` picks a saved rubric; an unknown one is 400 ([11-judge-criteria.md](../backlog/11-judge-criteria.md)) |

### The judge as a job (PL5.R6)

The owner chose to run the CLI's own judge in the worker (2026-12-26): DeepEval GEval through `evalsuite.api`, so the service and `python -m evalsuite run --judge anthropic` score alike.

- **Inputs.** `ingest.store` writes `judge_inputs` for every stored run, from `evalsuite.api.judge_items(cases)`. `evalsuite.judge.judge_input` gives the same request, inventory lines, response and tool calls to the CLI judge. Stored runs do not carry the inventory, so the input must be kept at ingest. A second store of the same files adds absent inputs (an insert). Because of this, an evaluation stored before M4.1 can be judged after it is stored again.
- **Model and key.** The provider is `anthropic`, the only model integration so far. The key is the tenant's model integration, passed to DeepEval's `AnthropicModel(api_key=…)`. The environment is not read. The model is `EVALS_JUDGE_MODEL`, default `claude-opus-5-6`, the CLI's default. It is not the integration's `model`, which picks the draft generator. Because of this, a judge does not accidentally grade drafts from the same model setting.
- **Result.** An insert into `judge_results` (`ON CONFLICT DO NOTHING`), the same table the CLI's judged reports fill. The stored report, checks and verdicts are never touched.
- **Status on the run.** `RunDetail.judge_status` is `done` when a result is stored. Otherwise it is one of these:
  - `pending` while a judge job for the run is queued or active;
  - `missing` when the job ended `dead`, `discarded` or `failed`;
  - null when no judge was asked for.

  S3 says "Missing: its job ended without a result. This is neither a pass nor a fail."

### S12 Jobs screen

[Jobs.tsx](../../../web/src/pages/Jobs.tsx) lists jobs with kind and status filters in the URL. Columns: status as an icon plus a word, tries as "n of max", the last error, and the next try or finish time. A click on a job id shows every error. Maintainers see Retry and Discard where the API permits them, and a "Judge evaluation" button for the chosen evaluation. The screen polls every 5 seconds and computes nothing: every value is from `/api/v1/jobs`.

## Tests

| Test | Shows |
|---|---|
| `test_pl5_t1_a_worker_killed_during_a_judge_job_loses_nothing_and_it_finishes_once` | A subprocess worker takes a judge job with a 2 s lease. Its fake judge sleeps, and the test kills it. The next worker expires the lease (one `job_errors` row) and finishes the job on try 2. Each of the 55 runs has exactly one judge result |
| `test_pl5_t1_a_worker_whose_lease_ran_out_cannot_finish_the_job_again` | Worker A outlives its lease, and worker B finishes the job. A's finish finds another token, and A's writes roll back |
| `test_pl5_t2_a_job_that_always_fails_is_dead_after_6_attempts_with_6_errors` | Waits of 4, 8, 16, 32 and 64 s, with jitter fixed at 1.0 and the clock moved by SQL. Then `dead` with 6 errors, listed under `status=dead` |
| `test_pl5_t3_a_dead_judge_job_shows_missing_and_changes_no_verdict` | `pending`, then `missing` after the judge cannot run. Verdict, checks and the evaluation response are unchanged, and the stored report is byte-identical |
| `test_pl5_r7_…` (2) | A lease that ran out is a failed try: queued again, or dead on the last try |
| `test_pl5_r7_one_claim_takes_one_job_whatever_the_plan` | With an empty queue's statistics and the nested-loop plan forced, one claim of 10 ready jobs takes 1. Before 0019 it took all 10 |
| `test_pl5_r5_…` (2) | Retry and discard, each audited, the 409 cases, and tenant isolation |
| `test_pl19_r8_…` (2) | Work done in part keeps its writes and is retried; `failed` after the last try; held drafts complete on the retry |
| `test_pl5_r3_a_judge_job_run_twice_calls_the_judge_once` | Idempotency of the judge job |
| `test_the_worker_runs_the_judge_with_the_tenant_key_…` | The tenant key and `EVALS_JUDGE_MODEL` reach the judge, and a judged run reads `done` |
| `test_m4_1_a_tenant_key_is_given_to_the_model_…` | DeepEval's `AnthropicModel` gets the tenant key even when `ANTHROPIC_API_KEY` is set |
| `test_pl3_t1_each_write_route_adds_exactly_one_row` | The three new write routes each add one audit row |

**Not checked here:** a real DeepEval call to Anthropic. The tests use `FakeJudge` and DeepEval's own code with a fake model, as the CLI's judge tests do.

## Fix: one claim takes one job (migration 0019)

Found during M4.5's tests: `test_judge_job` failed about one run in six. One call to `evals_claim_job` had set two jobs to `running` with the same lease.

- **Cause.** The claim joined a `LIMIT 1 … FOR UPDATE SKIP LOCKED` subquery in `UPDATE … FROM`. The statistics can say that the queue is empty. Then the planner can put that subquery on the inner side of a nested loop, and scan it again for each row. Each scan skips the rows already locked and returns the next job, so one claim can take several. With the plan forced, one claim took 10 of 10 ready jobs.
- **Effect.** The worker reads the first row only. The other jobs stayed `running` until their leases ran out (5 minutes for a judge job). Then each counted a lost try with a `job_errors` row. No work ran twice, because each finish needs its own lease token.
- **Fix.** `0019_claim_once.sql` replaces the function. The ready job is chosen in a `MATERIALIZED` common table expression, which Postgres evaluates one time whatever the plan. Migrations are never edited, so 0010 and 0016 keep the old text.
- **Regression test.** `test_pl5_r7_one_claim_takes_one_job_whatever_the_plan` analyzes the empty table and queues 10 jobs. It turns off hash join, merge join and materialize for the transaction, and claims one time.

The same function was in `main` from M3.0 (0010), so deployed services can show it too.

## Changes to M3 behaviour

- A `JobError` used to end a job `failed`. Now it retries, unless the handler marks it `retry=False`. The absent-integration errors of the import and draft jobs are marked so, and end `dead` immediately.
- An import that held drafts used to end `failed` and wait for someone to queue it again. Now it retries on its own (PL19.R8).
- `GET /api/v1/jobs/{id}` now includes `errors`, `max_attempts` and `next_attempt_at`.

## Not done in M4.1

- `langfuse_export` and `online_score` had no handler yet. Online scoring came in M4.8 ([08-online.md](08-online.md)), and the export job in [backlog B3](../backlog/03-langfuse-export-job.md). Their kinds are accepted, and an older worker never takes a kind it cannot run.
- Judge providers other than Anthropic, like draft generation (owner decision at the M3 close-out).
- The judge job did not check PL15's daily spend limit. M4.5 added it ([05-cost-latency.md](05-cost-latency.md)).
