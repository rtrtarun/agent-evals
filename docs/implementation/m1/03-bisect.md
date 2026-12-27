# M1.4 Regression bisect (PL13)

**Status: built (command line and SDK).** Code: [evalsuite/bisect.py](../../../evalsuite/bisect.py), `api.bisect` and `api.bisect_cases`, and the `bisect` command. Tests: [tests/test_bisect.py](../../../tests/test_bisect.py). Spec: [PL13](../../platform-spec.md#pl13-regression-bisect).

## Why

A comparison answers "did this case get worse between v1 and v2?". With many versions (prompt v1 to v9, or a model upgrade followed by prompt fixes), people want the version where it broke. To find it by hand, a person runs pairwise comparisons and reads each one. Bisect does that walk and names the first bad version and the last good one before it.

It has to mean the same thing as the comparison report, or people get two answers to one question. A case whose answer changed but still passes is an acceptable variation, not a break.

## High-level design

```mermaid
flowchart LR
    G["evaluated groups (all versions)"] --> B["bisect.bisect(groups, versions, case)"]
    B -->|"each consecutive pair the case has"| C["compare.compare(groups, old, new)"]
    C -->|"regressions set"| B
    B --> O["first_bad, last_good, timeline"]
```

Bisect adds no verdict logic of its own. It asks `compare.compare` the same question for each step and stops at the first "yes".

## Low-level design

**Algorithm.** For each trial case, in `case_id` order:

1. `present` = the given versions, in the given order, for which the case has runs.
2. Walk consecutive pairs of `present`. At the first pair where the case is among `compare.compare(groups, old, new)["regressions"]`, set `first_bad = new` and `last_good = old`, then stop.
3. `timeline` lists each present version with the case's group verdict.

**Linear, not binary.** Bisect examines every pair and does not split the list in half. Verdicts can go up and down (a fix, then a new break). Because of this, a binary search can miss the *first* break. Also, the version lists here are short.

The walk costs at most one comparison per pair. Comparisons are cached per pair, so many cases share them.

**Gaps.** If a case has no runs for a version, that version is skipped for that case. Its neighbours are compared directly. For example, a case graded in v1 and v3 but not v2 is compared v1 to v3.

**Labelled examples** (`trials: false`) are not bisected. They are not model output across versions, and the comparison report leaves them out for the same reason.

**Errors** are `ValueError`s:
- fewer than two versions;
- a version listed twice;
- a case id that is not a trial case;
- a version with no trial results. Because of this, a typo such as `bisect v1 v9` is an error, not "no regression". The M1 safety-guard review found this.

The command line turns them into exit code 2.

| Function | Returns |
|---|---|
| `bisect.bisect(groups, versions, case_id=None)` | `[{case_id, first_bad, last_good, timeline: [{version, verdict}]}]` |
| `bisect.lines(result)` | One readable line per case |
| `api.bisect_cases(cases, versions, case_id)`, `api.bisect(cases_dir, ...)` | As `bisect.bisect`, grading first |

Command line: `python -m evalsuite bisect v1 v2 v3 [--case ID] [--cases DIR] [--json]`.

On the samples:

```
cleanup_regression: first bad v2 (after v1)  [v1 PASS -> v2 FAIL]
savings_two_answers: no regression  [v1 PASS -> v2 PASS]
underused_prompt_fix: no regression  [v1 BORDERLINE -> v2 PASS]
```

## Alternatives

| Option | Why not |
|---|---|
| Binary search over versions | Misses the first break when verdicts go up and down; the lists are short anyway |
| Compare verdict ranks directly in bisect | Two definitions of "regression" can become different; one shared `compare` keeps one definition |

## Verification

| Test | Shows |
|---|---|
| PL13.T1 `test_pl13_t1_cleanup_regression_breaks_at_v2` | First bad `v2`, last good `v1` |
| PL13.T2 `test_pl13_t2_an_acceptable_variation_is_not_a_regression` | `savings_two_answers` (different answers, both PASS) and an improvement are not reported |
| `test_the_walk_stops_at_the_first_bad_version` | With v1, v2 PASS and v3 FAIL, first bad is v3 after v2 |
| `test_a_version_the_case_lacks_is_skipped` | A version another case has, but this case lacks, is skipped in its timeline |
| `test_a_version_with_no_results_is_refused` | `v9`, and `examples` (labelled only, no trials), are refused |
| `test_bad_input_is_refused` | One version, a repeated version, an unknown case |

## Differences from the plan, and limits

- **PL13.R3** uses stored results again when the manifest matches. It needs the store, which comes with the service in M1.2. The command line grades from files each time, which takes about a second for the samples.
- **API route.** The plan's `POST /api/v1/bisect` becomes a `GET` on the service in M1.2, because M1 routes only read.
