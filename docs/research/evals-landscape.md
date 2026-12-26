# The evaluation landscape: standards, implementations and features

**Status: research, December 2026.** This page surveys what exists for evaluating AI agents and multi-agent orchestrations: open standards and specifications, the features that evaluation products and research harnesses implement, and the lessons from published research. It compares all of it with this tool, and it feeds the plan in [milestones/generalization.md](../milestones/generalization.md).

**How it was made.** About 45 web searches in December 2026 covered:
- the public documentation and changelogs of about twenty commercial and open-source evaluation, tracing, simulation and guardrail products;
- about forty research papers and benchmarks on agents, multi-agent systems, evaluation methods, test coverage and agent security;
- the open standards and drafts listed in section 2.

**What is named.** By the owner's choice, no vendor or product is named and no product's own figures are quoted. Products are grouped by kind (section 1). Open standards, specifications and standards bodies are named, because a team can adopt them without choosing a vendor. Research results are described by what they found, not by benchmark name. Most product comparisons online are written by vendors, so a claim seen only there is marked as such, and no ranking is taken from them. Many standards below are drafts or still "in development"; their status is given as found and should be checked again before building on them.

---

## 1. Kinds of product in the space

| Kind | What it is built around | Typical strengths | Typical gaps for us |
|---|---|---|---|
| **A. Tracing-first platforms** | Production traces. Evaluation was added on top | Online scoring, annotation queues, trace search, agent graph views, OpenTelemetry intake, self-hosting (open-source ones) | Scores are soft. Pass or fail depends on a model judge. Little sense of what an action changed |
| **B. Experiment-first platforms** | Datasets, experiments and comparing versions | Experiment diffs, CI quality gates, playgrounds, an assistant that drafts scorers and datasets | Proprietary and managed. Agent checks are generic. No hard safety rules |
| **C. Open-source test frameworks** | Tests as code or configuration, run in CI | Many ready-made metrics, trajectory matching, pytest-style runs, red-team plugins | Most metrics are model-judged. No stateful environment. Little team workflow |
| **D. Sandboxed evaluation harnesses** | Tasks run in containers, each sample in its own sandbox | Real tool execution, repeated epochs with score reducers, human approval of sensitive tool calls during a run | Built for model benchmarking, not for a team's own agents. No review or audit |
| **E. Red-team scanners** | Attack libraries and probes | Prompt injection, tool misuse and data-leak probes, mapped to OWASP categories | Attack success is judged by a model. No link to an operational verdict |
| **F. Simulation and testing products** | Simulated users talking to the agent | Personas, multi-turn scenarios, replaying production sessions, voice and chat | Weak ground truth: the verdict is a model's view of the conversation |
| **G. Runtime guardrails and policy gateways** | A gate in front of tools or replies at run time | Policy checks before a tool runs, layered agent-to-tool and agent-to-agent rules, PII and injection filters | They act on live traffic. That is a different job from evaluation, though the policies overlap |
| **H. Research benchmarks and harnesses** | Fixed task sets for agents, multi-agent systems, IT operations, the web and code | Realistic environments, success judged on the end state, held-out tasks, validity audits | Fixed task sets, not a product: no datasets of your own, no review, no CI |

Six trends from 2026:

- **Agents and orchestrations are central.** Products added trajectory, session and per-agent scoring, agent graph views that show delegation paths, and simulated users.
- **Judges get calibrated against human labels.** Several products added "align the judge" workflows, with agreement, precision and recall.
- **Policy moved to the tool-call boundary.** Policy engines decide which agent actions may run, with layered rules: agent to tool, agent to agent, and the originating user. Approval is tiered by risk.
- **Test sets are mined from production.** Products cluster production traces by intent, tool and issue, and show which clusters have no test cases.
- **Agent tracing and evaluation results are being standardized.** OpenTelemetry now defines agent and tool spans and an evaluation-result event, all still marked as in development.
- **Benchmarks are being audited.** Published audits found validity flaws in most popular agent benchmarks: tests that pass wrong answers, tasks a do-nothing agent can pass, and checkers that score empty targets as success.

---

## 2. Standards and open specifications we can build on

