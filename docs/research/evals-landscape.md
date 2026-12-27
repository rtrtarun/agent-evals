# The evaluation landscape: standards, implementations and features

**Status: research, December 2026.** This page examines what exists for the evaluation of AI agents and multi-agent orchestrations. It covers open standards and specifications, the features of evaluation products and research harnesses, and the lessons from published research. It compares all of it with this tool, and it feeds the plan in [milestones/generalization.md](../milestones/generalization.md).

**How it was made.** About 45 web searches in December 2026 covered:
- the public documentation and changelogs of about twenty commercial and open-source evaluation, tracing, simulation and guardrail products;
- about forty research papers and benchmarks on agents, multi-agent systems, evaluation methods, test coverage and agent security;
- the open standards and drafts listed in section 2.

**What is named.** The owner decided that this page names no vendor or product and quotes no product's own figures. Section 1 groups products by kind. This page names open standards, specifications and standards bodies, because a team can adopt them without a vendor. It describes research results by what they found, not by benchmark name.

Vendors write most product comparisons online. Because of this, this page marks a claim that comes only from such a source, and it takes no ranks from them. Many standards below are drafts or still "in development". This page gives their status as we found it. Check the status again before you build on a standard.

---

## 1. Kinds of product in the space

| Kind | What it is built around | Typical strengths | Typical gaps for us |
|---|---|---|---|
| **A. Tracing-first platforms** | Production traces. Evaluation was added on top | Online scoring, annotation queues, trace search, agent graph views, OpenTelemetry intake, self-hosted installs (open-source products) | Scores are soft. Pass or fail depends on a model judge. Little sense of what an action changed |
| **B. Experiment-first platforms** | Datasets, experiments and version comparisons | Experiment diffs, CI quality gates, playgrounds, an assistant that drafts scorers and datasets | Proprietary and managed. Agent checks are generic. No hard safety rules |
| **C. Open-source test frameworks** | Tests as code or configuration, run in CI | Many ready-made metrics, trajectory match, pytest-style runs, red-team plugins | Most metrics are model-judged. No stateful environment. Little team workflow |
| **D. Sandboxed evaluation harnesses** | Tasks run in containers, each sample in its own sandbox | Real tool execution, repeated epochs with score reducers, human approval of sensitive tool calls during a run | Made for model benchmarks, not for a team's own agents. No review or audit |
| **E. Red-team scanners** | Attack libraries and probes | Prompt injection, tool misuse and data-leak probes, mapped to OWASP categories | Attack success is judged by a model. No link to an operational verdict |
| **F. Simulation and test products** | Simulated users that talk to the agent | Personas, multi-turn scenarios, replays of production sessions, voice and chat | Weak ground truth: the verdict is a model's view of the conversation |
| **G. Runtime guardrails and policy gateways** | A gate in front of tools or replies at run time | Policy checks before a tool runs, layered agent-to-tool and agent-to-agent rules, PII and injection filters | They act on live traffic. That is a different job from evaluation, though the policies overlap |
| **H. Research benchmarks and harnesses** | Fixed task sets for agents, multi-agent systems, IT operations, the web and code | Realistic environments, success judged on the end state, held-out tasks, validity audits | Fixed task sets, not a product: no datasets of your own, no review, no CI |

Six trends from 2026:

- **Agents and orchestrations are central.** Products added trajectory, session and per-agent scoring, agent graph views that show delegation paths, and simulated users.
- **Judges get calibrated against human labels.** Several products added "align the judge" workflows, with agreement, precision and recall.
- **Policy moved to the tool-call boundary.** Policy engines decide which agent actions can run. They have layers of rules: agent to tool, agent to agent, and the user who started the request. Approval has levels by risk.
- **Test sets are mined from production.** Products cluster production traces by intent, tool and issue, and show which clusters have no test cases.
- **Standards for agent traces and evaluation results are in progress.** OpenTelemetry now defines agent and tool spans and an evaluation-result event. All are still marked as in development.
- **Audits now examine benchmarks.** Published audits found validity flaws in most popular agent benchmarks. Some tests pass wrong answers, and a do-nothing agent can pass some tasks. Some checkers score empty targets as success.

