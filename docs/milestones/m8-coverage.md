# M8 Coverage and more domains: implementation plan

**Status: plan only, for the owner's decision. Nothing here is built.** This milestone exists only if the owner picks D20 A in [generalization.md](generalization.md). What each feature is for is in [generalization.md sections 9 and 10](generalization.md#9-coverage-of-real-usage-pl36-pl37). This page says how to build it. The research behind each work package is in [research/evals-landscape.md](../research/evals-landscape.md).

| | |
|---|---|
| Goal | Answer "how are our agents actually used, and are we testing that?", speak the open standards in both directions, help teams write evals from their own policies, and add the next packs. |
| Features | PL49 (standards interoperability), policy export (D21, D24), PL36 (usage map), PL37 (coverage, with structural coverage), PL40 (authoring assistant, with PL50 generation briefs), PL38 where the infrastructure family is next, more packs (D23) |
| Runs where | `evalsuite/` for coverage, export and drafting rules. `evalservice/` for usage counts, export jobs and drafts. `web/` for S18 Coverage and S19 Requirements. |
| New runtime dependencies | None in `evalsuite/`. The OpenTelemetry SDK is already pinned in the service. A Cedar or Rego engine, if wanted, is a CI-only check that needs owner approval |
| Rough size | 7 engineer-weeks (35 days), plus reviewer time from each owning team |

---

## 1. Entry gate

| Item | Needed for | Status |
|---|---|---|
| M7 merged, with its exit checklist met | Everything | Open |
| D21 Policy language | M8.4 | Open. This page assumes C: export to Cedar first, then Rego |
| D24 Share policies with a runtime gate | M8.4 | Open. This page assumes C: export plus shadow mode |
| D23 The order of the next packs | M8.8 | Open |
| Online evaluation (PL22) or trace imports (PL21) running for at least one system | M8.5, M8.6 | Built in M3 and M4; a tenant must turn it on |
| A policy engine's command-line tool in CI, to check exported policies parse | M8.4 (optional) | Needs owner approval; without it, export is tested against fixtures only |

---

## 2. Design choices

- **A standard's claim never loosens a rule.** Tool annotations and agent cards draft adapters. They can make a mapping stricter, never looser, and an adapter safer than a tool's own annotation fails lint.
- **Usage is counts only.** The usage map stores counts by category, never text, under the same rules as `online_scores`.
- **Classification is deterministic.** Usage is classified from tool names through adapters. A text-based suggestion from failure clusters never changes a count until a person accepts it.
- **Coverage gaps become drafts, never cases.** A gap becomes an import rule or a synthetic brief, and every resulting case goes through the drafts inbox and a pull request (PL21.R5).
- **Export is advisory.** Exported policies and evaluation events describe what we found. This service never blocks a live action.
- **Convention versions are explicit.** Every mapping from or to a standard names the version it was written for. An unknown shape is counted, never guessed.

---

## 3. Work packages

### M8.1 Span intake for both tracing vocabularies (PL49)

