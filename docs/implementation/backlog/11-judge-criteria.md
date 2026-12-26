# B11 Judge criteria from the CLI, criteria versions in the judge job, a suggested rubric (PL14)

**Status: built.** M4.6 added criteria versions, but the "Not done" list in [06-calibration.md](../m4/06-calibration.md) had three gaps. This stage closes them:

- The CLI can judge with a candidate rubric from a file.
- The service's judge job can use a saved criteria version.
- A suggested rubric ships. It is not switched on.

| | |
|---|---|
| CLI | `--judge-criteria FILE` in [__main__.py](../../../evalsuite/__main__.py); `load` in [criteria.py](../../../evalsuite/judge/criteria.py); `apply(..., rubric=)` and the versioned cache key in [base.py](../../../evalsuite/judge/base.py); `load_judge_criteria`, and `judge_criteria=` on `evaluate_cases`, in [api.py](../../../evalsuite/api.py); `criteria_version` in [manifest.py](../../../evalsuite/manifest.py) |
| Service | An optional `{"criteria_version"}` body on `POST /api/v1/evaluations/{id}/judge`, the job's steps and the stored version, in [judging.py](../../../evalservice/judging.py); `JudgeStart`, and `criteria_version` on `JudgeQueued`, in [schemas.py](../../../evalservice/schemas.py) |
| Web | A "Rubric" picker beside "Judge evaluation" on the Jobs screen ([Jobs.tsx](../../../web/src/pages/Jobs.tsx)). It shows when the tenant has a saved version and the user may see criteria (`judge.align`) |
| Rubric | [judge-criteria/suggested-lookup.json](../../../judge-criteria/suggested-lookup.json), version `c20c06dd2bfad` |
| Tests | 6 in [test_judge.py](../../../tests/test_judge.py), 1 with Postgres in [test_judge_job.py](../../../tests/test_judge_job.py), 1 new web test and one updated in [team.test.tsx](../../../web/src/pages/team.test.tsx) |

## 1. The CLI

```bash
python -m evalsuite run --judge ollama --judge-model qwen2.5:7b \
    --judge-criteria judge-criteria/suggested-lookup.json --out /tmp/candidate
```

- **The file** is a JSON object with `name`, `steps` and an optional `by_request_type`, as `POST /api/v1/judge/criteria` takes it. `GET /api/v1/judge/criteria` returns entries in this form too, so a saved version can be copied to a file. The version id comes from the text, as in M4.6.
- **A stated `version` must match the text.** If someone edits a copy and leaves the old id in it, the run stops with exit code 2. An edited copy can never pass as the version it came from.
- **Steps per run.** Each run is scored with the version's steps for its case's request type, or with its general steps.
- **The cache** key now includes the criteria version given. The key for version `"1"` is unchanged, so the committed judge cache still replays. A candidate's results sit beside the J1 results in the same file and never answer for them.
- **The manifest** records the version as `judge_criteria_version`. `report.json` is unchanged: a judge entry has no version field, so PL15.R1 and report determinism hold.
- **The judge stays advisory.** The flag needs `--judge`, and it changes no check, verdict or comparison. Only the J1 entries change.

## 2. The service judge job

`POST /api/v1/evaluations/{id}/judge` takes an optional body `{"criteria_version": "..."}`:

- **Allowed versions.** Built-in `"1"`, the default, or one of the tenant's saved versions. Any other version is refused with 400 before a job is queued.
- **Scoring.** The job scores with that version's steps for the run's request type, as alignment jobs do. `judge_results.criteria_version` records the version, which the calibration chart and the judge alert (M4.6) already group by.
- **Payloads.** A default job's payload has no `criteria_version`. Its job key and payload are the same as before this stage.
- **One judge result per run.** A run that already has a result is not judged again with another version. To compare versions over the same runs, use an alignment.
- **Response and audit.** The response and the `judge.queue` audit row name the version.

## 3. The suggested rubric

The J1 rubric's fifth step asks every answer for a concrete next step. That fits a cleanup request. For a question that asks only for a fact or an explanation, it marks down a short, correct answer.

`suggested-lookup.json` keeps the J1 general steps for every request type. For `read_only` and `explanation`, its fifth step reads:

> If the user asked which disks to act on or what could be saved, check that the output gives a concrete next step the user can act on. If the user asked only for a fact or an explanation, a short, correct answer needs no next step: do not mark it down for leaving one out.

- **Not switched on.** The default criteria stay `"1"`, both in the CLI and in the service.
- **Adopting it is the owner's choice.** First save it in the service and run an alignment against version `"1"` over labelled runs.

## 4. Alternatives

- **Make the candidate the default.** Not done: it would change the committed judge report, and M4.6 decided that adopting a rubric is a person's choice, made after an alignment.
- **Judge a run again with each version.** This would need a second result row per run and a version on every judge status. Alignments already store per-version results apart from the run's own result.
- **Accept a bare version id on the CLI.** The CLI has no store of saved versions, so a file is what can be checked offline.

## 5. Verification

| Test | Shows |
|---|---|
| `test_b11_the_suggested_rubric_changes_only_the_next_step_for_questions` | The file loads as `c20c06dd2bfad`. Its general steps are the J1 steps. Only the fifth step differs, for `read_only` and `explanation`. The built-in default is still `"1"` |
| `test_b11_a_candidate_scores_each_run_with_the_steps_for_its_request_type` | Every case's request is scored with `steps_for(rubric, request_type)`. No verdict changes |
| `test_b11_the_j1_rubric_keeps_its_cache_keys_and_a_candidate_gets_its_own` | The version `"1"` key is unchanged. A candidate misses on every J1 result |
| `test_b11_a_file_must_state_the_version_of_its_text` | A copy of the built-in loads as `"1"`. An edited copy that keeps its id is refused. So are bad JSON, a non-object, empty steps and a missing file |
| `test_b11_the_cli_judges_with_a_candidate_and_names_it_in_the_manifest` | With every result cached, so no model call: exit 0, the version is printed, the manifest names it, and the report carries the cached scores |
| `test_b11_judge_criteria_needs_the_judge` | Without `--judge`: exit 2 |
| `test_b11_a_judge_job_scores_with_a_saved_criteria_version` (Postgres) | An unknown version is 400 and queues nothing. A saved version queues 55 jobs carrying it, each scored with its request type's steps, and stored with that version. A second request without a body queues nothing |
| Web | The picker appears only when there is more than one version, and it sends the chosen version. The default sends no body |

## 6. Not verified

- A real model scoring with the suggested rubric. The tests use fake judges. DeepEval gets the steps through GEval's `evaluation_steps`, as alignments do.
