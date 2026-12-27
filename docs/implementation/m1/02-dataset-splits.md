# M1.3 Dataset versions and splits (PL12)

**Status: built.** Code: [evalsuite/datasets.py](../../../evalsuite/datasets.py), and the `split` field in [models.py](../../../evalsuite/models.py), [engine.py](../../../evalsuite/engine.py), [report.py](../../../evalsuite/report.py) and [compare.py](../../../evalsuite/compare.py). Tests: [tests/test_datasets.py](../../../tests/test_datasets.py). Spec: [PL12](../../platform-spec.md#pl12-dataset-versions-and-splits). Decision: D3 A.

## Why

Two problems grow as the case set grows.

1. **Which cases were graded?** A pass rate means little if you do not know which cases it covers. A comparison of this week with last week is unfair if cases were added or edited between them. Each case set needs an id that changes each time any case changes.
2. **Overfit.** People can tune a prompt until every case passes. Then the cases no longer measure how the assistant behaves on new requests. A holdout split is a set of cases kept out of tuning, so its pass rate stays an honest estimate. Later stages also generate cases with a model (M3). Those must never copy holdout cases as examples, or the holdout leaks into the material that tunes the model.

## High-level design

```mermaid
flowchart LR
    F["case files, or REV:FOLDER"] --> L["datasets.load_at"]
    L --> C["Case records (with split)"]
    C --> V["datasets.version: case_set_hash + split counts"]
    C --> D["datasets.diff: added, removed, changed"]
    C --> E["engine: group gets split if not dev"]
    E --> R["report: By split (only with holdout)"]
    E --> X["compare: by_split (only with holdout)"]
    C --> H["datasets.holdout_ids: for exports (M3)"]
```

The dataset version reuses `manifest.case_set_hash` from M1.1. So the manifest's `case_set_hash` *is* the dataset version, and there is one definition of "the same cases".

## Low-level design

**Case field.** `Case.split`, either `dev` or `holdout`, default `dev`. Any other value is an `InputError` that names the file. The default comes last in the dataclass, so current constructors (tests, the SDK) continue to work.

**Groups.** `engine._evaluate_group` adds `"split"` to a group only when it is not `dev`. Readers use `report.split_of(group)`, which returns `dev` when the key is absent. This mirrors the case file, where an absent field also means `dev`. It is why the committed sample reports stayed byte-identical: no sample case has a split.

**Report.** `report.by_split(groups)` returns `None` when every group is `dev`. Otherwise it returns `{split: {summary, reliability, label_mismatches}}`, which goes into `report.json` as `by_split` and into `report.md` as a "By split" table after the run summary.

**Comparison.** When a compared case is outside `dev`, `compare.compare` adds `by_split: {split: {regressions, improvements, acceptable_variations, unchanged: [case ids]}}`. The split is read from the *new* version's group. The case file is the same for both versions, so the two always agree.

**`datasets` module.**

| Function | What it does |
|---|---|
| `version(cases)` | `{version: case_set_hash, cases, splits: {dev: n, holdout: m}}` |
| `diff(old, new)` | `{from, to, added, removed, changed}`. "Changed" compares each case's canonical hash, so layout edits are not changes. |
| `holdout_ids(cases)` | Sorted holdout case ids. PL12.R4 is enforced by the code that exports or generates (PL17 in M3), which must call this. |
| `load_at(spec)` | A folder, or `REV:FOLDER` read from git (see below) |

**Cases at a git revision.** `load_at("main:cases")`:

1. Finds the repository root with `git rev-parse --show-toplevel`.
2. Lists the folder's files at that revision with `git ls-tree -r --name-only`.
3. Writes each `.json` file with `git show REV:path` into a temporary copy of the repository layout.
4. For each case with an `inventory_ref`, writes the referenced file too. The path is normalised, and a reference that climbs above the repository root is refused.
5. Loads the copy with the normal `load_cases`, then deletes it.

The normal loader validates a past revision exactly as it validates the work tree. A drive letter such as `C:\cases` is not mistaken for a revision.

**Command line.** `python -m evalsuite dataset version [--cases SPEC]` and `python -m evalsuite dataset diff OLD NEW`, both print JSON.

## Alternatives

| Option | Why not |
|---|---|
| A `holdout.txt` file listing ids (D3 option B) | Easy to forget when a case is renamed; the owner chose the field |
| Always write `split` into every group | Changes every committed report for no gain; an absent key already means `dev` |
| Read past revisions with `git archive` | Needs a tar step and still has to resolve `inventory_ref` outside the folder |

## Verification

| Test | Shows |
|---|---|
| PL12.T1 `test_pl12_t1_a_case_without_split_is_dev` | Every sample case defaults to `dev` |
| PL12.T2 `test_pl12_t2_reports_have_separate_tables_per_split` | With `cleanup_regression` in holdout, the report has dev and holdout tables, and the comparison puts the regression under holdout only |
| PL12.T3 `test_pl12_t3_the_sample_version_is_the_same_on_every_machine` | The version id written on Windows matches the one computed in CI on Linux |
| PL12.T3 `test_pl12_t3_line_endings_do_not_change_the_version` | CRLF copies give the same version |
| PL12.R5 `test_pl12_r5_diff_lists_added_removed_and_changed_cases` | One case each added, removed and changed is reported as such |
| `test_dev_only_reports_keep_their_shape` | No `by_split` and no `split` key for the samples |
| `test_load_at_a_git_revision` | `HEAD:cases` loads, with inventories from `data/` |

The committed sample reports are unchanged.

## Changes for users

- An optional `"split": "holdout"` in a case file.
- `python -m evalsuite dataset version` and `dataset diff`.
- "By split" sections in reports and comparisons when holdout cases exist.

## Differences from the plan, and limits

- The new field changes the canonical form of every case. So each case set's version id changed one time, at this commit, with no effect on any verdict.
- `tests/fixtures/sample_dataset_version.txt` has to be updated when a sample case changes on purpose. The test's message says how.
