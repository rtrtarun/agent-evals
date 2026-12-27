# M4.6 Judge calibration and alignment (PL14)

**Status: built.**
- The service tracks how well the advisory judge agrees with the labels, per evaluation, judge model and criteria version. The S5 Judge tab charts it.
- A maintainer can save a candidate rubric as a new criteria version. They can run it against labelled runs and compare it side by side with other versions.
- Nothing here can change a verdict.

| | |
|---|---|
| Core | [judge/criteria.py](../../../evalsuite/judge/criteria.py) (criteria versions; the J1 rubric is version `"1"`); `agreement` in [judge/summary.py](../../../evalsuite/judge/summary.py); `score(item, steps)` in [deepeval_judge.py](../../../evalsuite/judge/deepeval_judge.py); `judge_criteria`, `builtin_criteria`, `judge_steps`, `judge_agreement`, `replay_judged` and `judge_item(…, steps)` in [api.py](../../../evalsuite/api.py) |
| Service | [alignment.py](../../../evalservice/alignment.py) (routes and queries); alignment jobs in [judging.py](../../../evalservice/judging.py); manifest-less judged folders in [ingest.py](../../../evalservice/ingest.py); `judge.align` in [permissions.py](../../../evalservice/auth/permissions.py) |
| Migration | [0020_judge_alignment.sql](../../../evalservice/migrations/0020_judge_alignment.sql) |
| UI | [Judge.tsx](../../../web/src/pages/Judge.tsx) (the Judge tab, the Align view) and [AgreementChart.tsx](../../../web/src/components/AgreementChart.tsx); tabs in [Checks.tsx](../../../web/src/pages/Checks.tsx) |
| Reports | [reports/judge-ollama/](../../../reports/judge-ollama/) replayed from its cache: it now has C12 and C9 at `high` like every other report. Verdicts, judge results and calibration are unchanged |
| Tests | [test_alignment.py](../../../tests/test_alignment.py) (12: 6 standard library, 6 with Postgres); route registries in [test_team.py](../../../tests/test_team.py) and [test_service.py](../../../tests/test_service.py); [judge.test.tsx](../../../web/src/pages/judge.test.tsx) (2); the Judge tab in the e2e axe scan |
| Plan | [m4-operations.md M4.6](../../milestones/m4-operations.md#m46-judge-calibration-and-alignment-pl14) |

## Why

[judge-results.md](../../judge-results.md) measured the judge against the labels one time, by hand: 18 of 23 runs. It also found that one rubric for every request type fails correct, short lookup answers. Nobody can see if a new judge model or a new rubric did better, unless they do that analysis again.

## High-level design

```mermaid
flowchart LR
    R["judged report<br/>(CLI --judge, or judge jobs)"] --> JR["judge_results<br/>+ criteria_version"]
    JR --> CAL["GET /judge/calibration<br/>one row per evaluation,<br/>model, criteria version"]
    CAL --> S5["S5 Judge tab:<br/>chart over time,<br/>disagreements"]
    C["POST /judge/criteria<br/>(insert-only, id = hash of text)"] --> A
    A["POST /judge/alignments<br/>labelled runs × versions"] --> J["judge jobs<br/>(steps for the run's request type)"]
    J --> AR["alignment_results"]
    AR --> AV["Align view:<br/>versions side by side"]
```

- **Calibration is derived from stored results (PL14.R1).** Every judge result is an insert-only row with its judge model and, now, its criteria version. The calibration table is computed from those rows as the CLI's `judge_calibration` does. It uses labelled example runs only, and compares good and bad but not borderline. A separate snapshot table adds only a risk: it can go out of date while judge jobs are still active.
- **A criteria version is its text (PL14.R5).** A candidate's id is `c` plus 12 hex characters. They come from the sha256 of its steps and per-type rubrics. The same text is the same version, and changed text is a new one. `judge_criteria` grants insert and select, never update. The built-in J1 rubric stays version `"1"`, so the CLI's cache keys and the committed judge report do not change.
- **A rubric per request type (PL14.R3, D10 A).** A version has `steps` for every request type, and optional `by_request_type` rubrics that replace them for one type. Any change to any rubric is a new version, as D10 decided.
- **Alignment results are kept apart (PL14.R6).** An alignment's jobs write to `alignment_results`, never to `judge_results`. So a run can have one result per version, and the run's own judge result and status are untouched. No route or job writes a verdict, a check result or a stored report.

## Low-level design

### Migration 0020

| Change | Why |
|---|---|
| `judge_results.criteria_version` (default `'1'`) | The key PL14.R1 asks for. Every result so far used the J1 rubric. Ingest stores the manifest's `judge_criteria_version`; the judge job stores `"1"` |
| `judge_criteria (tenant, version, name, steps, by_request_type, created_by, created_at)` | Candidates. Insert-only for `evals_app`; kept until the tenant is deleted |
| `judge_alignments (tenant, alignment_id, evaluation_id, provider, model, criteria_versions, runs, …)` | What an alignment runs |
| `alignment_results (tenant, alignment_id, criteria_version, case, version, run, judge, at)` | One judge result per run and version, with a foreign key to the run |

The three new tables have row-level security like every tenant table. Tenant export and delete include them. Alignments and their results go with their evaluation after a year (D6).

### Calibration (`GET /api/v1/judge/calibration?model=`, viewer)

One row per (evaluation, provider, model, criteria version), oldest first by when the evaluation was stored. Each row has:
- `labelled_runs`, `compared`, `agreements`, `agreement_rate`;
- `precision_fail`: of the runs the judge failed, the share labelled bad;
- `recall_fail`: of the runs labelled bad, the share the judge failed;
- `disagreements`: each with the label, the rules' verdict, and the judge's score and reason.

`api.judge_agreement` computes all of it, so the CLI and the service count the same way.

### Importing the committed Ollama run (PL14.R1)

[reports/judge-ollama/](../../../reports/judge-ollama/) has `report.json`, `report.md` and `judge_cache.json` but no `manifest.json`. Manifests are git-ignored because they hold the commit sha.

`python -m evalservice ingest reports/judge-ollama --cases cases` now accepts a folder without a manifest if it has a judge cache:
1. `api.replay_judged` grades the cases again, with a judge that answers only from the cache. A miss is an error, never a model call.
2. The result must equal `report.json`, or nothing is stored.
3. The manifest is that run's.

During this work, the committed judge report was found to be stale. It predated check C12 and the M1.10 change of C9's severity to `high`. It was replayed from its cache (no model call, cache unchanged).

The verdicts, all 55 judge results and the calibration are identical; the report gains C12's `NOT_APPLICABLE` rows and C9's new severity, and the review queue is reordered. Now a test replays it, so that it does not become stale again. A CI step also replays it and compares `report.md` and the cache.

### Criteria (`GET/POST /api/v1/judge/criteria`, maintainer)

`POST` takes `{name, steps, by_request_type}`:
- 1 to 12 steps, each up to 600 characters after spaces are collapsed;
- rubric keys must be request types;
- 201 with the new version, or 200 with the current one for the same text;
- audited `judge.criteria` one time.

`GET` lists `"1"` (built in) and the tenant's versions.

### Alignments (`POST/GET /api/v1/judge/alignments[/{id}]`, maintainer)

`POST {evaluation_id, criteria_versions (1 to 4), runs?}`:
- `runs` are `[case_id, version, run_id]` of the evaluation's good or bad labelled runs that have a judge input. Without `runs`, the evaluation's labelled examples are used: the same 23 as the calibration.
- The alignment id is `al_` plus a hash of the evaluation, provider, model, versions and runs. A second request returns the same alignment and queues nothing.
- One judge job per run and version. Its payload adds `criteria_version` and `alignment_id`, and its idempotency key adds them too. A plain judge job's key is unchanged.
- Audited `judge.align` one time.
- Errors: 404 for an unknown evaluation. 400 for an unknown version, a repeated version, or a run that is not good or bad labelled. 409 without a model integration, as for `POST /evaluations/{id}/judge`.

In the worker, an alignment job reads its criteria version (built in or the tenant's). It picks the steps for the run's request type and calls `api.judge_item(judge, item, steps)`. DeepEval builds one GEval per set of steps. The job checks and records judge spend like any judge job (PL15). A version that no longer exists makes the job dead immediately.

`GET /{id}` returns:
- per version: `done`, `pending`, `missing`, agreement, precision and recall for fail, and the runs it gets wrong;
- per run: the label, the rules' verdict and each version's result or status.

`GET` lists the alignments of an evaluation.

A run's own `judge_status` ignores alignment jobs.

### S5 Judge tab

[Checks.tsx](../../../web/src/pages/Checks.tsx) now has two tabs, Checks and Judge (`?tab=judge`). The Judge tab shows:
- **The advisory label.** It is repeated in the Align view (PL14.R6).
- **Agreement with labels over time (PL14.R2).** A line chart in plain SVG, with one line per judge model and criteria version, from 0 to 100%. Series colours come from a validated categorical palette in fixed order. They are assigned by sorted series name, so a colour follows its series. The chart has these parts:
  - a legend for two or more series;
  - an end label with the latest value for up to four series;
  - a hover and keyboard tooltip per evaluation.

  The calibration table below is the same data as text, and each row's disagreements open with links to the runs.
- **Align (maintainers).** The criteria versions with their steps; a form to save a new version (one step per line, an optional rubric per request type); a form to pick criteria versions and labelled runs; the evaluation's alignments; and the selected alignment side by side. That view polls every 5 seconds while results are pending.

Every number is from the API; the page computes none.

## Tests

| Test | Shows |
|---|---|
| PL14.T1 `test_pl14_t1_importing_the_ollama_run_shows_18_of_23_and_its_5_disagreements` | Ingesting `reports/judge-ollama` with no manifest gives one calibration row: `ollama`, `qwen2.5:7b`, criteria `"1"`, 18 of 23, and exactly the five disagreements of judge-results.md. `wrong-order` shows the rules' FAIL beside the judge's pass |
| PL14.T1, core | The same 18 of 23 and the same five runs from `report.json`; precision 0.9 and recall 0.692 for fail |
| PL14.T2 `test_pl14_t2_two_criteria_versions_side_by_side_and_verdicts_unchanged` | Versions `"1"` and a candidate with a lookup rubric run over the 23 labelled examples (46 jobs, fake judge). Both tables are complete, the lookup rubric no longer fails `underused_disks/good-1`, and run verdicts, stored reports, judge results and the run's judge status are identical |
| PL14.R3 | A per-type rubric replaces the steps for that type only, and makes a different version |
| PL14.R4 | The same request returns the same alignment, one job, one audit row |
| PL14.R5 | Same text is the same version (200); `evals_app` cannot update `judge_criteria` |
| Bad requests | Unknown or repeated version, unlabelled or unknown run (400), unknown evaluation (404), no integration (409), and no jobs queued |
| Replay | The committed judge report replays from its cache; a changed report or a cache miss is refused |
| Lost version | An alignment job whose version does not exist is dead; a plain judge job keeps its old key |
| Web | The chart, the table with its disagreement links and the advisory label; a maintainer saves a version and starts an alignment, and the Align view shows both versions and a pending result |
| e2e | The Judge tab, seeded with the Ollama run, passes axe WCAG 2.2 AA and fits 1280 × 800 |

## Not verified

- A real model with a candidate rubric. The service tests use a fake judge. DeepEval gets the steps through GEval's own `evaluation_steps`, as the J1 rubric always has.
- A chart with many evaluations. The seeded data has one judged evaluation, so the chart shows one point. Tests and a screenshot cover that case and two points.

## Done later

Backlog B11 ([11-judge-criteria.md](../backlog/11-judge-criteria.md)) closed the three gaps this note listed:

- The CLI judges with a candidate from a file: `--judge-criteria FILE`.
- The service's judge job takes an optional `criteria_version`.
- A suggested rubric ships, not switched on: `judge-criteria/suggested-lookup.json`, where a short, correct answer to a question needs no next step. The owner still decides if it is adopted.
