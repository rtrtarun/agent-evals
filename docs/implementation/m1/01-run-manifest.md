# M1.1 Run manifest (PL4)

**Status: built.** Code: [evalsuite/manifest.py](../../../evalsuite/manifest.py). Tests: [tests/test_manifest.py](../../../tests/test_manifest.py). Spec: [PL4](../../platform-spec.md#pl4-workflow-versioning-run-manifest).

## Why

A report says what the verdicts were, but not what produced them. Two reports can differ for three reasons: the assistant's responses changed, the cases changed, or the checks changed. Without a record of which one, a "regression" can be a check that got stricter, and a "fix" can be a case that got easier.

The manifest records the three inputs that decide a verdict: the code, the checks and the cases. Later stages depend on it:
- the service uses it as the identity of a stored evaluation (M1.2);
- bisect reuses stored results only when the manifest matches (M1.4);
- packs will be recorded in it (M6).

It must not break the rule that the same input gives a byte-identical `report.json`. A commit id or a time inside the report breaks that rule on every commit. So the manifest lives beside the report, never in it.

## High-level design

```mermaid
flowchart LR
    C["Case records"] --> E["engine.evaluate"]
    E --> R["result (report.json)"]
    C --> M["manifest.build"]
    G["git: commit, dirty"] --> M
    K["check modules: source hashes"] --> M
    J["judge criteria version"] --> M
    M --> F["manifest.json (sidecar)"]
```

The manifest is computed beside grading, from the same case records. Grading never reads it, so it cannot change a verdict.

## Low-level design

| Function | What it does |
|---|---|
| `canonical_case(case)` | The parsed `Case` as JSON with sorted keys and fixed separators. Sets become sorted lists. |
| `case_hash(case)`, `case_set_hash(cases)` | sha256 of one canonical case, then sha256 over `case_id` and hash lines in `case_id` order |
| `checks_version()` | `{check_id: first 16 hex of sha256(module source with CRLF turned to LF)}` for every registered check |
| `git_state(cwd)` | `git rev-parse HEAD` and `git status --porcelain`. Returns `(None, False)` outside git or without git. |
| `build(cases, judge, version)` | The manifest dict: `manifest_version`, `code_sha`, `dirty`, `checks_version`, `case_set_hash`, `judge_criteria_version`, `version` |
| `changed_checks(old, new)` | Check ids added, removed or changed |
| `check_comparable(old, new, allow_check_change)` | PL4.R2: raises `ValueError` with the names of the changed checks, unless permitted |
| `write(manifest, out_dir)` | `manifest.json`, with sorted keys and LF line endings |

Wiring:
- **SDK:** `api.evaluate_cases(..., with_manifest=True)` returns `(result, manifest)`. Without the flag the return value is as before, so current callers do not change.
- **Command line:** `python -m evalsuite run` writes `reports/manifest.json` and warns on stderr when the tree is dirty (PL4.R4).
- **GitHub Action:** `python -m evalsuite.ci` writes `manifest.json` into the reports artifact.
- **Git:** `reports/manifest.json` is ignored, because `code_sha` changes on every commit.

### Why hash parsed cases, not file bytes

The plan said to hash file bytes with LF normalisation. The build hashes the parsed case records instead, for three reasons:

1. **The layout does not matter.** A new indent in a file, or a checkout with CRLF on Windows, keeps the hash. PL12.T3 (the same hash on two machines) then holds by construction.
2. **Referenced files are covered.** A case that uses `inventory_ref` is hashed with its inventory, because the parsed case holds the disks. A hash of the file bytes misses a change to `data/inventory.json`.
3. **Inline cases work too.** Cases sent to the HTTP API or the SDK have no files, but still get a hash.

The cost: a change that the parser ignores, such as an unknown extra key, does not change the hash. That is correct, because it cannot change a verdict.

### Why check source hashes, not a version number

A hand-kept version number is forgotten. The module source hash changes each time the code changes, also for a one-line fix to a threshold. That is exactly when results are no longer comparable. The hash is truncated to 16 hex characters (64 bits). That is enough to tell versions apart, and manifests stay easy to read.

## Alternatives

| Option | Why not |
|---|---|
| Put the manifest inside `report.json` | Breaks the byte-identical report rule on every commit |
| Hash file bytes | Sensitive to the file layout, and misses `inventory_ref` files |
| One hash over all check code | Cannot say *which* check changed, and PL4.T3 needs that |

## Verification

| Test | Shows |
|---|---|
| PL4.T1 `test_pl4_t1_same_input_same_manifest_and_report` | Equal manifests and equal results for the same input; the result holds no manifest field |
| PL4.T2 `test_pl4_t2_editing_a_case_changes_only_the_case_set_hash` | Editing one case changes `case_set_hash` and nothing else |
| PL4.T3 `test_pl4_t3_comparing_across_a_changed_check_is_refused` | A changed check is refused and named; the override returns the changed ids |
| `test_line_endings_and_formatting_do_not_change_the_hash` | CRLF and re-indented copies hash the same |
| `test_outside_git_the_commit_is_unknown` | No git means `code_sha` is `null`, not a crash |

The whole suite passed (70 tests), and the committed sample reports are unchanged.

## Changes for users

- `reports/manifest.json` after every `run`, and in the Action's artifact.
- `api.evaluate_cases(..., with_manifest=True)` and `api.build_manifest(cases)`.

## Differences from the plan, and limits

- The case set is hashed from parsed cases, not file bytes (see above).
- PL4.R2's refusal is a library function, `check_comparable`. The command line's `compare` always compares two versions graded by the same code, so it has nothing to refuse. A comparison of two *stored* evaluations comes with the service in M1.2, which calls this function and offers `allow_check_change`.