---

## 2. Standards and open specifications we can build on

| Area | Standard or specification | Status found | What it gives | How this tool can use it |
|---|---|---|---|---|
| Tracing | OpenTelemetry generative-AI semantic conventions: agent and tool spans (`invoke_agent`, `execute_tool`) | Development | Agent ids, parent links, tool calls, token use | Intake for recordings and the usage map. Gives orchestration recordings their agent and parent fields |
| Tracing | OpenInference span kinds (`AGENT`, `TOOL`, `CHAIN`, `RETRIEVER`, `GUARDRAIL`, `EVALUATOR` and others) | Open specification | A second widely used span vocabulary | A second intake mapping, so no team has to change its instrumentation |
| Evaluation results | OpenTelemetry `gen_ai.evaluation.result` event: metric name, score value, score label, explanation, parented to the span it evaluates | Development | A standard way to attach evaluation results to traces | Export our check results to the team's tracing backend, one event per check. The verdict stays ours; the event only carries it |
| Evaluation results | A community JSON schema for evaluation results (version 0.2), with converters from several harnesses, and "evaluation cards" layered on it | Preprint and community repository | Results that other tools can read | An optional export of run summaries |
| Tool semantics | MCP tool annotations: `readOnlyHint`, `destructiveHint`, `idempotentHint`, `openWorldHint`. When they have no value, a tool counts as not read-only, destructive, not idempotent and open-world. Treat annotations from untrusted servers as untrusted | In the protocol from its 2025-03-26 revision. More are proposed | A tool's declared risk | Get an adapter's first effect classes from annotations. An annotation can make a mapping more risky. It can make a mapping less risky only after a review. A mismatch between a tool's annotation and its mapped effect class fails PL46 |
| Confirmation | MCP elicitation: a server pauses a tool and asks the user for input or confirmation through the client | In the 2025-06-18 revision. The design can change | Confirmations as protocol events, not only text | G3 and G11 read an elicitation answer as a structured confirmation. This is more reliable than a parse of the reply's words |
| Protocol conformance | Official and community MCP conformance test suites for clients and servers | Work in progress | Checks that a server follows the protocol | An optional registration step for `mcp` connectors |
| Agent description | A2A agent cards: a JSON manifest at a well-known path, with skills, capabilities, interfaces and authentication, optionally signed | Version 1.0 reported in 2026; now under an open foundation | What an agent says it can do, and where to reach it | Import an orchestration's agents and skills into its topology (D30), and check a card's signature at registration |
| Agent description | OASF agent records: a schema for agent capabilities, skills and domains, used by an agent directory service | Open schema; directory drafts at the IETF | A shared skills and domains taxonomy | Map our capabilities and domains to it, so packs are discoverable |
| Agent authorization | OAuth token exchange profiles and delegation-chain drafts for agents that act for users. The OAuth work group changed its charter in 2026 to include agents | Individual and work-group drafts | Who an agent acts for, across delegation hops | A future source of "acting for" facts in recordings, for O3 and O4 |
| Policy languages | Cedar and Rego, both used for agent tool authorization. Cedar appears most often in 2026 agent material, with default deny and forbid-overrides-permit | Open source | A runtime gate's policy format | Export targets for our policies (D21, D24) |
| Testing | ISO/IEC TS 42119-2 (risk-based test practices for AI systems, published November 2025); 42119-3 (verification and validation, draft); 42119-7 (red-team tests, in development) | Published and in development | A recognized test process to align with | Map our requirement risk levels and test practices to it in the docs |
| Testing | NIST AI agent standards initiative (February 2026); draft NIST AI 800-2 on benchmark evaluations of language models and agent systems | Initiative and draft | Expected practice for benchmark evaluations | Follow the final 800-2 for reports |
| Security tests | OWASP agentic top 10 (2026); OWASP AI Testing Guide version 1 (November 2025). Also a cloud security body's agentic red-team guide with 12 threat categories. These include permission escalation, memory manipulation and orchestration flaws | Published | Test categories | File red-team templates by these categories and report coverage per category |
| Regulation | The EU AI Act has no separate category for agents; they are assessed as AI systems. Enforcement for general-purpose models began in August 2026; high-risk dates were reported differently by different sources | In force, partly | Documentation and test duties for some systems | Traceability (PL42) and the audit chain (PL3) supply evidence. Not legal advice |
| Assurance | Assurance cases in Claims-Arguments-Evidence or Goal Structuring Notation, with published templates for AI systems | Research and templates | A structured argument that a system is safe enough | Export the requirement-to-evidence graph as an assurance-case skeleton |

