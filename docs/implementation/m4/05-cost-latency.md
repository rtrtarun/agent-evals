# M4.5 Cost and latency (PL15)

**Status: built.**
- A run can carry the assistant's cost and latency. They are read from traces, shown next to the verdict, and never graded.
- The judge job keeps each tenant's judge spend under a daily limit. At the limit, jobs wait until the tenant's next midnight.

| | |
|---|---|
| Core | `Run.cost_usd` and `latency_ms` in [models.py](../../../evalsuite/models.py); copied to the run result in [engine.py](../../../evalsuite/engine.py); hashed only when present in [manifest.py](../../../evalsuite/manifest.py); judge usage in [deepeval_judge.py](../../../evalsuite/judge/deepeval_judge.py) and `api.judge_usage` |
| Traces | [record.py](../../../evalservice/traces/record.py), [mapper.py](../../../evalservice/traces/mapper.py), and the three sources in [sources/](../../../evalservice/traces/sources/) |
| Spend | [spend.py](../../../evalservice/spend.py); `Deferred` in [jobs.py](../../../evalservice/jobs.py); the judge handler in [judging.py](../../../evalservice/judging.py); limits in [tenants.py](../../../evalservice/tenants.py) |
| Prices | `DEFAULT_PRICES` and `EVALS_MODEL_PRICES` in [config.py](../../../evalservice/config.py) |
| Migration | [0018_cost.sql](../../../evalservice/migrations/0018_cost.sql) |
| UI | Cost and latency columns in S2 ([Runs.tsx](../../../web/src/pages/Runs.tsx)); beside the verdict in S3 ([RunDetail.tsx](../../../web/src/pages/RunDetail.tsx)); judge limit, time zone and today's spend in the service admin's tenant list ([SettingsAdmin.tsx](../../../web/src/pages/SettingsAdmin.tsx)) |
| Tests | [test_cost.py](../../../tests/test_cost.py) (14: 10 standard library, 4 with Postgres); 2 in [test_team.py](../../../tests/test_team.py); 1 in [test_judge_deepeval.py](../../../tests/test_judge_deepeval.py); 3 web tests |

## Why

- Teams weigh quality against cost. A version that passes more often but costs twice as much per run is a decision, and the suite showed neither number.
- The judge spends money on every run. Without a limit, a large evaluation or an alignment session (M4.6) can cost more than intended.

## High-level design

```mermaid
flowchart LR
    T["trace<br/>(OTLP, Langfuse, run export)"] -->|"cost, tokens, times"| M["mapper"]
    P["price table<br/>EVALS_MODEL_PRICES"] --> M
    M -->|"runs[0].cost_usd, latency_ms"| D["draft, then case"]
    D --> E["engine: copied to the run result,<br/>read by no check"]
    E --> UI["S2, S3: beside the verdict"]
    J["judge job"] -->|"before each call"| L{"spend today<br/>&lt; limit?"}
    L -->|no| W["Deferred to the<br/>tenant's midnight"]
    L -->|yes| C["call; judge_spend row"]
    P --> C
```

**Verdict-free by construction (PL15.R1, R2).**
- The engine copies `cost_usd` and `latency_ms` from the run into the run result after the checks have run. No check's context reads them.
- A run without them gets no keys, so every existing report keeps its shape.
- They do take part in the case hash when present. Two recordings of the same conversation with different costs are different recordings: otherwise the second would clash with the first as "the same manifest gave different results".

**Spend is checked before each call (PL15.R3).** The limit is a per-tenant row, like the hourly evaluation limit (PL1.R5). It is set by a service admin, and it has a time zone, so "a day" is the tenant's day.

## Low-level design

### Reading cost and latency from traces

| Source | Cost | Latency |
|---|---|---|
| Run export | `cost_usd` on the trace | `latency_ms` on the trace |
| OTLP | Token counts priced from the table: `gen_ai.usage.input_tokens` and `output_tokens` with `gen_ai.response.model` or `request.model`; or OpenInference's `llm.token_count.prompt` and `completion` with `llm.model_name` | Last span end minus first span start |
| Langfuse | A generation's own cost (`calculatedTotalCost`, `costDetails.total` or `totalCost`), else its `usageDetails` (or `usage`) tokens priced from the table | Last observation `endTime` minus first `startTime` |

- The mapper adds the source's own cost to the priced token counts.
- If any model call has no cost, no price or no token counts, the cost is unknown (absent), not a partial sum, which would look cheaper than the run was.
- Latency is rounded to a microsecond.
- The same trace in all three formats still maps to one draft (PL21.R8); the fixtures carry the same cost and latency in each format.

### Prices

`config.DEFAULT_PRICES` holds Anthropic's list prices in USD per million tokens, as published in December 2026, for prompts up to 100K tokens:

| Model | Input | Output |
|---|---|---|
| `claude-fable-5-2` | 8.00 | 40.00 |
| `claude-opus-5-6`, `claude-opus-5-5` | 4.00 | 20.00 |
| `claude-sonnet-5-6`, `claude-sonnet-5-5` | 2.00 | 10.00 |
| `claude-haiku-5-5` | 0.10 | 0.50 |

