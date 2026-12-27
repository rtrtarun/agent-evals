# M1.2 Service, Postgres store and read API (D2 C, D17)

**Status: built.** Code: [evalservice/](../../../evalservice/): [db.py](../../../evalservice/db.py), [migrations/](../../../evalservice/migrations/), [ingest.py](../../../evalservice/ingest.py), [store.py](../../../evalservice/store.py), [schemas.py](../../../evalservice/schemas.py), [app.py](../../../evalservice/app.py), [features.json](../../../evalservice/features.json). Local database: [deploy/local/](../../../deploy/local/docker-compose.yml). Pins: [requirements-service.txt](../../../requirements-service.txt). Tests: [tests/test_service.py](../../../tests/test_service.py). Plan: [m1-insight.md M1.2](../../milestones/m1-insight.md#m12-service-postgres-store-and-read-api-d2-c-d17).

## Why

Until now every result lived in one `report.json`, overwritten by the next run. The UI (M1.9) needs every evaluation, kept side by side, with fast filters ("all runs where C4 failed in v2"). It also needs links between runs, manifests and dataset versions. Postgres was chosen from M1 (D2 C). Because of this, M2's tenants, roles and audit use the same store, and no data moves.

The core stays as it is: `evalsuite/` is still standard library and file-based, and the CLI needs no database. The service is a separate, optional package that reads what the core writes.

## High-level design

```mermaid
flowchart LR
    RUN["python -m evalsuite run<br/>report.json, manifest.json"] --> ING["python -m evalservice ingest reports/<br/>(local command; no HTTP write)"]
    CASES["cases/"] --> ING
    ING -->|"SET ROLE evals_app<br/>INSERT only"| PG[("Postgres 17<br/>127.0.0.1:5433")]
    MIG["db.migrate<br/>(owner, advisory lock)"] --> PG
    PG -->|"SELECT only"| API["FastAPI /api/v1<br/>127.0.0.1:8001, GET only"]
    API --> SDK["evalsuite.api<br/>compare_results, bisect_result,<br/>check_comparable, diff_members"]
    API --> UI["React UI (M1.9)"]
    API --> OA["/api/v1/openapi.json"]
```

- **Writes are local only.** Results reach Postgres through `python -m evalservice ingest`, never over HTTP. Every `/api/v1` route is `GET` (M1 exit criterion 4).
- **No grading in the service.** Comparison, bisect, comparability and dataset diffs come from new `evalsuite.api` functions that work on stored results. Because of this, the service gives the same answers as the CLI.
- **Ready for tenants.** Every table has `tenant_id`, and every query filters on it. M1 uses the one built-in tenant `local`.

## Low-level design

### Schema (`migrations/0001_init.sql`)

| Table | Key | Holds |
|---|---|---|
| `tenants` | `tenant_id` | `local` |
| `datasets` | tenant, `dataset_id` | Named case folders, `cases` by default |
| `dataset_versions` | tenant, dataset, `version_id` (the case-set hash) | Case count, split counts, and `members`: each case's hash and split, so versions can be diffed without the files |
| `evaluations` | tenant, `evaluation_id` | The stored `report.json` plus `label_mismatches` (jsonb), its sha256, the dataset version, `ingested_at` |
| `manifests` | tenant, evaluation | The manifest (jsonb), with `code_sha`, `dirty`, `checks_version` and `case_set_hash` as columns |
| `run_results` | tenant, evaluation, case, version, run | Verdict, label, `label_mismatch`, split, request, and the run object (jsonb) |
| `check_results` | ... plus `check_id`; group checks use run `''` | Status, severity, score, reason; indexed for "runs where check X failed" |
| `judge_results` | as `run_results` | Advisory judge output, when present |
| `comparisons` | tenant, evaluation, base, new | The comparison that came with the evaluation |

Results are stored twice on purpose: whole, as jsonb, for exact fidelity ("the same numbers as `report.json`"), and as rows, for filters and counts in SQL.

### Insert-only results (`0002_app_role.sql`)

The role `evals_app` (no login) gets `SELECT` and `INSERT` on the data tables, and nothing else. Every service connection (`db.connect`) runs `SET ROLE evals_app`. Because of this, ingest and the API cannot `UPDATE` or `DELETE` a stored result, also through a bug: Postgres refuses. Migrations run as the owner user of the connection. New tables must be granted in their own migration; nothing is granted by default.

### Migrations (`db.migrate`)

- One transaction. It takes the advisory lock `pg_advisory_xact_lock(0x65766C73)`, so two processes that start together apply each file one time.
- `schema_migrations` records each file's name and the sha256 of its LF-normalised text. A file changed after it was applied is refused, because databases that already ran the old text are silently different. Changes go in a new file.
- It runs at service start-up and before each ingest, and on its own as `python -m evalservice migrate`.

### Ingest (`ingest.load`, `ingest.store`)

1. Read `report.json` and `manifest.json` (both necessary), and `comparison.json` if present.
2. Load `--cases` through the SDK. Its case-set hash must equal the manifest's, or the report is refused: it was not produced by these cases.
3. Add `label_mismatches` with `api.label_mismatches`.
4. Recompute the comparison from the report with `api.compare_results`. It picks groups by the exact version names. Only its labels get `@base` and `@new` when both names are equal. Until the M1 safety-guard review, it removed everything after `@`. Because of this, `m@a` against `m@b` compared `m` with `m` and can hide a regression (`test_compare_results_uses_the_exact_version_names`). Store `comparison.json` only if it matches; a stale one is skipped with a warning.
5. **Evaluation id:** the first 12 hex characters of the sha256 of the canonical manifest. The manifest includes the version filter, code, check hashes and case-set hash.
6. In one transaction, under an advisory lock on the id:
   - Same id and same report sha256: `exists`, and nothing is written. The folder can bring a checked comparison for a pair not yet stored. Then that comparison is inserted and the outcome is `comparison added` (fixed in M1.9; see [09-react-ui.md](09-react-ui.md)).
   - Same id but a different report: refused as a conflict. The same inputs must never give different results.
   - Otherwise, insert the dataset, dataset version, evaluation, manifest, runs, checks, judge results and comparison.

### Read API (`app.create_app`)

All routes are under `/api/v1`, `GET` only, scoped to tenant `local`:

| Route | Returns | For screen |
|---|---|---|
| `/health` | status, tenant | |
| `/evaluations` | Newest first: id, dataset version, code sha, dirty, versions, counts | S1 |
| `/evaluations/{id}` | Summary, reliability, review queue, label mismatches, by split, stored comparisons, manifest | S1 |
| `/evaluations/{id}/manifest` | The manifest | S3, S4 |
| `/evaluations/{id}/runs?version=&verdict=&check=&split=&case_id=&label_mismatch=` | Run rows with failed checks; `check` means the check failed or was partial | S2 |
| `/evaluations/{id}/runs/{case}/{version}/{run}` | Request, response, tool calls, state changes, every check, judge, manifest | S3 |
| `/evaluations/{id}/checks` | Per check: totals by status and failure rate | S5 |
| `/evaluations/{id}/compare?base=&new=&against=&allow_check_change=` | The comparison, plus `changed_checks` | S4 |
| `/evaluations/{id}/bisect?versions=v1,v2&case=` | First bad version per case | S4 |
| `/datasets`, `/datasets/{id}/versions`, `/datasets/{id}/diff?from=&to=` | Datasets, versions with split counts, cases added, removed and changed | S7 |
| `/platform/features` | PL1–PL30: milestone, status and spec link, from `features.json` | S17 |
| `/openapi.json` | OpenAPI 3.1, generated by FastAPI from the response models | PL27.R1 |

**A comparison of two evaluations (PL4.R2).** With `against=OTHER`, the base version is taken from the other evaluation. If the manifests' check hashes differ, the reply is 409 `conflict` with the names of the checks, unless `allow_check_change=true`. With that flag, the reply lists the changed checks.

**Errors.** One shape, `{"error", "code"}`, with codes `not_found` (404), `invalid` (400 for a bad query; 405 for a write method), `conflict` (409) and `unavailable` (503, database down). Another tenant's row is a plain 404.

**Static UI.** If `web/dist/index.html` exists, it is served at `/`, and every response carries a strict Content-Security-Policy ([09-react-ui.md](09-react-ui.md)). The Swagger and ReDoc pages are turned off, because they load scripts from a CDN.

### Running it

```bash
pip install -r requirements-service.txt
cd deploy/local && cp postgres.env.example postgres.env   # set a password
docker compose -p agent-evals-local --env-file postgres.env up -d && cd ../..
export EVALS_DATABASE_URL=postgresql://evals:PASSWORD@127.0.0.1:5433/evals
python -m evalsuite run && python -m evalsuite compare v1 v2
python -m evalservice ingest reports        # evaluation cd5f2b846c8d: stored
python -m evalservice serve                 # http://127.0.0.1:8001/api/v1/evaluations
```

## Alternatives

| Option | Why not |
|---|---|
| SQLite or files for M1 | Decided against in D2: M2 needs row-level security and concurrent writers |
| An ORM (SQLAlchemy) | D17 chose plain SQL migrations. The queries are few and read-mostly; SQL keeps the tenant filter visible in every query. |
| Alembic | Generated migrations and another dependency. An ordered folder of SQL files with checksums covers M1. |
| `POST /evaluations` to upload results | A write route in M1 needs authentication, which arrives in M2. A local command is safe by construction. |
| Store only rows, rebuild the report from them | Exact fidelity then depends on reassembly code. The jsonb copy is the report. |
| Evaluation id from a random UUID | Two loads of the same files store two evaluations |
| Restrict updates with triggers | A role without the privilege is simpler and also covers `DELETE` and `TRUNCATE` |
| A connection pool | One connection per request is enough on a laptop. Pooling (psycopg_pool) can come with load in M4/M5. |

## Verification

With the local Postgres 17.6 (`deploy/local`) and in CI with a Postgres service container:

| Test | Shows |
|---|---|
| `test_apply_on_empty_then_again_with_no_change` | Both migrations apply on an empty database; a second run applies nothing; the `local` tenant exists |
| `test_a_changed_applied_migration_is_refused` | A checksum mismatch stops migration with the file name |
| `test_ingested_numbers_equal_report_json` | Summary, reliability, review queue, label mismatches and every run verdict through the API equal the SDK's result; 55 runs; versions `examples`, `v1`, `v2`; the comparison was stored |
| `test_ingesting_twice_stores_one_evaluation` | Second store returns `exists`; one row |
| `test_a_different_report_under_the_same_manifest_is_a_conflict` | Refused with "different report" |
| `test_reports_from_other_cases_are_refused` | A case folder absent one case is refused (case-set hash) |
| `test_run_filters_and_detail` | `verdict`, `check`, `version` and `label_mismatch` filters; detail with 11 run checks and the manifest; unknown run 404 |
| `test_compare_and_bisect_equal_the_sdk` | Identical to `api.compare` and `api.bisect`; unknown version 404 |
| `test_pl4_r2_comparing_across_changed_checks_needs_permission` | A second evaluation with a changed C4 hash: 409 that names C4; permitted with the flag, which lists C4 |
| `test_checks_datasets_and_features` | 12 checks with C4 counted over 55 runs; one dataset and version of 11 cases; empty self-diff; 30 features, PL4 built |
| `test_exit_criterion_4_every_route_is_read_only` | POST, PUT, PATCH and DELETE on every `/api/v1` route: 405, `invalid` |
| `test_the_service_role_cannot_change_stored_results` | `UPDATE` and `DELETE` as the service role raise `InsufficientPrivilege` |
| `test_another_tenants_rows_are_not_found` | Another tenant's dataset is 404 and is not listed |
| `test_errors_have_one_shape` | 404 and 400 bodies |
| `test_openapi_lists_every_route` | The generated OpenAPI 3.1 has every route, only `get`, and passes `openapi-spec-validator` |

Each test class creates its own database and drops it afterwards; none was left behind. On the command line, `ingest reports` stored evaluation `cd5f2b846c8d`, and a second run printed `already stored`.

Results: 146 tests. Without the optional packages and a database, 23 skip (15 of them service tests). In the venv with `EVALS_TEST_DATABASE_URL` set, 2 skip (DeepEval).

CI gets a new job, **Service with Postgres**:
- a `postgres:17.6` service container;
- the service packages, pytest and `openapi-spec-validator` 0.9.0, CI-only as the M1 entry gate permits;
- the whole suite, so the database tests and both OpenAPI validators run;
- the sample reports ingested twice through the command line.

## Changes for users

- A new optional package, `evalservice`, with `python -m evalservice migrate | ingest | serve`, and `requirements-service.txt`.
- `deploy/local/` has a Postgres compose file. Its port is published on `127.0.0.1` only, and the password lives in the git-ignored `postgres.env`.
- New SDK functions, which the service uses and anyone can call: `compare_results`, `bisect_result`, `check_comparable`, `dataset_members`, `diff_members`, `label_mismatches` and `list_checks`. The MCP server's `list_checks` now uses the last one.

## Differences from the plan, and limits

- **Bisect is a `GET`** on an evaluation, as the plan said, not the spec's `POST /bisect`: it only reads.
- **Two routes beyond the spec table:** `/evaluations/{id}/checks` for S5 and `/evaluations/{id}/compare` for S4. Both are reads.
- **Error code `unavailable`** (503) is added to the spec's list, for a database that is down.
- **Ingest needs `--cases`** (default `cases`), to prove the report came from those cases and to store per-case hashes for diffs. The plan named only the report folder.
- **No authentication.** The service binds to `127.0.0.1` and warns on any other host. Sign-in is M2.
- **One connection per request,** no pool.
- **`ingested_at` and `first_seen` are wall-clock times.** They are metadata, never part of a result or a verdict.