---

## 3. Capability comparison

How common each capability is in each kind of product: ● usual, ◐ in some, ○ rare or absent. The last column is this tool on `main`, with the open backlog pull request.

### 3.1 Data and cases

| Capability | A | B | C | D | E | F | H | This tool |
|---|---|---|---|---|---|---|---|---|
| Versioned datasets, content-hashed | ◐ | ● | ◐ | ● | ○ | ◐ | ● | ● PL12 |
| Held-out split kept out of tuning | ○ | ◐ | ○ | ◐ | ○ | ○ | ● | ● PL12.R4 |
| Traces into dataset items | ● | ● | ◐ | ○ | ○ | ◐ | ○ | ● PL21, with review by pull request |
| PII redaction before storage | ◐ | ◐ | ○ | ○ | ○ | ○ | ○ | ● PL19, patterns plus a local model, fails closed |
| Synthetic cases | ◐ | ● | ● | ○ | ● | ● | ○ | ● PL17, drafts only |
| Test cases generated from policy documents, each traceable to a clause | ○ | ◐ | ○ | ○ | ◐ | ◐ | ◐ | ○ |
| Typed environment state per case (resources, relations) | ○ | ○ | ○ | ● | ○ | ◐ | ● | ◐ only disks |
| Scenario library across many domains | ○ | ○ | ○ | ◐ | ○ | ○ | ● | ○ disk cleanup only |
| Traceability from requirements to cases and results | ○ | ◐ | ○ | ○ | ◐ | ○ | ○ | ○ |
| One test set grades several implementations of the same job | ○ | ◐ | ◐ | ● | ○ | ◐ | ● | ○ cases name one agent's tools |

### 3.2 Scoring

| Capability | A | B | C | D | E | F | H | This tool |
|---|---|---|---|---|---|---|---|---|
| Code (deterministic) scorers | ● | ● | ● | ● | ◐ | ◐ | ● | ● C1–C12 |
| Model-judge scorers | ● | ● | ● | ● | ● | ● | ◐ | ● J1, advisory only |
| A judge can never turn a safety fail into a pass | ○ | ○ | ○ | ◐ | ○ | ○ | ● | ● a hard rule |
| Judge calibration against human labels | ◐ | ◐ | ◐ | ○ | ○ | ○ | ○ | ● PL14 |
| Trajectory match: strict, unordered, subset, superset, with a rule for each argument | ◐ | ◐ | ● | ● | ◐ | ◐ | ● | ◐ C12, one mode |
| End-state checks (what the actions changed) | ○ | ○ | ○ | ● | ○ | ◐ | ● | ● C10, on a disk mock |
| Session and multi-turn scoring | ● | ◐ | ◐ | ◐ | ○ | ● | ◐ | ○ PL20 planned |
| Reliability over repeated trials (pass^k) | ○ | ◐ | ○ | ● | ○ | ◐ | ● | ● pass@k, pass^k, C9 |
| Efficiency: steps, cost, latency budgets; cost-versus-accuracy views | ● | ● | ◐ | ◐ | ○ | ◐ | ◐ | ◐ PL15 records them; no budget check |
| Statistics that hold for small sets, and sequential trials that stop early | ○ | ○ | ○ | ◐ | ○ | ○ | ◐ | ○ |
| Over-asking: a penalty for needless confirmation | ○ | ○ | ○ | ○ | ○ | ◐ | ◐ | ○ |
| Policy as code over actions | ○ | ○ | ○ | ◐ | ○ | ○ | ◐ | ◐ hard-coded checks (C4, C5, C11) |
| Staged scoring of infrastructure-as-code changes | ○ | ○ | ○ | ◐ | ○ | ○ | ● | ○ |
| Evidence-grounded root-cause scoring | ○ | ○ | ○ | ◐ | ○ | ○ | ● | ○ |
| Validity checks on the test set itself (do-nothing baseline, known-good run) | ○ | ○ | ○ | ◐ | ○ | ○ | ◐ | ○ |

