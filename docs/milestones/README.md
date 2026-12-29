# Milestone implementation plans

**Status:**

- M0 and M1 are complete.
- M2 is complete, with the deployment stack (M2.7). To run it on a real VM, the owner must supply the host and credentials.
- M3 is complete and merged. It has these parts:
  - the minimal job runner (M3.0), redaction (M3.1) and trace import (M3.2);
  - the drafts inbox with approval by pull request (M3.3);
  - synthetic drafts (M3.4), adversarial cases (M3.5) and the prompt and model registry link (M3.6).
- M4 is complete and merged. It has these parts:
  - the job queue with retries, dead letters and the judge as a job (M4.1);
  - metrics with Grafana dashboards (M4.2), OpenTelemetry tracing (M4.3) and alerts (M4.4);
  - cost and latency (M4.5), and judge calibration and alignment (M4.6);
  - failure clusters (M4.7) and online evaluation (M4.8).
- The backlog pull request ([implementation/backlog](../implementation/backlog/README.md)) completes the M1 to M4 leftovers. This includes the `langfuse_export` job handler, which completes PL5.
- M5 Core is in progress: packs, adapters, policies, case schema v2 and the checks G1 to G10 run ([m5-core.md](m5-core.md)). The other milestones are plans only.

Each page tells how to build one milestone: the order, the files, the tests, and how to prove that the work is complete.

The three platform documents divide the work:

- [platform-design.md](../platform-design.md) says why the platform looks the way it does.
- [platform-spec.md](../platform-spec.md) says what each feature must do.
- This folder says how to build each milestone.

[future-features.md](../future-features.md) explains where PL24–PL30 came from.

| Milestone | Plan | Features | Rough size | Owner decisions first |
|---|---|---|---|---|
| Owner decisions | [decisions.md](decisions.md) | D1–D19 with options | none | none |
| M0 Foundation | [m0-foundation.md](m0-foundation.md) | Done | done | none |
| M1 Insight | [m1-insight.md](m1-insight.md) | PL4, PL12, PL13, PL23, PL24–PL27 | 9 weeks | none open (D1 C, D2 C, D3 A, D13 A, D17 A) |
| M2 Team | [m2-team.md](m2-team.md) | PL1, PL2, PL3, PL11 | 7 weeks | Approval for data to leave the machine (D4 A, D5 A, D6 A) |
| M3 Data loop | [m3-data-loop.md](m3-data-loop.md) | PL21, PL19, PL17, PL29, PL16 | 7 weeks | none open (D7 A, D8 A+B, D18 A) |
| M4 Operations | [m4-operations.md](m4-operations.md) | PL5, PL6, PL7, PL18, PL15, PL14, PL28, PL22 | 10 weeks | none open (D9 A, D10 A, D11 A, D14 A) |
| M5 Scale | [m5-scale.md](m5-scale.md) | PL8, PL9 | 3 weeks | The cluster to use (D5 A, D15 A) |
| M6 Ecosystem | [m6-ecosystem.md](m6-ecosystem.md) | PL10, PL20, PL30 | 8 weeks | none open (D3 A, D12 A with admins, D15 A, D16 A, D19 all three) |

Sizes are rough, for one engineer, and include tests and docs. They are not commitments; re-estimate at each milestone's start.

**Proposed, not decided:** [generalization.md](generalization.md) plans one evaluation platform for each agent and multi-agent orchestration that the team builds, in any domain. Teams write evals against requirements, not against one implementation (PL31–PL50, decisions D20–D31).

The owner selected D20 A on 2026-12-29, so four new milestones come first. These are M5 Core, M6 Orchestrations and first domains, M7 Agent testers and M8 Coverage. The M5 and M6 above then become M9 and M10. Each new milestone has a detailed plan:

- [m5-core.md](m5-core.md) (8 weeks);
- [m6-orchestrations.md](m6-orchestrations.md) (8 weeks);
- [m7-agent-testers.md](m7-agent-testers.md) (9 weeks);
- [m8-coverage.md](m8-coverage.md) (7 weeks).

Each plan has five minor milestones, one pull request each. The detailed design is [generalization-design.md](../generalization-design.md). The research behind it is [research/evals-landscape.md](../research/evals-landscape.md).