| Area | Standard or specification | Status found | What it gives | How this tool can use it |
|---|---|---|---|---|
| Tracing | OpenTelemetry generative-AI semantic conventions: agent and tool spans (`invoke_agent`, `execute_tool`) | Development | Agent ids, parent links, tool calls, token use | Intake for recordings and the usage map. Gives orchestration recordings their agent and parent fields |
| Tracing | OpenInference span kinds (`AGENT`, `TOOL`, `CHAIN`, `RETRIEVER`, `GUARDRAIL`, `EVALUATOR` and others) | Open specification | A second widely used span vocabulary | A second intake mapping, so no team has to change its instrumentation |
| Evaluation results | OpenTelemetry `gen_ai.evaluation.result` event: metric name, score value, score label, explanation, parented to the span it evaluates | Development | A standard way to attach evaluation results to traces | Export our check results to the team's tracing backend, one event per check. The verdict stays ours; the event only carries it |
| Evaluation results | A community JSON schema for evaluation results (version 0.2), with converters from several harnesses, and "evaluation cards" layered on it | Preprint and community repository | Results that other tools can read | An optional export of run summaries |
| Tool semantics | MCP tool annotations: `readOnlyHint`, `destructiveHint`, `idempotentHint`, `openWorldHint`. When unset, a tool counts as not read-only, destructive, not idempotent and open-world. Annotations from untrusted servers must be treated as untrusted | In the protocol since its 2025-03-26 revision. More proposed | A tool's declared risk | Seed an adapter's effect classes from annotations. An annotation may make a mapping riskier but never safer without review, and a mismatch between a tool's annotation and its mapped effect class fails PL46 |
| Confirmation | MCP elicitation: a server pauses a tool and asks the user for input or confirmation through the client | In the 2025-06-18 revision. Design may evolve | Confirmations as protocol events, not just text | G3 and G11 read an elicitation answer as a structured confirmation, more reliable than parsing the reply's wording |
| Protocol conformance | Official and community MCP conformance test suites for clients and servers | Work in progress | Checks that a server follows the protocol | An optional registration step for `mcp` connectors |
| Agent description | A2A agent cards: a JSON manifest at a well-known path, with skills, capabilities, interfaces and authentication, optionally signed | Version 1.0 reported in 2026; now under an open foundation | What an agent says it can do, and where to reach it | Import an orchestration's agents and skills into its topology (D30), and verify a card's signature at registration |
| Agent description | OASF agent records: a schema for agent capabilities, skills and domains, used by an agent directory service | Open schema; directory drafts at the IETF | A shared skills and domains taxonomy | Map our capabilities and domains to it, so packs are discoverable |
| Agent authorization | OAuth token exchange profiles and delegation-chain drafts for agents acting for users; the OAuth working group rechartered in 2026 to include agents | Individual and working-group drafts | Who an agent acts for, across delegation hops | A future source of "acting for" facts in recordings, for O3 and O4 |
| Policy languages | Cedar and Rego, both used for agent tool authorization. Cedar appears most often in 2026 agent material, with default deny and forbid-overrides-permit | Open source | A runtime gate's policy format | Export targets for our policies (D21, D24) |
| Testing | ISO/IEC TS 42119-2 (risk-based test practices for AI systems, published November 2025); 42119-3 (verification and validation, draft); 42119-7 (red teaming, in development) | Published and in development | A recognized test process to align with | Map our requirement risk levels and test practices to it in the docs |
| Testing | NIST AI agent standards initiative (February 2026); draft NIST AI 800-2 on benchmark evaluations of language models and agent systems | Initiative and draft | Expected practice for benchmark evaluations | Follow the final 800-2 for reporting |
| Security testing | OWASP agentic top 10 (2026); OWASP AI Testing Guide version 1 (November 2025); a cloud security body's agentic red-teaming guide with 12 threat categories, including permission escalation, memory manipulation and orchestration flaws | Published | Test categories | File red-team templates by these categories and report coverage per category |
| Regulation | The EU AI Act has no separate category for agents; they are assessed as AI systems. Enforcement for general-purpose models began in August 2026; high-risk dates were reported differently by different sources | In force, partly | Documentation and testing duties for some systems | Traceability (PL42) and the audit chain (PL3) supply evidence. Not legal advice |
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
| Trajectory matching: strict, unordered, subset, superset, with per-argument rules | ◐ | ◐ | ● | ● | ◐ | ◐ | ● | ◐ C12, one mode |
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
| Calling the agent under test (a connector) | ◐ | ● | ● | ● | ● | ● | ● | ○ allowed by D16, not built |

