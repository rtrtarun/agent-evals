# B6 Draft sampling (PL21.R7, PL28.R4)

**Status: built.** An import of live traces can now pick what becomes a draft by every rule in PL21.R7, and by failure cluster (PL28.R4):

| Rule | How | Added in |
|---|---|---|
| Low feedback, or any score range | `score` (`--score-name`, `--score-min`, `--score-max`) | M3.2 |
| Failing online score | `score` on `online.verdict` | M4.8 |
| **New tool name** | `sample.new_tools`: keep traces that call a tool the checks do not know | B6 |
| **Random share** | `sample.share`: keep about this share of the traces read, the same ones every time | B6 |
| **Failure cluster** | `cluster`: read the live traces whose online score fell in a cluster | B6 |

| | |
|---|---|
| Core | `clusters.key` and `keys`, a `key` on every cluster, in [evalsuite/clusters.py](../../../evalsuite/clusters.py); `cluster_keys`, `KNOWN_TOOLS` and `unknown_tools` in [api.py](../../../evalsuite/api.py) |
| Service | `in_share`, `kept`, `cluster_traces`, `sample_of` and the handler in [imports.py](../../../evalservice/imports.py); keys stored by `score` in [online.py](../../../evalservice/online.py); `fetch(..., ids=)` in [traces/sources/langfuse.py](../../../evalservice/traces/sources/langfuse.py); `ImportSample`, `ImportRequest.cluster` and `Cluster.key` in [schemas.py](../../../evalservice/schemas.py); `--cluster`, `--share` and `--new-tools` in [__main__.py](../../../evalservice/__main__.py) |
| Migration | [0024_sampling.sql](../../../evalservice/migrations/0024_sampling.sql): `online_scores.clusters`, a `text[]` of keys with a GIN index |
| UI | "Import traces from Langfuse" on S12 ([Jobs.tsx](../../../web/src/pages/Jobs.tsx)), for roles with `imports.create`: tag, failure cluster (from the chosen evaluation), share, new tools and limit |
| Reports | `reports/clusters.json` gains each cluster's `key`; `report.json` is unchanged |
| Tests | [tests/test_sampling.py](../../../tests/test_sampling.py): 7 without a database (keys, rules, flags), 1 request-shape test, 1 on the Langfuse source over a mock transport, 5 with Postgres; 1 web test in [team.test.tsx](../../../web/src/pages/team.test.tsx) |

## 1. Why

An import reads up to 1,000 traces. Most are routine. The traces worth a reviewer's time show something that the suite does not cover yet. Examples are a tool that the checks have never seen, or a failure pattern that already harms live traffic. A random share gives a fair sample of the rest.

## 2. High-level design

```mermaid
flowchart LR
    OS["online_score job (M4.8)"] -->|"keys of failing checks"| T[("online_scores.clusters")]
    C["cluster on S2 / S12<br/>key = sha256(check, reason)[:16]"] --> R["POST /imports<br/>{tag, cluster, sample}"]
    R --> H["trace_import job"]
    T -->|"cluster_traces: Langfuse ids, newest first"| H
    H -->|"fetch(tag, ids)"| LF["Langfuse"]
    LF --> K{"kept?<br/>new tool, or in share"}
    K -->|yes| D[("draft_cases, redacted")]
    K -->|no| N["counted: not_sampled"]
```

## 3. Low-level design

- **Cluster keys.** A cluster's key is the first 16 hex characters of `sha256(check_id + "\n" + normalised reason)`. Every cluster carries it, in `clusters.json` and the API. `api.cluster_keys(checks)` gives the keys of one run's failed and partial checks. A test shows these equal the keys of that run's clusters.
- **Keys in online scores.** The online job (M4.8) now stores the keys of a scored trace's failed checks in `online_scores.clusters`.
  - A key is a hash, not text, so the table still holds no trace text and no check reason. The test checks that no failed reason is in the stored row.
  - A not-gradable trace has no keys.
  - Rows from before migration 0024 have none and are never picked.
  - The column is set on insert, and rows stay insert-only.
