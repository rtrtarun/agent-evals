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
| M3.6 Prompt and model registry link (PL16) | [07-registry.md](07-registry.md) | Built from `versions.json`: the map in the manifest and comparison, S3 and S4, `GET /versions/{name}/prompt` with conflicts. Langfuse prompt management is not read |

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