### 3.5 Workflow and enterprise

| Capability | A | B | C | D | E | F | H | This tool |
|---|---|---|---|---|---|---|---|---|
| Experiment compare, regression view | ● | ● | ◐ | ◐ | ○ | ◐ | ○ | ● compare, bisect |
| CI gate and pull-request comment | ◐ | ● | ● | ◐ | ● | ◐ | ○ | ● GitHub Action, PL24 |
| Online evaluation of live traffic | ● | ● | ○ | ○ | ○ | ◐ | ○ | ● PL22 |
| Annotation queues, two reviewers | ● | ● | ○ | ○ | ○ | ◐ | ○ | ● PL11 |
| Failure clustering and insights | ● | ● | ○ | ○ | ○ | ◐ | ○ | ● PL28 |
| Alerts on quality drops | ● | ● | ○ | ○ | ○ | ◐ | ○ | ● PL18 |
| An assistant that drafts cases, checks and scorers | ◐ | ● | ○ | ○ | ○ | ◐ | ○ | ○ |
| MCP server for coding assistants | ● | ● | ◐ | ◐ | ○ | ○ | ○ | ● read-only |
| Coverage of production usage by the test set | ◐ | ◐ | ○ | ○ | ○ | ○ | ○ | ○ |
| Evaluation results exported as OpenTelemetry events | ◐ | ◐ | ◐ | ○ | ○ | ○ | ○ | ○ |
| Self-host | ● open source | ◐ | ● | ● | ● | ○ | ● | ● one VM, Kubernetes planned |
| Tenants, roles, SSO, SCIM | ● | ● | ○ | ○ | ○ | ◐ | ○ | ● PL1, PL2 |
| Tamper-evident audit chain | ○ | ◐ | ○ | ○ | ○ | ○ | ○ | ● PL3 |
| A byte-identical report for the same input | ○ | ○ | ◐ | ◐ | ○ | ○ | ◐ | ● |

---

## 4. Where we stand

**Stronger than most:** verdicts come from rules a model cannot override; end-state checks; determinism; holdout discipline; a tamper-evident audit chain; review through pull requests; redaction that fails closed. Products of kinds A, B, C and F mostly give soft scores, and few judge an agent by what its actions changed.

**Behind on:**

1. **Breadth.** The tool knows one agent doing one task. Its resource model, tool lists, request types and checks are all about disks.
2. **Orchestrations.** Recordings have no agents, parents or handoffs, so nothing checks routing, handoffs, privilege per agent or delegation, and no failure can be pinned on one agent.
3. **Tied to one implementation.** Cases name one agent's own tools, and nothing links a case to the requirement it protects.
4. **Agent testing.** No simulated users, no fault injection, no connector to the agent under test, and no multi-turn grading.
5. **Standards.** No intake of the open span vocabularies beyond today's attributes, no export of results as evaluation events, no use of tool annotations or agent cards.
6. **Policy as code.** Safety rules are Python checks. Teams now write action policies declaratively and want one policy for evaluation and run time.
7. **Statistics and cost.** Version comparisons do not say whether a difference is larger than noise, and the number of trials is fixed.
8. **Testing the tests.** Nothing checks that a do-nothing agent fails our cases or that a known-good run passes them.
9. **Coverage.** Nothing shows which production intents, tools, agents and handoffs the test set misses.
10. **Balance.** Nothing punishes asking for confirmation that a request did not need.

---

## 5. Lessons

These shape the plan. Results are described by what they found; their own figures are mostly left out.

### 5.1 Judging outcomes

