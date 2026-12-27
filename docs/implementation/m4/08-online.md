# M4.8 Online evaluation (PL22)

**Status: built.**
- A tenant's admin turns online evaluation on, with the tag a live trace must carry (D7).
- 5% of tagged traces are scored, at most 10,000 a UTC day per tenant (D11 A). The same checks run as for offline runs, through `evalsuite.api.evaluate_case` (PL22.R1).
- Scores are labelled online and kept in their own table, never with offline verdicts (PL22.R2).
- Langfuse traces get their scores written back as `online.verdict` and one `online.<check>` score per check (PL22.R3).
- A drop in the online pass rate raises a PL18 alert. Failed traces can be imported as drafts through the current score filter (PL22.R4).
- S1 has an online panel, and Settings has an online section.

| | |
|---|---|
| Service | [online.py](../../../evalservice/online.py) (sampling, scoring, settings, the receiver, the Langfuse poll, the `online_score` job, the summary, routes); `ids`, `record` and `post_scores` on the Langfuse client in [langfuse.py](../../../evalservice/traces/sources/langfuse.py); the `online_pass_rate` metric in [alerts.py](../../../evalservice/alerts.py); the worker's `--tick-every` in [\_\_main\_\_.py](../../../evalservice/__main__.py); `online.submit` and `online.manage` in [permissions.py](../../../evalservice/auth/permissions.py) |
| Migration | [0022_online.sql](../../../evalservice/migrations/0022_online.sql) |
| UI | The online panel at the end of [Overview.tsx](../../../web/src/pages/Overview.tsx) (S1); the online section in [Settings.tsx](../../../web/src/pages/Settings.tsx) (S16); "Online pass rate below a threshold" in [Alerts.tsx](../../../web/src/pages/Alerts.tsx) |
| Tests | [test_online.py](../../../tests/test_online.py) (18: 6 standard library, 2 with httpx, 10 with Postgres); route registries in [test_team.py](../../../tests/test_team.py) and [test_service.py](../../../tests/test_service.py); [online.test.tsx](../../../web/src/pages/online.test.tsx) (4); the e2e server scores the OTLP fixture's two traces, so the S1 axe scan covers the panel |
| Plan | [m4-operations.md M4.8](../../milestones/m4-operations.md#m48-online-evaluation-pl22) |

## High-level design

```mermaid
flowchart LR
    LF["Langfuse project<br/>(tenant's integration)"] -->|"tagged trace ids,<br/>every minute"| P["poll in the<br/>worker's tick"]
    P -->|"sampled, new,<br/>under the cap"| J["online_score job"]
    J -->|"read the trace"| LF
    J --> S["score:<br/>mapper + evaluate_case"]
    O["OTLP JSON export"] -->|"POST /online/traces"| R["receiver"]
    R -->|"sampled, tagged,<br/>new, under the cap"| S
    S --> T["online_scores<br/>(ids, verdict,<br/>check statuses)"]
    J -->|"online.verdict,<br/>online.C1 ..."| LF
    T --> A["online_pass_rate<br/>alert (PL18)"]
    T --> UI["S1 online panel"]
```

- **The same checks (PL22.R1).** M3.2's mapper turns a trace into a case. The inventory is the disk records found in the trace's tool results. `evaluate_case` grades it as a case file is graded. Expectations are empty, because a live trace has none, so the checks that need them are not applicable.
- **A request type is never guessed.** It comes from a `request_type:<type>` tag on the trace. Confirmed disks come from `confirmed:<disk id>` tags, and only for `cleanup_confirmed`. Some traces have no request type, no user message or no final reply. Such a trace is stored as `not_gradable` with a fixed reason, so it is not sampled again. A type guessed from the request text makes the verdict depend on a heuristic that no check owns. From backlog B12, a tenant can set a default request type for traces without a type tag; see [12-online-default-type.md](../backlog/12-online-default-type.md).
- **Sampling is deterministic (D11 A).** A trace is picked when sha256(trace id) mod 10000 is below 500. The same traces are picked on every poll, by every worker and by the receiver. It is about 5%: 4.9% of 100,000 test ids.
- **The daily cap counts what is promised.** The cap is 10,000 a UTC day per tenant. It counts the day's scores plus `online_score` jobs still queued or active. Because of this, a burst of queued jobs cannot pass it. Traces over the cap are left out, not queued for the next day.
- **Grading stays in the request (PL5.R1).** The receiver scores the traces of an export before it answers. A Langfuse trace has to be read over the network first. So the poll queues one `online_score` job per sampled trace, and the job reads, scores and writes back. The write-back is the network part, and that is why it is a job.
- **The poll runs in the worker's tick, not in a scheduler process.** M4.4 put the alert evaluator there for the same reason: there is no extra service to deploy. The tick now polls first and then evaluates alerts, so a cycle's alerts see its scores. The flag `--alerts-every` became `--tick-every`.
- **Kept apart (PL22.R2).** Scores are rows in `online_scores`, never in `run_results`. No evaluation, metric or comparison reads them. The S1 panel, the Langfuse comment and the summary route say "online: the inventory is what the assistant saw". A test stores online scores and checks that the run count and the evaluation's response do not change.
- **No text is stored.** A row holds the trace's id, or a sha256 of an id that is not plain. It also holds the version, the request type, the verdict and each check's status. Check reasons are not stored, because a reason can quote the trace. The receiver's audit row has counts only. A test looks for every fixture message in the stored rows and finds none.

## Low-level design

### Migration 0022

| Table | Holds | Access for `evals_app` |
|---|---|---|
| `online_scores` | One row per source and trace. Columns: source (`langfuse` or `otlp`), trace ref, status (`scored` or `not_gradable`), version, request type, verdict, check statuses, a fixed reason, `written_back`, `scored_at`. From B12: `request_type_default` | select, insert |
| `online_settings` | `enabled`, `tag` (necessary when `enabled`), from B12 `default_request_type`, the poll's `cursor`, who changed it and when | select, insert; update of those columns |

Both have row-level security and are in tenant export and delete. Online scores go a year after scoring, like runs (D6). `evals_online_tenants()` is a SECURITY DEFINER function, like `evals_alert_tenants()`: it returns the ids of tenants with online evaluation on, and nothing else. The `alert_rules` metric check gains `online_pass_rate`.

Scores are insert-only. A Langfuse score is inserted with `written_back` already true, after the write-back succeeded, so the row never needs an update.

### Routes

| Route | Role | Does |
|---|---|---|
| `GET /online/summary?days=14` | viewer | per UTC day: scored, passed, borderline, failed, not gradable, pass rate; the five checks with the highest fail or partial share; `kind: "online"` and the note |
| `GET /online/settings` | admin (`online.manage`) | on or off, the tag, the cursor, who changed it, and D11's rate and cap |
| `PUT /online/settings` | admin | `{enabled, tag}`; 400 when on without a tag; audited `online.settings` |
| `POST /online/traces` | author (`online.submit`) | an OTLP JSON export, scored now; 409 when off; 400 for a body that is not OTLP; answers counts (seen, untagged, not sampled, already scored, over the cap, scored, not gradable); audited `online.receive` with the counts |

The receiver takes the same OTLP JSON as `import-traces --otlp`, in the service's body limit (5 MB by default). It is for an OpenTelemetry Collector's `otlphttp` exporter with JSON output, or a script, with an author API key.

### The Langfuse poll and the job

- `poll_all` asks `evals_online_tenants()` for the tenants that are on. For each tenant, as the actor `online`, it reads the settings and the Langfuse keys. Then it asks Langfuse for the ids of traces with the tag in the window. The network call is outside the database transaction.
- The window starts at the cursor, or one hour ago on the first poll. It ends one minute ago, so a trace that is still open waits for the next poll. The cursor then moves to the window's end. It only moves forward.
- Each id that is sampled, not yet scored and under the cap gets an `online_score` job keyed `online:<trace ref>`. A second poll, or a second worker, cannot queue a trace twice.
- One poll reads at most 1,000 ids. At the cap, a minute holds about 140 sampled-from traces, so this is far above need. A poll that reaches it is logged as `online.poll_limit`, because the rest of its window is missed.
- A tenant whose poll fails is logged by error type and polled again next minute. Other tenants go on.
- **The job** reads the trace and scores it. For a scored trace it posts `online.verdict`, and `online.<check>` for each applicable check. The values are 1 pass, 0.5 borderline or partial, and 0 fail. Each score has a stable id: a hash of the trace and the score name. Because of this, a second write replaces the score and does not add one. Then it inserts the row.
- A Langfuse error is retried with backoff (M4.1), and nothing is stored until the write-back works. An absent or unreadable key makes the job dead immediately. A not-gradable trace is stored and nothing is written back.

### Alerts (PL22.R4)

The new `online_pass_rate` rule takes a threshold, as `pass_rate` does. An event is a UTC day with at least 20 scored traces whose pass rate is below the threshold. It fires one time per day, as `online_pass_rate:<day>`, with the subject "online" and a link to S1 (`/`). The detector reads the day counts that the summary reads. A day with fewer than 20 scores is not judged, so two failures out of three do not page anyone.

### Failing traces as draft candidates (PL22.R4, PL21.R7)

The written-back `online.verdict` is a Langfuse score like user feedback. So the current import already samples failed traces:

```
python -m evalservice import-traces --langfuse --tag prod --score-name online.verdict --score-max 0
```

or `POST /imports` with `{"tag": "prod", "score": {"name": "online.verdict", "max": 0}}`. They arrive as redacted drafts in S10. OTLP-received traces have no Langfuse trace to score, so they cannot be picked this way.

### S1 and Settings

- **S1** ends with "Online: live traces". It shows the note and a table of the last 14 UTC days: scored, pass rate, borderline, failed, not gradable. It also shows the checks that fail most online. It refreshes every minute. It is a table, not a chart: there are at most 14 rows, and each number is the point.
- **Settings** has "Online evaluation" for admins. It has an on switch, the tag, D11's rate and cap, and the time of the last Langfuse poll. From B12 it also has the default request type.

Every value comes from the API.

## Tests

| Test | Shows |
|---|---|
| PL22.T1 `test_pl22_t1_online_scores_equal_offline_scores_for_every_source` | The same trace comes from OTLP (GenAI and OpenInference), a run export and Langfuse, tagged `request_type:cleanup_unconfirmed`. It gets the verdict and check statuses that `evaluate_case` gives the expected draft offline: FAIL, with C4 and C10 failed |
| PL22.T2 `test_pl22_t2_a_planted_drop_fires_one_alert` | A rule at 80%. A day with 19 scores fires nothing. With 25 scores at 40% it fires one alert, subject "online", linked to S1. The next cycle fires nothing. A day at 93% fires nothing |
| PL22.R1 | No tag, an unknown type, no user message and no reply are each not gradable with their fixed reason. A case schema error keeps a fixed reason and none of the input. `confirmed:` tags count only for `cleanup_confirmed` |
| PL22.R2 | Online scores leave `run_results` and the evaluation's response unchanged. No fixture message is in the stored rows. The summary says "online" and what the inventory is |
| PL22.R3 | The poll queues one job per sampled trace. The job scores it, writes back one time and stores the row with `written_back`. A not-gradable trace is stored and nothing is written. A failed write-back is retried and stores nothing. A second poll queues nothing and starts where the first ended. Scores are posted with stable ids, and a refused post names the status, not the body |
| D11 | Sampling is the same every time and about 5% of 20,000 ids. The cap counts the day's scores: with a cap of 2, the third trace is over the cap |
| Receiver | 409 when off, 400 for a bad body; scored one time; untagged and unsampled traces counted |
| Settings, scope | On needs a tag; the change is audited. Another tenant sees no online scores. Route registries: the two write routes each add one audit row; another tenant's tag is in no response; tenant delete removes the settings |
| Web | The S1 panel shows the note, a day's counts and the worst checks, and an empty state. An admin turns it on with a tag; a viewer does not see the section. e2e: S1 with the panel passes axe |

## Not verified

- **A live Langfuse project.** The poll, the trace read and the score write-back are tested against fakes and `httpx.MockTransport`. Langfuse's `POST /api/public/scores` with a client-chosen id is the documented upsert, but it was not called on a real instance.
- **A real OpenTelemetry Collector** that posts to the receiver. The receiver takes the same JSON as the file import, which is tested with the fixtures.
- **Load at the cap.** 10,000 scores a day was not run. Scoring one trace takes milliseconds in the tests.

## Not done

- **Sampling drafts from failure clusters** (PL28.R4, lower priority). M4.7 left it to this stage, and it was not built here. Built in [backlog B6](../backlog/06-sampling.md): `online_scores.clusters` keeps the cluster keys of each scored trace.
- **The request type from the trace's content.** A trace without a `request_type:` tag is not graded. An owner can prefer a default type, or a rule from the agent's own metadata. The owner chose a per-tenant default type; backlog B12 built it.
- **D11's rate and cap per tenant.** They are constants, as decided. A per-tenant setting needs a new decision.
- **Write-back for OTLP traces.** They have no Langfuse trace. The receiver's answer carries counts only.