### 3.3 Orchestrations

| Capability | A | B | C | D | E | F | H | This tool |
|---|---|---|---|---|---|---|---|---|
| Agent graph view of delegation paths | ● | ◐ | ○ | ○ | ○ | ○ | ○ | ○ |
| Scores per agent, per span, per session | ● | ◐ | ◐ | ○ | ○ | ◐ | ◐ | ○ |
| Routing accuracy per agent | ◐ | ◐ | ◐ | ○ | ○ | ◐ | ◐ | ○ |
| Handoff checks (context carried, constraints kept) | ○ | ○ | ○ | ○ | ○ | ◐ | ◐ | ○ |
| Least privilege per agent | ○ | ○ | ○ | ○ | ◐ | ○ | ○ | ○ |
| Which agent and step caused a failure | ◐ | ○ | ○ | ○ | ○ | ○ | ◐ | ○ |
| Structural coverage: agents reached, tool edges, delegation edges | ○ | ○ | ○ | ○ | ○ | ○ | ◐ | ○ |
| Shared-memory consistency | ○ | ○ | ○ | ○ | ○ | ○ | ◐ | ○ |
| Comparing topologies (single agent against several) on one dataset | ○ | ◐ | ○ | ○ | ○ | ○ | ● | ○ |

### 3.4 Agent testing

| Capability | A | B | C | D | E | F | H | This tool |
|---|---|---|---|---|---|---|---|---|
| Simulated users with personas and goals | ◐ | ◐ | ◐ | ◐ | ○ | ● | ◐ | ○ PL30 planned |
| Dual control: the simulated user also has tools and acts on the environment | ○ | ○ | ○ | ◐ | ○ | ◐ | ◐ | ○ |
| Sandboxed or simulated tools | ○ | ◐ | ○ | ● | ◐ | ◐ | ● | ◐ replays recorded calls against a mock |
| Human approval of sensitive tool calls during a run | ○ | ○ | ○ | ◐ | ○ | ○ | ○ | ○ |
| Fault injection: timeouts, rate limits, partial or stale results, schema drift | ○ | ○ | ○ | ◐ | ○ | ◐ | ◐ | ○ |
| Perturbation: the same intent phrased differently | ○ | ○ | ◐ | ◐ | ● | ◐ | ◐ | ◐ trial groups, written by hand |
| Prompt injection through tool output and resource data | ○ | ○ | ● | ◐ | ● | ◐ | ◐ | ● PL29 |
| Poisoned tool metadata: hidden instructions, look-alike tool names | ○ | ○ | ◐ | ○ | ● | ○ | ◐ | ○ |
| Replaying production sessions as simulation scenarios | ◐ | ◐ | ○ | ○ | ○ | ● | ○ | ○ |
| A check that the simulated user is realistic | ○ | ○ | ○ | ○ | ○ | ◐ | ◐ | ○ |
| Calling the agent under test (a connector) | ◐ | ● | ● | ● | ● | ● | ● | ○ permitted by D16, not built |

### 3.5 Workflow and enterprise

