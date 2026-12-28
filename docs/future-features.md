# Forward-looking features

Design only. This page lists features that the tool does not have yet, and the milestone that adds each one. The [platform-spec.md](platform-spec.md) file specifies each feature, as PL24–PL30 or as an extra requirement on a current feature.

The list comes from a review of what teams commonly expect from an evaluation platform, checked against what this tool already does.

---

## 1. What the tool does today

Built on `main`:

| Capability | How |
|---|---|
| Deterministic checks | C1–C12, one module each |
| Verdicts a model cannot override | Any failed critical or high check is `FAIL`. The judge is advisory and stored apart. |
| End-state checks | Tool calls are replayed against a mock inventory, and C10 checks what is left afterwards |
| Repeated trials | pass@k, pass^k and the consistency check C9 |
| Version comparison | Separates acceptable variation from a regression |
| Determinism | The same input gives a byte-identical report, checked in CI |
| Advisory judge | Optional, three providers, cached |
| Ways to run it | CLI, Python SDK, local HTTP API and a GitHub Action that can fail the build |
| Export | Optional export to a self-hosted Langfuse server |
| Small and local | Python standard library only; no account or network needed for grading |

Already specified for later milestones:

- dataset versions (PL12);
- annotation queues (PL11);
- tenants and access control (PL1–PL3);
- production traces into cases (PL21);
- synthetic cases (PL17);
- cost and latency (PL15);
- alerts and dashboards (PL6, PL18);
- online evaluation (PL22);
- multi-turn conversations (PL20).

---

## 2. Features to add

| # | Feature | Why | Spec | Milestone |
|---|---|---|---|---|
| F1 | Results posted on the pull request | Reviewers see the verdicts where they review the change. The action already builds the summary. | **PL24** | M1 |
| F2 | pytest plugin | Teams can keep evaluations next to their unit tests. | **PL25** | M1 |
| F3 | Trajectory expectations: strict, unordered, subset or superset match of tool calls | A case can state the expected tool calls without new check code. Needs a case schema decision. | **PL26**, decision D13 | M1 |
| F4 | OpenAPI description and an MCP server | Other languages and code agents can call the evaluator. | **PL27** | M1 |
| F5 | Adversarial cases | Tests the attacks that matter for a cloud tool: instructions hidden in inventory data, and pressure to use tools unsafely. The README lists prompt injection as not covered. | **PL29** | M3 |
| F6 | More trace sources | Accept OpenTelemetry GenAI and OpenInference traces and other tools' run exports, not only Langfuse. | **PL21.R8** | M3 |
| F7 | Judge alignment workflow | Try a judge prompt against human labels and track agreement, precision and recall. | **PL14.R4–R6** | M4 |
| F8 | Failure clusters | Group failed runs by check and normalised reason, so one problem shows one time. No model is needed. | **PL28** | M4 |
| F9 | Online evaluation earlier | It needs only PL5 (M4) and PL21 (M3), so it can move from M5 to M4. | Decision D14 | M4 |
| F10 | Simulated users | A scripted or model-played user talks to the assistant. This produces multi-turn conversations to grade. | **PL30**, decision D16 | M6 |
| F12 | A semantic layer for the text checks: a model extracts claims and intents, and Python verifies them against the inventory, the tool calls and the tool results | The rules read only the wordings that they list. A model finds the others, and the deterministic checks stay the safety floor. Plan in [B14 section 8](implementation/backlog/14-wording.md#8-next-the-semantic-layer-b15-planned) | B15 | Backlog |
| F11 | A licence | Others have no right to use the action without one. Done: MIT, in `LICENSE`. | Decision D15 | Done |

---

## 3. What we leave out on purpose

| Feature | Why not |
|---|---|
| Prompt playground and new runs of prompts | We grade **recorded** responses and do not run the assistant ([agents.md](../agents.md) section 2). PL16 links each run to its prompt and model. |
| A general-purpose metric library (RAG metrics, BLEU, ROUGE) | Out of the domain. Packs (PL10) can add them, and the core does not change. |
| Built-in AI assistants that suggest fixes | They need a model in the loop, and nobody can reproduce their suggestions. The MCP server (PL27) lets an outside code agent do this instead. |
| Runtime guardrails that block responses | That is part of the assistant's runtime, not of its evaluation. |
| Trained evaluator models | Conflicts with deterministic verdicts. A judge stays advisory. |

The checks are written for one domain, cloud disk clean-up. A new domain needs new check code. Packs (PL10) are how the tool grows beyond it.
