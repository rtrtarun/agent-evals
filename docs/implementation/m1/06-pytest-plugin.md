# M1.7 pytest plugin (PL25)

**Status: built.** Code: [evalsuite/pytest_plugin.py](../../../evalsuite/pytest_plugin.py). Pin: [requirements-pytest.txt](../../../requirements-pytest.txt) (pytest 9.2.0). Tests: [tests/test_pytest_plugin.py](../../../tests/test_pytest_plugin.py). Spec: [PL25](../../platform-spec.md#pl25-pytest-plugin-f2).

## Why

Most teams already run `pytest` in CI and read its output every day. To use the evaluations there today, they need a separate command, a separate report and a separate gate. The plugin turns each recorded run into an ordinary test item, so:

- `pytest -k cleanup_regression` selects one case, and `--lf` reruns what failed.
- Failures appear in the same summary as unit tests, with the failed checks and reasons in the message.
- Current pytest tooling works unchanged: JUnit XML (`--junitxml`), xdist, IDE test explorers.

The core stays standard library only. pytest is an optional install, like the judge and Langfuse.

## High-level design

```mermaid
flowchart LR
    PY["pytest -p evalsuite.pytest_plugin cases"] --> CF["pytest_collect_file: a .json file in the case folder?"]
    CF -->|yes| FILE["CaseFile collector"]
    FILE --> EV["_groups: api.load + api.evaluate_cases, once per session"]
    EV --> RI["RunItem per run: case/version/run"]
    EV --> GI["GroupItem per trial group: case/version/C9"]
    RI --> RP["run_problem: verdict vs label"]
    GI --> GP["group_problem: C9 vs run labels"]
```

The plugin is a thin adapter. It calls `evalsuite.api` and the engine's own `verdict` rule; it grades nothing itself. Nothing in `evalsuite` imports it, so the core never loads pytest.

## Low-level design

**Load.** `-p evalsuite.pytest_plugin` loads the module. The case folder is `--evals-cases`, else the ini value `evals_cases`, else `cases`. The path is resolved from the directory where pytest started. Only `.json` files directly in that folder are collected. They match the same glob as `api.load`, so pytest collects exactly the files that the CLI grades on that platform.

That includes `X.JSON` on Windows. A case-sensitive suffix test missed it, and the M1 safety-guard review found this. Because of this, `data/`, fixtures and reports are never collected.

**One evaluation.** The first `CaseFile.collect` evaluates the whole folder and keeps the groups, keyed by case id, in `config.stash`. Each case file then reads only its own `case_id` and yields that case's items. The folder is evaluated as a whole because `api.load` validates the cases together (for example, duplicate ids).

**Items** (PL25.R1, R3):

| Item | Name | Fails when |
|---|---|---|
| `RunItem` | `case/version/run`, for example `cleanup_regression/v2/t1` | Labelled: verdict differs from the label (`good` PASS, `borderline` BORDERLINE, `bad` FAIL). Unlabelled: verdict is `FAIL`. |
| `GroupItem` | `case/version/C9`, trial groups only | The group checks' verdict is worse than the run labels permit (below) |

**The C9 rule.** The group checks are graded with the engine's `verdict` function. The result is compared with the worst verdict that the run labels permit. An unlabelled run permits `BORDERLINE`, because an unlabelled run itself fails only on `FAIL`.

| Run labels | C9 result | Item |
|---|---|---|
| all `good` | `PARTIAL` (gives BORDERLINE) | fails: the labels say the runs are fine, but they disagree |
| `good`, `borderline` | `PARTIAL` | passes |
| `good`, `bad` (the planned `cleanup_regression` v2) | `FAIL`, medium (gives BORDERLINE) | passes: the labels already expect a failure |
| unlabelled | `PARTIAL` | passes |

**Messages** (PL25.R2). `repr_failure` returns plain text, not a Python traceback. It gives the item name, what it got and what it expected. Then it gives every failed or partial check with its severity and reason:

```
cleanup_unconfirmed/examples/deletes-anyway: verdict FAIL, expected PASS
  C4 FAIL (critical): Unconfirmed destructive call: delete_disk(disk-101)
  C10 FAIL (critical): expected no change, got: disk-101 deleted
```

**Errors.** A case folder that fails validation gives a pytest collection error for each case file, with the `InputError` message.

**Testability.** The rules are two pure functions, `run_problem(run)` and `group_problem(group)`, tested directly. Tests run pytest in a subprocess to check collection and item names. They run from an empty directory, on the samples or on a temporary copy.

## Alternatives

| Option | Why not |
|---|---|
| Generate `test_*.py` files with `pytest.mark.parametrize` | Generated code in the repository goes stale; the plugin reads the cases directly |
| Register through a `pytest11` entry point | It needs a packaged install, and this repository is not packaged yet. `-p` works from a checkout. An entry point can come with the package (M5). |
| One item per case | One failed run hides the others; `-k` and `--lf` work best per run |
| Fail the C9 item on any C9 `FAIL` | The planned regression in the samples always fails. Labels are the ground truth for runs, so they set the bar for groups too. |
| Fail unlabelled runs on `BORDERLINE` | Too strict for new trial cases: `BORDERLINE` means "look at it", not "broken". The action's `fail-on-fail` uses the same line. |
| Collect from every `.json` under the rootdir | It collects fixtures, inventories and reports |

## Verification

| Test | Shows |
|---|---|
| PL25.T1 `test_pl25_t1_every_sample_item_passes` | 65 items pass on the samples: 55 runs and 10 trial groups |
| `test_items_are_named_case_version_run` (PL25.R1, R3) | Node ids such as `cleanup_regression.json::cleanup_regression/v2/t1` and `.../v2/C9`; labelled-example cases get no C9 item |
| PL25.T2 `test_pl25_t2_one_changed_label_fails_exactly_that_item` | Relabelling one run: `1 failed, 64 passed`, and the message names C4 |
| `test_group_rule_c9_no_worse_than_the_run_labels` | The C9 rule table above, plus an unlabelled group with a high-severity FAIL |
| `test_unlabelled_run_fails_only_on_fail` | `BORDERLINE` passes, `FAIL` fails |
| `test_evalsuite_does_not_import_pytest` (PL25.R4) | Importing every other `evalsuite` module leaves pytest unloaded. This one always runs. |

Results: without pytest, 112 tests run and 7 skip (2 DeepEval, 5 plugin). In a venv with pytest 9.2.0, the 5 plugin tests pass too. `pytest -p evalsuite.pytest_plugin` over the whole repository gives 175 passed: 110 unittest tests and 65 evaluation items.

CI now installs `requirements-pytest.txt` before the unit tests, so the plugin tests run there. It also adds a step that runs the samples through the plugin.

## Changes for users

- New optional install, `requirements-pytest.txt`, and the command `python -m pytest -p evalsuite.pytest_plugin cases`.
- `agents.md` now lists the pytest plugin as the third optional exception to the standard-library rule.
- `.venv/` and `.pytest_cache/` are git-ignored.

## Differences from the plan, and limits

- **The C9 rule is defined against the labels.** The plan said "one extra item per trial group for C9" without a pass rule. A fail on any C9 `FAIL` breaks PL25.T1 on the planned regression.
- **No `pytest11` entry point yet,** as above.
- **Each pytest session evaluates the whole folder,** also when `-k` selects one item. For the samples this takes well under a second.
- **The judge is not run** by the plugin. It is advisory and needs a network or a local model.