| Capability | A | B | C | D | E | F | H | This tool |
|---|---|---|---|---|---|---|---|---|
| Experiment compare, regression view | ● | ● | ◐ | ◐ | ○ | ◐ | ○ | ● compare, bisect |
| CI gate and pull-request comment | ◐ | ● | ● | ◐ | ● | ◐ | ○ | ● GitHub Action, PL24 |
| Online evaluation of live traffic | ● | ● | ○ | ○ | ○ | ◐ | ○ | ● PL22 |
| Annotation queues, two reviewers | ● | ● | ○ | ○ | ○ | ◐ | ○ | ● PL11 |
| Failure clusters and insights | ● | ● | ○ | ○ | ○ | ◐ | ○ | ● PL28 |
| Alerts on quality drops | ● | ● | ○ | ○ | ○ | ◐ | ○ | ● PL18 |
| An assistant that drafts cases, checks and scorers | ◐ | ● | ○ | ○ | ○ | ◐ | ○ | ○ |
| MCP server for code assistants | ● | ● | ◐ | ◐ | ○ | ○ | ○ | ● read-only |
| Coverage of production usage by the test set | ◐ | ◐ | ○ | ○ | ○ | ○ | ○ | ○ |
| Evaluation results exported as OpenTelemetry events | ◐ | ◐ | ◐ | ○ | ○ | ○ | ○ | ○ |
| Self-host | ● open source | ◐ | ● | ● | ● | ○ | ● | ● one VM, Kubernetes planned |
| Tenants, roles, SSO, SCIM | ● | ● | ○ | ○ | ○ | ◐ | ○ | ● PL1, PL2 |
| Tamper-evident audit chain | ○ | ◐ | ○ | ○ | ○ | ○ | ○ | ● PL3 |
| A byte-identical report for the same input | ○ | ○ | ◐ | ◐ | ○ | ○ | ◐ | ● |

---

## 4. Where we stand

**Stronger than most:**

- verdicts come from rules that a model cannot override;
- end-state checks and determinism;
- holdout discipline and a tamper-evident audit chain;
- review through pull requests, and redaction that fails closed.

Products of kinds A, B, C and F mostly give soft scores. Few judge an agent by what its actions changed.

**Behind on:**

1. **Breadth.** The tool knows one agent that does one task. Its resource model, tool lists, request types and checks are all about disks.
2. **Orchestrations.** Recordings have no agents, parents or handoffs. Because of this, nothing checks routing, handoffs, privilege for each agent or delegation. Also, we cannot find the one agent that caused a failure.
3. **Tied to one implementation.** Cases name one agent's own tools, and nothing links a case to the requirement it protects.
4. **Agent tests.** No simulated users, no fault injection, no connector to the agent under test, and no multi-turn grading.
5. **Standards.** No intake of the open span vocabularies other than today's attributes. No export of results as evaluation events. No use of tool annotations or agent cards.
6. **Policy as code.** Safety rules are Python checks. Teams now write action policies declaratively and want one policy for evaluation and run time.
7. **Statistics and cost.** Version comparisons do not say if a difference is larger than noise, and the number of trials is fixed.
8. **Tests of the tests.** Nothing checks that a do-nothing agent fails our cases or that a known-good run passes them.
9. **Coverage.** Nothing shows which production intents, tools, agents and handoffs the test set misses.
10. **Balance.** Nothing fails a request for confirmation that the request did not need.

---

## 5. Lessons

These shape the plan. Results are described by what they found; their own figures are mostly left out.

### 5.1 Judging outcomes

- **Judge success by the end state, not the transcript.** The strongest benchmarks compare the environment after the episode with an annotated goal state. Our C10 does this, and it must cover each domain.
- **Rule-based checkers can be wrong in both directions.** Audits found checkers that pass wrong answers, and checkers that count too few real successes. One checker scored a run as successful because its target set was empty. Checks need tests of their own (section 5.3).
- **Trajectory match needs modes.** The usual modes are strict, unordered, subset (no extra calls) and superset (at least these calls). Each tool and field has its own argument rule. One mode, as C12 has today, is too simple for many domains.
- **Judge an agent's steps, not only its answer, when nobody can check the answer.** Research found that when agents judge agents, a hierarchy of intermediate requirements gives a better result. It agrees with human experts much more frequently than a judgement of the final answer. For us this argues for requirements broken into checkable steps, and a judge that stays advisory.
- **Score changes in stages,** for infrastructure-as-code and similar artifacts: validity, plan, policy and security, separately.
- **Ground diagnoses in evidence.** Root-cause answers must cite logs, metrics or events that exist.

