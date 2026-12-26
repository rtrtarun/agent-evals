# M3.6 Prompt and model registry link (PL16)

**Status: built, from `versions.json`.** A case folder may hold `versions.json`, which maps each version name to the prompt version and the model behind its runs. The map goes into the run manifest and into `comparison.json`. The service shows it on every run (S3) and comparison (S4). `GET /api/v1/versions/{name}/prompt` returns it and warns when stored evaluations map one name two ways. Since [backlog B5](../backlog/05-langfuse-prompts.md), `python -m evalsuite versions --from-langfuse PROMPT` writes the map from Langfuse prompt labels.

| | |
|---|---|
| Data | [cases/versions.json](../../../cases/versions.json) (the samples: `examples`, `v1`, `v2`) |
| Code | [evalsuite/registry.py](../../../evalsuite/registry.py) (parse, load, pair), [models.py](../../../evalsuite/models.py) (`case_files` skips the map), [manifest.py](../../../evalsuite/manifest.py), [api.py](../../../evalsuite/api.py), [compare.py](../../../evalsuite/compare.py), [__main__.py](../../../evalsuite/__main__.py), [mcp.py](../../../evalsuite/mcp.py); [evalservice/store.py](../../../evalservice/store.py) (`version_entries`, `version_map`), [app.py](../../../evalservice/app.py), [ingest.py](../../../evalservice/ingest.py), [schemas.py](../../../evalservice/schemas.py), [github_app.py](../../../evalservice/github_app.py) |
| Migration | none: the manifest is stored whole as `jsonb` since M1 |
| Routes | `GET /api/v1/versions/{name}/prompt?evaluation=` (viewer); `version_map` on run detail; `versions` on compare; `POST /api/v1/evaluations` accepts `versions` |
| Screens | [RunDetail.tsx](../../../web/src/pages/RunDetail.tsx) (S3: prompt and model in the manifest panel, a warning on conflicts), [Compare.tsx](../../../web/src/pages/Compare.tsx) (S4: a table of both sides) |
| Tests | [tests/test_registry.py](../../../tests/test_registry.py) (6, standard library), 2 in [test_service.py](../../../tests/test_service.py) plus an assertion in the run detail test, one in [test_synth.py](../../../tests/test_synth.py); 3 web tests in [pages.test.tsx](../../../web/src/pages/pages.test.tsx) |
| Plan | [m3-data-loop.md M3.6](../../milestones/m3-data-loop.md#m36-prompt-and-model-registry-link-pl16) |

## Why

A version name such as `v2` says nothing about what produced the runs. Two teams can use `v2` for different prompts, and a model can change under the same name. PL16 records the prompt version and model next to each result, so a regression can be traced to the change that caused it.

## Design

```mermaid
flowchart LR
    V["cases/versions.json"] --> L["registry.load"]
    L --> M["manifest.json<br/>versions"]
    L --> C["comparison.json<br/>versions: base, new"]
    M --> I["ingest<br/>manifests.manifest (jsonb)"]
    I --> RD["run detail<br/>version_map"]
    I --> CMP["compare<br/>versions"]
    I --> VP["GET /versions/{name}/prompt<br/>conflicts"]
```

1. **The file.** `{"<version>": {"prompt_version": "...", "model": "..."}}`. Both fields are non-empty strings, and nothing else is allowed. A broken file stops the run with exit code 2 and names `versions.json`.
2. **Not a case, not grading.** `models.case_files` lists every `*.json` but the map, and the loader, the pytest plugin, the test helpers and the GitHub example reader all use it or the same rule. The case hash, the case-set hash, the dataset version and `report.json` are unchanged by the map. A test grades a copy of `cases/` with and without it and compares.
3. **The manifest** (PL4) gets `versions` only when the folder has a map, so the manifest of a folder without one is as before. Because the evaluation id is a hash of the manifest, a changed map is a new evaluation: the record of what produced the runs changed.
4. **The comparison** gets `versions: {"base": entry, "new": entry}`, where a version without an entry is `null`. `comparison.md` starts with a table of the two. Ingest checks the stored comparison against the report and the manifest, versions included.
5. **The service.** Run detail has `version_map`, the entry of the run's version from its manifest. Compare has `versions`, the base side from the base evaluation (or `against`) and the new side from the new one. `POST /api/v1/evaluations` takes an optional `versions` object, validated the same way.
6. **Conflicts (PL16.R3).** `GET /api/v1/versions/{name}/prompt` reads every stored evaluation whose manifest maps `name`, newest first. It returns the newest entry (or the one from `?evaluation=`) and, under `conflicts`, every other evaluation that maps the name to a different prompt or model. S3 shows the conflicts as a warning beside the run's prompt and model.

## Alternatives

- **A `run_results` column for the prompt and model.** Rejected: the manifest already holds what produced an evaluation, and it is stored whole. No migration was needed.
- **Put the map in `report.json`.** Rejected: the report is what was graded, and the manifest is what produced it (PL4). Keeping the report unchanged keeps every stored report comparable.
- **Fields on each run.** Rejected by the owner at the M3 close-out: it would widen the case schema beyond D3 (extended).

## Verification

| Check | Result |
|---|---|
| `tests/test_registry.py` | 6 OK |
| Full suite with Postgres and the optional packages | 349 OK, 3 skip |
| Full suite without the optional packages | 349 OK, 156 skip |
| Web | 51 tests OK; typecheck, ESLint and build clean |
| PL16.T1 | Every sample version (`examples`, `v1`, `v2`) has a prompt version and a model in the manifest; S3 shows them |
| PL16.T2 | A second evaluation that maps `v2` to another prompt is listed as a conflict, from either side |
| Sample reports | `report.json` is byte-identical; `comparison.json` and `comparison.md` gain the versions |
| Dataset version | unchanged: `894e163af510…` |

## Changes for users

- Add `versions.json` to a case folder to record the prompt and model of each version.
- `comparison.md` starts with a prompt and model table.
- S3 shows the run's prompt version and model; S4 shows both sides.

## Differences from the plan, and limits

- **Langfuse prompt management is read into the file, not at run time.** PL16.R1 allows the map to be declared in the case set or read from Langfuse. M3 built the first. [Backlog B5](../backlog/05-langfuse-prompts.md) adds a command that writes `versions.json` from Langfuse prompt labels, so runs still read only the file.
- **Conflicts are found across evaluations.** The plan's first wording of R3 compared "trace metadata" of runs under one name. Runs carry no prompt or model fields, and the owner decided they should not: `versions.json` is the only source. PL16.R3 and T2 now say so. Comparing stored evaluations catches the case that matters: the same name used for two prompts or models over time.
- **The sample map is illustrative.** The sample runs are hand-written, so `examples` maps to `hand-written`, and `v1` and `v2` name a made-up prompt and model.
