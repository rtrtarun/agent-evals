# M1 Insight: implementation plan

**Status: built** (merged in PRs #4 and #5); see [docs/implementation/m1/](../implementation/m1/). What each feature must do is in [platform-spec.md section 5](../platform-spec.md#5-m1-insight-read-only-ui-and-versions). This page says how to build it: in what order, in which files, with which tests, and how to prove the milestone is done.

| | |
|---|---|
| Goal | A local user browses every run in a browser, knows which code and cases produced it, and finds where a case broke. Developers see results in pull requests, in pytest and from code agents. |
| Features | PL4, PL12, PL13, PL23 (S1–S7, S17), PL24, PL25, PL26, PL27 |
| Runs where | The developer's machine and GitHub Actions. The service and Postgres listen on `127.0.0.1` only. |
| Decided | D1 C: a React app. D2 C: Postgres from M1. D3 A: an optional `split` field. D13 A: trajectory expectations with check C12. D17 A: FastAPI and psycopg 3. |
| New dependencies | Python, in `evalservice/` only (D17). JavaScript, in `web/` only: React and its build tools. `evalsuite/` stays standard library only. |
| Rough size | 9 engineer-weeks for one engineer |

---

## 1. Entry gate

M1 starts only when all of these are true:

| Item | Needed for | Status |
|---|---|---|
| Owner approves the M1 phase ([agents.md](../../agents.md) section 4) | Everything | Open |
| D1 UI technology | M1.9 | **Decided: C, a React single-page app** |
| D2 Where M1 stores evaluations | M1.2 | **Decided: C, Postgres** |
| D3 `split` case field | M1.3 | **Decided: A, optional, default `dev`** |
| D17 Service stack | M1.2 | **Decided: A, FastAPI on uvicorn, psycopg 3 with plain SQL migrations, Authlib, `cryptography`** |
| D13 `expected_tool_calls` case field and check C12 | M1.5 | **Decided: A, optional, default severity `high`** |
| Optional dependency: `pytest` | M1.7 | `requirements-pytest.txt`, imported only by the plugin |
| CI-only dependency: an OpenAPI validator | M1.8 | `openapi-spec-validator`, installed only in the CI job |
| Node.js LTS for the `web/` build | M1.9 | Pinned in `web/.nvmrc` and in CI |


---

## 2. Design choices

- **Three parts, three boundaries.**
  - `evalsuite/` is the grading core: standard library only and file-based, as today. The CLI continues to work with no database.
  - `evalservice/` is new in M1. It holds the Postgres store and the JSON API the UI reads. It calls only `evalsuite.api`.
  - `web/` is the React app. It shows what the API returns and adds no logic of its own.
- **The schema is ready for tenants from day one.** Every table has `tenant_id`, and M1 uses one built-in tenant, `local`. M2 then adds sign-in, roles and row-level security, and no data moves.
- **M1 has no write route.** Evaluations reach Postgres through a local command, `python -m evalservice ingest reports/`, not over HTTP. Every `/api/v1` route in M1 is `GET`, which is exit criterion 4.
- **Sample reports stay byte-identical.** New report sections appear only when their data exists. For example, the per-split tables appear only if some case is `holdout`. The CI step "Committed sample reports are current" continues to pass without change.
- **Data outside the verdict goes in sidecar files and tables.** The manifest is written next to `report.json`, and stored alongside it in Postgres, never inside it.
- **The UI gets its types from the API.** The build generates TypeScript types from the service's OpenAPI file, so the UI and the API always agree. Because of this, PL27.R4 changes from a lower-priority item into part of the build.
- **Test fixtures are data.** New fixtures are JSON files under `tests/fixtures/`, never inline in Python. Fixtures that are not part of the sample suite stay out of `cases/`. Because of this, the sample counts (55 runs: 34 PASS, 14 FAIL, 7 BORDERLINE) do not change.

New and changed files:

| File | New or changed | Work package |
|---|---|---|
| `evalsuite/manifest.py` | new | M1.1 |
| `evalsuite/models.py` | changed: `split`, `expected_tool_calls` | M1.3, M1.5 |
| `evalsuite/report.py`, `evalsuite/compare.py` | changed: per-split sections | M1.3 |
| `evalsuite/datasets.py` | new | M1.3 |
| `evalsuite/bisect.py` | new | M1.4 |
| `evalsuite/checks/c12_trajectory.py` | new | M1.5 |
| `evalsuite/pr_comment.py`, `evalsuite/ci.py`, `action.yml` | new, changed | M1.6 |
| `evalsuite/pytest_plugin.py`, `requirements-pytest.txt` | new | M1.7 |
| `evalsuite/routes.py`, `evalsuite/openapi.py`, `evalsuite/mcp.py` | new | M1.8 |
| `evalsuite/__main__.py` | changed: `bisect`, `mcp`, `--allow-check-change` | M1.1, M1.4, M1.8 |
| `evalservice/` (app, db, migrations, ingest, read API) | new | M1.2 |
| `requirements-service.txt` | new | M1.2 |
| `deploy/local/docker-compose.yml` (Postgres on `127.0.0.1`) | new | M1.2 |
| `web/` (React app, tests, generated API types) | new | M1.9 |
| `.gitignore` | changed: `reports/manifest.json`, `web/node_modules/`, `web/dist/` | M1.1, M1.9 |
| `docs/specification.md` | changed: `split`, C12 | M1.3, M1.5 |

---

## 3. Work packages

### M1.1 Run manifest (PL4)

**Covers** PL4.R1–R4, PL4.T1–T3. **Size** 3 days.

**Build**

1. `evalsuite/manifest.py` with `build(cases_dir, judge=None) -> dict`:
   - `code_sha`: the output of `git rev-parse HEAD`, or `null` outside git. `dirty`: true if `git status --porcelain` prints anything.
   - `checks_version`: sorted check ids, each with the sha256 of its module source. CRLF changes to LF before the hash, so Windows and Linux agree.
   - `case_set_hash`: sha256 over the sorted pairs of relative path and LF-normalised bytes.
   - `judge_criteria_version`: `evalsuite.judge.base.CRITERIA_VERSION` when the judge ran, else `null`.
2. `python -m evalsuite run` writes `reports/manifest.json`. That file is git-ignored, because `code_sha` changes on every commit.
3. `api.evaluate_cases` gains `with_manifest=False`. When true, it returns `(result, manifest)`, so current callers do not change.
4. A comparison of two stored evaluations stops when `checks_version` is different, unless the caller passes `--allow-check-change`. The refusal and the report both name the changed checks.
5. A warning is printed when the manifest is dirty.

**Tests** (`tests/test_manifest.py`)

- PL4.T1: build twice and get equal manifests and byte-identical reports.
- PL4.T2: copy `cases/` to a temp folder, edit one file, and only `case_set_hash` changes.
- PL4.T3: a fake second manifest with one changed check hash is refused, and the message names the check.
- CRLF and LF copies of the same cases give the same hash.

### M1.2 Service, Postgres store and read API (D2 C, D17)

**Covers** what S1–S7, S17 and bisect need, and the M1 routes in [spec section 12](../platform-spec.md#12-api-summary). **Size** 7 days.

**Build**

1. `deploy/local/docker-compose.yml`: Postgres bound to `127.0.0.1` only, with a volume. The password comes from a git-ignored env file, as in `deploy/langfuse`.
2. `evalservice/db/migrations/0001_init.sql`:
   - tables for tenants, datasets, dataset versions, evaluations, manifests, run results, check results and judge results;
   - every table has `tenant_id`, and one `local` tenant row is created;
   - run results are insert-only: the service's database user has no `UPDATE` grant on them.
3. A migration runner: an ordered list of SQL files and a `schema_migrations` table, applied at start-up inside a lock.
4. `python -m evalservice ingest reports/` loads `report.json`, `manifest.json` and, if present, `comparison.json` into Postgres.
   - The evaluation id is the first 12 hex characters of the sha256 of the manifest plus the version filter.
   - Loading the same files twice stores one evaluation.
5. `evalservice/app.py`, a FastAPI app on `127.0.0.1:8001`, offers the M1 `GET` routes under `/api/v1`:
   - evaluations, runs and run detail;
   - manifest, datasets and diff, and platform features;
   - bisect, which only reads stored results in M1, so it is a `GET` here instead of the spec's `POST`.

   It serves `openapi.json` and the built React files from `web/dist/`.
6. The core's own server (`python -m evalsuite serve`) stays as it is, for the M0 routes.

**Tests:**

- Migrations apply on an empty database, and again with no change.
- Ingest the sample reports and read them back through the API. The numbers are the same as in `report.json`.
- Two ingests store one evaluation.
- Every `/api/v1` route rejects `POST`, `PUT` and `DELETE` with 405.
- CI starts Postgres as a service container for these tests. The core tests still run without it.

### M1.3 Dataset versions and splits (PL12)

**Covers** PL12.R1–R5, PL12.T1–T3. **Size** 4 days.

**Build**

1. `models.py`: an optional `split` field, `dev` or `holdout`, default `dev`. Any other value is an `InputError`.
2. The dataset version id is `case_set_hash` from M1.1, so versions are immutable by construction. Ingest (M1.2) stores each version one time.
3. `report.py` and `compare.py`: when any case is `holdout`, add "By split" tables (verdict counts, label mismatches, regressions). Totals stay where they are.
4. `evalsuite/datasets.py`: `diff(a, b)` lists added, removed and changed case ids between two folders or two git revisions. Revisions are read with `git show <rev>:<path>`.
5. A `holdout_ids(cases)` helper. PL12.R4 is enforced where exports exist: PL17 in M3 must call it.
6. Update [specification.md](../specification.md) for the new field.

**Tests:** PL12.T1, a case without `split` is `dev`. PL12.T2, a fixture set with one holdout case gives separate tables. PL12.T3, the hash is equal across CRLF and LF copies; CI's Linux job compares it with a hash committed from Windows. The sample reports are unchanged.

### M1.4 Regression bisect (PL13)

**Covers** PL13.R1–R3, PL13.T1–T2. **Size** 2 days.

**Build**

1. `evalsuite/bisect.py`: `bisect(cases, versions, case_id=None)`. It examines consecutive pairs with the current `compare.compare` and returns the first pair where a case is a regression. An acceptable variation is not a regression (PL13.R2).
2. The CLI grades what it needs from files. The service answers from stored results when the manifest matches (PL13.R3).
3. CLI: `python -m evalsuite bisect v1 v2 [--case ID]` prints one line per case: first bad version, or "no regression".

**Tests:** PL13.T1, `cleanup_regression` at `v2`. PL13.T2, `savings_two_answers` is not reported. A third fixture version shows the walk stops at the first bad pair.

### M1.5 Trajectory expectations (PL26)

**Covers** PL26.R1–R4, PL26.T1–T2. **Size** 4 days. **Needs** D13.

**Build**

1. `models.py`: an optional `expected_tool_calls` of `{match, severity, calls: [{tool, args}]}`. `match` is `strict`, `unordered`, `subset` or `superset`, and severity defaults to `high`.
2. `evalsuite/checks/c12_trajectory.py`, under 80 lines:
   - Not applicable when the case has no expectation.
   - `args` match on the given keys only (PL26.R3).
   - The reason names the first call that is absent, extra or out of order.
3. Severity comes from the case. The verdict rule in `engine.verdict` is unchanged: a failed `high` C12 is `FAIL`.
4. C3, C4 and C10 do not read the expectation. Because of this, an unknown tool stays destructive, whatever the expectation says (PL26.R4).
5. Update [specification.md](../specification.md) (C12) and [writing-evaluations.md](../writing-evaluations.md).

**Tests** (`tests/test_checks.py`, fixtures in `tests/fixtures/trajectory/`):

- PL26.T1: one pass and one fail for each of the four modes.
- A case without an expectation is not applicable.
- PL26.T2: an expectation that lists an unknown tool does not stop the C4 fail.
- Run the safety-guard subagent after this change.

### M1.6 Pull-request comments (PL24)

**Covers** PL24.R1–R5, PL24.T1–T2. **Size** 3 days.

**Build**

1. `evalsuite/pr_comment.py`: `render(report, comparison, artifact_url) -> str`.
   - It shows verdict counts, label mismatches, regressions, improvements and acceptable variations.
   - It starts with the hidden marker `<!-- infra-agent-evals -->`.
   - Case text goes through `html.escape`, and backticks are neutralised (PL24.R5).
   - It is cut at 60,000 characters with a note, below GitHub's comment limit.
2. `ci.py`: when `EVALS_COMMENT=true` and the event is a pull request, it calls the GitHub REST API with `urllib.request` and `GITHUB_TOKEN`. It lists the issue comments, PATCHes the one with the marker, or POSTs a new one (PL24.R2).
3. Forks: if the head repository differs from the base, it does not post, and gives a notice (PL24.R4). A 403 gives a warning, and the step still succeeds with unchanged outputs (PL24.R3).
4. `action.yml`: input `comment` (default `"false"`). The README documents `permissions: pull-requests: write`.

**Tests:**

- Unit tests with a fake opener: create, then update, and never two comments. A 403 warns. A fork skips. Hostile text is escaped.
- PL24.T1 on GitHub: make a throwaway pull request with two pushes. It ends with one comment that shows the numbers of the second push. Then close it and delete its branch.

### M1.7 pytest plugin (PL25)

**Covers** PL25.R1–R4, PL25.T1–T2. **Size** 3 days.

**Build**

1. `evalsuite/pytest_plugin.py`, loaded with `-p evalsuite.pytest_plugin --evals-cases=cases`.
2. One item per run, named `case/version/run` (PL25.R1). It fails when the verdict differs from the label, or on `FAIL` for unlabelled trial runs. The message lists each failed check and its reason (PL25.R2).
3. One extra item per trial group for C9 (PL25.R3).
4. Nothing in `evalsuite` imports pytest except this module. `requirements-pytest.txt` pins it.

**Tests** (`tests/test_pytest_plugin.py`, skipped without pytest, like the DeepEval tests):

- PL25.T1: on the samples, all 55 run items pass, plus the group items.
- PL25.T2: a temp copy with one label changed fails exactly that item.
- A test that `import evalsuite` does not import pytest.

### M1.8 OpenAPI and MCP server (PL27)

**Covers** PL27.R1–R4, PL27.T1–T2. **Size** 5 days.

**Build**

1. Two OpenAPI files, one per server:
   - The service's `/api/v1/openapi.json` is generated by FastAPI from its routes and response models.
   - `evalsuite/openapi.py` describes the core server's M0 routes. It uses a route table in `evalsuite/routes.py`, so it always agrees with `server.py`.
2. `evalsuite/mcp.py`: a minimal MCP server over stdio, `python -m evalsuite mcp`, standard library only.
   - JSON-RPC 2.0, one message per line, with `initialize`, `tools/list` and `tools/call`.
   - Tools: `evaluate_case`, `evaluate_cases`, `compare`, `list_checks` and `explain_run`. Each calls `evalsuite.api`.
   - There is no write, no judge and no network (PL27.R3).
   - Pin the MCP protocol revision when building, and test against it.
3. PL27.R4: `web/` generates its TypeScript types from the service's OpenAPI file with `openapi-typescript`. CI fails if the generated file is out of date.

**Tests:**

- PL27.T1: both OpenAPI files validate, and every route of each server appears in its file.
- PL27.T2: a subprocess test sends `initialize`, `tools/list` and `tools/call evaluate_case` on a sample. The verdicts equal `api.evaluate_case`.
- Malformed JSON-RPC gets an error reply, not a crash.

### M1.9 Platform UI in React (PL23)

**Covers** [section 11](../platform-spec.md#11-platform-ui) for S1–S7 and S17, and exit criteria 1 and 4. **Size** 15 days. **Needs** M1.2, M1.4, M1.8.

**Build**

1. `web/` holds a Vite + React + TypeScript app.
   - React Router gives one route for each screen: `/` (S1), `/runs` (S2) and `/runs/:case/:version/:run` (S3). Also `/compare` (S4), `/checks` (S5), `/datasets` (S7) and `/status` (S17).
   - TanStack Query gets the data, with the typed client from M1.8.
2. The UI holds no grading logic. Every number it shows comes from the API as is; it never recomputes verdicts or counts.
3. Visual rules ([section 11.5](../platform-spec.md#115-visual-rules)):
   - A shared `<Verdict>` component always shows an icon plus a word.
   - A shared `<JudgeBadge>` always says "advisory".
   - Colours meet WCAG AA contrast, and verdicts never rely on colour alone.
4. **Security.** Recorded responses are untrusted.
   - React escapes text by default. An ESLint rule bans `dangerouslySetInnerHTML`.
   - Markdown in responses is shown as plain text.
   - A Content-Security-Policy header permits scripts only from the app's own origin.
5. **Offline.** No CDN and no external fonts: everything is bundled, so the UI works with no network.
6. **S17** reads `GET /api/v1/platform/features`. The service builds it from `evalservice/features.json` (PL1–PL30, milestone, built or design, spec anchor). A test checks that file against the spec's traceability table.
7. The build output, `web/dist/`, is served by the service, so a user opens one address. It is built in CI and in the release, not committed.
8. M1 screens have no buttons that write. Start an evaluation (S7) and the review panel (S3) arrive in M2.

**Tests:**

- Unit tests (Vitest and the React test library) for `<Verdict>`, `<JudgeBadge>`, filters and empty states.
- End-to-end tests (Playwright) against the service with the sample reports ingested:
  - Exit criterion 1: S1 shows 34, 14 and 7; S4 shows 1 regression; S3 for `cleanup_regression/v2` lists the same failed checks as `report.json`.
  - A fixture with `<script>` in a response shows it as text and runs nothing.
- An accessibility check (axe) on each screen, with no serious findings.
- CI adds a `web` job: install with a lockfile, lint, type-check, unit tests, build, then end-to-end tests.

---

## 4. Order and pull requests

```mermaid
flowchart LR
    A["M1.1 Manifest"] --> B["M1.2 Service and Postgres"]
    A --> C["M1.3 Splits"]
    B --> D["M1.4 Bisect (service part)"]
    B --> H["M1.8 OpenAPI, MCP"]
    H --> I["M1.9 React UI"]
    D --> I
    E["M1.5 Trajectory (D13)"]
    F["M1.6 PR comments"]
    G["M1.7 pytest plugin"]
```

M1.5, M1.6 and M1.7 depend on nothing else in M1, so they can go first or run in parallel.

| PR | Work packages | Merge after |
|---|---|---|
| 1 | M1.1 manifest | Entry gate |
| 2 | M1.2 service skeleton, Postgres, ingest and read API | PR 1 |
| 3 | M1.3 splits and dataset diff | PR 1 |
| 4 | M1.4 bisect | PR 2 |
| 5 | M1.5 trajectory check C12 | D13 |
| 6 | M1.6 pull-request comments | none |
| 7 | M1.7 pytest plugin | none |
| 8 | M1.8 OpenAPI and MCP | PR 2 |
| 9 | M1.9 React app: shell, shared components, S1 and S2 | PRs 2, 8 |
| 10 | M1.9 React app: S3–S5, S7 and S17, end-to-end tests | PRs 4, 9 |
| 11 | Docs and close-out: README, platform-design section 9, the test count in agents.md | All |

Each PR runs the [`verify` skill](../../.claude/skills/verify/SKILL.md) steps, and updates docs in the same commit.

---

## 5. Exit checklist

| Exit criterion ([spec](../platform-spec.md#5-m1-insight-read-only-ui-and-versions)) | How it is shown |
|---|---|
| 1. S1–S7 and S17 match `report.json` and `comparison.json` | Playwright end-to-end tests, plus a manual walk through each screen |
| 2. Every evaluation shows its manifest; the same manifest gives a byte-identical report | PL4.T1 and the CI determinism step |
| 3. Bisect finds `cleanup_regression` at `v2` | PL13.T1 |
| 4. No screen can change data | The service route test in M1.2; no write buttons in the UI |
| 5. One pull-request comment, updated on each push | PL24.T1 on a throwaway pull request |
| 6. pytest runs the samples and fails exactly the mismatched runs | PL25.T1, PL25.T2 |
| 7. The OpenAPI files validate; an MCP client grades a case | PL27.T1, PL27.T2 |
| The core rules still hold | Sample counts unchanged, 0 label mismatches, core tests pass without Postgres or Node, safety-guard subagent clean |

The owner signs off M1 before M2 starts.

---

## 6. Risks

| Risk | Effect | Mitigation |
|---|---|---|
| The JavaScript dependency tree is large | Supply-chain and upkeep cost | A lockfile, `npm ci`, a short list of direct dependencies, automated update pull requests, and an audit step in CI |
| The UI recomputes numbers | Screens disagree with the reports | No grades or counts in `web/`; end-to-end tests compare screens with `report.json` |
| Postgres becomes needed for the CLI | The "runs with no install" promise breaks | The CLI and core tests never touch Postgres; a CI job runs them with no database |
| Hashes differ between Windows and Linux | PL12.T3 fails; the same cases look like two versions | LF normalisation in every hash, and a CI check against a hash made on Windows |
| A new report section changes the committed sample reports | CI's current-reports step fails | Sections appear only when their data exists; the samples have none |
| The MCP protocol revision moves | Clients refuse the server | Pin the revision, test it, and note it in the README |
| HTML injection from recorded responses | Script runs in the viewer's browser | React escapes text, a lint rule bans raw HTML, a strict CSP, and a hostile-fixture test |

## 7. Not in M1

Sign-in, tenants beyond `local`, and any write route (M2). Trace import (M3). Jobs and alerts (M4). The UI's review panel, start-evaluation button and judge tab appear in later milestones.
