# M4.7 Failure clustering (PL28)

**Status: built.** Failed and partial check results are grouped into clusters, found without a model. This is in the core, the CLI, the service and the UI. PL28.R4 (lower priority) feeds alerts and sampling. The "new cluster" alert rule is built in M4.4. Sampling was left to M4.8, which did not build it.

[Backlog B6](../backlog/06-sampling.md) built it: each cluster has a `key`, and an import can read the live traces that failed the same way.

| | |
|---|---|
| Code | [clusters.py](../../../evalsuite/clusters.py), `normalise_reason` in [text.py](../../../evalsuite/text.py), `api.clusters` in [api.py](../../../evalsuite/api.py), `run --base` in [\_\_main\_\_.py](../../../evalsuite/__main__.py) |
| Service | `GET /api/v1/evaluations/{id}/clusters` in [app.py](../../../evalservice/app.py); `Cluster` and `ClusterMember` in [schemas.py](../../../evalservice/schemas.py) |
| UI | [Clusters.tsx](../../../web/src/components/Clusters.tsx); "Group by failure" in [Runs.tsx](../../../web/src/pages/Runs.tsx) (S2); "Top failure clusters" in [Overview.tsx](../../../web/src/pages/Overview.tsx) (S1) |
| Output | [reports/clusters.json](../../../reports/clusters.json), new and committed. `report.json` and `report.md` are unchanged |
| Tests | [test_clusters.py](../../../tests/test_clusters.py) (12, standard library), one service test in [test_service.py](../../../tests/test_service.py), 2 web tests; CI compares `clusters.json` across two runs |

## Why

The sample report has 47 failed or partial results. Many are the same problem on a different disk: C7 "missing disk-101" and "missing disk-103" are one fault. If you read them one run at a time, you do not see that. A cluster shows the problem one time, with how often it happens and where.

## High-level design

```mermaid
flowchart LR
    G["groups<br/>(report.json)"] --> N["normalise each failing reason<br/>quoted text, disk ids, numbers"]
    N --> K["group by check id<br/>and normalised reason"]
    K --> S["sort: size, check number, reason"]
    S --> O["clusters.json<br/>GET …/clusters<br/>S2, S1"]
```

**Read-only over results.** `cluster(groups, base=None)` reads groups and returns new objects. It changes no verdict, writes nothing into `report.json`, and uses no model, time or randomness.

**Computed, not stored.** The service clusters a stored report when asked. A report is insert-only, so the clusters of an evaluation never change.

## Low-level design

### Normalising a reason (PL28.R1)

`text.normalise_reason` replaces, in this order:

1. Quoted text with `<TEXT>`: double quotes, backticks, curly quotes, and single quotes that are not inside a word. So "isn't" and "owner's" stay as they are.
2. Disk ids with `<DISK>`, with the same `DISK_ID` pattern that the checks use.
3. Numbers with `<N>`, also "1,000.5".

Example: "Removal of disk-103 lacks: snapshot before delete" becomes "Removal of `<DISK>` lacks: snapshot before delete".

### A cluster (PL28.R2, R3)

| Field | Meaning |
|---|---|
| `check_id`, `dimension`, `severity` | The check |
| `reason` | The normalised reason; the cluster's key with `check_id` |
| `size` | Failing and partial results in it, group checks (C9) included |
| `severity` | The highest of its members'. C12's severity is set per case, so members can differ |
| `statuses` | Counts by `FAIL` and `PARTIAL` |
| `versions`, `cases` | Where it appears, sorted |
| `new` | With a base version: true when the cluster is absent from base. Without one: null |
| `members` | Each result: case, version, run (null for a group check) and the reason as written |

Order: size, largest first; then check number (C2 before C10); then reason. Members are sorted by case, version and run.

A base that was not evaluated is an error. The CLI checks it against the cases' versions (and `--version`) before grading, and exits 2. No judge call is made and no file is written. The API answers 400.

### Interfaces

- CLI: `python -m evalsuite run` writes `clusters.json` next to `report.json`, as `{"base": ..., "clusters": [...]}`. `--base v1` marks clusters that are new after v1. The committed file has no base.
- SDK: `api.clusters(result, base=None, versions=None)`. `versions` keeps only those versions' groups; base is always kept.
- Service: `GET /api/v1/evaluations/{id}/clusters?base=v1&version=v2` (the `read` permission). 404 for an unknown evaluation.
- S2: a "Group by failure" checkbox (`?group=failure`) shows clusters, with a version filter and a "New since" base. Each cluster's runs are listed in a disclosure, each with a link to its run.
- S1: the three largest clusters and a link to the grouped view.

The UI shows reasons as text, as it shows every recorded value.

### What the samples give

The committed `clusters.json` has 23 clusters over 47 results. The largest is C7 "missing `<DISK>`", 9 partial results in `examples`, v1 and v2.

C9's reasons list each trial's disks and action, so most C9 drifts stay clusters of one. That is correct: they describe different drift. It also shows the limit of a model-free key.

The safety-guard subagent reviewed this stage and M4.3's hook. It found nothing that can change a verdict, a check result or `report.json`. Its three small findings are fixed here: cluster severity, the early `--base` check, and the check-group end event on an error.

## Tests

| Test | Shows |
|---|---|
| PL28.T1 `test_pl28_t1_reasons_that_differ_only_in_disk_id_are_one_cluster` | disk-101 and disk-103 reasons make one cluster of 2, with both reasons kept in `members` |
| PL28.T2 `test_pl28_t2_clustering_the_same_report_twice_is_identical` | The committed report clusters to identical JSON twice; CI also compares `clusters.json` from two runs |
| PL28.R1 | Quoted text, disk ids and numbers become placeholders; apostrophes in words do not |
| PL28.R2 `test_order_is_size_then_check_number_then_reason` | C10 of size 2 first, then C2 by reason |
| `test_a_cluster_shows_the_highest_severity_of_its_members` | A medium and a high C12 failure with the same reason make one high cluster |
| PL28.R3 `test_new_means_absent_from_the_base_version` | `new` true only when absent from base; an unknown base raises |
| `test_clustering_changes_no_result` | The result is byte-identical after clustering |
| CLI | `run --base v1` writes `clusters.json` and the same `report.json` as committed; `--base v9`, or `--version v2 --base v1`, exits 2 and writes nothing |
| Service `test_pl28_clusters_of_a_stored_evaluation_match_the_sdk` | The route returns what the SDK gives; sizes add up to every failed and partial result; 400 and 404 |
| Web | S1 shows three of four clusters and links to the grouped view; S2 groups, links members and asks for `base` |

## Not done

- PL28.R4 (lower priority): the "new cluster" alert rule is built in M4.4 ([04-alerts.md](04-alerts.md)). Draft sampling from clusters was planned with M4.8 and built in [backlog B6](../backlog/06-sampling.md).
- Clusters of different checks that share a cause are not joined; the key includes the check id, as the specification says.