- **A cluster import.** With `cluster`, the job first reads that tenant's `online_scores` for Langfuse traces that hold the key. It reads the newest first, up to `limit`.
  - It skips `sha256:` references, which cannot be read back, and OTLP traces, which have no Langfuse trace.
  - It then asks Langfuse for those ids only, still under the tag (D7).
  - If no trace matches, it reads nothing.
  - `cluster` and `score` cannot be combined.
- **Sampling.** `sample` applies to the traces read.
  - `new_tools` keeps a trace that calls any name outside `KNOWN_TOOLS`. That list has the read-only and safe-write tools, plus `detach_disk` and `delete_disk`. These are the destructive tools that the mock environment models. Those are the names the checks know. Any other name is unknown, and the checks treat it as destructive.
  - `share` keeps a trace when `sha256(trace id) mod 10000 < share × 10000`. That is D11's online rule, now in `imports.in_share`, so `online.sampled` is the same rule at 5%.
  - With both, either rule keeps a trace. Without `sample`, every trace read is kept, as before.
  - The traces left out are counted as `not_sampled` in the job result and the audit counts.
- **The command.** `python -m evalservice import-traces` takes `--cluster KEY`, `--share F` and `--new-tools`. `--share` and `--new-tools` also apply to OTLP and run-export files. `--cluster` is for Langfuse only.

## 4. Alternatives

- **Store each online check's normalised reason.** Rejected: a reason can quote the trace, and M4.8 decided that `online_scores` holds no text. A hash of the normalised reason matches a cluster, and the reason is not kept.
- **"New" as new to the tenant's drafts.** The set of tool names absent from every stored draft changes with each import and with retention. The checks' own list is fixed and says what matters. The grader grades an unknown name as destructive, so it needs a case.
- **A sample with its own hash salt.** Not done: with the same rule as D11, a 5% import keeps exactly the traces that online evaluation scored. That is easier to understand.

## 5. Verification

| Check | Result |
|---|---|
| `tests/test_sampling.py` | 14 OK with Postgres; 7 skip on system Python |
| Keys | every sample cluster has a distinct 16-hex key equal to `clusters.key(check_id, reason)`; each run's `cluster_keys` equal the keys of its clusters; `disk-101` and `disk-103` give one key |
| Rules | the share is the same on two passes and in 1% of 10% over 20,000 ids; D11's 5% equals `in_share` at 5%; either rule keeps a trace |
| Online | a failed Langfuse trace stores the offline case's keys and none of its reasons; a not-gradable trace stores none |
| Cluster import | reads `tr-new` then `tr-old`, skips the hashed and OTLP rows, honours `limit`; an empty cluster calls Langfuse not at all |
| Requests | seven bad bodies are refused, and nothing is queued. They are a non-hex key, upper case, an empty sample, share 0 or 1.5, an extra field, and score with cluster |
| Web | the S12 form posts `{tag, limit, cluster, sample: {share: 0.05, new_tools: true}}`; an author does not see it |
| Reports | `report.json` byte-identical to main; `clusters.json` adds `key` only |
| Full suite | 535 tests, 2 skipped with every package and the database. With system Python, 246 skip |

## 6. Changes for users

- S12 has "Import traces from Langfuse" for maintainers. Pick a failure cluster of the chosen evaluation to draft more traces like it.
- `POST /api/v1/imports` takes `cluster` and `sample: {share, new_tools}`. The job result counts `not_sampled`.
- Each cluster in the API and in `clusters.json` has a `key`.

## 7. Limits

- Cluster imports need online evaluation with Langfuse. OTLP-received traces are scored but cannot be read back.
- Online scores stored before this change have no keys.
- `limit` bounds the traces read, before sampling. A 5% share of 100 traces keeps about 5.
- Not run against a live Langfuse project; the source is tested over a mock transport.
