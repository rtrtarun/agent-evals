# B3 Langfuse export as a job (PL5)

**Status: built.** A maintainer can queue the export of a stored evaluation to the tenant's own Langfuse project. The worker sends the same datasets, dataset runs, traces and scores as the CLI's `run --langfuse`, with retries and dead letters like any other job. This was the last job kind of PL5.R1 without a handler, so PL5 is now built.

| | |
|---|---|
| Core | `case_data` and a `plan` that takes it in [langfuse_export.py](../../../evalsuite/langfuse_export.py); `make_client(base_url, public_key, secret_key)`; `api.export_case_data` in [api.py](../../../evalsuite/api.py) |
| Service | [exports.py](../../../evalservice/exports.py) (queue, inputs, the `langfuse_export` handler, the route); `_insert_export_inputs` in [ingest.py](../../../evalservice/ingest.py); `export.start` in [permissions.py](../../../evalservice/auth/permissions.py); the worker in [\_\_main\_\_.py](../../../evalservice/__main__.py) |
| Migration | [0023_export_inputs.sql](../../../evalservice/migrations/0023_export_inputs.sql) |
| UI | "Export evaluation ... to Langfuse" on the Jobs screen, S12 ([Jobs.tsx](../../../web/src/pages/Jobs.tsx)) |
| Image and CI | `requirements-langfuse.txt` in [Dockerfile](../../../deploy/vm/Dockerfile), `.dockerignore` and the CI service job |
| Tests | [test_exports.py](../../../tests/test_exports.py) (7: 1 standard library, 6 with Postgres); the write-route registry in [test_team.py](../../../tests/test_team.py); [team.test.tsx](../../../web/src/pages/team.test.tsx) |

## 1. Why

The export ran only from the CLI, with keys in environment variables. A team that used the service had to copy reports to a machine with the SDK and the keys. The M4 job queue was built for exactly this kind of network work. But it had no handler, because the SDK was not permitted in the service image. The owner approved that on 2026-12-26.

## 2. High-level design

```mermaid
flowchart LR
    I["ingest<br/>(CLI or POST /evaluations)"] --> E["evaluations.report"]
    I --> X["export_inputs<br/>(inventory, acceptable answers)"]
    U["S12: Export to Langfuse"] -->|"POST /evaluations/{id}/export"| Q["langfuse_export job<br/>key: tenant, evaluation, host"]
    Q --> W["worker"]
    E --> W
    X --> W
    J["judge_results"] --> W
    V["vault: langfuse<br/>(host, keys)"] --> W
    W -->|"SR-7 host check,<br/>evalsuite.api.export_langfuse"| L["tenant's Langfuse"]
```

## 3. Low-level design

- **What the export needs.** `report.json` has the graded runs, but not each case's inventory or acceptable answers. `langfuse_export.case_data(cases)` gives those as plain JSON, and `plan()` accepts it in place of the cases. A test shows that the plan from stored data equals the plan from the case files.
- **`export_inputs`.**
  - One row per case of an evaluation, filled at ingest, with insert-only rights.
  - Row-level security per tenant, and the same one-year retention as `judge_inputs`.
  - Included in tenant export and tenant delete.
  - A second ingest of the same reports adds the rows to an evaluation stored before B3. M4.1 did the same for judge inputs.
- **Queue.**
  - `POST /api/v1/evaluations/{id}/export` needs `export.start` (maintainer) and the tenant's Langfuse integration (409 without it).
  - The job key is the sha256 of the tenant, the evaluation and the Langfuse host. So a second request returns the same job (`queued: false`), and a new host gets a new job.
  - One `export.queue` audit row records the host, not the keys.
- **The handler.**
  - It reads the integration, the stored report, the export inputs and any judge results stored by judge jobs.
  - It checks the host as trace imports do (SR-7: https, public addresses unless listed in `EVALS_PRIVATE_SOURCE_HOSTS`).
  - It then calls `evalsuite.api.export_langfuse`, the CLI's own code.
  - The result counts the dataset runs sent and skipped.
- **Errors.**
  - No integration, no evaluation, absent export inputs or a private host: dead immediately, with the reason.
  - An absent SDK: dead, and the error names `requirements-langfuse.txt`.
  - Any SDK or network error: retried, and stored as its type name only, because the text can quote a key.
- **Idempotent (PL5.R3).** The export skips dataset runs whose name, the version plus a hash of its runs, already exists. Items have stable ids. A retry or a second job adds nothing.

## 4. Alternatives

- **Store the case files with each evaluation.** Rejected: more data than the export needs, and the case schema can change under stored rows. `export_inputs` holds exactly what the export sends.
- **Rebuild the cases from `judge_inputs`.** Rejected: those are text for the judge, and they do not include the acceptable answers.
- **Call the Langfuse HTTP API without the SDK.** Rejected: it duplicates `langfuse_export`, and the two can become different. The owner approved the SDK in the image.

## 5. Verification

- `test_exports.py`:
  - The plan from stored case data equals the plan from cases.
  - Every stored case has its export input.
  - A queue request needs the integration. It is audited one time and deduplicated.
  - The job sends what the CLI sends: the same items and runs to a fake client. A rerun skips every run.
  - An evaluation without export inputs is a dead letter that says what to do.
  - A private host is refused.
  - A Langfuse error is retried and stored without its text.
- `test_team.py`: the new write route adds exactly one audit row (PL3.T1).
- UI: a maintainer queues the export from S12, and an author sees no button.
- Full suite: 498 tests, 2 skipped, with the test database and every optional package.

## 6. Changes for users

- On the Jobs screen, choose an evaluation and press "Export evaluation ... to Langfuse". The tenant's Langfuse integration (Settings) must be set.
- The service image now includes `langfuse==5.3.0`.
- The CLI's `python -m evalsuite run --langfuse` is unchanged.

## 7. Limits

- Not run against a live Langfuse from the worker. The tests use the same fake client as the CLI export tests. The CLI export itself was checked against Langfuse 4.105.0 in Docker in M0.
- Langfuse ingests in the background. Because of this, an export queued seconds after another cannot see the first one's runs yet. It can send them two times. The job key stops a second job for the same host. But a retry after a partial send can still do this.
