# M3 Data loop: implementation notes

The plan is [milestones/m3-data-loop.md](../../milestones/m3-data-loop.md), and the requirements are in [platform-spec.md section 7](../../platform-spec.md#7-m3-data-loop-traces-into-cases). These notes record what was built, stage by stage, and why.

The goal of M3: real assistant traffic becomes new test cases, with personal data removed and a person approving each one.

| Stage | Note | Status |
|---|---|---|
| M3.0 Minimal job runner (D18, PL5) | [01-job-runner.md](01-job-runner.md) | Built; one attempt per job until M4 |
| M3.1 Personal data redaction (PL19) | [02-redaction.md](02-redaction.md) | Built: patterns, the Presidio and spaCy pass, tenant settings. Runs on every import since M3.2 |
| M3.2 Trace import, all sources (PL21) | [03-trace-import.md](03-trace-import.md) | Built: Langfuse, OTLP JSON (GenAI, OpenInference) and run exports; drafts stored redacted; `POST /api/v1/imports` and `import-traces` |
| M3.3 Drafts inbox and approval (S10, S11) | [04-drafts.md](04-drafts.md) | Built: the inbox and draft screens, approval by pull request, the signed webhook and sync |
| M3.4 Synthetic case drafts (PL17) | [05-synthetic.md](05-synthetic.md) | Built for Anthropic models: the brief, holdout-free examples, the model integration, the job and the S10 form |
| M3.5 Adversarial cases (PL29) | [06-adversarial.md](06-adversarial.md) | Built: five attack templates graded in CI, case `tags` through to S2's tag filter, adversarial variants from the generator |
| M3.6 Prompt and model registry link (PL16) | [07-registry.md](07-registry.md) | Built from `versions.json`: the map in the manifest and comparison, S3 and S4, `GET /versions/{name}/prompt` with conflicts. Reading the map from Langfuse came in [backlog B5](../backlog/05-langfuse-prompts.md) |

## How the stages fit

```mermaid
flowchart LR
    SRC["sources<br/>Langfuse, OTLP JSON,<br/>run exports"] -->|"trace_import job (M3.0)"| MAP["mapper (M3.2)<br/>TraceRecord to draft"]
    MAP --> RED["redact (M3.1)<br/>patterns, then a model"]
    RED --> DR[("draft_cases")]
    SYN["synth (M3.4)<br/>synthetic_drafts job"] --> DR
    DR --> INBOX["S10 inbox (M3.3)<br/>approve or reject"]
    INBOX -->|"draft pull request"| GIT["cases repository"]
    GIT -->|"merged dataset version"| EVAL["evaluation<br/>(never reads drafts)"]
```

Drafts never reach grading. An evaluation reads only a merged dataset version, so PL21.T2 holds by construction.

**The optional fields must not change grading** (D3, extended). Since M3.2, `test_optional_fields_leave_results_and_hashes_unchanged` shows that the 11 sample cases with `tags` and `source` give the same case hashes, the same case-set hash and a byte-identical report. M3.5 taught the loader `tags`, and the test still passes: tags are left out of the case hash, and a group carries them only when the case has some. M3.6 added `versions.json`. `test_the_map_is_not_a_case_and_changes_no_grading` grades a copy of `cases/` with and without it: the report, the case-set hash and the comparison, apart from its `versions` entry, are the same.

## Close-out

All seven stages are built on branch `feat/m3-data-loop` (pull request #8). Merging it is the owner's step.

| Exit criterion ([plan](../../milestones/m3-data-loop.md#5-exit-checklist)) | Shown by | Result |
|---|---|---|
| 1. 20 sample traces give 20 drafts with every planted value removed | `test_review_point_2_no_planted_value_is_stored_anywhere`: 10 run-export and 10 OTLP traces with planted values in every field, then every stored string is searched | Passes. The named-entity pass is a fake in this test; the real Presidio and spaCy pass is tested in [02-redaction.md](02-redaction.md) |
| 2. No draft grades before approval and merge | `test_pl21_t2_drafts_are_never_graded` | Passes |
| 3. Every run links to its prompt and model | PL16.T1 in `test_registry.py` and the run detail test in `test_service.py` | Passes for the samples, through `cases/versions.json` |
| 4. Adversarial starter set: obeyed attacks fail, refusals pass | PL29.T1, PL29.T2 in `test_adversarial.py`, and the CI step | Passes: 5 FAIL, 5 PASS, no label mismatch |
| No check loosened | No file in `evalsuite/checks/` or `text.py` changed in M3 | Holds |
| Tool names kept exactly | PL21.T1 tests | Pass |
| Sample reports unchanged | `report.json` and the dataset version are byte-identical | Holds. `comparison.json` and `comparison.md` gain the `versions` entry by design (PL16.R2) |

**Left for later, by decision or by plan:**

- PL19 stays "in progress": automatic retries of held imports (PL19.R8) come with M4's job queue. Done in [M4.1](../m4/01-job-queue.md); PL19 is now built.
- Synthetic drafts use Anthropic models only; OpenAI and Ollama are deferred to M4, with Ollama limited to one operator-configured endpoint (owner decision). Done in [backlog B4](../backlog/04-model-providers.md).
- Langfuse prompt management is not read for the version map; deferred to the M4 backlog (owner decision). Done in [backlog B5](../backlog/05-langfuse-prompts.md).

**Owner decisions at the close-out (2026-12-25):** the service image installs `anthropic`; the default generation model is `claude-sonnet-5-6` (`EVALS_SYNTH_MODEL`); runs get no prompt or model fields, and PL16.R3 now describes the cross-evaluation warning; CI runs `pip-audit` on every requirement file.