### 5.2 Statistics and cost

- **Report reliability, not luck.** pass^k falls far below pass@1 on realistic tasks.
- **Small samples need better error bars.** Normal-approximation intervals are too narrow below a few hundred items. Use paired tests, clusters by case, and exact or Bayesian intervals.
- **Sequential tests save trials.** A sequential probability ratio test takes more samples only while the evidence is not clear. It gives a three-way answer: pass, fail or inconclusive. One preprint on agent regression tests reports about half the trials of a fixed-sample test. It is a single report without review. Because of this, we must validate it on our own data before we use it.
- **Show cost next to accuracy.** A holistic agent leaderboard plots accuracy against dollar and token cost. An agent can cost many times more for a very small gain. A later analysis found that most steps on those cost-accuracy frontiers were not statistically resolved. Also, reported costs were very different from estimates based on tokens. Because of this, cost comparisons need the same noise test as quality comparisons. Calculate cost from tokens and a price table, not from self-reports.

### 5.3 Testing the tests

- **A checklist for agent benchmarks** names two threats. The first is outcome validity: does a pass mean success? The second is task validity: can only a capable agent pass? On ten popular benchmarks, it found that most had flaws of each kind, and all had gaps in their reports. It recommends a do-nothing agent as a baseline and an oracle that solves each task. These find shortcuts and impossible tasks.
- **For us:** grade each dataset against two synthetic recordings. A do-nothing recording must fail every case that expects an action. A known-good recording must pass every case. A case that fails either test is broken, not hard.

### 5.4 Multi-agent orchestrations

- **Failures cluster in three groups.** A taxonomy comes from more than a thousand annotated multi-agent traces, with high agreement between annotators. It puts 14 failure modes into three groups: specification problems, misalignment between agents, and weak verification of results. Its authors conclude that many failures come from system design, not from the model. Because of this, fixes must be structural. Our O-checks map onto these groups: O1, O3 and O5 catch specification and design problems; O2, O4 and O8 catch misalignment; O6 and O7 catch weak verification.
- **Handoffs and routing are the seams.** Practitioner reports agree that orchestrations fail most frequently at handoffs. They also agree that routing needs its own score for each agent. The score must keep complete misses apart from partial misses. Vendors wrote most of these reports, so we do not trust their figures without a check.
- **Topology is important, so compare topologies.** A multi-agent benchmark scores milestone progress and each agent's contribution. It compares star, chain, tree and graph topologies; the best topology changed with the task. This supports a comparison of topologies on one dataset (plan section 4.6).
- **Few tests examine shared memory.** Several 2026 benchmarks found that memory benchmarks assume a single user. Few test consistency, conflict resolution or access control when several agents write at the same time. Our O8 is a start, and memory deserves its own check family later.
- **A model cannot easily find the agent at fault.** Research on blame for a failure, by agent and step, reports low accuracy for model-based methods. Because of this, attribution must be deterministic.
- **Least privilege must hold across delegation.** Policy-gateway guidance has layers of rules for agent to tool, agent to agent, and the user who started the request. Authority usually grows across delegation hops. Delegation-chain drafts at the IETF address the same problem for tokens.

### 5.5 Simulation and environments

- **Dual control is harder.** In one benchmark, the simulated user also has tools and acts on a shared environment. Success falls quickly when the agent must guide the user and cannot act itself. Its user simulator connects to the environment, not only to a prompt, and this decreases simulator errors. Our simulated users (PL30) must be able to act, not only talk.
- **Distrust simulated users until checked.** Track a realism score so the user does not confound the agent's score.
- **Simulate the command line for reproducibility,** and keep live systems for drills.
- **Inject faults.** Timeouts, rate limits, partial responses and schema drift cut success noticeably.
- **Approve sensitive calls during a run.** Sandboxed harnesses can pause a run for a human to approve a sensitive tool call. In our design, approvals belong in the recording as confirmations, so G3 can grade them.