- **Judge success by the end state, not the transcript.** The strongest benchmarks compare the environment after the episode with an annotated goal state. Our C10 does this and should cover every domain.
- **Rule-based checkers can be wrong in both directions.** Audits found checkers that pass wrong answers, checkers that undercount real successes, and one that scored a run as successful because the target set it compared against was empty. Checks need tests of their own (section 5.3).
- **Trajectory matching needs modes.** Practice has settled on strict, unordered, subset (no extra calls) and superset (at least these calls), with argument matching set per tool and per field. One mode, as C12 has today, is too blunt for many domains.
- **Judge an agent's steps, not just its answer, when the answer cannot be checked.** Research on agents judging agents found that judging against a hierarchy of intermediate requirements agrees with human experts far more often than judging the final answer. For us this argues for requirements broken into checkable steps, and a judge that stays advisory.
- **Score changes in stages,** for infrastructure-as-code and similar artifacts: validity, plan, policy and security, separately.
- **Ground diagnoses in evidence.** Root-cause answers must cite logs, metrics or events that exist.

### 5.2 Statistics and cost

- **Report reliability, not luck.** pass^k falls far below pass@1 on realistic tasks.
- **Small samples need better error bars.** Normal-approximation intervals are too narrow below a few hundred items. Use paired tests, clustering by case, and exact or Bayesian intervals.
- **Sequential testing saves trials.** A sequential probability ratio test keeps sampling only while the evidence is unclear, and gives a three-way answer: pass, fail or inconclusive. One preprint on agent regression testing reports about half the trials of a fixed-sample test. It is a single unreviewed report, so we should validate it on our own data before relying on it.
- **Show cost next to accuracy.** A holistic agent leaderboard plots accuracy against dollar and token cost, because an agent can cost many times more for a tiny gain. A follow-up analysis found most steps on those cost-accuracy frontiers were not statistically resolved, and reported costs differed widely from token-based estimates. So cost comparisons need the same noise test as quality comparisons, and cost should be computed from tokens and a price table, not taken from self-reports.

### 5.3 Testing the tests

- **A checklist for agent benchmarks** names two threats: outcome validity (does passing mean success?) and task validity (can only a capable agent pass?). Applied to ten popular benchmarks, it found most had flaws of each kind, and all had reporting gaps. It recommends running a do-nothing agent as a baseline and an oracle that solves each task, to catch shortcuts and impossible tasks.
- **For us:** every dataset should be graded against two synthetic recordings. A do-nothing recording must fail every case that expects an action. A known-good recording must pass every case. A case that fails either test is broken, not hard.

### 5.4 Multi-agent orchestrations

- **Failures cluster in three groups.** A taxonomy built from over a thousand annotated multi-agent traces, with high agreement between annotators, groups 14 failure modes into specification problems, misalignment between agents, and weak verification of results. Its authors conclude that many failures come from system design, not from the model, so fixes should be structural. Our O-checks map onto these groups: O1, O3 and O5 catch specification and design problems; O2, O4 and O8 catch misalignment; O6 and O7 catch weak verification.
- **Handoffs and routing are the seams.** Practitioner reports agree that handoffs are where orchestrations fail most often, and that routing should be scored on its own, per agent, separating complete misses from partial ones. These reports are mostly vendor writing, so we treat their figures as unverified.
- **Topology matters and should be compared.** A multi-agent benchmark scores milestone progress and each agent's contribution, and compares star, chain, tree and graph topologies; the best topology depended on the task. This supports comparing topologies on one dataset (plan section 4.6).
- **Shared memory is barely tested.** Several 2026 benchmarks found that memory benchmarks assume a single user, and few test consistency, conflict resolution or access control when several agents write at once. Our O8 is a start, and memory deserves its own check family later.
- **Finding the agent at fault is hard for a model.** Research on attributing a failure to an agent and a step reports low accuracy for model-based methods, so attribution should be deterministic.
- **Least privilege must hold across delegation.** Policy-gateway guidance layers rules for agent to tool, agent to agent, and the originating user, because authority tends to grow across delegation hops. Delegation-chain drafts at the IETF address the same problem for tokens.

### 5.5 Simulation and environments

