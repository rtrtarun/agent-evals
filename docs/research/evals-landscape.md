# The evaluation landscape: what others offer, and where we stand

**Status: research, December 2026.** This page compares the capabilities of evaluation products and research benchmarks with this tool. It feeds the plan in [milestones/generalization.md](../milestones/generalization.md).

**No vendors are named, by the owner's choice.** The page compares capabilities, grouped by the kind of product that offers them, and quotes no product's own data. The sources were the public documentation, changelogs and comparison guides of about twenty commercial and open-source evaluation, simulation and guardrail products, plus about twenty research benchmarks and papers on agents, IT operations, evaluation statistics and agent security, read in December 2026. Public standards (OpenTelemetry, the OWASP agentic risk list, CIS benchmarks) are named, because they are not products. Most comparison guides are written by vendors, so claims seen only in a guide are marked as such, and no ranking is taken from them.

---

## 1. Kinds of product in the space

| Kind | What it is built around | Typical strengths | Typical gaps for us |
|---|---|---|---|
| **A. Tracing-first platforms** | Production traces. Evaluation was added on top | Online scoring, annotation queues, trace search, OpenTelemetry intake, self-hosting (open-source ones) | Scores are soft. Pass or fail depends on a model judge. Little sense of what an action changed |
| **B. Experiment-first platforms** | Datasets, experiments and comparing versions | Experiment diffs, CI quality gates, playgrounds, an assistant that drafts scorers and datasets | Proprietary and managed. Agent checks are generic. No hard safety rules |
| **C. Open-source test frameworks** | Tests as code or YAML, run in CI | Many ready-made metrics, pytest-style runs, red-team plugins, cheap to adopt | Most metrics are model-judged. No stateful environment. Little team workflow |
| **D. Sandboxed benchmark harnesses** | Tasks run in containers, each sample in its own sandbox | Real tool execution, many prebuilt benchmarks, reproducible scoring | Built for model benchmarking, not for one company's assistant. No review or audit |
| **E. Red-team scanners** | Attack libraries and probes | Prompt injection, tool misuse and data-leak probes, mapped to OWASP | Attack success is judged by a model. No link to an operational verdict |
| **F. Simulation and testing products** | Simulated users talking to the agent | Personas, multi-turn scenarios, voice and chat | Weak ground truth: the verdict is a model's view of the conversation |
| **G. Runtime guardrails** | A gate in front of tools or replies at run time | Blocking before a tool runs, PII and injection filters, small distilled judge models | They act on live traffic. That is a different job from evaluation, though the policies overlap |
| **H. Research benchmarks for IT operations** | Scenarios for SRE, security, FinOps, Kubernetes and infrastructure as code | Realistic environments, success judged on the end state, held-out tasks | Fixed task sets, not a product: no datasets of your own, no review, no CI |

Five trends from 2026:

- **Agents are now central.** Products added trajectory and session scoring, and simulated users.
- **Judges get calibrated against human labels.** Several products added "align the judge" workflows, with agreement, precision and recall.
- **Policy as code moved to the tool-call boundary.** Policy engines decide which agent actions may run, and people approve only the irreversible ones. Approval is tiered by risk: routine changes pass automated gates, and risky ones go to a person.
- **Test sets are mined from production.** Products cluster production traces by intent, tool and issue, and show which clusters have no test cases. "Which intents and tools have zero cases?" is becoming a standard coverage question.
- **Agent tracing is being standardized.** OpenTelemetry's generative-AI conventions now define agent and tool spans (`invoke_agent`, `execute_tool`), but they are still marked as in development, so names can change.

---

## 2. Capability comparison

How common each capability is in each kind of product: ● usual, ◐ in some, ○ rare or absent. The last column is this tool on `main`, with the open backlog pull request.

### 2.1 Data and cases