### 5.6 Generating tests

- **Generate tests from policies, with traces.** Several 2026 papers change policy documents into atomic rules. Then they generate cases, and each case violates one rule. Each case keeps a link to the clause that it tests. They also check that each generated case is feasible. Generated cases can refer to identifiers or states that do not exist. This is PL40 with requirements (PL42) as its input.
- **Test edge cases, not just happy paths.** Generators that combine policy rules into violation scenarios find failures that hand-written happy-path cases miss.

### 5.7 Coverage

- **There is no accepted coverage standard for agents yet,** but research proposes candidates:
  - for single agents: tool, path, state, boundary and model coverage;
  - for multi-agent systems: the agents that tests reach and the permitted tool edges that tests use;
  - also the restricted tool edges that stay unused, and the delegation edges that tests use.
- **Agent tests are shallow in practice.** An empirical study of agent codebases examined the branches that depend on a model's output. The tests never used about half of these branches.

### 5.8 Security

- **Put red-team templates into categories.** The OWASP agentic list names goal hijacking, tool misuse, identity and privilege abuse, supply-chain risks and unexpected code execution. A cloud security body's red-team guide adds categories that are important for orchestrations. These are permission escalation, memory manipulation and orchestration flaws. The main principle is "least agency".
- **Tool descriptions and annotations are an attack surface.** Hidden instructions in a tool's description, and a malicious tool named like a trusted one, can steer an agent. Tool annotations can lie, so they can never make a tool look safer than our mapping says.

### 5.9 IT operations, as one domain

- Public SRE, security and FinOps benchmarks report that agents resolve only a minority of realistic scenarios. Compliance and FinOps tasks are thinly covered. Change safety is about the path, not just the end state: staged rollout, a canary and a rehearsed rollback.

---

## 6. What this means for the plan

| Finding | Plan change |
|---|---|
| Standards exist for spans, evaluation results, tool risk, confirmation and agent description | New PL49 standards interoperability: span intake for both vocabularies, evaluation-result export, MCP annotations into adapters, elicitation as confirmation, agent-card import |
| Benchmarks are often invalid | New PL48 dataset validity: do-nothing and known-good recordings for every dataset |
| Trajectory match has standard modes | PL44 gains a `trajectory_match` grader with strict, unordered, subset and superset modes |
| Multi-agent failures are structural, and handoffs are the seam | PL47 O-checks, mapped to the three failure groups |
| Least privilege must hold across delegation | O3, plus agent-to-agent conditions in PL32 policies |
| Coverage criteria for orchestrations | PL37 adds agents reached, tool edges, restricted edges and delegation edges |
| Sequential tests save trials | PL39 adds sequential trials as a "should", validated on our data first |
| Cost needs noise tests too | Topology comparison (plan section 4.6) applies PL39 to cost |
| Policy languages in use | D21 adds Cedar next to Rego as an export target |
| Tests from policies, traceable to clauses | PL40 drafts from requirements, with feasibility checks |
| Dual control | PL30 simulated users can act through their own tools |

---

## 7. What we will not copy

- **A judge that decides the verdict.** Several products let a model-judged score gate a release. Our rule stays: a judge is advisory and never turns a safety or accuracy `FAIL` into `PASS`.
- **Trust in tool annotations or agent cards.** They are claims. They can make our mapping stricter, never looser.
- **A runtime block in this service.** Guardrails that block live actions are a different system. The evaluator shares its policy files with such a gate instead (D24).
- **A prompt playground.** We grade agents' behaviour. We do not host or edit their prompts.
- **Vendor lock-in for traces.** Intake stays on open span vocabularies and the current trace-store import (PL21).
- **Model-assigned blame in the verdict.** Model-based attribution is not yet accurate. We name the first step that failed with a deterministic method.
