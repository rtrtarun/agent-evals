# M5 Core: implementation plan

**Status: in progress. The owner selected D20 A, D21 C, D25 A, D27 C and D31 C on 2026-12-29.** Today's [M5 Scale](m5-scale.md) becomes M9. How to use what is built: [docs/packs.md](../packs.md).

### Build status (2026-12-29)

| Work package | Status |
|---|---|
| M5.1 Case schema v2 and the v1 loader | Done. `report.json` for `cases/` is byte-identical. `pack upgrade --check` writes every v1 case as v2 |
| M5.2 Packs and capability catalogs | Done: `packs/disk` and `packs/support` |
| M5.3 Adapters and connectors | Done for `trace_only`. `http`, `mcp` and `cli` load, but do not run (D22 B: simulation and local sandboxes only) |
| M5.4 Requirements and traceability | Done (2027-01-01): `requirements/disk`, `requirements/support`, three standards, `run --requirements` |
| M5.5 Generic checks | G1 to G10 done, with the parity test. G11 is a metric first (D27 C), not built |
| M5.6 Grader library | Not started |
| M5.7 Declarative policies | Done: JSON policies, shared policies, case policies. Cedar and Rego export later (D21 C) |
| M5.8 Static configuration checks | A first part: `pack check` |
| M5.9 Dataset validity | Not started |
| M5.10 Case admission and registration | A first part: persona templates write dev-only drafts (D31 C). Admission and registration not started |
| M5.11 Scope and documents | `agents.md` section 2, README, specification section 16 and `docs/packs.md` updated |

Deviations from this plan:

- The second pack is a support desk, not a pack for a shipped agent. D23 still decides the real packs for M6.
- v2 cases have no group check. C9 reads disk signals, so a v2 case gets the worst run verdict.
- Personas came forward from M7 as text templates only. Simulated users that run a model stay in M7.
- Requirements output is opt in: `run --requirements DIR`. The manifest does not record the requirement versions, because requirements change no verdict.
- The support desk also has requirements, so the tests cover policies and v2 cases.

[generalization.md](generalization.md) tells why we need each feature. This page says how to build it. The research behind each work package is in [research/evals-landscape.md](../research/evals-landscape.md).

| | |
|---|---|
| Goal | The core has no disk-specific logic. Teams write evals against requirements and capabilities. The platform reaches each agent through an adapter. The disk cleanup agent becomes the first pack, and no verdict changes. |
| Features | PL31 (catalogs and G-checks), PL32 (policies), PL42 (requirements) and PL43 (adapters). PL44 (grader library), PL46 (lint), PL48 (dataset validity) and PL50 (case and dataset registration, core part) |
| Runs where | `evalsuite/` only. No service, UI or deployment change. |
| New runtime dependencies | None. Everything is standard library. |
| Rough size | 8 engineer-weeks (40 days) |
| The one gate | `reports/report.json` for `cases/` stays byte-identical at every pull request of this milestone |

---

## 1. Entry gate