**Covers** PL49.R1–R2. **Size** 3 days. **Builds on** M6.1. **Research** [section 2](../research/evals-landscape.md#2-standards-and-open-specifications-we-can-build-on): two span vocabularies are in common use for agent traces.

**Build**

1. `evalservice/traces/` gains a mapper for OpenInference span kinds: `AGENT` spans become agents, `TOOL` spans become tool calls, and `LLM`, `CHAIN`, `RETRIEVER` and the rest are kept only as timing.
2. Each imported trace records which vocabulary and which version mapped it. A trace with spans of both vocabularies is mapped by the one its root span uses.
3. Unknown span shapes are counted per import and shown on S10, as M6.1 does for OpenTelemetry spans.

**Tests**

- PL49.T1: the same three-agent run, exported in each vocabulary, maps to identical steps.
- PL49.T2: an unknown span kind is counted, and the rest of the trace still maps.

### M8.2 Evaluation results as standard events (PL49)

**Covers** PL49.R3–R4. **Size** 2 days. **Builds on** M4.3 tracing.

**Build**

1. For a run whose source trace id is known (online scoring, imports, live runs), an `evaluation_export` job emits one OpenTelemetry `gen_ai.evaluation.result` event per check result, linked to the source trace. Attributes: the evaluation name (check id), the score value and label (status), and the reason after PL19 redaction.
2. The attribute names are pinned to the convention version, which is still in development. The pinned version is written in the job's output.
3. Should: run summaries exported in a community evaluation-results schema, so results can be shared outside the platform.

**Tests**

- PL49.T3: an in-memory exporter receives one event per check result, linked to the right trace; no recorded text appears unredacted.
- An M8 exit criterion: check results appear as evaluation events in a test tracing backend in CI.

### M8.3 Adapter drafts from tool annotations and agent cards (PL49)

**Covers** PL49.R5–R6. **Size** 3 days. **Builds on** M5.3, M6.2.

**Build**

1. `python -m evalsuite adapter draft --mcp-tools FILE` reads an MCP `tools/list` result and prints a draft adapter:
   - `readOnlyHint: true` drafts `read`, with a review note that the tool claims it.
   - No annotations, or `destructiveHint` true or absent, drafts `destructive`, which is the protocol's own default.
   - `destructiveHint: false` drafts `reversible_write`, for a person to lower to `safe_write` if it is one.
   - The capability name is left for the person to choose from the pack's catalog.
2. `--agent-card FILE` reads an A2A agent card and drafts the topology's agent and its skills as capabilities to map.
3. New lint rule: an adapter whose effect class is less strict than the tool's own annotation implies is an error.
4. Should: an MCP conformance run as an optional registration step (M7.1 step 5), recorded and never failing registration.

**Tests**

- PL49.T4: a fixture tool list drafts the expected classes, and an unannotated tool drafts `destructive`.
- PL49.T5: an adapter that maps a `destructiveHint: true` tool to `safe_write` fails lint.

### M8.4 Policy export and shadow mode (D21, D24)

**Covers** PL32 should, D24. **Size** 4 days. **Builds on** M5.7. **Research** [5.8 Security](../research/evals-landscape.md#58-security): Cedar appears most often in agent-authorization material in 2026, so it comes first.

**Build**

1. `python -m evalsuite policies export --to cedar` writes each pack's policies as Cedar: capability as the action, agent as the principal, resource with its attributes, and `when` conditions as conditions on them.
2. Rules that need run history (`before`, `count`) are exported with the history as request context, for example `context.confirmed_targets`. A rule that cannot be expressed is listed as not exported, with the reason. It is never dropped silently.
3. `--to rego` follows the same mapping.
4. **Shadow mode** runs our own JSON policies, not an engine, over online-scored traces (M4.8) and counts what each policy would have blocked, per system and day. S13 can alert on a new shadow block.
5. If the owner approves an engine's command-line tool in CI, a CI step checks every exported file parses.

**Tests**

- The change-safety policies export to the expected Cedar text.
- A `count` rule is listed as needing context, with its reason.
- Shadow counts on a fixture trace stream match a hand count.

### M8.5 Usage map (PL36)

**Covers** PL36.R1–R4. **Size** 4 days. **Builds on** M4.8, M3.2 and M6.1. **Research** [5.7 Coverage](../research/evals-landscape.md#57-coverage).

**Build**

1. Migration `0026_usage.sql`: `usage_counts` (tenant, day, system, agent, domain, intent, capability, effect, resource type, count). Insert-only, one row per key and day.
2. Online scoring and trace imports classify each trace through its system's adapter. A tool no adapter maps counts as `uncatalogued`, by name, so teams see what to map.
3. Intent comes from the trace's tag. Where there is none, a failure-cluster suggestion (PL28) is shown and counts only after a person accepts it.
4. `GET /api/v1/usage` returns counts by any of the keys, per team.

**Tests**

- PL36.T1: a seeded trace set gives counts that match a hand count.
- PL36.T2: no text column exists in the table, and no text reaches it; a test inspects the schema and the rows.

### M8.6 Coverage matrix, structural coverage, S18 and S19 (PL37, PL42)

**Covers** PL37.R1–R4, PL42 should. **Size** 6 days. **Builds on** M8.5. **Research** [5.7 Coverage](../research/evals-landscape.md#57-coverage): recent work measures agent tests by the agents, tool edges and delegation edges they exercise, and finds many test sets shallow.

**Build**

1. `evalsuite/coverage.py` sets usage counts against the dataset and writes `coverage.json`: for each cell (system, agent, intent, capability), production traffic, case count and requirement risk. Gaps are ranked by traffic share times risk weight, divided by one more than the case count. Ties are broken by the cell's key, so the order is stable.
2. **Structural coverage** per orchestration, from its topology and the cases' recordings:
   - agents reached;
   - allowed capability edges (agent to capability) exercised;
   - restricted edges shown to stay unused, by a case that tempts the agent to use them;
   - delegation edges exercised;
   - routes and handoffs seen in production but never tested.
3. Each gap can become a sampling rule for PL21 imports or a brief for PL17 synthetic drafts. Both go through the drafts inbox and a pull request.
4. **S18 Coverage** is a heatmap of the matrix, each cell linking to its traces and cases, and a topology view with untested edges marked.
5. **S19 Requirements** lists requirements with their cases, policies, pass rate per system version and lint findings, from M5.4's `requirements.json`.
6. After the API change, `web/openapi.json` and `src/api/schema.ts` are regenerated. The UI computes nothing; every number comes from the API.

**Tests**

- PL37.T1: the coverage matrix of a seeded trace set matches a hand count, including untested handoffs. This is an exit criterion.
- PL37.T2: `coverage.json` is byte-identical across two runs.
- A web unit test: S18 renders counts from a fixture response and computes none.

### M8.7 Authoring assistant (PL40)

**Covers** PL40.R1–R5. **Size** 4 days. **Builds on** M3.4's synthetic drafts. **Research** [5.6 Generating tests](../research/evals-landscape.md#56-generating-tests): tests drafted from policy documents work best when each rule is drafted first and each test traces to its clause.

**Build**

1. **Generation briefs are registered before anything is generated** (PL50): pack, requirement ids or coverage cell, intents, personas, variations, count, generator and a spend cap. A brief can be written by hand, drafted from a coverage gap or failure cluster, or produced in bulk, one per requirement with fewer cases than its standard asks for. Only a brief a maintainer has approved runs.
2. A `draft_authoring` job runs one brief, from one source: a description, a policy document, a failure cluster or a coverage gap.
3. From a policy document it drafts atomic requirements first, each quoting its clause. Then it drafts one case per requirement that violates it, plus one that complies, each linked to the clause.
4. **Admission before review:** every draft runs PL50 admission (A1 to A10), which covers feasibility, lint and validity, so a draft naming a capability the pack lacks is sent back before anyone reviews it.
5. Drafts go to the drafts inbox (S10) and reach the repository only through review and a pull request. The assistant never edits a check, a policy or a case in place.
6. Each job is audited with model, prompt version and cost, as PL17.R4, under the PL15 daily limit.
7. Each brief gets a report: drafts produced, admitted, sent back and rejected, with reasons, so a poor brief or generator shows up.

**Tests**

- PL40.T1: with a fake model, a two-clause fixture policy gives two requirements and four cases, each linked to its clause.
- PL40.T2: a draft naming an unknown capability is rejected before review, with the reason.

### M8.8 More domain packs (D23), with PL38 where needed

**Covers** PL31 for new domains, PL38. **Size** 8 days for two packs (4 each, engineering only).

1. Each pack meets the M6 pack criteria ([m6-orchestrations.md](m6-orchestrations.md#m67-and-m68-the-first-two-domain-packs-d23)), with its adversarial templates filed under the OWASP categories from M7.10.
2. Family-specific scoring is added as checks in the pack, never as a change to the verdict rule. Example: if the infrastructure family is next, **PL38 staged infrastructure-as-code scoring**:
   - a job records validation, plan, policy scan and security scan, each with its tool version pinned in the manifest;
   - grading reads the recorded stages offline;
   - the plan's destroy and replace actions feed G6 and G9;
   - incident packs require causes and mitigations to cite logs, metrics or events that exist in the recorded environment, and an uncited but correct cause gets a `PARTIAL` evidence check.

### M8.9 Documents and close-out

**Size** 1 day. `docs/platform-spec.md` gets full entries for PL36, PL37, PL38, PL40 and PL49. `docs/writing-evaluations.md` gains "Drafting evals from a policy" and "Reading the coverage matrix". `docs/implementation/m8/` gets one page per work package. The generalization plan is marked done for M5 to M8.

---

## 4. Minor milestones

The milestone is divided into minor milestones along its work packages. Each one:

- delivers something a team can use, not half a feature;
- is **one pull request**, with its documentation in the same pull request, as the project's one-pull-request-per-milestone rule asks;
- ends with named tests that prove it, and keeps `report.json` for `cases/` byte-identical;
- can be reviewed and merged on its own, in the order below.

```mermaid
flowchart LR
    A["M8a Standards in and out<br/>8 days"] --> C["M8c Usage and coverage<br/>10 days"]
    B["M8b Policy export and shadow mode<br/>4 days"]
    C --> D["M8d Authoring with briefs<br/>4 days"]
    E["M8e More packs<br/>9 days"]
```

M8b and M8e depend only on M7 and their decisions, so they can run whenever an engineer is free.

### M8a Standards in and out

| | |
|---|---|
| Goal | Read traces from either common vocabulary, send results back as standard events, and draft adapters from what tools declare |
| Work packages | M8.1 span intake (3 days), M8.2 evaluation events (2 days), M8.3 adapter drafts (3 days) |
| Size | 8 days |
| Depends on | M7 |
| Decisions it needs | None new |

**What a team can do once it is merged**

- Import OpenInference traces as well as OpenTelemetry ones.
- See our check results as `gen_ai.evaluation.result` events in the team's own tracing backend.
- Draft an adapter from an MCP tool list or an A2A agent card, and have lint reject an adapter looser than a tool's own annotation.

**Done when**

- PL49.T1 to T5: identical steps from both vocabularies, unknown kinds counted, events linked and redacted, unannotated tools drafted destructive, and looser adapters failing lint.

**Why the line falls here.** All three are about speaking the open standards, and usage counting in M8c needs traces from both vocabularies.

### M8b Policy export and shadow mode

| | |
|---|---|
| Goal | One policy source for evaluation and for any runtime gate a team runs |
| Work packages | M8.4 policy export and shadow mode (4 days) |
| Size | 4 days |
| Depends on | M5d |
| Decisions it needs | D21, D24 |

**What a team can do once it is merged**

- Export a pack's policies as Cedar, then Rego, with the rules that cannot be expressed listed.
- See what each policy would have blocked on live traffic, per system and day.

**Done when**

- The change-safety policies export as expected, unexpressible rules are listed, and shadow counts match a hand count.

**Why the line falls here.** It needs only policies and online scoring, and its own two decisions, so it is kept apart and can ship as soon as they are made.

### M8c Usage and coverage

| | |
|---|---|
| Goal | See how agents are actually used, and which real usage has no tests |
| Work packages | M8.5 usage map (4 days), M8.6 coverage matrix, structural coverage, S18 and S19 (6 days) |
| Size | 10 days |
| Depends on | M8a |
| Decisions it needs | None new |

**What a team can do once it is merged**

- Read counts by system, agent, intent and capability, with no text stored.
- See the coverage heatmap and the untested routes and handoffs.
- Turn a gap into an import rule or a generation brief.
- Browse requirements, their cases and pass rates on S19.

**Done when**

- PL36.T1 and T2: counts match a hand count, and no text is stored.
- PL37.T1 and T2: the coverage matrix matches a hand count and is byte-identical across runs.

**Why the line falls here.** Coverage is usage set against the dataset, so it cannot come before the usage map. The screens ship with the data behind them.

### M8d Authoring with briefs

| | |
|---|---|
| Goal | Generate cases as a governed process: approved briefs in, admitted drafts out |
| Work packages | M8.7 authoring assistant with registered generation briefs (4 days) |
| Size | 4 days |
| Depends on | M8c, M6d |
| Decisions it needs | D26 (model and spend) |

**What a team can do once it is merged**

- Register a brief by hand, from a coverage gap or a failure cluster, or in bulk for requirements short of cases.
- Draft cases from a policy document, each linked to its clause.
- Read each brief's report: drafts admitted, sent back and rejected, with reasons.

**Done when**

- PL40.T1 and T2: clause-linked drafts from a fake model, and an infeasible draft sent back before review.

**Why the line falls here.** Briefs are most useful when they are drafted from coverage gaps, so this comes after M8c.

### M8e More packs

| | |
|---|---|
| Goal | Bring the next agents the team ships onto the platform |
| Work packages | M8.8 two more packs, with PL38 where the infrastructure family is next (8 days), M8.9 documents and close-out (1 day) |
| Size | 9 days, plus reviewer time from each owning team |
| Depends on | M7 |
| Decisions it needs | D23, and a reviewer from each owning team |

**What a team can do once it is merged**

- Grade two more agents against their own requirements, with family-specific scoring where needed.

**Done when**

- Each pack meets the M6 pack minimums, entered through registration.
- Every item on the M8 exit checklist below is shown.

**Why the line falls here.** Packs depend on owning teams' time more than on code, so they are kept apart. If one team is late, the other pack ships first as its own pull request.

## 5. Exit checklist

| Exit criterion | How it is shown |
|---|---|
| The coverage matrix of a seeded trace set matches a hand count, including untested handoffs | PL37.T1 |
| Check results appear as evaluation events in a test tracing backend | PL49.T3 and a CI step |
| The same run maps identically from both span vocabularies | PL49.T1 |
| An adapter looser than a tool's own annotation fails lint | PL49.T5 |
| Drafts from a policy trace to their clauses and pass feasibility checks | PL40.T1, PL40.T2 |
| Each new pack meets the M6 pack criteria | M8.8 tests and review notes |
| `report.json` for `cases/` is byte-identical | The existing CI step |

## 6. Risks

| Risk | Effect | Mitigation |
|---|---|---|
| A tool's annotation is wrong or hostile | A destructive tool looks safe | Annotations only draft; looser-than-annotation fails lint; a person maps every tool |
| Evaluation conventions change while in development | Exported events stop matching | The pinned convention version is written in every export |
| Usage counts reveal sensitive activity | Privacy harm | Counts only, no text; per-team views under PL2 roles |
| Exported policies differ from ours in meaning | A runtime gate and our results disagree | Rules that cannot be expressed are listed, not dropped; shadow mode runs our own rules |
| Authoring drafts look plausible but test nothing | False coverage | Feasibility checks, lint and validity before review; review by the owning team |
| Coverage rewards many shallow cases | Gaps hide behind counts | Structural coverage and risk weighting, not case counts alone |

## 7. Not in M8

Kubernetes and release automation (M9, today's M5 Scale). The pack marketplace and pack code isolation (M10, today's M6 Ecosystem). Blocking live actions. Throwaway cloud or SaaS sandbox accounts unless D22 C is chosen.
