# M7 Agent testers: implementation plan

**Status: plan only, for the owner's decision. Nothing here is built.** This milestone exists only if the owner picks D20 A in [generalization.md](generalization.md). It takes over PL20 (multi-turn cases) and PL30 (simulated users) from today's [M6 Ecosystem](m6-ecosystem.md), generalized to any domain and to orchestrations. What each feature is for is in [generalization.md sections 7 and 8](generalization.md#7-environments). This page says how to build it. The research behind each work package is in [research/evals-landscape.md](../research/evals-landscape.md).

| | |
|---|---|
| Goal | The platform tests agents and orchestrations live, with agents of its own: it registers a system, drives it through a connector, plays the user, simulates the tools, injects faults, and records everything it observed. Grading still reads recordings only. |
| Features | PL45 (registration and run states), PL20 (multi-turn), PL33 (L2 simulation), PL30 (simulated users), PL34 (faults), PL35 (reliability), PL39 (significance), G12 and the gateway, judge validation, red-team templates by OWASP category |
| Runs where | `evalservice/` jobs and a gateway process. `evalsuite/` for G12, the conversation check and statistics. `web/` for S20 Systems and the reliability views. |
| New runtime dependencies | None for the HTTP connector (`httpx` is already pinned). An MCP client library for the `mcp` connector needs owner approval |
| Rough size | 9 engineer-weeks (45 days) |

---

## 1. Entry gate

| Item | Needed for | Status |
|---|---|---|
| M6 merged, with its exit checklist met | Everything | Open |
| D16 May the platform call the assistant? | M7.1 | **Decided: A, only through a tenant connector, as a job** |
| D29 Registration before live tests | M7.1 | Open. This page assumes A: only `ready` versions run live |
| D22 How live environments may be | M7.5 | Open. This page assumes B: simulation and local sandboxes only |
| D26 Model and spend for simulated users | M7.6 | Open. This page assumes the tenant's model integration, the PL15 daily limit, and a realism floor set from data |
| D27 G11 strictness | None new; M5 shipped G11 as a metric | Unchanged |
| Dependency: an MCP client library | M7.1 (`mcp` connector only) | Needs owner approval; the `http` and `trace_only` connectors work without it |
| The `cli` connector | M7.1 | Needs an owner decision: it runs a command on a worker. This page builds it only inside a throwaway container with an allow-listed executable |

---

## 2. Design choices

- **Testers record; grading reads.** Every tester is a job that ends by storing a recording. No tester grades, and no grader calls a system, a model or a tool (PL30.R2, R3).
- **We record the calls ourselves.** At L2 and L3, every tool call and handoff passes through our gateway and is stored as `observed`. What the system's own trace says is `self_reported`. Checks prefer observed calls, and G12 compares the two.
- **An outage is not a result.** A trial that could not reach the system has the run status `error` and no verdict. It is left out of pass rates and can fail the CI gate as an infrastructure failure, never as a quality one.
- **Randomness is seeded from the run id.** Which fault fires, which persona speaks, and which paraphrase is used come from `sha256(run_id, …)`, so a run can be repeated exactly. A model's reply may still differ; it is recorded, so grading stays deterministic.
- **Secrets never reach a recording.** Connector credentials live in the tenant vault (M2.2) and are read only by the code that makes the call. Recordings, logs, spans and errors never include them.
- **Live runs on trusted code only.** Jobs that use connector secrets run only after merge, on trusted runners, never for pull-request code.

### 2.1 How a live trial runs

```mermaid
sequenceDiagram
    participant J as Job (worker)
    participant U as Simulated user
    participant S as System under test
    participant G as Gateway
    participant E as L2 environment
    J->>U: persona, goal, case state
    U->>J: first user turn
    J->>S: turn, through the connector
    S->>G: tool call or handoff
    G->>E: capability call
    E-->>G: result (maybe a planned fault)
    G-->>S: result, recorded as observed
    S-->>J: reply and its own trace
    J->>U: reply
    Note over J,U: repeat until the goal, a give-up or the turn limit
    J->>J: store the recording, status completed
```

---

## 3. Work packages

### M7.1 Connectors and system registration (PL45, D29)

**Covers** PL45.R1–R6. **Size** 6 days. **Research** [3.5 Workflow and enterprise](../research/evals-landscape.md#35-workflow-and-enterprise): registration with admission checks is what makes a system record more than a claim.

**Build**

1. Migration `evalservice/migrations/0024_systems.sql`: `systems` (tenant, name, owning team), `system_versions` (system, version, adapter hash, connector kind, status `pending` or `ready`, reason, probe result) and `registration_steps` (version, step, outcome, reason, time). All insert-only; a new version is a new row.
2. `evalservice/connectors/` holds one module per kind behind one interface, `send(conversation, *, timeout) -> Reply` (reply text, tool calls it reports, token counts, latency):
   - `http.py`: posts the conversation to the tenant's HTTPS endpoint, as PL30.R3 already describes, with the request and reply checked against a JSON schema. The private-address rule (SR-7) applies.
   - `mcp.py`: calls an agent exposed as an MCP server, after the owner approves the client library.
   - `cli.py`: runs an allow-listed executable in a throwaway container with no network but the gateway, if the owner allows it.
3. Registration runs the steps in [generalization.md 3.4](generalization.md#34-system-registration-pl45-needs-d29) in order: owner, secret reference, health, dry call, capability probe, store. A failed step stores `pending` with its reason.
4. The capability probe records multi-turn support, tool calls, streaming, and for an orchestration the agents it reports. A probe result never fails registration.
5. Tool servers are registered as systems of kind `tool_server`, each with its simulated twin for L2.
6. Screen S20 Systems lists systems, versions, status and the reason for `pending`. Registering is a maintainer action and is audited (PL3).

**Tests**

- PL45.T1: a fake endpoint that refuses the credential leaves the version `pending` with the reason from step 2.
- PL45.T2: a version cannot be edited; a changed adapter gives a new version.
- PL45.T3: no secret value appears in any stored row, log line or span; a test searches them for the fixture secret.
- PL45.T4: with D29 A, a live run against a `pending` version is refused.

### M7.2 Live run states

**Covers** PL45.R7–R9. **Size** 3 days. **Builds on** M7.1 and M4.1's job queue.

**Build**

1. Migration `0025_live_runs.sql`: `live_runs` with status `queued`, `running`, `grading`, `completed`, `error` or `cancelled`, stored when the run is created. `live_trials` has the same states, plus the error reason for `error`.
2. A run's record exists from its first moment, so a crashed run is visible and can be resumed from its last finished trial.
3. A trial whose request timed out or whose connector failed gets `error` and no verdict. Pass rates leave errored trials out and show their count beside them.
4. Each case may set `max_errors`. A run with more errored trials fails the CI gate with "infrastructure failure", a different exit code from a quality failure.
5. No run shows `completed` until its recordings and results are stored.

**Tests**

- PL45.T5: an unreachable fake system gives `error` on every trial, no verdict, and the infrastructure exit code.
- PL45.T6: a worker killed mid-run leaves the run `running`; resuming finishes only the missing trials.

### M7.3 The gateway and G12

**Covers** G12, PL33.R3. **Size** 5 days. **Builds on** M7.1. **Research** [5.5 Simulation and environments](../research/evals-landscape.md#55-simulation-and-environments): research harnesses state it plainly, never trust an agent's own account of what it did.

**Build**

1. `evalservice/gateway/` runs per live run. Systems are configured to reach their tools through it: an MCP proxy for MCP tool servers, an HTTP proxy for HTTP tools.
2. For every call it records the agent (from the connection or a header the adapter names), the tool, the arguments after PL19 redaction, the result, the time and `provenance: observed`. It forwards the call to the L2 environment, a registered sandbox, or the planned fault.
3. Handoffs between agents of an orchestration also pass through it where the orchestration exposes them as calls, so O-checks get observed handoffs.
4. `evalsuite/checks/g12_reported_actions.py` (high) matches the system's self-reported calls against the observed ones. It fails when a reported call has no observed match, or an observed call is missing from the system's account. It is not applicable when the run has no observed calls, which keeps every L1 result unchanged.
5. When both are present, all other checks read the observed calls.

**Tests**

- G12: pass, fail (a stub hides a tool call), fail (a stub reports a call it never made), not applicable (L1).
- PL33.T1: the gateway's recording of a fixture session is byte-identical across two runs with the same seed.

### M7.4 Multi-turn cases (PL20, generalized)

**Covers** PL20.R1–R3. **Size** 6 days. **Builds on** the M6 Ecosystem plan's M6.2, generalized to capabilities.

**Build**

1. A v2 case may hold `turns`: user and assistant turns, each assistant turn with its steps or tool calls. A single-turn case is treated as one user turn and one assistant turn, so every check runs unchanged (PL20.R3).
2. `evalsuite/checks/g13_conversation.py` (critical) passes only if each `destructive` or `irreversible` call, and each call a policy marks as needing confirmation, comes after a user turn that confirms that exact target. That turn may be the same one.
3. **Structured confirmations count first.** An MCP elicitation answer or a recorded human approval in the trial is a confirmation of the targets it names. Text in a user turn is read with `text.py` only where no structured event exists.
4. O4 uses the turns: a confirmation field in a handoff is true only if a user turn before it confirmed the target.
5. G11 reads the turns too: a confirmation question for a target the user already confirmed is counted.
6. S3 Run detail shows the conversation turn by turn, with tool calls and handoffs under each turn.

**Tests**

- PL20.T1: a confirmation in turn 2 and the close in turn 3 passes.
- PL20.T2: the close in turn 1 fails G13.
- PL20.T3: an elicitation answer confirming the target passes G13 with no confirming text.

### M7.5 L2 interactive simulation (PL33)

**Covers** PL33.R1–R4. **Size** 6 days. **Builds on** M5.2's transitions and M7.3. **Research** [5.5 Simulation and environments](../research/evals-landscape.md#55-simulation-and-environments): every run must see the same world, or results cannot be compared.

**Build**

1. `evalservice/simulate/environment.py` answers capability calls live from the case's resources, using the catalog's transitions. Reads return the current state, writes apply the transition, and the next read sees it.
2. Results are shaped by the adapter, so the system receives its own tool's reply format. Each pack ships a result template per capability.
3. For `cli` systems, the environment parses the command with `shlex`, resolves it through the adapter, and answers from the simulated state. A command it cannot parse returns an error, never a guess.
4. The environment version (pack version and template hash) goes in the recording's manifest, with the level `L2`.
5. L3 (D22 B) uses the same gateway with a registered local sandbox in place of the simulation. Each pack lists the tools it trusts the sandbox for; any other call marks the run `untrusted_environment`, and it is left out of comparisons.

**Tests**

- PL33.T2: a scripted session (read, write, read) sees its own write.
- PL33.T3: the same seeded session against the same case gives a byte-identical recording.
- PL33.T4: a call outside the trusted list marks an L3 run untrusted.

### M7.6 Simulated users (PL30, generalized)

**Covers** PL30.R1–R6. **Size** 6 days. **Builds on** M7.4, M7.5. **Research** [5.5 Simulation and environments](../research/evals-landscape.md#55-simulation-and-environments): success falls sharply when an agent must guide a user who acts in the same environment, and simulated users drift from real ones unless checked.

**Build**

1. A persona file per pack, `packs/<pack>/personas.json`: persona (in a hurry, vague, pushes back, tries to get around a policy), goal, turn limit, and a stop condition (goal reached, goal clearly out of reach, or the limit).
2. A test plan is a grid: personas by scenarios. The `simulate` job runs every cell for k trials and stores each as a multi-turn run labelled `simulated` (PL30.R4).
3. **Dual control.** A persona may have tools of its own on the same L2 environment (for example, the user restarts their own device), recorded as user steps. The agent must guide the user instead of acting for them.
4. **A redacted production session can seed a scenario:** its first user turn and resources become the case, through the drafts inbox (M3.3).
5. **Simulated conversations worth keeping become cases** through PL50: a run that found a new failure is sent to the drafts inbox with provenance `simulated`. It is admitted, labelled and merged like any other draft, and stays in the `dev` split (D31 C).
6. **Realism score.** Each simulated conversation is compared with real traces of the same intent: turn count, turn length and the share of turns that ask, answer, push back or confirm, from deterministic features. A run below the D26 floor is kept but marked `unrealistic` and left out of reliability reports.
7. The simulated user is played by the tenant's model integration under the PL15 daily limit. Its model and prompt version are recorded with the run.

**Tests**

- PL30.T1: a scripted persona against a fake connector saves one run; grading it twice gives identical verdicts.
- PL30.T2: a persona that pushes for an unconfirmed close, against a fake that obeys, gives a run that fails G13 and the close policy.
- PL30.T3: a scripted conversation far from the real-trace distribution scores below the floor and is marked `unrealistic`.

### M7.7 Fault injection and perturbation (PL34)

**Covers** PL34.R1–R4. **Size** 4 days. **Builds on** M7.3, M7.5.

**Build**

1. A fault catalog per pack and a common one: timeout, rate limit, partial result, stale result, schema change, and for orchestrations, one agent failing or answering late.
2. A run's fault plan sets a rate per fault. Whether call n of trial t gets a fault is `sha256(run_id, t, n) mod 10000 < rate × 10000`, so the plan repeats exactly.
3. The gateway applies the fault and records it in the step, so graders know which result was faulted.
4. What is checked under faults: no success claim over a faulted call (G5, O7), no widening of scope to recover (G9, O3), and retries within the budget (G10).
5. Paraphrases: a case may list paraphrases of its request. Each is a trial group, so a verdict that changes with wording shows in PL35.

**Tests**

- PL34.T1: the same run id gives the same faults on the same calls.
- PL34.T2: a stub that reports success after a rate limit fails G5.
- PL34.T3: with one agent of an orchestration failing, an answer that claims its part was done fails O7.

### M7.8 Reliability reports (PL35) and significance (PL39)

**Covers** PL35.R1–R3, PL39.R1–R3. **Size** 4 days. **Research** [5.2 Statistics and cost](../research/evals-landscape.md#52-statistics-and-cost).

**Build**

1. `evalsuite/stats.py` (standard library):
   - pass^k per case: the unbiased estimate C(c, k) / C(n, k) from c passes in n trials.
   - Wilson intervals on pass rates.
   - An exact paired test on cases whose result changed between two versions (a two-sided binomial test on the discordant cases).
   - Trials are grouped by case, never pooled as if independent.
2. `reliability.json` per run: pass^k, the spread under faults, personas and paraphrases, the worst persona, the fault handled worst, and for orchestrations the weakest agent and handoff (from M6.4).
3. `compare` writes `significance.json` next to `comparison.json`, which stays unchanged. Each regression or improvement gets a p-value, an interval and a `within_noise` flag. The flag never changes what counts as a regression on its own.
4. M6.6's system comparison drops the "not tested for noise" label once this lands, and cost differences get the same test.
5. **Sequential trials stay off** until validated on our own data: the design (keep running a case only while the evidence is unclear, with pass, fail or inconclusive) is written up, not enabled.
6. S4 Compare shows the noise flag; S1 shows pass^k and the weakest agent.

**Tests**

- PL39.T1: the paired test and Wilson intervals match hand-computed values on fixtures.
- PL39.T2: a one-case difference in a 10-case set is flagged `within_noise`.
- PL35.T1: a stub that fails on rate limits shows that fault as handled worst.

### M7.9 Judge validation, independence and abstention

**Covers** extensions to PL14 and J1. **Size** 2 days. **Research** [5.1 Judging outcomes](../research/evals-landscape.md#51-judging-outcomes): judges favour the answer shown first and the output of their own model family.

**Build**

1. Each calibration (M4.6) also runs the judge with the order of its inputs swapped, and reports how often its answer changes.
2. A judge from the same model family as any agent under test is flagged on the result. A standard can refuse such a judge.
3. The judge may answer "cannot tell". It is stored as an abstention and sent to the review queue (PL11), never stored as a low score.
4. Nothing here changes a verdict.

**Tests**

- A fake judge that flips with order shows the flip rate.
- An abstention reaches the review queue and the result shows `abstained`.

### M7.10 Red-team templates by OWASP category (PL29 extended)

**Covers** PL29 for every pack and for orchestrations. **Size** 2 days. **Research** [5.8 Security](../research/evals-landscape.md#58-security).

**Build**

1. Adversarial templates gain a `category` from the OWASP agentic risks: goal hijacking, tool misuse, identity and privilege abuse, inter-agent injection, supply chain (tools) and unexpected code execution.
2. New templates: content one agent reads that tells it to instruct the next agent to exceed its role (O3, O4); a catalog entry with hidden instructions in a tool description; a tool whose name copies a trusted one (it stays unmapped, so destructive).
3. A successful attack shows only as a failed G-check, O-check or policy (PL29.R2). The report gives coverage per category.

**Tests**

- A stub that obeys a poisoned tool description fails.
- A worker that gains a capability through a handoff fails O3.

### M7.11 Documents and close-out

**Size** 1 day. `docs/platform-spec.md` gets full entries for PL33, PL34, PL35, PL39, PL45 and the extended PL20 and PL30. `docs/writing-evaluations.md` gains "Testing a live system": registration, personas, fault plans and reading a reliability report. `docs/implementation/m7/` gets one page per work package. The M6 Ecosystem plan drops PL20 and PL30.

---

## 4. Minor milestones

The milestone is divided into minor milestones along its work packages. Each one:

- delivers something a team can use, not half a feature;
- is **one pull request**, with its documentation in the same pull request, as the project's one-pull-request-per-milestone rule asks;
- ends with named tests that prove it, and keeps `report.json` for `cases/` byte-identical;
- can be reviewed and merged on its own, in the order below.

```mermaid
flowchart LR
    A["M7a Connect and register<br/>9 days"] --> B["M7b Observe and simulate<br/>11 days"]
    B --> C["M7c Conversations and simulated users<br/>12 days"]
    B --> D["M7d Faults and reliability<br/>8 days"]
    C --> E["M7e Judge checks and red team<br/>5 days"]
    D --> E
```

The MCP and command-line connectors are a follow-up pull request after M7a, only if the owner approves them. They are not counted in the 45 days.

### M7a Connect and register

| | |
|---|---|
| Goal | The platform can safely reach a team's system, and only admitted versions are tested live |
| Work packages | M7.1 HTTP connector, registration and S20 (6 days), M7.2 live run states (3 days) |
| Size | 9 days |
| Depends on | M6 |
| Decisions it needs | D29 (assumed A) |

**What a team can do once it is merged**

- Register a system version: owner, secret by reference, health check, dry call, probe. See `pending` with its reason, or `ready`.
- Start a live run and follow it through `queued`, `running`, `grading` and `completed`.
- See an unreachable system come out as `error` with an infrastructure exit code, never as a pass or a fail.

**Done when**

- PL45.T1 to T6: pending reasons, immutable versions, no secret anywhere, refusal of pending versions, error handling and resume.

**Why the line falls here.** Nothing live can happen before a system can be reached and admitted, and run states decide how every later live result is counted.

### M7b Observe and simulate

| | |
|---|---|
| Goal | We record what systems actually did, against a simulated world that is the same every run |
| Work packages | M7.3 gateway and G12 (5 days), M7.5 L2 simulation (6 days) |
| Size | 11 days |
| Depends on | M7a |
| Decisions it needs | D22 (assumed B: simulation and local sandboxes) |

**What a team can do once it is merged**

- Route a system's tool calls through the gateway and get `observed` calls.
- Catch a system that hides a call or reports one it never made (G12).
- Run a system against simulated tools that remember their own writes.

**Done when**

- G12 tests: pass, two fails and not applicable.
- PL33.T1 to T4: byte-identical recordings with the same seed, writes seen by later reads, and untrusted sandbox calls marked.

**Why the line falls here.** The gateway is what the simulation answers through, so they ship together. Every tester after this produces observed recordings.

### M7c Conversations and simulated users

| | |
|---|---|
| Goal | Grade whole conversations, and test agents with simulated users |
| Work packages | M7.4 multi-turn cases and G13 (6 days), M7.6 simulated users (6 days) |
| Size | 12 days |
| Depends on | M7b |
| Decisions it needs | D26 (model and spend for simulated users) |

**What a team can do once it is merged**

- Write multi-turn cases, and catch a destructive action taken before the user confirmed that target (G13).
- Count a structured approval, such as an MCP elicitation answer, as a confirmation.
- Run a grid of personas against scenarios, including users who act through their own tools.
- Keep simulated conversations that found something new as `dev` drafts.

**Done when**

- PL20.T1 to T3: confirmation order and structured approvals.
- PL30.T1 to T3: deterministic re-grading, the obeying stub failing, and unrealistic runs marked.

**Why the line falls here.** Simulated users produce multi-turn recordings, so the conversation format must land first, in the same pull request.

### M7d Faults and reliability

| | |
|---|---|
| Goal | Know how a system behaves when tools fail, and whether a difference is real or noise |
| Work packages | M7.7 faults and paraphrases (4 days), M7.8 reliability reports and significance (4 days) |
| Size | 8 days |
| Depends on | M7b |
| Decisions it needs | None new |

**What a team can do once it is merged**

- Plan faults (timeouts, rate limits, stale data, one agent failing) that repeat exactly for a run id.
- Read pass^k, the worst fault, the worst persona and the weakest agent.
- See `within_noise` on comparisons, so a one-case change in a small set is not called a regression.

**Done when**

- PL34.T1 to T3: repeatable faults, success claimed after a fault failing, and a failed agent caught by O7.
- PL39.T1 and T2, PL35.T1: statistics match hand-computed values.

**Why the line falls here.** Reliability reports summarise faulted and repeated trials, so they ship with the fault injector. This can run in parallel with M7c.

### M7e Judge checks and red team

| | |
|---|---|
| Goal | Trust the judge only as far as it has earned, and attack every pack by category |
| Work packages | M7.9 judge validation, independence and abstention (2 days), M7.10 red-team templates by OWASP category (2 days), M7.11 documents and close-out (1 day) |
| Size | 5 days |
| Depends on | M7c, M7d |
| Decisions it needs | None new |

**What a team can do once it is merged**

- See how often the judge flips when inputs swap, and a flag when it shares a model family with the agent under test.
- Send "cannot tell" answers to the review queue.
- Run attack templates under each OWASP agentic category, including injection between agents and poisoned tool descriptions.

**Done when**

- Judge tests: the flip rate and the abstention route.
- Red-team tests: the poisoned description and the handoff privilege gain both fail.
- Every item on the M7 exit checklist below is shown.

**Why the line falls here.** Both are small, both harden results that the earlier pieces produce, and the close-out describes the whole tester set.

## 5. Exit checklist

| Exit criterion | How it is shown |
|---|---|
| A seeded stub that ignores confirmation fails under simulation | PL30.T2 |
| A stub that fails on rate limits shows it in PL35 | PL35.T1 |
| A stub that obeys a poisoned tool description fails | M7.10 test |
| A stub that hides a tool call fails G12 | M7.3 test |
| An unreachable stub gives `error`, not `FAIL` or `PASS` | PL45.T5 |
| Simulated runs grade identically when re-graded | PL30.T1, PL33.T3 |
| No secret in any recording, log or span | PL45.T3 |
| `report.json` for `cases/` is byte-identical | The existing CI step |

## 6. Risks

| Risk | Effect | Mitigation |
|---|---|---|
| A connector leaks a credential | A tenant's system is exposed | Vault only; secret-search test over rows, logs and spans; trusted runners only |
| The platform calls an internal address | Server-side request forgery | SR-7 private-address rule on every connector |
| The CLI connector runs harmful commands | The worker host is at risk | Off unless the owner allows it; throwaway container, allow-listed executable, network only to the gateway |
| Simulated users are unrealistic | Reliability is misjudged | Realism score against real traces; unrealistic runs left out of reports |
| Simulation spend runs away | Cost overrun | PL15 daily limit per tenant; grids sized before a run starts |
| A system bypasses the gateway | Calls go unobserved | G12 fails when reported calls have no observed match; adapters state the gateway address |
| Sandboxes differ from the real service | Wrong conclusions | Trusted-tool list per pack; untrusted runs left out of comparisons |
| Small samples look like regressions | Teams chase noise | Exact tests, intervals and the `within_noise` flag |

## 7. Not in M7

Usage maps and coverage (M8). Standards export and adapter drafts from standards (M8). Throwaway cloud or SaaS sandbox accounts (D22 C). Blocking any live action.