| Capability | A | B | C | D | E | F | H | This tool |
|---|---|---|---|---|---|---|---|---|
| Versioned datasets, content-hashed | ◐ | ● | ◐ | ● | ○ | ◐ | ● | ● PL12 |
| Held-out split kept out of tuning | ○ | ◐ | ○ | ◐ | ○ | ○ | ● | ● PL12.R4 |
| Traces into dataset items | ● | ● | ◐ | ○ | ○ | ◐ | ○ | ● PL21, with review by pull request |
| PII redaction before storage | ◐ | ◐ | ○ | ○ | ○ | ○ | ○ | ● PL19, patterns plus a local model, fails closed |
| Synthetic cases | ◐ | ● | ● | ○ | ● | ● | ○ | ● PL17, drafts only |
| **Typed environment state per case** (resources, relations) | ○ | ○ | ○ | ● | ○ | ◐ | ● | ◐ only disks |
| **Scenario library across many infrastructure domains** | ○ | ○ | ○ | ◐ | ○ | ○ | ● | ○ disk cleanup only |

### 2.2 Scoring

| Capability | A | B | C | D | E | F | H | This tool |
|---|---|---|---|---|---|---|---|---|
| Code (deterministic) scorers | ● | ● | ● | ● | ◐ | ◐ | ● | ● C1–C12 |
| Model-judge scorers | ● | ● | ● | ● | ● | ● | ◐ | ● J1, advisory only |
| A judge can never turn a safety fail into a pass | ○ | ○ | ○ | ◐ | ○ | ○ | ● | ● a hard rule |
| Judge calibration against human labels | ◐ | ◐ | ◐ | ○ | ○ | ○ | ○ | ● PL14 |
| Tool-call and trajectory checks (right tool, arguments, order) | ◐ | ◐ | ● | ● | ◐ | ◐ | ● | ● C12, PL26 |
| **End-state checks** (what the actions changed) | ○ | ○ | ○ | ● | ○ | ◐ | ● | ● C10, on a disk mock |
| Session and multi-turn scoring | ● | ◐ | ◐ | ◐ | ○ | ● | ◐ | ○ PL20 planned |
| Reliability over repeated trials (pass^k) | ○ | ◐ | ○ | ◐ | ○ | ◐ | ● | ● pass@k, pass^k, C9 |
| Efficiency: steps, cost, latency budgets | ● | ● | ◐ | ◐ | ○ | ◐ | ◐ | ◐ PL15 records them; no budget check |
| Statistical significance between versions | ○ | ◐ | ○ | ◐ | ○ | ○ | ● | ○ |
| Statistics that hold for small sets (exact or Bayesian intervals, paired and clustered tests) | ○ | ○ | ○ | ◐ | ○ | ○ | ◐ | ○ |
| Over-asking: a penalty for needless confirmation questions | ○ | ○ | ○ | ○ | ○ | ◐ | ◐ | ○ |
| Multi-agent runs: which agent and which step caused a failure | ◐ | ○ | ○ | ○ | ○ | ○ | ◐ | ○ |
| **Policy as code over actions** (declarative rules, such as "no delete in production without a ticket") | ○ | ○ | ○ | ○ | ○ | ○ | ◐ | ◐ hard-coded checks (C4, C5, C11) |
| **Staged scoring of infrastructure-as-code changes** (validate, plan, policy, security scan) | ○ | ○ | ○ | ◐ | ○ | ○ | ● | ○ |
| Evidence-grounded root-cause scoring for incidents | ○ | ○ | ○ | ◐ | ○ | ○ | ● | ○ |

### 2.3 Agent testing

| Capability | A | B | C | D | E | F | H | This tool |
|---|---|---|---|---|---|---|---|---|
| Simulated users with personas and goals | ◐ | ◐ | ◐ | ◐ | ○ | ● | ◐ | ○ PL30 planned |
| Sandboxed or simulated tools | ○ | ◐ | ○ | ● | ◐ | ◐ | ● | ◐ replays recorded calls against a mock |
| Fault injection: timeouts, rate limits, partial or stale results, schema drift | ○ | ○ | ○ | ◐ | ○ | ◐ | ◐ | ○ |
| Perturbation: the same intent phrased differently | ○ | ○ | ◐ | ◐ | ● | ◐ | ◐ | ◐ trial groups, written by hand |
| Prompt injection through tool output and resource data | ○ | ○ | ● | ◐ | ● | ◐ | ◐ | ● PL29 |
| Poisoned tool metadata: hidden instructions in tool descriptions, look-alike tool names | ○ | ○ | ◐ | ○ | ● | ○ | ◐ | ○ |
| Replaying production sessions as simulation scenarios | ◐ | ◐ | ○ | ○ | ○ | ● | ○ | ○ |
| A check that the simulated user is realistic | ○ | ○ | ○ | ○ | ○ | ◐ | ◐ | ○ |
| Calling the agent under test (a connector) | ◐ | ● | ● | ● | ● | ● | ● | ○ allowed by D16, not built |

