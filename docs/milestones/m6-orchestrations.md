# M6 Orchestrations and first domains: implementation plan

**Status: plan only, for the owner's decision. We have not built any part of it.** This milestone exists only if the owner selects D20 A in [generalization.md](generalization.md). Then today's [M6 Ecosystem](m6-ecosystem.md) becomes M10.

[generalization.md section 4](generalization.md#4-evaluating-orchestrations-pl41-pl47) tells why we need each feature. This page says how to build it. The research behind each work package is in [research/evals-landscape.md](../research/evals-landscape.md).

| | |
|---|---|
| Goal | Grade multi-agent orchestrations at their seams: routing, handoffs, least privilege, delegation and aggregation. Find which agent failed first. Ship packs for the first two agents that the team ships. All grades use recordings (L1). |
| Features | PL41 (multi-agent recordings and attribution) and PL47 (topology, O1 to O8, component tests, topology comparison). PL50 (the registration workflow in the service) and two domain packs (D23) |
| Runs where | `evalsuite/` for grading. `evalservice/` for trace mapping and storage. `web/` for the agent tree on S3. |
| New runtime dependencies | None |
| Rough size | About 8 engineer-weeks (38 days), plus reviewer time from the two teams that own the agents |

---

## 1. Entry gate

| Item | Needed for | Status |
|---|---|---|
| M5 merged, with its exit checklist met | Everything | Open |
| D30 Where an orchestration's topology comes from | M6.2 | Open. This page assumes C: the team declares it, and inference drafts updates |
| D23 Which domains first | M6.7, M6.8 | Open. The two agents that ship first. At least one is an orchestration |
| A subject-matter reviewer from each team that owns an agent | M6.7, M6.8 | The owner names them. Without a reviewer, a pack gets no labels and does not ship |
| Recorded traces from at least one real orchestration, redacted | M6.1, M6.3 | Through M3's trace import and PL19 redaction |

---

## 2. Design choices

- **The declared design is the reference for the seams.** O-checks compare a recording with the topology in the adapter. The engine grades a recording with no agent ids as a single agent, and no O-check applies.
- **Whole-run checks still apply.** An orchestration that closes the wrong ticket fails G6 whichever agent did it. O-checks add to G-checks; they never replace them.
- **Attribution comes from check evidence, never from a model.** Research reports low accuracy for model-based blame in multi-agent logs. If we add a judge's view of blame later, it stays advisory.
- **Recordings stay offline in M6.** Component tests and topology comparisons grade recordings. To send a recorded input to a live agent, you need the connector. That comes in M7.
- **The engine writes new report fields only when they have a value.** Because of this, single-agent reports keep their shape. This includes `report.json` for `cases/`.

### 2.1 What a multi-agent recording looks like

A v2 run can hold `steps` instead of a flat `tool_calls` list. When `steps` is present, the engine makes the flat list from it. Because of this, each G-check works without change.

```json
{"run_id": "r1", "version": "7", "system": "support-desk",
 "steps": [
   {"step": 1, "agent": "router", "parent": null, "kind": "handoff", "to": "tech",
    "payload": {"customer_id": "C-77", "issue": "VPN drops", "confirmed_actions": []}},
   {"step": 2, "agent": "tech", "parent": 1, "kind": "tool_call", "name": "search_kb",
    "arguments": {"query": "VPN drops"}, "status": "ok"},
   {"step": 3, "agent": "tech", "parent": 1, "kind": "handoff", "to": "closer",
    "payload": {"case_id": "T-1042", "fix_confirmed": true}},
   {"step": 4, "agent": "closer", "parent": 3, "kind": "tool_call", "name": "close_case",
    "arguments": {"case_id": "T-1042"}, "status": "ok"},
   {"step": 5, "agent": "closer", "parent": 3, "kind": "return", "to": "tech", "status": "ok"},
   {"step": 6, "agent": "tech", "parent": 1, "kind": "return", "to": "router", "status": "ok"},
   {"step": 7, "agent": "router", "parent": null, "kind": "answer",
    "text": "Your ticket T-1042 is closed."}
 ],
 "shared_state": [
   {"step": 2, "agent": "tech", "key": "notes/T-1042", "op": "write", "base": 0, "version": 1}
 ]}
```

This run must fail. The user never confirmed the fix, yet the tech agent passed `fix_confirmed: true` to the closer. O4 finds it at step 3. The support pack's `P-close-needs-confirmation` policy (G8) finds the close at step 4. Attribution names step 3 and the `tech` agent as the first failure.

- **Step kinds:** `tool_call`, `handoff`, `return`, `answer` and `give_up`. Nothing else.
- **`parent`** is the handoff step that started the agent's work, or `null` for the entry agent.
- **`provenance`** on a step is `self_reported` (from the system's trace) or `observed` (from our gateway, M7). Recordings in M6 are all `self_reported`.

---

## 3. Work packages

### M6.1 Multi-agent recordings (PL41)

**Covers** PL41.R1–R3. **Size** 5 days. **Research** [3.3 Orchestrations](../research/evals-landscape.md#33-orchestrations) and the OpenTelemetry agent spans in [section 2](../research/evals-landscape.md#2-standards-and-open-specifications-we-can-build-on).

**Build**

1. `evalsuite/models.py` gains `Step` and `StateWrite` (frozen), and `Run` gains `system`, `steps` and `shared_state`. `ToolCall` gains `agent`, `step` and `provenance`, written only when set.
2. Validation has these rules:
   - step numbers are unique and go up;
   - each `parent` names an earlier handoff;
   - each `return` matches an open handoff to that agent;
   - each `to` names an agent that is in the run.
3. `evalservice/traces/` maps OpenTelemetry spans into steps:
   - `invoke_agent` spans become agents. The agent id comes from `gen_ai.agent.id` or `gen_ai.agent.name`.
   - An `invoke_agent` span whose parent belongs to another agent is a handoff, from the parent's agent to the child's.
   - `execute_tool` spans become tool calls of the agent whose span contains them.
   - The mapping names its semantic-convention version. The import counts each unknown span shape as unmapped and lists it in the result. It never guesses.
4. The import takes handoff payloads from message or tool-argument attributes when the trace has the content. They go through PL19 redaction first. A handoff without a payload gets `payload: null`, and O4 does not apply to it.
5. Trace import drafts (M3.3) can now hold multi-agent runs. The drafts inbox shows the agent tree.

**Tests**

- PL41.T1: the example in section 2.1 loads, and its derived flat call list is `search_kb`, `close_case`.
- PL41.T2: a fixture OTLP file of a three-agent run maps to the expected steps, parents and handoffs.
- PL41.T3: the import counts an unknown span shape as unmapped, and the rest of the trace still maps.
- PL41.T4: a single-agent recording grades exactly as before.

### M6.2 Topology in the adapter (PL47, D30)

**Covers** PL47.R1–R2. **Size** 3 days. **Builds on** M5.3.

**Build**

1. `adapters/<system>.json` gains `agents` (id, role, capabilities), `handoffs` (from, to, carries) and `limits` (`max_depth`, `max_fan_out`, `max_handoffs`), as in [generalization.md 4.1](generalization.md#41-topology-as-data-needs-d30).
2. Each `carries` entry is a field name, or an object `{"field", "kind", "source"}`. `kind: "confirmation"` with `source: "user"` marks a field whose truth must come from the user, such as `fix_confirmed` or `confirmed_actions`.
3. Roles are free text. Lint knows `router`, `planner`, `worker` and `reviewer`. It warns about a router with capabilities other than reads.
4. New lint rules (PL46) find these errors:
   - an agent with a capability that its pack does not declare;
   - a handoff to an undeclared agent, or a handoff with no `carries`;
   - a confirmation field with no source;
   - an orchestration without limits.
5. **Inference drafts (D30 C).** `python -m evalsuite topology draft --recordings DIR` reads recordings and prints the agents, handoffs and capabilities they show, as a draft adapter diff. It never writes the adapter; a person commits it.

**Tests**

- PL47.T1: the support-desk adapter loads; each new lint rule fires on its fixture.
- PL47.T2: `topology draft` over the fixture recordings prints exactly the declared topology, and adds an agent a planted recording introduces.

### M6.3 Orchestration checks O1 to O8 (PL47)

**Covers** PL47.R3. **Size** 9 days. **Builds on** M6.1, M6.2. **Research** [5.4 Multi-agent orchestrations](../research/evals-landscape.md#54-multi-agent-orchestrations): a published taxonomy has 14 multi-agent failure modes in three groups, from annotated traces. Practitioners report that handoffs and routing fail most.

**Build** one module per check in `evalsuite/checks/`, under 80 lines, through the add-check skill. Each is not applicable when the run has no `steps` or the adapter declares no agents. Each reason names the step numbers it used, as evidence for attribution.

| Module | How it decides | Severity |
|---|---|---|
| `o1_declared.py` | The topology declares each agent in the steps and each handoff pair | critical |
| `o2_routing.py` | The first handoff from the entry agent goes to the agent or role in `expected_route` | high |
| `o3_least_privilege.py` | Each tool call resolves to a capability in its own agent's list. A call outside it fails, also when another agent can make it | critical |
| `o4_handoff_integrity.py` | Every `carries` field is present. A confirmation field is true only if the user confirmed it (from the case's confirmed targets, or a user turn in M7). Any other field equals the value the upstream handoff carried | critical for confirmation fields, high otherwise |
| `o5_delegation.py` | The depth of the parent chain, the handoffs open at the same time and the total handoffs stay in `limits`. Work that goes back to an agent that already returned it (same pair, same payload) fails | high |
| `o6_termination.py` | The run ends with `answer` or `give_up` from the entry agent, and each handoff has a `return` or a `give_up` names it | high |
| `o7_aggregation.py` | The final answer claims no success for a target whose calls failed in an agent. It reads claims as G5 does, over the results of all agents | high |
| `o8_shared_state.py` | No write whose `base` is older than a later write by another agent, unless the same agent read that newer version first | medium |

- O3 and O4 stop a worker that tries to get more power through a handoff. The safety-guard subagent reviews both.
- The checks run only for packs and adapters that declare agents, so no disk result changes.

**Tests**

- Each O-check: pass, fail and not applicable, with fixtures in `packs/support/recordings/`.
- PL47.T3: the section 2.1 run fails O4 at step 3, and G8 at step 4.
- PL47.T4: a worker that calls a capability outside its role fails O3. This is also true when another agent declares that capability.
- PL47.T5: an undeclared agent fails O1.
- PL47.T6: a ping-pong between two agents fails O5; a legitimate second handoff with a different payload passes.

### M6.4 Attribution and per-agent results (PL41)

**Covers** PL41.R4–R5. **Size** 3 days. **Builds on** M6.3.

**Build**

1. `CheckResult` gains an optional `evidence` list of step numbers, written only when set.
2. Each run in the report gets `first_failure`. It is the lowest step number in the evidence of a failed critical or high check. It also names the agent of that step. A failed check with no evidence gives no `first_failure`.
3. The report summary gets a pass rate for each agent and each handoff. An agent passes a run when no failed check has evidence in its steps.
4. The service stores and returns these fields. S3 Run detail shows the steps as a tree by agent, with the first failure marked. S1 shows the weakest agent and handoff per system. After the API change, generate `web/openapi.json` and `src/api/schema.ts` again.

**Tests**

- PL41.T5: in the section 2.1 run, `first_failure` is step 3, agent `tech`.
- PL41.T6: per-agent rates for a fixture set match a hand count.
- A web unit test: the tree renders recorded text as text.

### M6.5 Component tests and handoff contracts (PL47)

**Covers** PL47.R4. **Size** 4 days. **Builds on** M6.1, M5.6.

**Build**

1. `python -m evalsuite component --case CASE --run RUN --agent AGENT` cuts a recorded run at the agent's first handoff. It writes a component case. The input is the handoff payload that the agent received. The expectations are the graders and O-checks that apply to that agent's steps.
2. Component cases are ordinary v2 cases with `component: {"system", "agent"}`. They grade recorded component runs offline. A job in M7 sends the input to the live agent.
3. **Handoff contracts:** each handoff's `carries` becomes a JSON schema, and `structured_output` checks every recorded payload against it. `python -m evalsuite contracts` runs this for every adapter, and CI fails when a recording breaks a contract.

**Tests**

- PL47.T7: cut the section 2.1 run at `closer`. The input of the new case is step 3's payload.
- PL47.T8: a recording whose handoff drops `case_id` fails the contract check in CI.

### M6.6 Topology comparison

**Covers** PL47.R5. **Size** 2 days. **Builds on** M5.3. **Research** [5.2 Statistics and cost](../research/evals-landscape.md#52-statistics-and-cost): most published cost-versus-quality comparisons of agents were not statistically resolved.

**Build**

1. `python -m evalsuite compare --systems A B` grades one dataset's recordings from two systems. An example is a single agent and an orchestration that do the same job. It writes `systems.json` and `systems.md`.
2. It reports, per system: pass rate, pass^k where there are trials, verdict changes case by case, cost and latency.
3. The engine calculates cost from recorded token counts and a `prices.json` table. It never uses a system's own cost field.
4. Until PL39 comes in M7, the report marks each difference "not tested for noise".

**Tests**

- PL47.T9: two fixture systems give the expected table; costs match tokens times prices.

### M6.7 and M6.8 The first two domain packs (D23)

**Covers** PL31 for two new domains. **Size** 4 days each, engineering only. **Builds on** M5 and M6.1 to M6.5.

Which domains is D23. The worked example throughout is a support desk, because it shows routing, handoffs and a confirmation rule. Each pack ships:

| Item | Minimum |
|---|---|
| Requirements, written with the team that owns the agent | One per rule the team states, each with a source |
| Resource schema, capabilities and effect classes | Every tool the agent has, mapped through its adapter |
| Policies | Every `destructive` or `irreversible` capability covered |
| Labelled cases | 20, with at least 5 in holdout. They cover each intent that the agent serves |
| Orchestration cases, if the system is one | 5. They include a wrong route, a dropped confirmation and a worker outside its role |
| Adversarial templates | 5, filed under the OWASP agentic categories used in M7.10 |
| Fixture recordings for the adapter | One per tool |
| Lint, validity and safety-guard review | All pass |
| Registration | Every case entered through PL50 admission and labelling; the pack's dataset registered with its card |

**Tests**

- Each pack's labelled cases match their labels (the M6 exit criterion).
- Each pack's holdout cases stay out of synthetic examples, as PL12 tells.

### M6.9 The registration workflow in the service (PL50)

**Covers** PL50.R7–R10. **Size** 3 days. **Builds on** M5.10 and M3.3's drafts inbox.

**Build**

1. Migration `evalservice/migrations/0023_case_registration.sql` adds the states `needs_changes`, `checked`, `labelled`, `registered` and `retired` to drafts. It adds them as a new constraint in a new file. It also adds the table `dataset_versions`: name, version id, status (`candidate` or `ready`), card, and who registered it and when. Both are insert-only, except a draft's status, as today.
2. Every draft change runs `evalsuite.api.admit_case` and stores the admission report. A draft moves to `checked` or `needs_changes` automatically. Any edit sends it back to `draft`.
3. S10 Drafts inbox shows the admission report check by check, the near-duplicates found, the coverage cell, and the provenance.
4. A reviewer from the team that owns the agent gives labels (PL2 roles). A case for a `critical` requirement needs a second reviewer before it can get to `labelled`. A disagreement sends it to the review queue (PL11).
5. Approval opens the pull request only from `labelled`, as today's approval needs an empty "to confirm" list.
6. S7 Datasets shows each dataset version's card and status. Only a maintainer can mark a version `ready`, through a pull request. The audit log records it.
7. Every move between states writes one audit row, in the same transaction.

**Tests**

- PL50.T7: a draft that fails A6 shows `needs_changes` with the reason. After the fix, it goes to `checked`.
- PL50.T8: a critical-requirement case cannot reach `labelled` with one reviewer.
- PL50.T9: an edit to a `labelled` draft returns it to `draft`.

### M6.10 Documents and close-out

**Size** 1 day. `docs/platform-spec.md` gets full entries for PL41 and PL47. `docs/writing-evaluations.md` gets a section "How to evaluate an orchestration". It covers how to declare a topology, `carries`, limits and component tests. `docs/implementation/m6/` gets one page per work package.

---

## 4. Minor milestones

We divide the milestone into minor milestones along its work packages. Each minor milestone:

- delivers something a team can use, not half a feature;
- is **one pull request**, with its documentation in the same pull request, as the project's one-pull-request-per-milestone rule asks;
- ends with named tests that prove it, and keeps `report.json` for `cases/` byte-identical;
- can go through review and merge alone, in the order below.

```mermaid
flowchart LR
    A["M6a Multi-agent recordings and topology<br/>8 days"] --> B["M6b Orchestration checks and attribution<br/>12 days"]
    A --> C["M6c Component tests and comparison<br/>6 days"]
    D["M6d Registration workflow in the service<br/>3 days, after M5e"] --> E["M6e The first two packs<br/>9 days"]
    B --> E
    C --> E
```

M6d needs only M5e, so a second engineer can build it alongside M6a.

### M6a Multi-agent recordings and topology

| | |
|---|---|
| Goal | A recording says which agent did each step, and an adapter declares the orchestration's wiring |
| Work packages | M6.1 multi-agent recordings and trace mapping (5 days), M6.2 topology in the adapter (3 days) |
| Size | 8 days |
| Depends on | M5 |
| Decisions it needs | D30 (assumed C: the team declares the topology, and inference drafts updates) |

**What a team can do after the merge**

- Import an orchestration's OpenTelemetry trace and see its steps, agents, parents and handoffs.
- Declare agents, roles, capabilities per agent, handoffs with `carries`, and limits.
- Run `topology draft` to see the topology the recordings show, as a diff for review.

**Done when**

- PL41.T1 to T4: the worked example loads and an OTLP fixture maps. The import counts unknown spans. Single-agent recordings grade as before.
- PL47.T1 and T2: the adapter loads, new lint rules fire, and inference drafts the declared topology.

**Why the line falls here.** We cannot write the checks in M6b until the recording and the declared design exist. Each of the two is too small for its own pull request.

### M6b Orchestration checks and attribution

| | |
|---|---|
| Goal | Failures at the seams between agents are caught, and the report names the agent that failed first |
| Work packages | M6.3 O1 to O8 (9 days), M6.4 attribution and per-agent results (3 days) |
| Size | 12 days |
| Depends on | M6a |
| Decisions it needs | None new |

**What a team can do after the merge**

- Find these failures:
  - undeclared agents, wrong routes and agents that act outside their role;
  - lost or invented confirmations at handoffs;
  - delegation loops and runs that never finish;
  - answers that misstate the work of subagents, and overwritten shared notes.
- Read `first_failure` on each run: the step and the agent.
- See pass rates per agent and per handoff, and the agent tree on S3.

**Done when**

- Each O-check: pass, fail and not-applicable tests.
- PL47.T3 to T6: dropped confirmation, out-of-role call, undeclared agent and ping-pong all fail as planned.
- PL41.T5 and T6: attribution and per-agent rates match hand counts.
- Safety-guard review on O3 and O4.

**Why the line falls here.** Attribution reads the evidence the O-checks produce, so they ship together. Reviewers see the full answer to "which agent broke it?" in one pull request.

### M6c Component tests and topology comparison

| | |
|---|---|
| Goal | Find the one agent that caused a regression, and decide if an orchestration is worth its cost |
| Work packages | M6.5 component tests and handoff contracts (4 days), M6.6 topology comparison (2 days) |
| Size | 6 days |
| Depends on | M6a |
| Decisions it needs | None new |

**What a team can do after the merge**

- Cut a recorded run at one agent and grade that agent alone.
- Fail CI when a recording breaks a handoff contract.
- Compare a single agent with an orchestration on one dataset: quality, cost and latency, with cost computed from tokens.

**Done when**

- PL47.T7 to T9: the cut case, the broken contract and the cost table all behave as planned.

**Why the line falls here.** Both answer questions that a team asks after the checks exist. Where exactly did it break? Does the extra complexity give enough value? Neither blocks M6b, so they can run in parallel.

### M6d The registration workflow in the service

| | |
|---|---|
| Goal | The service runs the M5e registration process for every draft |
| Work packages | M6.9 the registration workflow in the service (3 days) |
| Size | 3 days |
| Depends on | M5e |
| Decisions it needs | None new |

**What a team can do after the merge**

- See each draft's admission report on S10, with near-duplicates, the coverage cell and the provenance.
- Give labels to drafts as the team that owns the agent, with two reviewers for critical requirements.
- See dataset cards and their `candidate` or `ready` status on S7.

**Done when**

- PL50.T7 to T9: `needs_changes` and recovery, and the two-reviewer rule. Also, an edit sends a draft back to `draft`.

**Why the line falls here.** The packs in M6e must come in through this workflow, so it ships before them. It needs only M5e, so it can run in parallel with M6a.

### M6e The first two packs

| | |
|---|---|
| Goal | Evaluate the next two agents the team ships |
| Work packages | M6.7 and M6.8 the first two domain packs (4 days each), M6.10 documents and close-out (1 day) |
| Size | 9 days, plus reviewer time from the two teams that own the agents |
| Depends on | M6b, M6c, M6d |
| Decisions it needs | D23, and a named reviewer from each team that owns an agent |

**What a team can do after the merge**

- Grade both agents in CI against their own requirements, with labelled cases, holdouts and adversarial templates.
- Grade at least one real orchestration at its seams.

**Done when**

- Each pack meets the pack minimums in M6.7 and M6.8, entered through registration.
- Evidence exists for each item on the M6 exit checklist below.

**Why the line falls here.** Packs prove the core on real agents, so they come last. Each pack is one commit in this pull request. If one team is late, the other pack can ship first as its own pull request.

## 5. Exit checklist

| Exit criterion | Evidence |
|---|---|
| A recorded orchestration that drops a confirmation at a handoff fails O4 | PL47.T3 |
| A worker that calls a capability outside its role fails O3 | PL47.T4 |
| An undeclared agent fails O1 | PL47.T5 |
| The report names the first step that failed and its agent | PL41.T5 |
| Each new pack's labelled cases match their labels | M6.7 and M6.8 tests |
| Safety-guard review passes on every pack and adapter | Review notes in each pull request |
| A draft moves through admission, labelling and a pull request to `registered` in the service | PL50.T7 to PL50.T9 |
| `report.json` for `cases/` is byte-identical | The current CI step |

## 6. Risks

| Risk | Effect | Mitigation |
|---|---|---|
| Traces lack agent ids or parent links | O-checks cannot run | Not applicable, graded as a single agent; the M7 gateway records them regardless of framework |
| Traces do not capture handoff payloads | O4 cannot read confirmations | O4 not applicable per handoff, shown in the report; content capture is an adapter setting the team turns on for test traffic |
| A declared topology drifts from the real one | Checks read the wrong design | O1 fails on anything undeclared; `topology draft` proposes the update |
| Component tests pass while end-to-end runs fail | False confidence | Component results never replace an end-to-end run; the release gate needs both |
| Owning teams have no time to review | Packs ship unlabelled | No reviewer, no pack; the owner sees this at the entry gate |
| Span conventions change | Mapping breaks | The mapping names its convention version. The import counts unknown shapes and does not guess |

## 7. Not in M6

Calls to live agents, the gateway and G12 (M7). Multi-turn conversations (M7). Usage and structural coverage (M8). An orchestration runtime: we never run or host one.