`EVALS_MODEL_PRICES` (JSON) is merged over the table, to correct a price or add a model. A bad value stops the service at start.

### The judge's usage

- `make_model(..., price)` passes the price to DeepEval's `AnthropicModel` as `cost_per_input_token` and `cost_per_output_token`. DeepEval 4.3.7 knows no price for the newer Claude models.
- After each score, `DeepEvalJudge.usage` holds the call's `cost_usd` and tokens, read from GEval's `evaluation_cost`, `input_tokens` and `output_tokens`. These reset on every measure.
- `api.judge_usage(judge)` returns that usage. Usage is kept out of the judge entry, so `report.json` and the judge cache do not change.

### Judge spend and the daily limit

- **Migration 0018:**
  - `tenant_limits` gains `judge_usd_per_day` (NULL means none) and `time_zone` (default `UTC`).
  - A new insert-only `judge_spend` table holds one row per judge call: job, evaluation, model, tokens, and cost (NULL when unpriced). It has row-level security like every tenant table, and is kept for one year.
  - Tenant export, delete and retention include it.
- **`PUT /api/v1/tenants/{id}/limits`:**
  - now takes `judge_usd_per_day` and `time_zone` with `evaluations_per_hour`, and sets all three. A null limit is none.
  - A time zone Postgres does not know (`pg_timezone_names`) is a 400.
  - The tenant list shows each tenant's limit, time zone and `judge_spent_today_usd`.
- **Before each call, `spend.check`:**
  - Without a limit it does nothing.
  - With a limit and a model that has no price, the job is dead at once (`JobError`, not retried). An unpriced call must not count as free.
  - Otherwise it sums today's spend from the tenant's local midnight. At or over the limit it raises `jobs.Deferred(message, until=next local midnight)`. Day boundaries are computed in Postgres, which has the full time zone database.
- **`jobs.Deferred`:**
  - The handler's writes roll back, and the job goes back to `queued` with `next_attempt_at` set to that midnight.
  - `attempts` drops by one, so waiting never uses up attempts or makes a job dead.
  - `last_error` says why it waits. No `job_errors` row is added, because waiting is not an error.
- **After a call,** `spend.record` inserts the usage in the same transaction as the judge result.

The check comes before the call, so the last call of a day can take spend past the limit by one call's cost.

## Tests

| Test | Shows |
|---|---|
| PL15.T1 `test_pl15_t1_verdicts_are_identical_with_and_without_cost_data` | With a cost and latency on every sample run, every group, run and check is identical once the two fields are removed, and so is the summary |
| PL15.T1, service: `test_pl15_r2_stored_runs_show_cost_and_latency_beside_the_verdict` | Posted with costs, each stored run has the verdict of the plain grading, and S2's rows and S3's detail carry the cost and latency |
| `test_a_run_without_cost_data_keeps_its_shape` | No new keys without cost data |
| `test_a_run_without_cost_hashes_as_before_and_recorded_cost_is_part_of_the_case` | The sample dataset version is unchanged; a costed recording hashes differently |
| Input checks | Negative, boolean, string and list costs are refused |
| PL15.R1 mapping | Source cost plus priced tokens; unknown when a call is unpriced or uncounted; Langfuse token pricing; OTLP without end times; run export validation; all three fixtures map to one draft |
| Prices | Defaults, overrides and bad values |
| PL15.T2 `test_pl15_t2_judge_jobs_wait_at_the_daily_limit_and_run_the_next_day` | Limit $0.01 in Asia/Kolkata, $0.006 a call. Two jobs run; the rest are queued for the next Kolkata midnight with no attempt used and no error row. After moving the spend back a day, two more run |
| `test_a_limit_with_an_unpriced_model_is_refused_not_counted_as_free` | With a limit and no price, judge jobs are dead with "has no price" |
| Spend without a limit, and with a judge that reports no usage | Recorded for each call; nothing recorded |
| Limits route | Set, listed with today's spend, unknown time zone 400, tenant admin 403 |
| DeepEval | The configured price reaches DeepEval: 1,000 input and 200 output tokens cost $0.008. A judge with no price reports no cost |
| Web | S2 columns with a dash when missing; S3 headline; the admin form sends all three limits |

## Not verified

- A real DeepEval call to Anthropic with the price set. DeepEval's `calculate_cost` was checked; a live GEval run was not.
- Costs from a live Langfuse or OTLP collector. The field names follow Langfuse's v2 and v3 observation APIs and the OpenTelemetry GenAI and OpenInference conventions; they were tested on fixtures only.

## Not done

- No cost or latency summary per version in `report.json`. The plan asks for per-run display only, and a summary would change the report's shape. Backlog B9 adds one in the API instead (`GET /evaluations/{id}/costs`), computed from stored runs ([09-spend-costs-clickhouse.md](../backlog/09-spend-costs-clickhouse.md)).
- No spend metric in `/metrics` in M4.5. Backlog B9 adds `evals_judge_spend_usd_total`, `evals_judge_spend_today_usd` and `evals_judge_limit_usd`.