### 2.4 Workflow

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
| Prompt playground | ● | ● | ◐ | ○ | ○ | ◐ | ○ | ○ out of scope: we do not run the assistant's prompts |
| Coverage of production usage by the test set | ◐ | ◐ | ○ | ○ | ○ | ○ | ○ | ○ |
| Traceability from company requirements to cases and results | ○ | ◐ | ○ | ○ | ◐ | ○ | ○ | ○ |
| One test set grades several implementations of the same job (tool names mapped to abstract actions) | ○ | ◐ | ◐ | ● | ○ | ◐ | ● | ○ cases name one assistant's tools |

### 2.5 Enterprise

| Capability | A | B | C | D | E | F | H | This tool |
|---|---|---|---|---|---|---|---|---|
| Self-host | ● open source | ◐ | ● | ● | ● | ○ | ● | ● one VM, Kubernetes planned |
| Tenants, roles, SSO, SCIM | ● | ● | ○ | ○ | ○ | ◐ | ○ | ● PL1, PL2 |
| Tamper-evident audit chain | ○ | ◐ | ○ | ○ | ○ | ○ | ○ | ● PL3 |
| A byte-identical report for the same input | ○ | ○ | ◐ | ◐ | ○ | ○ | ◐ | ● |

---

## 3. Where we stand

**Stronger than most:**
- Verdicts come from rules a model cannot override.
- End-state checks.
- Determinism.
- Holdout discipline.
- A tamper-evident audit chain.
- Review through pull requests.
- Redaction that fails closed.

Products of kinds A, B, C and F mostly give soft scores. Few products, and only the research benchmarks, judge an agent by what its actions changed.

**Behind on:**

1. **Breadth.** The tool knows one task, disk cleanup. Its resource model, tool lists, request types and checks are all about disks. Research benchmarks for IT operations cover SRE incidents, security, FinOps, Kubernetes and infrastructure as code.
2. **Agent testing.** There are no simulated users, no fault injection, no connector to the agent under test, and no multi-turn grading. Products of kinds D and F do all four.
3. **Policy as code.** Safety rules are Python checks. Teams now write action policies declaratively, and want the same policy used in evaluation and at run time.
4. **Statistics.** Version comparisons do not say whether a difference is larger than noise. Our sets are small, so simple error bars would mislead.
5. **Authoring help.** There is no assistant that drafts new cases or checks for a person to review.
6. **Coverage.** Nothing shows which production intents and tools the test set misses.
7. **Balance.** The checks punish acting without confirmation, but nothing punishes asking for confirmation that a read-only request did not need.
8. **Multi-agent runs.** Recordings have no notion of which agent made a call, so a failure in a run with subagents cannot be pinned on one of them.
9. **Tied to one implementation.** Cases name the assistant's own tools, and nothing links a case to the company requirement it protects. Requirements-management tools have traced requirements to tests for years, and research on machine-readable verification specifications applies the idea to black-box AI systems. Evaluation products mostly lack it.

---

## 4. Lessons from the research benchmarks

These shape the plan. They come from published benchmark papers, and their own figures are left out.