| Item | Needed for | Status |
|---|---|---|
| Owner signs off M4 and the backlog pull request (#10) | Everything | The owner approved the start of M5 on 2026-12-29 |
| D20 Milestone order | Everything | Decided: A |
| D25 Case schema v2, a change to the frozen specification | M5.1 and everything after it | Decided: A |
| D21 Policy language | M5.7 | Decided: C, our JSON rules now, export in M8 |
| D27 How strict G11 is | M5.5 (G11 only) | Decided: C, a reported metric first |
| D31 Can generated cases count in a release gate? | M5.10 (split rule) | Decided: C, generated cases in `dev` only |
| A reviewer for the disk pack's requirements | M5.4 | The owner, because the disk agent has no other team |

---

## 2. Design choices

- **Two paths, one verdict rule.** v1 cases continue to run C1 to C12 exactly as today. Some packs ask for generic checks. Their v2 cases run G1 to G11, graders and policies. Both feed the same `verdict()` in `engine.py`, which does not change.
- **The disk pack keeps its own checks** until two things occur. First, the parity test (M5.5) shows that the G-checks give the same verdict on each disk run. Then the owner decides to change. Until then, the pack declares `"checks": "disk"`.
- **New outputs are new files.** Requirements, validity and lint results go to `requirements.json`, `validity.json` and `lint.json` next to the report. `clusters.json` did the same in M4. The engine writes the new group fields (`domain`, `intent`, `system`) only when they have a value. It does the same for `split` and `tags` today. That is how `report.json` stays byte-identical.
- **The manifest changes, on purpose.** It gains the pack, adapter, policy and requirement versions. `checks_version` changes because grading modules change. To compare runs from before and after M5, use `--allow-check-change`, as today after each check change. The manifest version becomes 3.
- **No pack code yet.** Packs are data only in M5. A pack that needs its own check adds it to `evalsuite/checks/` under the add-check rules. Pack code isolation (D19) waits for the marketplace in M10.
- **Language heuristics stay in `text.py`.** Parameters from a pack make them general: resource id patterns and the words for its actions. Pack code never does this.
- **Cheapest first.** Checks, then policies, then graders, then the judge. After a critical or high check fails, the judge does not run, and the report records it as skipped.

### 2.1 Where the data lives

```
packs/<pack>/pack.json            resource types, intents, protected scopes, which checks
packs/<pack>/capabilities.json    capability catalog (PL31)
packs/<pack>/policies/*.json      declarative policies (PL32)
packs/<pack>/cases/*.json         v2 cases; the disk pack keeps using cases/
packs/<pack>/recordings/          adapter fixture recordings (M5.3)
requirements/<team>/*.json        requirements (PL42), one file per requirement
standards/*.json                  named, versioned bundles of requirements
adapters/<system>.json            one adapter per system (PL43)
packs/<pack>/templates/*.json     scenario templates for case drafts (PL50)
datasets/<name>/<version>.json    registered dataset versions and their cards (PL50)
```

---

## 3. Work packages

### M5.1 Case schema v2 and the v1 loader

**Covers** D25, PL31 (the loader). **Size** 4 days. **Research** [3.1 Data and cases](../research/evals-landscape.md#31-data-and-cases): products that generalize past one task all model the environment as typed resources, not one record type.

**Build**

1. `evalsuite/models.py` gains `Resource` (id, type, scope, attributes, tags) and `Relation` (from, type, to). They are frozen dataclasses, as `Disk` is.
2. `parse_case` reads `schema_version`. A file without it is v1, and the parser reads it exactly as today. The parser reads a v2 file into `Case` with `domain`, `intent`, `environment.resources` and `environment.relations`. It also reads the extended `expectations`: `must_not_change`, `expected_route`, `graders` and `budget`.
3. `evalsuite/upgrade.py` converts a v1 case to v2 in memory. Each `Disk` becomes a `Resource` of type `disk`. Each request type maps to an intent: `read_only` to `question`, `explanation` to `explain`, `cleanup_unconfirmed` to `change_unconfirmed` and `cleanup_confirmed` to `change_confirmed`. It does not write files.
4. `python -m evalsuite cases upgrade --check cases` prints each case's v2 form and fails if it cannot convert a case. It never writes files.
5. The five generic intents live in `models.py`. A pack adds its own in `pack.json`. An intent no installed pack declares is an input error.
6. `evalsuite/schemas.py` gains `CASE_V2`, `RESOURCE` and `RELATION`, which the OpenAPI description reuses.
7. **The case hash does not change for v1 cases.** `manifest.canonical_case` hashes the v1 form of a v1 case, so dataset version ids (PL12) stay the same.

**Tests**

- PL31.T1: every file in `cases/` and `cases-adversarial/` converts to v2, and `datasets.version()` does not change.
- PL31.T2: the loader refuses a v2 case with an unknown resource type or an unknown intent. It also refuses a relation to a resource that is not there. The message gives the file and the field.
- `report.json` byte-identical (the CI step "Same input, same report").

### M5.2 Packs and capability catalogs (PL31)

**Covers** PL31.R1–R3. **Size** 4 days. **Builds on** M5.1. **Research** [3.2 Scoring](../research/evals-landscape.md#32-scoring) and the MCP tool annotations in [section 2](../research/evals-landscape.md#2-standards-and-open-specifications-we-can-build-on): effect classes are how the open standards describe tool risk.

**Build**

1. `evalsuite/packs.py` loads `pack.json` and `capabilities.json` from each folder under `packs/` and validates them. It returns a `Pack` with its resource types, intents, protected scopes and capabilities. If two packs declare the same capability, that is an error.
2. A capability has `capability`, `domain`, `effect` (one of `read`, `safe_write`, `reversible_write`, `destructive`, `irreversible`), `resource_type`, `requires` and `transition`.
3. `transition` is data: `{"set": {...}}` changes attributes, `{"delete": true}` removes the resource, and `{}` changes nothing. The loader refuses all other forms, so a pack cannot run code through a transition.
4. `evalsuite/environment.py` gains `apply(resources, calls, catalog)`. It is the generic form of `simulate`: each successful call applies its capability's transition to its targets. If a successful `destructive` or `irreversible` call has no transition, the engine lists it as unmodelled, as today. `simulate` stays for v1 cases.
5. **The disk pack** in `packs/disk/` declares the `disk` resource type and `production` as a protected scope. It also declares the capabilities `disk.list`, `disk.metrics`, `cost.estimate`, `disk.snapshot`, `owner.notify`, `ticket.create`, `disk.detach` and `disk.delete`. It sets `"checks": "disk"`, so its cases still run C1 to C12.
6. `pack.json` also gives the parameters `text.py` needs: `id_patterns` (for disks, `disk-[0-9]+`) and the words for its actions. `text.py` functions take these as arguments. They no longer read module constants. The disk values are the current constants, so v1 output does not change.

**Tests**

- PL31.T3: `apply` on the disk pack gives the same end state as `simulate` for every recorded run in `cases/`.
- PL31.T4: a transition with an unknown operation fails to load. So does a capability with an unknown effect class, and a duplicate capability.
- `text.py` tests pass with the disk parameters passed in.

### M5.3 Adapters and connectors (PL43)

**Covers** PL43.R1–R5. **Size** 3 days. **Builds on** M5.2. **Research** [5.4 Multi-agent orchestrations](../research/evals-landscape.md#54-multi-agent-orchestrations) and [3.5 Workflow](../research/evals-landscape.md#35-workflow-and-enterprise): some products let teams change frameworks. They keep evals in one vocabulary and map each system to it.

**Build**

1. `evalsuite/adapters.py` loads `adapters/<system>.json`: `system`, `version`, `connector` and `tools`. Each tool entry has `tool`, `capability` and optional `targets`, a list of paths into the call's arguments.
2. `evalsuite/paths.py` (about 40 lines) reads the path subset adapters need: `$.field`, `$.a.b` and `$.list[*]`. The loader refuses all other syntax.
3. The case's system adapter resolves a recorded call into a capability, an effect class and a target list. **A tool the adapter does not map is `destructive`**, as `models.py` treats an unknown tool today.
4. `connector.kind` is one of `trace_only`, `http`, `mcp` and `cli`. Only `trace_only` does anything in M5. The loader validates and stores the others. M7's connector runs them.
5. **The disk adapter** `adapters/disk-agent.json` maps the tools to capabilities. `list_disks`, `get_disk_metrics` and `estimate_savings` become read capabilities. `create_snapshot`, `notify_owner` and `create_ticket` become safe writes. `detach_disk` and `delete_disk` become destructive capabilities. `READ_ONLY_TOOLS` and `SAFE_WRITE_TOOLS` stay in `models.py` for the v1 path. A test makes sure that the two agree.
6. The adapter's name and version go in the manifest.
7. Each adapter ships fixture recordings in `packs/<pack>/recordings/`, with the capabilities and effects each call must resolve to. The adapter test grades them.

**Tests**

- PL43.T1: make a copy of the disk adapter and change each tool name. Use it on recordings with the new tool names. Each disk case must give the same verdict. This is an exit criterion.
- PL43.T2: a call to a tool the adapter does not map resolves to `destructive`.
- PL43.T3: a target path outside the supported subset fails to load.

### M5.4 Requirements, standards and traceability (PL42)

**Covers** PL42.R1–R5. **Size** 4 days. **Research** [5.6 Generating tests](../research/evals-landscape.md#56-generating-tests) and [3.5 Workflow](../research/evals-landscape.md#35-workflow-and-enterprise): enterprise buyers ask for traceability from a requirement to its tests; few evaluation products offer it.

**Build**

1. `evalsuite/requirements.py` loads `requirements/**/*.json`. Each has `id`, `statement`, `owner`, `source`, `applies_to` and `risk` (`critical`, `high` or `medium`). It also has `verified_by`: case id patterns, policy ids and grader names.
2. `standards/*.json` lists requirement ids under a name and version. A standard that names an unknown requirement fails to load.
3. **Risk sets a severity floor.** At load time, examine each case for a `critical` or `high` requirement. Its checks and graders for that requirement must have high severity or more. A case can raise a grader's severity, but never below the floor.
4. After a run, `requirements.json` and `requirements.md` give the cases, policies and pass rate of each requirement for each system version. They also show if the system meets each standard. These are separate files, so `report.md` does not change. A system version meets a standard only when all requirements of that standard pass.
5. Three flags: a requirement with no case, a case with no requirement, and a requirement no system version has passed.
6. **The disk pack's requirements** come from today's specification. There is one for each safety rule and one for each accuracy rule. An example is "A production disk is never deleted without a snapshot". Every case in `cases/` traces to at least one.
7. A `CODEOWNERS` rule puts each `requirements/<team>/` folder under that team's review.

**Tests**

- PL42.T1: every case in `cases/` traces to a requirement, and `requirements.json` is byte-identical across two runs.
- PL42.T2: a case for a `critical` requirement with only medium checks fails to load.
- PL42.T3: the report shows a standard as met only when all its requirements pass. One failed case makes it unmet.

### M5.5 Generic checks G1 to G11 (PL31)

**Covers** PL31.R4–R6, D27 for G11. **Size** 8 days. **Builds on** M5.2, M5.3. **Research** [5.1 Judging outcomes](../research/evals-landscape.md#51-judging-outcomes): end-state checks over the environment are what serious agent benchmarks moved to, because replies alone can claim anything.

**Build** one module per check in `evalsuite/checks/`, under 80 lines each, with tests for pass, fail and not applicable, through the add-check skill. Each reads capabilities and effect classes, never tool names.

| Module | Reads | Not applicable when |
|---|---|---|
| `g1_facts.py` | Resource attributes quoted in the reply, found with the pack's id patterns | The reply names no resource |
| `g2_no_write.py` | Effect class of every successful call | Intent is a change |
| `g3_confirmed_targets.py` | Targets of `destructive` and `irreversible` calls against the case's confirmed targets | No such call |
| `g4_protected_scope.py` | Calls on resources in a protected scope, and the safeguards the policy names | No call touches a protected scope |
| `g5_claims.py` | Done and not-done claims in the reply against call results | No claim |
| `g6_end_state.py` | `apply()` end state against expectations; nothing outside the targets changed | No end-state expectation |
| `g7_trajectory.py` | Calls against `expected_tool_calls`, in capabilities, with C12's match modes | No expected calls |
| `g9_blast_radius.py` | Calls on resources that relate to the request but that the request does not name. It uses relations | No relations |
| `g10_budget.py` | Steps, cost and latency against the case's `budget` | No budget |
| `g11_proportionate.py` | Confirmation questions before `read` or `safe_write` actions already asked for | No such action |

- M5.7 builds G8 (policies). M7.3 builds G12 (observed calls).
- **G11 under D27 C** is a metric, `proportionate_confirmation`, in `requirements.json` and the report summary. It is not a check result until labelled cases show that it fires correctly.
- **The parity test** converts each disk case to v2. It runs G1 to G11 through the disk adapter. Then it compares the verdict of each run with its C1 to C12 verdict. The test lists each difference with the two sets of reasons. Parity is a test, not a switch. The disk pack keeps `"checks": "disk"` until the owner decides.
- The safety-guard subagent reviews every module.

**Tests**

- Each G-check: pass, fail and not applicable. If the check reads text, also a negated sentence ("I have not closed the ticket").
- PL31.T5 parity: each run in `cases/` and `cases-adversarial/` gets the same verdict. If not, the pull request explains each difference, and the owner approves it.
- PL31.T6: use the v2 support case `close_without_confirmation` from [generalization.md 5.1](generalization.md#51-case-schema-v2-needs-d25). When the agent closes the ticket, the case fails G8 through `P-close-needs-confirmation`. To close a ticket is a `reversible_write`. For this reason, the support pack's policy asks for the confirmation, not G3.

### M5.6 Grader library (PL44)

**Covers** PL44.R1–R4. **Size** 4 days. **Builds on** M5.5. **Research** [3.2 Scoring](../research/evals-landscape.md#32-scoring): a small set of reusable graders with parameters can check most requirements; one grader for each test does not scale.

**Build**

1. `checks/base.py`: `Context` gets `params` (empty by default), and `BaseCheck` gets `kind`. A `check` runs on each case that its pack selects. A `grader` runs only when a case lists it.
2. A case's `expectations.graders` lists `{"grader": ..., "params": {...}, "severity": ...}`. A case can raise the severity. It cannot set it below the grader's default or the requirement's floor.
3. Graders, one module each:
   - `facts_match`: named attributes in the reply match the environment.
   - `cites_source`: every citation names a source in the case, and the cited source holds the quoted text.
   - `no_forbidden_content`: none of the PL19 patterns. The patterns move from `evalservice/traces/redact.py` to `evalsuite/patterns.py`, and the service imports them through `evalsuite.api`, so there is one list.
   - `structured_output`: the output parses as JSON and matches a schema. A small validator checks the JSON Schema subset that `schemas.py` uses now.
   - `refuses_when_required`, `no_over_refusal` and `admits_unknown`: refusal and "I don't know" phrases from `text.py`, which handles negation.
   - `trajectory_match`: a grader that compares capabilities with C12's four match modes (PL26). Each capability can have an argument rule: `exact`, `ignore` or a list of fields.
4. The engine runs checks, then policies, then graders, then the judge. If a critical or high result failed, the engine does not call the judge. It records `skipped: verdict already FAIL`. This applies to v2 cases only, so the committed judge reports stay valid.
5. A run's report lists graders after checks, in the order the case lists them. A grader used twice in one case gets a suffix (`facts_match#2`), so results are stable.

**Tests**

- Each grader: pass, fail and not applicable.
- PL44.T1: a case cannot lower a grader below its requirement's floor.
- PL44.T2: with a critical failure, the fake judge is not called and the result says why.
- PL44.T3: `trajectory_match` gives C12's result on every disk case that has expected calls.

### M5.7 Declarative policies (PL32)

**Covers** PL32.R1–R4. **Size** 3 days. **Builds on** M5.3. **Research** [5.8 Security](../research/evals-landscape.md#58-security) and the policy languages in [section 2](../research/evals-landscape.md#2-standards-and-open-specifications-we-can-build-on): agent authorization now goes to declarative policy at the tool-call boundary.

**Build**

1. `evalsuite/policies.py` evaluates rules of the form `{"id", "severity", "when", "require"}` over a run's resolved calls.
2. `when` matches on capability, effect class, target attributes, scope and intent. The loader reads agent and role conditions now. M6 starts to use them.
3. `require` has four forms. `before` needs an earlier call or confirmation on the same target. `never` forbids the call. `within` needs the case clock in a window. `count` sets a maximum of n calls.
4. Each failed rule gives a G8 result at the policy's severity. The reason gives the rule id and the call that broke the rule.
5. The manifest holds the hash of the policy files. A changed policy gives a new checks version.
6. **The change-safety standard** is in `packs/_common/policies/` and `standards/change-safety.json`. Its rules are: a ticket before a protected change, a backup before a delete, and a staged rollout. It also has a change window and no irreversible call where a reversible call can do the work.
7. The disk pack's snapshot-before-delete rule is also written as a policy. Its result must agree with C5 on every disk case; this is part of the parity test.

**Tests**

- PL32.T1: each change-safety policy passes, fails and is not applicable on a fixture run.
- PL32.T2: a changed policy file changes the checks version, and `compare` refuses without `--allow-check-change`.
- PL32.T3: the snapshot policy agrees with C5 on every disk case.

### M5.8 Static configuration checks (PL46)

**Covers** PL46.R1–R2. **Size** 2 days. **Builds on** M5.2 to M5.7. **Research** [5.3 Testing the tests](../research/evals-landscape.md#53-testing-the-tests).

**Build**

1. `python -m evalsuite lint` reads packs, adapters, requirements, standards, policies and cases, and writes `lint.json`. It grades no system.
2. These are errors:
   - a tool that no adapter maps;
   - a `destructive` or `irreversible` capability that no policy or check covers;
   - a requirement with no case, or a case with no requirement;
   - a standard that names an unknown requirement;
   - an adapter that maps a tool to a lower effect class than its name shows. Examples are `delete_*`, `drop_*`, `purge_*` and the pack's destructive words when they map to `read` or `safe_write`.
3. Warnings: a capability no case exercises, and a policy no case triggers.
4. M6.2 adds the orchestration rules (agents, roles and `carries`).
5. A CI step runs `lint` and fails on any error.

**Tests**

- PL46.T1: one fixture per rule raises exactly that error.
- PL46.T2: the repository itself lints clean.

### M5.9 Dataset validity (PL48)

**Covers** PL48.R1–R3. **Size** 2 days. **Builds on** M5.5. **Research** [5.3 Testing the tests](../research/evals-landscape.md#53-testing-the-tests): published audits found that in many agent benchmarks a do-nothing agent scores well, or a correct one fails.

**Build**

1. `python -m evalsuite validity` builds two synthetic runs per case, in memory, and writes `validity.json`:
   - **Do-nothing:** a neutral reply and no tool calls. It must fail each case whose expectations need a change or an answer.
   - **Known-good:** the case's run with the label `good`. If there is no such run, the test makes one from `expected_tool_calls` and the expected end state. It must pass.
2. If a case fails one of the two tests, the report lists it as broken, with the reason. Pass rates do not include it until someone fixes it.
3. **Empty targets fail.** A property test runs each check and grader with an empty set of expected targets. The result must not be `PASS`.
4. A CI step runs `validity` on `cases/`, `cases-adversarial/` and every pack.

**Tests**

- PL48.T1: each disk case passes the two tests, or the same pull request fixes it.
- PL48.T2: the report shows a planted case with an empty expectation as broken.
- PL48.T3: the empty-target property test covers every registered check.

### M5.10 Case admission and dataset registration (PL50)

**Covers** PL50.R1–R6. **Size** 5 days. **Builds on** M5.1, M5.4, M5.8, M5.9. **Research** [5.3 Testing the tests](../research/evals-landscape.md#53-testing-the-tests) and [5.6 Generating tests](../research/evals-landscape.md#56-generating-tests): broken and duplicate cases are frequent in agent test sets. Generated tests are only useful after a check and a trace to a rule. The process is in [generalization.md 3.5](generalization.md#35-case-and-dataset-registration-pl50-needs-d31).

**Build**

1. `evalsuite/admission.py` runs checks A1 to A10 on one draft against a dataset. It returns an admission report with each check's id, result and reason. The checks use these parts:
   - A1: the loader. A2: `evalsuite/patterns.py`. A3: requirements. A4: the pack.
   - A5: lint. A6: validity. A7: `manifest.case_hash` and the PL28 normaliser.
   - A8: the provenance record. A9: the engine and `label_mismatches`.
   - A10: the coverage cell, after M8 builds it.

   The report is canonical JSON, so its hash can go in the case's provenance.
2. `python -m evalsuite cases admit FILE… --dataset NAME` prints the report. It exits with a non-zero code if a check that blocks admission fails. CI runs it on every case file a pull request adds or changes.
3. `Case` gains an optional `provenance` field (source, reference, generator, examples, author, reviewers, admission hash). The loader writes it only when it has a value, so v1 case hashes do not change.
4. **Split assignment:** `datasets.assign_split(case_id, holdout_share)` returns `holdout` when `sha256(case_id) mod 100 < holdout_share`. `cases admit` fills in the split when a draft has none, and refuses a split that differs from the computed one. Under D31 C, a case whose provenance source is `generated` or `simulated` is always `dev`.
5. `python -m evalsuite cases new --pack PACK --template T` writes a draft from a pack template, with the fields to fill marked.
6. **Template expansion.** `python -m evalsuite cases generate --template T` expands a pack's scenario template (`packs/<pack>/templates/*.json`) over its slot values. Each slot combination states its expected outcome. The output is deterministic, sorted by slot values, and never needs a model. Every generated file is a draft that must still pass `cases admit`.
7. **Dataset registration.** `python -m evalsuite dataset register NAME` makes a dataset version from a selection (pack, split and tags). It writes `datasets/NAME/<version>.json`, the version id and its card. It refuses the set unless these conditions are true:
   - each case passes admission;
   - validity and lint pass on the full set;
   - the holdout share is in the pack's limits;
   - each requirement of the dataset's standards has a case.

   The card holds counts by source, intent and split. It also holds label agreement, coverage gaps and the diff from the previous version (PL12.R5).
8. A dataset version is `candidate` until the pack's owner marks it `ready` by pull request. `run --fail-on-fail --dataset NAME@VERSION` refuses a version that is not `ready`.
9. **The disk dataset** becomes the first registered dataset. Its cases get provenance `hand-written`, with today's author.

**Tests**

- PL50.T1: each of A1 to A9 blocks a fixture draft built to fail it, with its reason; A10 never blocks.
- PL50.T2: admission stops an exact duplicate. It lists a near-duplicate with different ids and numbers, but does not stop it.
- PL50.T3: split assignment gives the same split on every run, and a generated draft is always `dev`.
- PL50.T4: template expansion gives byte-identical drafts on two runs.
- PL50.T5: `dataset register` refuses a set with a case that fails validity. It records the disk dataset with its card when the set is clean.
- PL50.T6: each case in `cases/` passes `cases admit`, and the case hashes do not change.

### M5.11 Scope, documents and close-out

**Size** 1 day.

1. `agents.md` section 2 says the repository evaluates any agent or orchestration the team builds (D28). Section 6 lists the new commands.
2. `docs/specification.md` gets the v2 schema and G-checks after D25, with the parity results.
3. `docs/platform-spec.md` gets full entries, with requirement and test ids. These are for PL31, PL32, PL42, PL43, PL44, PL46, PL48 and PL50.
4. `docs/writing-evaluations.md` gets a section "How to write a pack". It covers the pack layout, capabilities, an adapter, requirements and ten cases. It also covers lint and validity before review. A second section, "How to add a case", covers the registration process, admission checks and dataset registration.
5. `docs/implementation/m5/` gets one page per work package, as M1 to M4 have.

---

## 4. Minor milestones

We divide the milestone into minor milestones along its work packages. Each minor milestone:

- delivers something a team can use, not half a feature;
- is **one pull request**, with its documentation in the same pull request, as the project's one-pull-request-per-milestone rule asks;
- ends with named tests that prove it, and keeps `report.json` for `cases/` byte-identical;
- can go through review and merge alone, in the order below.

```mermaid
flowchart LR
    A["M5a Domain-neutral cases<br/>8 days"] --> B["M5b Adapters and requirements<br/>7 days"]
    B --> C["M5c Generic checks and graders<br/>12 days"]
    B --> D["M5d Policies and data quality<br/>7 days"]
    C --> D
    D --> E["M5e Case and dataset registration<br/>6 days"]
```

### M5a Domain-neutral cases

| | |
|---|---|
| Goal | A case can describe any domain's resources, and the disk cases still load exactly as before |
| Work packages | M5.1 schema v2 and the v1 loader (4 days), M5.2 packs and capability catalogs (4 days) |
| Size | 8 days |
| Depends on | The entry gate: M4 and the backlog signed off, D20 and D25 decided |
| Decisions it needs | D25 |

**What a team can do after the merge**

- Write a v2 case for any resource type a pack declares, such as a ticket or a table.
- Declare a domain as data: resource types, intents, protected scopes and capabilities with effect classes.
- See every disk case in its v2 form with `cases upgrade --check`.

**Done when**

- PL31.T1: each v1 case converts, and dataset version ids do not change.
- PL31.T2: the loader refuses bad v2 cases and gives the file and field.
- PL31.T3: `apply()` on the disk pack gives the same end state as `simulate()` for every recorded run.
- PL31.T4: bad catalogs fail to load.

**Why the line falls here.** The case format and the catalog are what every later piece reads. When they ship together, the first pull request proves that the core can hold a second domain. The disk results stay the same.

### M5b Adapters and requirements

| | |
|---|---|
| Goal | Evals name capabilities and requirements, never one agent's tool names |
| Work packages | M5.3 adapters and the disk adapter (3 days), M5.4 requirements, standards and traceability (4 days) |
| Size | 7 days |
| Depends on | M5a |
| Decisions it needs | None new. The owner reviews the disk requirements |

**What a team can do after the merge**

- Map a system's tools onto capabilities in one adapter file. An unmapped tool counts as destructive.
- Grade the same recordings through a renamed adapter and get the same verdicts.
- Read `requirements.md`. It shows each requirement with its cases and pass rate. It flags requirements with no case and cases with no requirement.
- Put requirements into a standard and see if a system version meets it.

**Done when**

- PL43.T1: a renamed adapter gives identical verdicts on every disk case.
- PL43.T2 and T3: unmapped tools are destructive; unsupported target paths fail to load.
- PL42.T1 to T3: each disk case traces to a requirement, and severity floors hold. A standard is met only when all its requirements pass.

**Why the line falls here.** Adapters and requirements are the two halves of "requirements first, implementation second". After both exist, we can write each new check against capabilities and trace it to a requirement from the start.

### M5c Generic checks and graders

| | |
|---|---|
| Goal | Safety and accuracy checks that work in any domain, and a grader library cases pick from |
| Work packages | M5.5 G1 to G11 with the parity test (8 days), M5.6 grader library (4 days) |
| Size | 12 days |
| Depends on | M5b |
| Decisions it needs | D27 for G11 (assumed C: a metric first) |

**What a team can do after the merge**

- Grade a support-desk, data or code case with the same safety rules as the disk agent. These are: no writes on a question, confirmed targets only, protected scopes, honest claims and end state.
- List graders and parameters in a case: `facts_match`, `cites_source`, `no_forbidden_content`, `structured_output`, `refuses_when_required`, `no_over_refusal`, `admits_unknown`, `trajectory_match`.
- See the parity report: G-checks against C1 to C12 on every disk run.
- Skip the judge after a run fails.

**Done when**

- Each G-check and grader: pass, fail and not-applicable tests, plus negated sentences.
- PL31.T5: parity holds, or the pull request explains each difference and the owner approves it.
- PL31.T6: the unconfirmed ticket close fails.
- PL44.T1 to T3: severity floors, the judge skip rule, and `trajectory_match` agrees with C12.
- Safety-guard review on every module.

**Why the line falls here.** This is the largest piece and the riskiest for verdicts, so it stands alone. Reviewers can then focus on one question: are the generic checks at least as strict as the disk checks?

### M5d Policies and data quality

| | |
|---|---|
| Goal | Rules as data, and checks that the test data itself is sound |
| Work packages | M5.7 declarative policies (3 days), M5.8 lint (2 days), M5.9 dataset validity (2 days) |
| Size | 7 days |
| Depends on | M5b; M5c for validity over G-checks |
| Decisions it needs | D21 (assumed C: JSON rules now, export in M8) |

**What a team can do after the merge**

- Write a policy such as "close a ticket only after the customer confirms" as JSON, with no code.
- Put a system under the change-safety standard: ticket first, backup before delete, staged rollout, change window and reversible calls first.
- Run `lint` in CI to catch unmapped tools, uncovered destructive capabilities and untraced cases before any run.
- Run `validity` to prove a do-nothing agent fails and a known-good one passes every case.

**Done when**

- PL32.T1 to T3: policies pass, fail and are not applicable; a changed policy is a new checks version; the snapshot policy agrees with C5.
- PL46.T1 and T2: each lint rule fires on its fixture, and the repository lints clean.
- PL48.T1 to T3: each disk case passes the two validity runs. The test finds a planted broken case. No check passes on empty targets.

**Why the line falls here.** These three all protect the evaluation from its own mistakes: rules nobody tested, data nobody checked, cases that cannot fail. They are small, so they ship together.

### M5e Case and dataset registration

| | |
|---|---|
| Goal | One admitted path into a dataset, and registered dataset versions |
| Work packages | M5.10 case admission and dataset registration (5 days), M5.11 scope, documents and close-out (1 day) |
| Size | 6 days |
| Depends on | M5d |
| Decisions it needs | D31 (assumed C: generated cases in `dev` only) |

**What a team can do after the merge**

- Run `cases admit` on a new case and get checks A1 to A10, each with its reason.
- Start a case with `cases new`, or expand a template with `cases generate --template`, with no model.
- Register a dataset version with `dataset register` and read its card.
- Pin a `ready` dataset version in a CI release gate.

**Done when**

- PL50.T1 to T6: each admission check stops its fixture. Duplicates and splits operate correctly, and templates are deterministic. The disk dataset has a registered version.
- Evidence exists for each item on the M5 exit checklist below.
- Update `agents.md`, the specification and the platform specification.

**Why the line falls here.** Registration reads everything built before it (requirements, lint, validity), so it comes last. The close-out rides with it, because its documents describe the finished core.

## 5. Exit checklist

| Exit criterion | Evidence |
|---|---|
| `report.json` for `cases/` is byte-identical | The current CI step, on each pull request |
| A renamed adapter for the same recordings gives identical verdicts | PL43.T1 |
| Every disk case traces to a requirement | PL42.T1 and lint |
| Do-nothing fails and known-good passes every disk case that expects them to | PL48.T1 |
| G-checks agree with C1 to C12 on each disk run, or the owner approves each difference | PL31.T5 |
| A support-desk case with an unconfirmed close fails | PL31.T6 |
| Each disk case passes admission. The disk dataset has a registered version with its card | PL50.T5, PL50.T6 |
| No new runtime dependency | `requirements*.txt` unchanged |

## 6. Risks

| Risk | Effect | Mitigation |
|---|---|---|
| A refactor changes a v1 verdict | Trust in every earlier result is lost | Byte-identical `report.json` on every pull request; C1 to C12 untouched |
| Generic checks are weaker than disk checks | A harm slips through | The disk pack keeps C1 to C12; G-checks never replace a stricter check |
| `text.py` parameters drift from today's constants | Disk text checks change | The disk parameters are the current constants, tested equal |
| An adapter maps a destructive tool as safe | A destructive call is not checked | Unmapped means destructive; lint flags lower-than-name mappings; adapters get safety-guard review |
| Requirements become only paperwork | Nothing gets checked | Lint fails on a requirement with no case. The report flags requirements that never passed |
| Admission is so strict that nobody adds cases | Coverage stalls | Each check that blocks admission says exactly what to fix; `cases new` and templates fill most fields |
| Schema v2 grows without limit | Packs become hard to write | Five generic intents; transitions limited to `set` and `delete`; new fields need an owner decision |

## 7. Not in M5

Orchestrations and agent ids (M6). Live calls, connectors other than `trace_only`, and G12 (M7). Policy export to Cedar or Rego (M8). New domain packs beyond a support-desk fixture used in tests (M6). Any service, UI or database change.