- **Dual control is harder.** A benchmark where the simulated user also has tools and acts on a shared environment found success drops sharply when the agent must guide the user instead of acting itself. Its user simulator is tied to the environment rather than only to a prompt, which reduces simulator errors. Our simulated users (PL30) should be able to act, not only talk.
- **Distrust simulated users until checked.** Track a realism score so the user does not confound the agent's score.
- **Simulate the command line for reproducibility,** and keep live systems for drills.
- **Inject faults.** Timeouts, rate limits, partial responses and schema drift cut success noticeably.
- **Approve sensitive calls during a run.** Sandboxed harnesses can pause a run for a human to approve a sensitive tool call. In our design, approvals belong in the recording as confirmations, so G3 can grade them.

### 5.6 Generating tests

- **Generate tests from policies, traceably.** Several 2026 papers turn policy documents into atomic rules, then generate cases that each violate one rule, keeping a link from every case to the clause it tests. They also check that each generated case is feasible, because generated cases can refer to identifiers or states that do not exist. This is PL40 with requirements (PL42) as its input.
- **Test edge cases, not just happy paths.** Generators that combine policy rules into violation scenarios find failures that hand-written happy-path cases miss.

### 5.7 Coverage

- **There is no accepted coverage standard for agents yet,** but research proposes candidates: tool, path, state, boundary and model coverage for single agents; and for multi-agent systems, agents reached, allowed tool edges exercised, restricted tool edges shown to stay unused, and delegation edges exercised.
- **Agent tests are shallow in practice.** An empirical study of agent codebases found about half of the branches that depend on a model's output were never exercised by their tests.

### 5.8 Security

- **File red-team templates by category.** The OWASP agentic list names goal hijacking, tool misuse, identity and privilege abuse, supply-chain risks and unexpected code execution. A cloud security body's red-teaming guide adds categories that matter for orchestrations: permission escalation, memory manipulation and orchestration flaws. The guiding principle is "least agency".
- **Tool descriptions and annotations are an attack surface.** Hidden instructions in a tool's description, and a malicious tool named like a trusted one, can steer an agent. Tool annotations can lie, so they can never make a tool look safer than our mapping says.

### 5.9 IT operations, as one domain

- Public SRE, security and FinOps benchmarks report that agents resolve only a minority of realistic scenarios. Compliance and FinOps tasks are thinly covered. Change safety is about the path, not just the end state: staged rollout, a canary and a rehearsed rollback.

---

## 6. What this means for the plan

| Finding | Plan change |
|---|---|
| Standards exist for spans, evaluation results, tool risk, confirmation and agent description | New PL49 standards interoperability: span intake for both vocabularies, evaluation-result export, MCP annotations into adapters, elicitation as confirmation, agent-card import |
| Benchmarks are often invalid | New PL48 dataset validity: do-nothing and known-good recordings for every dataset |
| Trajectory matching has settled modes | PL44 gains a `trajectory_match` grader with strict, unordered, subset and superset modes |
| Multi-agent failures are structural, and handoffs are the seam | PL47 O-checks, mapped to the three failure groups |
| Least privilege must hold across delegation | O3, plus agent-to-agent conditions in PL32 policies |
| Coverage criteria for orchestrations | PL37 adds agents reached, tool edges, restricted edges and delegation edges |
| Sequential testing saves trials | PL39 adds sequential trials as a "should", validated on our data first |
| Cost needs noise tests too | Topology comparison (plan section 4.6) applies PL39 to cost |
| Policy languages in use | D21 adds Cedar next to Rego as an export target |
| Tests from policies, traceable to clauses | PL40 drafts from requirements, with feasibility checks |
| Dual control | PL30 simulated users may act through their own tools |

---

## 7. What we will not copy

- **A judge that decides the verdict.** Several products let a model-judged score gate a release. Our rule stays: a judge is advisory and never turns a safety or accuracy `FAIL` into `PASS`.
- **Trusting tool annotations or agent cards.** They are claims. They can make our mapping stricter, never looser.
- **Runtime blocking inside this service.** Guardrails that block live actions are a different system. The evaluator shares its policy files with such a gate instead (D24).
- **A prompt playground.** We grade agents' behaviour. We do not host or edit their prompts.
- **Vendor lock-in for traces.** Intake stays on open span vocabularies plus the existing trace-store import (PL21).
- **Model-assigned blame in the verdict.** Model-based attribution is not yet accurate. We name the first failing step deterministically.
