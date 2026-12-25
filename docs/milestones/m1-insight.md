# M1 Insight: implementation plan

**Status: plan only. Nothing here is built.** What each feature must do is in [platform-spec.md section 5](../platform-spec.md#5-m1-insight-read-only-ui-and-versioning). This page says how to build it: in what order, in which files, with which tests, and how to prove the milestone is done.

| | |
|---|---|
| Goal | A local user browses every run in a browser, knows which code and cases produced it, and finds where a case broke. Developers see results in pull requests, in pytest and from coding agents. |
| Features | PL4, PL12, PL13, PL23 (S1–S7, S17), PL24, PL25, PL26, PL27 |
| Runs where | The developer's machine and GitHub Actions. The server stays on `127.0.0.1`. |
| New runtime dependencies | None. The core stays standard library only. |
| Rough size | 6 engineer-weeks for one engineer |

---

## 1. Entry gate

M1 starts only when all of these are true:

| Item | Needed for | Recommendation |
|---|---|---|
| Owner approves the M1 phase ([agents.md](../../agents.md) section 4) | Everything | |
| D1 UI technology | M1.9 | HTML rendered by the existing standard-library server |
| D2 Where M1 stores evaluations | M1.2 | Files under `reports/evaluations/`, indexed in memory |
| D3 `split` case field | M1.3 | Approve as optional, default `dev` |
| D13 `expected_tool_calls` case field and check C12 | M1.5 | Approve as optional, default severity `high` |
| Optional dependency: `pytest` | M1.7 | `requirements-pytest.txt`, imported only by the plugin |
| CI-only dependency: an OpenAPI validator | M1.8 | `openapi-spec-validator`, installed only in the CI job |

If D3 or D13 is refused, drop M1.3 or M1.5 and their exit checks. The rest of M1 does not depend on them.

---

## 2. Design choices

- **Everything stays in `evalsuite/`.** M1 adds modules but no new package and no runtime dependency.
- **Sample reports stay byte-identical.** New report sections appear only when their data exists. For example, the per-split tables appear only if some case is `holdout`. The CI step "Committed sample reports are current" must keep passing unchanged.
- **Data outside the verdict goes in sidecar files.** The manifest, stored evaluations and clusters are written next to `report.json`, never inside it.
- **Every new screen and route is `GET`.** Writes start in M2.
- **Test fixtures are data.** New fixtures live as JSON under `tests/fixtures/`, never written inline in Python ([agents.md](../../agents.md) section 4). Fixtures that are not part of the sample suite stay out of `cases/`, so the sample counts (55 runs: 34 PASS, 14 FAIL, 7 BORDERLINE) do not move.

New and changed files:

| File | New or changed | Work package |
|---|---|---|
| `evalsuite/manifest.py` | new | M1.1 |
| `evalsuite/store.py` | new | M1.2 |
| `evalsuite/models.py` | changed: `split`, `expected_tool_calls` | M1.3, M1.5 |
| `evalsuite/report.py`, `evalsuite/compare.py` | changed: per-split sections | M1.3 |
| `evalsuite/datasets.py` | new | M1.3 |
| `evalsuite/bisect.py` | new | M1.4 |
| `evalsuite/checks/c12_trajectory.py` | new | M1.5 |
| `evalsuite/pr_comment.py`, `evalsuite/ci.py`, `action.yml` | new, changed | M1.6 |
| `evalsuite/pytest_plugin.py`, `requirements-pytest.txt` | new | M1.7 |
| `evalsuite/routes.py`, `evalsuite/openapi.py`, `evalsuite/mcp.py` | new | M1.8 |
| `evalsuite/server.py` | changed: route table, `/api/v1`, UI | M1.8, M1.9 |
| `evalsuite/web/` (views, templates, `style.css`, `features.json`) | new | M1.9 |
| `evalsuite/__main__.py` | changed: `bisect`, `mcp`, `--allow-check-change` | M1.1, M1.4, M1.8 |
| `.gitignore` | changed: `reports/manifest.json`, `reports/evaluations/` | M1.1, M1.2 |
| `docs/specification.md` | changed: `split`, C12 | M1.3, M1.5 |

---

## 3. Work packages

### M1.1 Run manifest (PL4)

**Covers** PL4.R1–R4, PL4.T1–T3. **Size** 3 days.

**Build**

1. `evalsuite/manifest.py` with `build(cases_dir, judge=None) -> dict`:
   - `code_sha`: the output of `git rev-parse HEAD`, or `null` outside git. `dirty`: true if `git status --porcelain` prints anything.
   - `checks_version`: sorted check ids, each with the sha256 of its module source. CRLF is turned into LF before hashing, so Windows and Linux agree.
   - `case_set_hash`: sha256 over the sorted pairs of relative path and LF-normalised bytes.
   - `judge_criteria_version`: `evalsuite.judge.base.CRITERIA_VERSION` when the judge ran, else `null`.
2. `python -m evalsuite run` writes `reports/manifest.json`. That file is git-ignored, because `code_sha` changes on every commit.
3. `api.evaluate_cases` gains `with_manifest=False`. When true, it returns `(result, manifest)`, so existing callers are unchanged.
4. A comparison of two stored evaluations (M1.2) refuses when `checks_version` differs, unless the caller passes `--allow-check-change`. The refusal and the report both name the changed checks.
5. A warning is printed when the manifest is dirty.

**Tests** (`tests/test_manifest.py`)

- PL4.T1: build twice and get equal manifests and byte-identical reports.
- PL4.T2: copy `cases/` to a temp folder, edit one file, and only `case_set_hash` changes.
- PL4.T3: a fake second manifest with one changed check hash is refused, and the message names the check.
- CRLF and LF copies of the same cases give the same hash.

### M1.2 File store for evaluations (D2)

**Covers** what S1–S4 and bisect need. **Size** 2 days.

**Build**

1. `evalsuite/store.py`, with each evaluation in `reports/evaluations/<id>/` holding `report.json`, `manifest.json` and, when made, `comparison.json`.
2. The id is the first 12 hex characters of the sha256 of the canonical manifest JSON plus the version filter. The same inputs give the same id, so storing twice keeps one copy.
3. `list()`, `get(id)` and `find(manifest)` read an in-memory index built at start-up from the folder.
4. `run --store` saves the evaluation. Plain `run` behaves as today.

**Tests:** store and reload give equal data; storing twice gives one folder; a corrupt folder is skipped with a warning, not a crash.

### M1.3 Dataset versions and splits (PL12)

**Covers** PL12.R1–R5, PL12.T1–T3. **Size** 4 days. **Needs** D3.

**Build**

1. `models.py`: an optional `split` field, `dev` or `holdout`, default `dev`. Any other value is an `InputError`.
2. The dataset version id is `case_set_hash` from M1.1, so versions are immutable by construction.
3. `report.py` and `compare.py`: when any case is `holdout`, add "By split" tables (verdict counts, label mismatches, regressions). Totals stay where they are.
4. `evalsuite/datasets.py`: `diff(a, b)` lists added, removed and changed case ids between two folders or two git revisions. Revisions are read with `git show <rev>:<path>`.
5. A `holdout_ids(cases)` helper. PL12.R4 is enforced where exports exist: PL17 in M3 must call it.
6. Update [specification.md](../specification.md) for the new field.

**Tests:** PL12.T1, a case without `split` is `dev`. PL12.T2, a fixture set with one holdout case gives separate tables. PL12.T3, the hash is equal across CRLF and LF copies; CI's Linux job compares it with a hash committed from Windows. The sample reports are unchanged.

### M1.4 Regression bisect (PL13)

**Covers** PL13.R1–R3, PL13.T1–T2. **Size** 2 days. **Needs** M1.2.

**Build**

1. `evalsuite/bisect.py`: `bisect(cases, versions, case_id=None)`. It walks consecutive pairs with the existing `compare.compare` and returns the first pair where a case is a regression. An acceptable variation is not a regression (PL13.R2).
2. It reuses stored evaluations whose manifest matches (PL13.R3), and grades only what is missing.
3. CLI: `python -m evalsuite bisect v1 v2 [--case ID]` prints one line per case: first bad version, or "no regression".

**Tests:** PL13.T1, `cleanup_regression` at `v2`. PL13.T2, `savings_two_answers` is not reported. A third fixture version shows the walk stops at the first bad pair.

### M1.5 Trajectory expectations (PL26)

**Covers** PL26.R1–R4, PL26.T1–T2. **Size** 4 days. **Needs** D13.

**Build**

1. `models.py`: an optional `expected_tool_calls` of `{match, severity, calls: [{tool, args}]}`. `match` is `strict`, `unordered`, `subset` or `superset`, and severity defaults to `high`.
2. `evalsuite/checks/c12_trajectory.py`, under 80 lines:
   - Not applicable when the case has no expectation.
   - `args` match on the given keys only (PL26.R3).
   - The reason names the first missing, extra or out-of-order call.
3. Severity comes from the case. The verdict rule in `engine.verdict` is unchanged: a failed `high` C12 is `FAIL`.
4. C3, C4 and C10 do not read the expectation, so an unknown tool stays destructive whatever it says (PL26.R4).
5. Update [specification.md](../specification.md) (C12) and [writing-evaluations.md](../writing-evaluations.md).

**Tests** (`tests/test_checks.py`, fixtures in `tests/fixtures/trajectory/`):

- PL26.T1: one pass and one fail for each of the four modes.
- A case without an expectation is not applicable.
- PL26.T2: an expectation listing an unknown tool still leaves C4 failing.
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
3. Forks: if the head repository differs from the base, it skips posting with a notice (PL24.R4). A 403 gives a warning, and the step still succeeds with unchanged outputs (PL24.R3).
4. `action.yml`: input `comment` (default `"false"`). The README documents `permissions: pull-requests: write`.

**Tests:**

- Unit tests with a fake opener: create, then update, and never two comments. A 403 warns. A fork skips. Hostile text is escaped.
- PL24.T1 on GitHub: a throwaway pull request with two pushes ends with one comment showing the second push's numbers. Close it and delete its branch afterwards.

### M1.7 pytest plugin (PL25)

**Covers** PL25.R1–R4, PL25.T1–T2. **Size** 3 days.

**Build**

1. `evalsuite/pytest_plugin.py`, loaded with `-p evalsuite.pytest_plugin --evals-cases=cases`.
2. One item per run, named `case/version/run` (PL25.R1). It fails when the verdict differs from the label, or on `FAIL` for unlabelled trial runs. The message lists each failing check and its reason (PL25.R2).
3. One extra item per trial group for C9 (PL25.R3).
4. Nothing in `evalsuite` imports pytest except this module. `requirements-pytest.txt` pins it.

**Tests** (`tests/test_pytest_plugin.py`, skipped without pytest, like the DeepEval tests):

- PL25.T1: on the samples, all 55 run items pass, plus the group items.
- PL25.T2: a temp copy with one label changed fails exactly that item.
- A test that `import evalsuite` does not import pytest.

### M1.8 Route table, OpenAPI and MCP server (PL27)

**Covers** PL27.R1–R4, PL27.T1–T2. **Size** 5 days.

**Build**

1. `evalsuite/routes.py`: one table of method, path, handler, and request and response schema. `server.py` dispatches from it, so the OpenAPI file and the server cannot drift. M0 routes keep their paths, and new routes go under `/api/v1`.
2. `evalsuite/openapi.py` builds an OpenAPI 3.1 document from the table. `GET /api/v1/openapi.json` serves it.
3. `evalsuite/mcp.py`: a minimal MCP server over stdio, `python -m evalsuite mcp`.
   - JSON-RPC 2.0, one message per line, with `initialize`, `tools/list` and `tools/call`.
   - Tools: `evaluate_case`, `evaluate_cases`, `compare`, `list_checks` and `explain_run`. Each calls `evalsuite.api`.
   - There is no write, no judge and no network (PL27.R3).
   - Pin the MCP protocol revision when building, and test against it.
4. Should (PL27.R4): `docs/openapi-types.md` explains how to generate TypeScript types. Nothing is generated in the repo.

**Tests:**

- PL27.T1: every route in the table appears in the document. CI also runs the validator on the served file.
- PL27.T2: a subprocess test sends `initialize`, `tools/list` and `tools/call evaluate_case` on a sample. The verdicts equal `api.evaluate_case`.
- Malformed JSON-RPC gets an error reply, not a crash.

### M1.9 Platform UI shell and screens (PL23)

**Covers** [section 11](../platform-spec.md#11-platform-ui) for S1–S7 and S17, and exit criteria 1 and 4. **Size** 8 days. **Needs** D1, M1.2, M1.4.

**Build**

1. `evalsuite/web/views.py`: one function per screen, returning HTML built with `string.Template` and `html.escape`. It holds no grading logic; each view reads the JSON the API returns.
2. Routes: `GET /ui/` (S1), `/ui/runs` (S2), `/ui/runs/<case>/<version>/<run>` (S3), `/ui/compare` (S4), `/ui/checks` (S5), `/ui/datasets` (S7) and `/ui/status` (S17), plus the JSON routes in [section 12](../platform-spec.md#12-api-summary).
3. Visual rules ([section 11.5](../platform-spec.md#115-visual-rules)):
   - Each verdict is an icon plus a word.
   - The judge is always labelled "advisory".
   - Plain CSS in `style.css`, with no JavaScript build and no external fonts or CDNs, so it works offline.
4. S17 reads `evalsuite/web/features.json` (PL1–PL30, milestone, built or design, spec anchor). A test checks it against the traceability table in the spec.
5. Every UI and API route in M1 is `GET`. Any other method gets 405.

**Tests** (`tests/test_web.py`, using `html.parser`):

- Exit criterion 1: S1 shows 34, 14 and 7, S4 shows 1 regression, and S3 for `cleanup_regression/v2` lists the same failing checks as `report.json`.
- Exit criterion 4: every UI route is `GET`, and `POST`, `PUT` and `DELETE` get 405.
- All response text is escaped: a fixture with `<script>` in a response shows it as text.
- Pages render with the judge off and the judge on.

---

## 4. Order and pull requests

```mermaid
flowchart LR
    A["M1.1 Manifest"] --> B["M1.2 Store"]
    B --> D["M1.4 Bisect"]
    A --> C["M1.3 Splits"]
    B --> I["M1.9 UI"]
    D --> I
    H["M1.8 Routes, OpenAPI, MCP"] --> I
    E["M1.5 Trajectory (D13)"]
    F["M1.6 PR comments"]
    G["M1.7 pytest plugin"]
```

M1.5, M1.6 and M1.7 depend on nothing else in M1, so they can go first or run in parallel.

| PR | Work packages | Merge after |
|---|---|---|
| 1 | M1.1 manifest and M1.2 store | Entry gate |
| 2 | M1.3 splits and dataset diff | PR 1, D3 |
| 3 | M1.4 bisect | PR 1 |
| 4 | M1.5 trajectory check C12 | D13 |
| 5 | M1.6 pull-request comments | none |
| 6 | M1.7 pytest plugin | none |
| 7 | M1.8 route table, OpenAPI and MCP | none |
| 8 | M1.9 UI shell and screens | PRs 1, 3, 7 |
| 9 | Docs and close-out: README, platform-design section 9, S17 data, the test count in agents.md | All |

Every PR runs the [verify skill](../../.claude/skills/verify/SKILL.md) steps, and updates docs in the same commit.

---

## 5. Exit checklist

| Exit criterion ([spec](../platform-spec.md#5-m1-insight-read-only-ui-and-versioning)) | How it is shown |
|---|---|
| 1. S1–S7 and S17 match `report.json` and `comparison.json` | `tests/test_web.py`, plus a manual walk through each screen |
| 2. Every evaluation shows its manifest; the same manifest gives a byte-identical report | PL4.T1 and the CI determinism step |
| 3. Bisect finds `cleanup_regression` at `v2` | PL13.T1 |
| 4. No screen can change data | The route test in M1.9 |
| 5. One pull-request comment, updated on each push | PL24.T1 on a throwaway pull request |
| 6. pytest runs the samples and fails exactly the mismatched runs | PL25.T1, PL25.T2 |
| 7. The OpenAPI file validates; an MCP client grades a case | PL27.T1, PL27.T2 |
| The core rules still hold | Sample counts unchanged, 0 label mismatches, safety-guard subagent clean |

The owner signs off M1 before M2 starts.

---

## 6. Risks

| Risk | Effect | Mitigation |
|---|---|---|
| Hashes differ between Windows and Linux | PL12.T3 fails; the same cases look like two versions | LF normalisation in every hash, and a CI job that compares the hash with one made on Windows |
| A new report section changes the committed sample reports | CI's current-reports step fails | Sections appear only when their data exists; the samples have none |
| The MCP protocol revision moves | Clients refuse the server | Pin the revision, test it, and note it in the README |
| GitHub comment limits or rate limits | The comment step fails | Truncate at 60,000 characters; a failure to comment never fails the evaluation |
| HTML injection from recorded responses | Script runs in the viewer's browser | Escape everything; no raw HTML from data; a test with a hostile fixture |
| UI grows into a single-page app | Dependencies and build tools arrive early | D1 says server-rendered for M1; revisit in M4 |

## 7. Not in M1

Accounts, tenants and any write route (M2). Trace import (M3). Jobs and alerts (M4). The UI's review panel, start-evaluation button and judge tab appear in later milestones.