```mermaid
flowchart LR
    M0["M0 done"] --> M1["M1 Insight"]
    M1 --> M2["M2 Team"]
    M2 --> M3["M3 Data loop"]
    M2 --> M4["M4 Operations"]
    M3 --> M5["M5 Scale"]
    M4 --> M5
    M5 --> M6["M6 Ecosystem"]
```

M3 and M4 can run in parallel with two engineers. With one, the plans assume M3 first, with the minimal job runner from D18.

---

## How every plan is laid out

1. **Summary:** goal, features, where it runs, new dependencies and size.
2. **Entry gate:** the owner decisions, approvals and dependencies needed before work starts.
3. **Design choices:** the few choices that shape the code, and the files added or changed.
4. **Work packages** (`M<n>.<k>`), each with:
   - the spec ids it covers;
   - its size;
   - the build steps;
   - the tests, named by their spec test ids.
5. **Order and pull requests:** one pull request per work package or small group, with what each waits for.
6. **Exit checklist:** each exit criterion in the spec, and the test or check that shows it.
7. **Risks** and what is **not** in the milestone.

---

## Rules every milestone keeps

These come from [agents.md](../../agents.md) and [platform-spec.md section 1](../platform-spec.md#1-how-to-read-this):

- **Approval per phase.** A milestone starts only after the owner signs off the one before it and approves the new one.
- **Verdicts are never changed** by a feature, role, pack, review, judge or online score. A failed critical or high check is `FAIL`.
- **Determinism.** The same input gives a byte-identical `report.json`. Ids, times, tenants, traces and costs stay outside it.
- **The core stays small.** `evalsuite/` imports only the standard library. Service dependencies live in `evalservice/` (Python) and `web/` (JavaScript) from M1. Each has an exact pin and the owner's approval (D17, D1).
- **Tests and docs.**
  - Every check has pass, fail and not-applicable tests, and every bug fix adds a regression test.
  - Tests and commits use spec ids.
  - Docs change in the same commit as the code.
- **Sample reports stay put.** New report sections appear only when their data exists. The CI step that checks committed reports must continue to pass.
- **Safety review.** After each change to `evalsuite/checks/`, `text.py`, the mock environment or the verdict logic, run the safety-guard subagent.
- **Nothing leaves the machine without approval.** From M2 on, the deploy step in each plan needs it.

## Decisions raised by these plans

The options for every decision, D1–D19, with their trade-offs, are in [decisions.md](decisions.md). Reply with an id and a letter, such as "D1 A".

The plans add three decisions to [platform-spec.md section 14](../platform-spec.md#14-decisions-for-the-owner):

| Id | Decision | Milestone | Recommendation |
|---|---|---|---|
| D17 | Service stack for `evalservice/` | M1 | FastAPI on uvicorn, psycopg 3 with plain SQL migrations, Authlib for OIDC, `cryptography` for secrets; all pinned |
| D18 | How M3 runs background work before M4's job queue | M3 | Build the PL5 job table and a single-attempt worker at the start of M3; M4 adds leases, retries and dead letters |
| D19 | How to isolate pack code | M6 | A separate container with no network and a read-only filesystem; only signed packs load |

## Package layout over time

| Milestone | `evalsuite/` (core, standard library only) | `evalservice/` (service, pinned dependencies) |
|---|---|---|
| M1 | `manifest`, `datasets`, `bisect`, `checks/c12_trajectory`, `pr_comment`, `pytest_plugin`, `routes`, `openapi`, `mcp` | app, Postgres migrations, ingest, read API; the React app in `web/` |
| M2 | unchanged | auth, tenants, row-level security, audit, reviews, GitHub App; M2 screens in `web/` |
| M3 | unchanged | jobs (minimal), ingest (sources, mapper, redaction), drafts, synth, registry |
| M4 | `clusters`, the `on_event` hook | jobs (leases, retry, dead letters), metrics, tracing, alerts, calibration, online scoring |
| M5 | unchanged | Dockerfile, Helm chart and release workflow at the repository root |
| M6 | `checks/c13_conversation`, the `turns` parser, the pack loader guard | packs, install jobs, simulator, connectors |
