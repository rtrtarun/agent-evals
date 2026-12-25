# M3 Data loop: implementation notes

The plan is [milestones/m3-data-loop.md](../../milestones/m3-data-loop.md), and the requirements are in [platform-spec.md section 7](../../platform-spec.md#7-m3-data-loop-traces-into-cases). These notes record what was built, stage by stage, and why.

The goal of M3: real assistant traffic becomes new test cases, with personal data removed and a person approving each one.

| Stage | Note | Status |
|---|---|---|
| M3.0 Minimal job runner (D18, PL5) | [01-job-runner.md](01-job-runner.md) | Built; one attempt per job until M4 |
| M3.1 Personal data redaction (PL19) | [02-redaction.md](02-redaction.md) | Built: patterns, the Presidio and spaCy pass, tenant settings. Wired into imports in M3.2 |
| M3.2 Trace import, all sources (PL21) | 03-trace-import.md | Not started |
| M3.3 Drafts inbox and approval (S10, S11) | 04-drafts.md | Not started |
| M3.4 Synthetic case drafts (PL17) | 05-synthetic.md | Not started |
| M3.5 Adversarial cases (PL29) | 06-adversarial.md | Not started. The optional `tags` field is approved (D3, extended) |
| M3.6 Prompt and model registry link (PL16) | 07-registry.md | Not started. The optional `versions.json` is approved (D3, extended) |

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

**Owed by M3.5 and M3.6:** the optional fields `tags`, `source` and `versions.json` (D3, extended) must not change grading. Those stages add a test that the 11 sample cases give a byte-identical `report.json`, the same PL4.R1 grading hash and the same stored comparison baselines, with and without the fields.