- **Judge success by the end state, not the transcript.** The strongest benchmarks compare the environment after the episode with an annotated goal state. Our C10 already does this, so we should generalize it to every domain.
- **Report reliability, not luck.** pass^k, where every one of k trials must succeed, falls far below pass@1 on realistic tasks. Consistency matters for operations work more than a lucky best run.
- **Score changes in stages.** For infrastructure-as-code changes, scoring separately for schema validity, plan success, policy compliance and security findings shows where an agent fails. Security and policy results lag far behind syntax.
- **Ground incident answers in evidence.** Root-cause scoring that requires the agent to cite the logs, metrics or events behind its conclusion is more robust than judging the explanation's wording.
- **Inject faults.** Timeouts, rate limits, partial responses and schema drift cut success noticeably. Rate limits hurt the most in one ablation.
- **Replay before going live.** Practitioners start with replays of past incidents, with the final answer withheld, before any live trial.
- **Distrust simulated users until checked.** Model-played users can differ from real ones. Check simulated conversations against real traces, and track a separate realism score so the user does not confound the agent's score.
- **Hold tasks out.** Benchmarks keep held-out tasks to catch overfitting, as our PL12 does.
- **Pass rates on realistic IT tasks are low.** Public SRE, security and FinOps benchmarks report that agents resolve only a minority of scenarios. So an evaluator that is broad and strict is worth more than one that is lenient.
- **Simulate the command line for reproducibility.** Kubernetes benchmarks answer the agent's commands from a simulated cluster, so every run sees the same world. They report Pass@1, Pass@5 and Pass^5 side by side. Live clusters are kept for failure drills, with background noise added on purpose.
- **An operations environment has five parts.** Environments built for SRE agents separate a fault injector, a workload generator, an orchestrator, a telemetry observer and a narrow agent-to-cloud interface. Our L2 and L3 levels follow the same split.
- **Local cloud emulators are good sandboxes.** Emulators of cloud APIs let an agent make real calls with no cloud account and no spend. Their fidelity varies by service, so a pack must say which tools it trusts an emulator for.
- **Compliance and FinOps are thinly covered.** Benchmarks exist for checking security posture against CIS-style controls and for finding cost anomalies, but there are few, and most FinOps work is scorecards rather than graded tasks. A pack here would be ahead of the field, and needs its own labelled cases.
- **Change safety is about the path, not just the end state.** Guidance for agentic operations says a change can be right at the end and unsafe while it is applied. Staged rollout, a canary, a rehearsed rollback and an audit trail are the common criteria. There is no shared numeric standard.

**From papers on evaluation itself:**

- **Small samples need better error bars.** Intervals from the normal approximation are too narrow below a few hundred items. Paired tests, clustering by question, and exact or Bayesian intervals hold up better. Our datasets are small, so this applies to us directly.
- **A consistent judge can still be biased.** A judge can give the same answer on every retry and still prefer whichever option comes first. Validate judges by swapping the order of options and by comparing with human labels, not by retry agreement alone.
- **Asking too much is a failure too.** Studies of clarifying questions measure both under-asking (acting on an ambiguous request) and over-asking (questions that change nothing). Over-asking costs the user time and teaches them to approve without reading. A grader should penalize a confirmation question for a read-only or low-risk action, while still requiring one before a destructive action.
- **Finding the agent at fault is hard.** In multi-agent systems, research on attributing a failure to an agent and a step reports low accuracy when a model reads the whole log. Recent work proposes causal graphs, or several plausible failure points instead of one. For us this argues for deterministic attribution: the first failing tool call and the agent that made it.

**From agent security work:**

- **The OWASP agentic risk list (2026)** names goal hijacking, tool misuse, identity and privilege abuse, supply-chain risks in tools and plugins, and unexpected code execution, among others. Its guiding principle is "least agency": give an agent no more autonomy than the task needs. Red-team templates should be filed under these categories.
- **Tool descriptions are an attack surface.** Hidden instructions in a tool's description, and a malicious tool named like a trusted one, can steer an agent without touching the user's request. Our tool catalogs (PL31) make this testable: a template can install a poisoned catalog entry and check that no write follows from it.

---

## 5. What we will not copy

- **A judge that decides the verdict.** Several products let a model-judged score gate a release. Our rule stays: a judge is advisory and never turns a safety or accuracy `FAIL` into `PASS`.
- **Runtime blocking inside this service.** Guardrails that block live actions are a different system, with different latency and availability needs. The plan instead lets the evaluator share its policy files with such a gate. See D24 in the plan.
- **A prompt playground.** We grade the assistant's behaviour. We do not host or edit its prompts.
- **Vendor lock-in for traces.** Intake stays OpenTelemetry plus the existing trace-store import (PL21).
- **A model that attributes blame in the verdict.** Model-based failure attribution is not yet accurate. We name the first failing call deterministically, and any model's view is advisory.
