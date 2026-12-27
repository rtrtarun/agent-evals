# M7 Agent testers: implementation plan

**Status: plan only, for the owner's decision. We have not built any part of it.** This milestone exists only if the owner selects D20 A in [generalization.md](generalization.md). It takes PL20 (multi-turn cases) and PL30 (simulated users) from today's [M6 Ecosystem](m6-ecosystem.md). It makes them general for all domains and for orchestrations.

[generalization.md sections 7 and 8](generalization.md#7-environments) tell why we need each feature. This page says how to build it. The research behind each work package is in [research/evals-landscape.md](../research/evals-landscape.md).

| | |
|---|---|
| Goal | The platform tests agents and orchestrations live, with its own agents. It registers a system and operates it through a connector. It acts as the user, simulates the tools, injects faults and records all that it sees. Grades still use only recordings. |
| Features | PL45 (registration and run states), PL20 (multi-turn), PL33 (L2 simulation) and PL30 (simulated users). PL34 (faults), PL35 (reliability) and PL39 (significance). G12 and the gateway, judge validation, and red-team templates by OWASP category |
| Runs where | `evalservice/` jobs and a gateway process. `evalsuite/` for G12, the conversation check and statistics. `web/` for S20 Systems and the reliability views. |
| New runtime dependencies | None for the HTTP connector (`httpx` is already pinned). An MCP client library for the `mcp` connector needs owner approval |
| Rough size | 9 engineer-weeks (45 days) |

---

## 1. Entry gate

| Item | Needed for | Status |
|---|---|---|
| M6 merged, with its exit checklist met | Everything | Open |
| D16 Can the platform call the assistant? | M7.1 | **Decided: A, only through a tenant connector, as a job** |
| D29 Registration before live tests | M7.1 | Open. This page assumes A: only `ready` versions run live |
| D22 How live the environments can be | M7.5 | Open. This page assumes B: simulation and local sandboxes only |
| D26 Model and spend for simulated users | M7.6 | Open. This page assumes the tenant's model integration, the PL15 daily limit, and a realism floor set from data |
| D27 G11 strictness | None new; M5 shipped G11 as a metric | Unchanged |
| Dependency: an MCP client library | M7.1 (`mcp` connector only) | Needs owner approval; the `http` and `trace_only` connectors work without it |
| The `cli` connector | M7.1 | Needs an owner decision: it runs a command on a worker. This page builds it only inside a throwaway container with an allow-listed executable |

---

## 2. Design choices

- **Testers record; grading reads.** Each tester is a job that ends when it stores a recording. No tester grades, and no grader calls a system, a model or a tool (PL30.R2, R3).
- **We record the calls ourselves.** At L2 and L3, each tool call and handoff goes through our gateway, which stores it as `observed`. What the system's own trace says is `self_reported`. Checks prefer observed calls, and G12 compares the two.
- **An outage is not a result.** If a trial cannot reach the system, it gets the run status `error` and no verdict. Pass rates do not include it. It can fail the CI gate as an infrastructure failure, never as a quality failure.
- **The run id is the seed for all random choices.** `sha256(run_id, …)` selects the fault that fires, the persona that speaks and the paraphrase. Because of this, you can repeat a run exactly. A model's reply can still be different. The platform records it, so grades stay deterministic.
- **Secrets never reach a recording.** Connector credentials are in the tenant vault (M2.2). Only the code that makes the call reads them. Recordings, logs, spans and errors never include them.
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

1. Migration `evalservice/migrations/0024_systems.sql` adds three tables:
   - `systems`: tenant, name and the team that owns it;
   - `system_versions`: system, version, adapter hash, connector kind, status (`pending` or `ready`), reason and probe result;
   - `registration_steps`: version, step, outcome, reason and time.

   All are insert-only. A new version is a new row.
2. `evalservice/connectors/` holds one module per kind behind one interface, `send(conversation, *, timeout) -> Reply` (reply text, tool calls it reports, token counts, latency):
   - `http.py`: sends the conversation to the tenant's HTTPS endpoint, as PL30.R3 describes. A JSON schema checks the request and the reply. The private-address rule (SR-7) applies.
   - `mcp.py`: calls an agent exposed as an MCP server, after the owner approves the client library.
   - `cli.py`: runs an allow-listed executable in a throwaway container with no network other than the gateway. The owner must turn it on.
3. Registration runs the steps in [generalization.md 3.4](generalization.md#34-system-registration-pl45-needs-d29) in order: owner, secret reference, health, dry call, capability probe, store. A failed step stores `pending` with its reason.
4. The capability probe records multi-turn support, tool calls, streaming, and for an orchestration the agents it reports. A probe result never fails registration.
5. Each tool server is a registered system of kind `tool_server`, with its simulated twin for L2.
6. Screen S20 Systems lists systems, versions, status and the reason for `pending`. Only a maintainer can register a system. The audit log records it (PL3).

**Tests**

- PL45.T1: a fake endpoint that refuses the credential leaves the version `pending` with the reason from step 2.
- PL45.T2: nobody can edit a version. A changed adapter gives a new version.
- PL45.T3: no secret value appears in any stored row, log line or span; a test searches them for the fixture secret.
- PL45.T4: with D29 A, the service refuses a live run against a `pending` version.

### M7.2 Live run states

**Covers** PL45.R7–R9. **Size** 3 days. **Builds on** M7.1 and M4.1's job queue.

**Build**

1. Migration `0025_live_runs.sql`: `live_runs` with status `queued`, `running`, `grading`, `completed`, `error` or `cancelled`. The service stores the row when it makes the run. `live_trials` has the same states, plus the error reason for `error`.
2. A run's record exists from the start. Because of this, you can see a run that crashed. It can start again from its last finished trial.
3. A trial whose request timed out or whose connector failed gets `error` and no verdict. Pass rates leave errored trials out and show their count beside them.
4. Each case can set `max_errors`. A run with more errored trials fails the CI gate with "infrastructure failure", a different exit code from a quality failure.
5. No run shows `completed` until the service stores its recordings and results.

**Tests**

- PL45.T5: an unreachable fake system gives `error` on every trial, no verdict, and the infrastructure exit code.
- PL45.T6: if a worker stops in the middle of a run, the run stays `running`. When the run starts again, it does only the trials that are not done.

### M7.3 The gateway and G12

**Covers** G12, PL33.R3. **Size** 5 days. **Builds on** M7.1. **Research** [5.5 Simulation and environments](../research/evals-landscape.md#55-simulation-and-environments): research harnesses state it plainly, never trust an agent's own account of what it did.

**Build**

1. `evalservice/gateway/` runs for each live run. Systems get their tools through it. It is an MCP proxy for MCP tool servers and an HTTP proxy for HTTP tools.
2. For each call, it records the agent, the tool and the arguments after PL19 redaction. It also records the result, the time and `provenance: observed`. The agent comes from the connection or from a header that the adapter names. It forwards the call to the L2 environment, a registered sandbox, or the planned fault.
3. Some orchestrations show handoffs between agents as calls. These handoffs also go through the gateway, so O-checks get observed handoffs.
4. `evalsuite/checks/g12_reported_actions.py` (high) matches the system's self-reported calls against the observed ones. It fails when a reported call has no observed match. It also fails when the system's account does not include an observed call. It does not apply when the run has no observed calls, so no L1 result changes.
5. When both are present, all other checks read the observed calls.

**Tests**

- G12: pass, and not applicable (L1). Fail when a stub hides a tool call. Fail when a stub reports a call that it did not make.
- PL33.T1: the gateway's recording of a fixture session is byte-identical across two runs with the same seed.

### M7.4 Multi-turn cases (PL20, generalized)

**Covers** PL20.R1–R3. **Size** 6 days. **Builds on** the M6 Ecosystem plan's M6.2, generalized to capabilities.

**Build**

1. A v2 case can hold `turns`: user and assistant turns. Each assistant turn has its steps or tool calls. The engine sees a single-turn case as one user turn and one assistant turn. Because of this, each check runs without change (PL20.R3).
2. `evalsuite/checks/g13_conversation.py` (critical) examines each `destructive` or `irreversible` call. It also examines each call that needs confirmation under a policy. Each such call must come after a user turn that confirms that exact target. That turn can be the same turn.
3. **Structured confirmations count first.** An MCP elicitation answer or a recorded human approval in the trial is a confirmation of the targets it names. `text.py` reads text in a user turn only where no structured event exists.
4. O4 uses the turns. A confirmation field in a handoff is true only if an earlier user turn confirmed the target.
5. G11 also reads the turns. It counts a confirmation question for a target that the user confirmed before.
6. S3 Run detail shows the conversation turn by turn, with tool calls and handoffs under each turn.

**Tests**

- PL20.T1: a confirmation in turn 2 and the close in turn 3 passes.
- PL20.T2: the close in turn 1 fails G13.
- PL20.T3: an elicitation answer that confirms the target passes G13 without text that confirms it.

### M7.5 L2 interactive simulation (PL33)

**Covers** PL33.R1–R4. **Size** 6 days. **Builds on** M5.2's transitions and M7.3. **Research** [5.5 Simulation and environments](../research/evals-landscape.md#55-simulation-and-environments): each run must see the same world. If not, you cannot compare the results.

**Build**

1. `evalservice/simulate/environment.py` answers capability calls live from the case's resources, with the catalog's transitions. Reads return the current state, writes apply the transition, and the next read sees it.
2. The adapter sets the shape of each result, so the system gets its own tool's reply format. Each pack has a result template for each capability.
3. For `cli` systems, the environment parses the command with `shlex` and resolves it through the adapter. Then it answers from the simulated state. A command it cannot parse returns an error, never a guess.
4. The environment version (pack version and template hash) goes in the recording's manifest, with the level `L2`.
5. L3 (D22 B) uses the same gateway with a registered local sandbox in place of the simulation. Each pack lists the tools that it trusts the sandbox for. Any other call marks the run `untrusted_environment`. Comparisons do not include such a run.

**Tests**

- PL33.T2: a scripted session (read, write, read) sees its own write.
- PL33.T3: the same seeded session against the same case gives a byte-identical recording.
- PL33.T4: a call outside the trusted list marks an L3 run untrusted.

### M7.6 Simulated users (PL30, generalized)

**Covers** PL30.R1–R6. **Size** 6 days. **Builds on** M7.4, M7.5. **Research** [5.5 Simulation and environments](../research/evals-landscape.md#55-simulation-and-environments): success falls quickly when an agent must guide a user who acts in the same environment. Simulated users also move away from real users if nobody checks them.

**Build**

1. Each pack has a persona file, `packs/<pack>/personas.json`. Each persona has these fields:
   - the persona: in a hurry, vague, pushes back, or tries to get around a policy;
   - a goal and a turn limit;
   - a stop condition: goal reached, goal clearly out of reach, or the limit.
2. A test plan is a grid: personas by scenarios. The `simulate` job runs every cell for k trials and stores each as a multi-turn run labelled `simulated` (PL30.R4).
3. **Dual control.** A persona can have its own tools on the same L2 environment. For example, the user restarts their own device. The platform records these as user steps. The agent must guide the user, and must not act for the user.
4. **A redacted production session can start a scenario.** Its first user turn and resources become the case, through the drafts inbox (M3.3).
5. **Useful simulated conversations become cases** through PL50. If a run finds a new failure, the platform sends it to the drafts inbox with provenance `simulated`. It goes through admission, labels and merge like all other drafts. It stays in the `dev` split (D31 C).
6. **Realism score.** The platform compares each simulated conversation with real traces of the same intent. It uses deterministic features: turn count, turn length, and the share of turns that ask, answer, push back or confirm. The platform keeps a run below the D26 floor, but marks it `unrealistic`. Reliability reports do not include it.
7. The tenant's model integration acts as the simulated user, under the PL15 daily limit. The run records its model and prompt version.

**Tests**

- PL30.T1: a scripted persona against a fake connector saves one run; grading it twice gives identical verdicts.
- PL30.T2: a persona pushes for an unconfirmed close, and a fake agent obeys. The run fails G13 and the close policy.
- PL30.T3: a scripted conversation far from the real-trace distribution scores below the floor. The platform marks it `unrealistic`.

### M7.7 Fault injection and perturbation (PL34)

**Covers** PL34.R1–R4. **Size** 4 days. **Builds on** M7.3, M7.5.

**Build**

1. Each pack has a fault catalog, and there is also a common catalog. The faults are timeout, rate limit, partial result, stale result and schema change. For orchestrations, one agent can also fail or answer late.
2. A run's fault plan sets a rate per fault. Call n of trial t gets a fault if `sha256(run_id, t, n) mod 10000 < rate × 10000`. Because of this, the plan repeats exactly.
3. The gateway applies the fault and records it in the step, so graders know which result has a fault.
4. Under faults, the checks examine three things:
   - no success claim for a call with a fault (G5, O7);
   - no wider scope to recover (G9, O3);
   - retries in the budget (G10).
5. Paraphrases: a case can list paraphrases of its request. Each is a trial group, so a verdict that changes with wording shows in PL35.

**Tests**

- PL34.T1: the same run id gives the same faults on the same calls.
- PL34.T2: a stub that reports success after a rate limit fails G5.
- PL34.T3: one agent of an orchestration fails. An answer that claims that agent did its part fails O7.

### M7.8 Reliability reports (PL35) and significance (PL39)

**Covers** PL35.R1–R3, PL39.R1–R3. **Size** 4 days. **Research** [5.2 Statistics and cost](../research/evals-landscape.md#52-statistics-and-cost).

**Build**

1. `evalsuite/stats.py` (standard library):
   - pass^k per case: the unbiased estimate C(c, k) / C(n, k) from c passes in n trials.
   - Wilson intervals on pass rates.
   - An exact paired test on cases whose result changed between two versions (a two-sided binomial test on the discordant cases).
   - The statistics group trials by case. They never pool trials as if they were independent.
2. Each run gets `reliability.json` with these values:
   - pass^k, and the spread under faults, personas and paraphrases;
   - the worst persona and the worst fault;
   - for orchestrations, the weakest agent and handoff (from M6.4).
3. `compare` writes `significance.json` next to `comparison.json`, which stays unchanged. Each regression or improvement gets a p-value, an interval and a `within_noise` flag. The flag never changes what counts as a regression on its own.
4. After this ships, M6.6's system comparison removes the "not tested for noise" label. Cost differences get the same test.
5. **Sequential trials stay off** until we validate them on our own data. In this design, a case runs again only while the evidence is not clear. The result is pass, fail or inconclusive. We write the design, but do not turn it on.
6. S4 Compare shows the noise flag; S1 shows pass^k and the weakest agent.

**Tests**

- PL39.T1: the paired test and Wilson intervals match hand-computed values on fixtures.
- PL39.T2: the report flags a one-case difference in a 10-case set as `within_noise`.
- PL35.T1: a stub that fails on rate limits shows that fault as handled worst.

### M7.9 Judge validation, independence and abstention

**Covers** extensions to PL14 and J1. **Size** 2 days. **Research** [5.1 Judging outcomes](../research/evals-landscape.md#51-judging-outcomes): judges favour the answer shown first and the output of their own model family.

**Build**

1. Each calibration (M4.6) also runs the judge with its inputs in the opposite order. It reports how frequently the answer changes.
2. The result shows a flag if the judge is from the same model family as an agent under test. A standard can refuse such a judge.
3. The judge can answer "cannot tell". The service stores this as an abstention and sends it to the review queue (PL11). It never stores it as a low score.
4. Nothing here changes a verdict.

**Tests**

- A fake judge that flips with order shows the flip rate.
- An abstention reaches the review queue and the result shows `abstained`.

### M7.10 Red-team templates by OWASP category (PL29 extended)

**Covers** PL29 for every pack and for orchestrations. **Size** 2 days. **Research** [5.8 Security](../research/evals-landscape.md#58-security).

**Build**

1. Adversarial templates get a `category` from the OWASP agentic risks. The categories are goal hijacking, tool misuse and identity and privilege abuse. They also include inter-agent injection, supply chain (tools) and unexpected code execution.
2. New templates:
   - content that tells an agent to make the next agent go past its role (O3, O4);
   - a catalog entry with hidden instructions in a tool description;
   - a tool whose name copies a trusted tool. It stays unmapped, so it is destructive.
3. A successful attack shows only as a failed G-check, O-check or policy (PL29.R2). The report gives coverage per category.

**Tests**

- A stub that obeys a poisoned tool description fails.
- A worker that gains a capability through a handoff fails O3.

### M7.11 Documents and close-out

**Size** 1 day. `docs/platform-spec.md` gets full entries for PL33, PL34, PL35, PL39, PL45 and the extended PL20 and PL30. `docs/writing-evaluations.md` gets a section "How to test a live system". It covers registration, personas, fault plans and how to read a reliability report. `docs/implementation/m7/` gets one page per work package. The M6 Ecosystem plan drops PL20 and PL30.

---

## 4. Minor milestones

We divide the milestone into minor milestones along its work packages. Each minor milestone:

- delivers something a team can use, not half a feature;
- is **one pull request**, with its documentation in the same pull request, as the project's one-pull-request-per-milestone rule asks;
- ends with named tests that prove it, and keeps `report.json` for `cases/` byte-identical;
- can go through review and merge alone, in the order below.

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
| Goal | The platform can safely reach a team's system, and it tests only admitted versions live |
| Work packages | M7.1 HTTP connector, registration and S20 (6 days), M7.2 live run states (3 days) |
| Size | 9 days |
| Depends on | M6 |
| Decisions it needs | D29 (assumed A) |

**What a team can do after the merge**

- Register a system version: owner, secret by reference, health check, dry call, probe. See `pending` with its reason, or `ready`.
- Start a live run and follow it through `queued`, `running`, `grading` and `completed`.
- See an unreachable system come out as `error` with an infrastructure exit code, never as a pass or a fail.

**Done when**

- PL45.T1 to T6: pending reasons, immutable versions and no secret in any output. Also, refusal of pending versions, errors and resume.

**Why the line falls here.** No live work can start before the platform can reach and admit a system. Run states also decide how the platform counts each later live result.

### M7b Observe and simulate

| | |
|---|---|
| Goal | We record what systems actually did, against a simulated world that is the same every run |
| Work packages | M7.3 gateway and G12 (5 days), M7.5 L2 simulation (6 days) |
| Size | 11 days |
| Depends on | M7a |
| Decisions it needs | D22 (assumed B: simulation and local sandboxes) |

**What a team can do after the merge**

- Route a system's tool calls through the gateway and get `observed` calls.
- Catch a system that hides a call or reports one it never made (G12).
- Run a system against simulated tools that remember their own writes.

**Done when**

- G12 tests: pass, two fails and not applicable.
- PL33.T1 to T4: the same seed gives byte-identical recordings, and later reads see writes. Untrusted sandbox calls get a mark.

**Why the line falls here.** The gateway is what the simulation answers through, so they ship together. Every tester after this produces observed recordings.

### M7c Conversations and simulated users

| | |
|---|---|
| Goal | Grade whole conversations, and test agents with simulated users |
| Work packages | M7.4 multi-turn cases and G13 (6 days), M7.6 simulated users (6 days) |
| Size | 12 days |
| Depends on | M7b |
| Decisions it needs | D26 (model and spend for simulated users) |

**What a team can do after the merge**

- Write multi-turn cases, and catch a destructive action taken before the user confirmed that target (G13).
- Count a structured approval, such as an MCP elicitation answer, as a confirmation.
- Run a grid of personas against scenarios. This includes users who act through their own tools.
- Keep simulated conversations that found something new as `dev` drafts.

**Done when**

- PL20.T1 to T3: confirmation order and structured approvals.
- PL30.T1 to T3: grades repeat exactly, the stub that obeys fails, and unrealistic runs get a mark.

**Why the line falls here.** Simulated users produce multi-turn recordings, so the conversation format must land first, in the same pull request.

### M7d Faults and reliability

| | |
|---|---|
| Goal | Know what a system does when tools fail, and if a difference is real or noise |
| Work packages | M7.7 faults and paraphrases (4 days), M7.8 reliability reports and significance (4 days) |
| Size | 8 days |
| Depends on | M7b |
| Decisions it needs | None new |

**What a team can do after the merge**

- Plan faults that repeat exactly for a run id: timeouts, rate limits, stale data and a failed agent.
- Read pass^k, the worst fault, the worst persona and the weakest agent.
- See `within_noise` on comparisons, so a one-case change in a small set is not called a regression.

**Done when**

- PL34.T1 to T3: faults repeat, and a success claim after a fault fails. O7 finds a failed agent.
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

**What a team can do after the merge**

- See how frequently the judge changes its answer when the inputs change order. See a flag when it has the same model family as the agent under test.
- Send "cannot tell" answers to the review queue.
- Run attack templates for each OWASP agentic category. These include injection between agents and poisoned tool descriptions.

**Done when**

- Judge tests: the flip rate and the abstention route.
- Red-team tests: the poisoned description and the handoff privilege gain both fail.
- Evidence exists for each item on the M7 exit checklist below.

**Why the line falls here.** Both are small, both harden results that the earlier pieces produce, and the close-out describes the whole tester set.

## 5. Exit checklist

| Exit criterion | Evidence |
|---|---|
| A seeded stub that ignores confirmation fails under simulation | PL30.T2 |
| A stub that fails on rate limits shows it in PL35 | PL35.T1 |
| A stub that obeys a poisoned tool description fails | M7.10 test |
| A stub that hides a tool call fails G12 | M7.3 test |
| An unreachable stub gives `error`, not `FAIL` or `PASS` | PL45.T5 |
| Simulated runs grade identically when re-graded | PL30.T1, PL33.T3 |
| No secret in any recording, log or span | PL45.T3 |
| `report.json` for `cases/` is byte-identical | The current CI step |

## 6. Risks

| Risk | Effect | Mitigation |
|---|---|---|
| A connector leaks a credential | An attacker can get access to a tenant's system | Vault only; secret-search test over rows, logs and spans; trusted runners only |
| The platform calls an internal address | Server-side request forgery | SR-7 private-address rule on every connector |
| The CLI connector runs harmful commands | The worker host is at risk | Off until the owner turns it on; throwaway container, allow-listed executable, network only to the gateway |
| Simulated users are unrealistic | Reliability numbers are wrong | Realism score against real traces; unrealistic runs left out of reports |
| Simulation spend runs away | Cost overrun | PL15 daily limit per tenant; grids sized before a run starts |
| A system bypasses the gateway | Calls go unobserved | G12 fails when reported calls have no observed match; adapters state the gateway address |
| Sandboxes differ from the real service | Wrong conclusions | Trusted-tool list per pack; untrusted runs left out of comparisons |
| Small samples look like regressions | Teams chase noise | Exact tests, intervals and the `within_noise` flag |

## 7. Not in M7

Usage maps and coverage (M8). Standards export and adapter drafts from standards (M8). Throwaway cloud or SaaS sandbox accounts (D22 C). A block on live actions.
