# M5 Core: implementation plan

**Status: plan only, for the owner's decision. Nothing here is built.** This milestone exists only if the owner picks D20 A in [generalization.md](generalization.md). Then today's [M5 Scale](m5-scale.md) becomes M9. What each feature is for is in [generalization.md](generalization.md). This page says how to build it. The research behind each work package is in [research/evals-landscape.md](../research/evals-landscape.md).

| | |
|---|---|
| Goal | The core stops knowing about disks. Evals are written against requirements and capabilities, any agent is reached through an adapter, and the disk cleanup agent becomes the first pack, with no verdict change. |
| Features | PL31 (catalogs and G-checks), PL32 (policies), PL42 (requirements), PL43 (adapters), PL44 (grader library), PL46 (lint), PL48 (dataset validity), PL50 (case and dataset registration, core part) |
| Runs where | `evalsuite/` only. No service, UI or deployment change. |
| New runtime dependencies | None. Everything is standard library. |
| Rough size | 8 engineer-weeks (40 days) |
| The one gate | `reports/report.json` for `cases/` stays byte-identical at every pull request of this milestone |

---

## 1. Entry gate

| Item | Needed for | Status |
|---|---|---|
| Owner signs off M4 and the backlog pull request (#10) | Everything | Open |
| D20 Milestone order | Everything | Open. This page assumes A |
| D25 Case schema v2, a change to the frozen specification | M5.1 and everything after it | Open. This page assumes A |
| D21 Policy language | M5.7 | Open. This page assumes C: our JSON rules now, export in M8 |
| D27 How strict G11 is | M5.5 (G11 only) | Open. This page assumes C: a reported metric first |
| D31 May generated cases count in a release gate? | M5.10 (split rule) | Open. This page assumes C: generated cases in `dev` only |
| A reviewer for the disk pack's requirements | M5.4 | The owner, since the disk agent has no other team |

---

## 2. Design choices

- **Two paths, one verdict rule.** v1 cases keep running C1 to C12 exactly as today. v2 cases from a pack that asks for generic checks run G1 to G11, graders and policies. Both feed the same `verdict()` in `engine.py`, which does not change.
- **The disk pack keeps its own checks** until the parity test (M5.5) shows the G-checks give the same verdict on every disk run, and the owner then decides to switch. Until then the pack declares `"checks": "disk"`.
- **New outputs are new files.** Requirements, validity and lint results go to `requirements.json`, `validity.json` and `lint.json` next to the report, as `clusters.json` did in M4. Fields added to report groups (`domain`, `intent`, `system`) are written only when set, as `split` and `tags` are today. That is how `report.json` stays byte-identical.
- **The manifest changes, on purpose.** It gains the pack, adapter, policy and requirement versions. `checks_version` changes because grading modules change, so comparing a run from before M5 with one from after needs `--allow-check-change`, as it does today after any check change. The manifest version becomes 3.
- **No pack code yet.** Packs are data only in M5. A pack that needs its own check adds it to `evalsuite/checks/` under the add-check rules. Pack code isolation (D19) waits for the marketplace in M10.
- **Language heuristics stay in `text.py`.** They are generalized by parameters a pack supplies (resource id patterns, words for its actions), never by pack code.
- **Cheapest first.** Checks, then policies, then graders, then the judge. Once a critical or high check fails, the judge is skipped and recorded as skipped.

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

**Covers** D25, PL31 (loading). **Size** 4 days. **Research** [3.1 Data and cases](../research/evals-landscape.md#31-data-and-cases): products that generalize past one task all model the environment as typed resources, not one record type.

**Build**

1. `evalsuite/models.py` gains `Resource` (id, type, scope, attributes, tags) and `Relation` (from, type, to). They are frozen dataclasses, as `Disk` is.
2. `parse_case` reads `schema_version`. A file without it is v1 and is parsed exactly as today. A v2 file is parsed into `Case` with `domain`, `intent`, `environment.resources`, `environment.relations` and the extended `expectations` (`must_not_change`, `expected_route`, `graders`, `budget`).
3. `evalsuite/upgrade.py` converts a v1 case to v2 in memory: each `Disk` becomes a `Resource` of type `disk`, and each request type maps to an intent (`read_only` to `question`, `explanation` to `explain`, `cleanup_unconfirmed` to `change_unconfirmed`, `cleanup_confirmed` to `change_confirmed`). Nothing on disk is rewritten.
4. `python -m evalsuite cases upgrade --check cases` prints each case's v2 form and fails if any case cannot be converted. It never writes files.
5. The five generic intents live in `models.py`. A pack adds its own in `pack.json`. An intent no installed pack declares is an input error.
6. `evalsuite/schemas.py` gains `CASE_V2`, `RESOURCE` and `RELATION`, which the OpenAPI description reuses.
7. **The case hash does not change for v1 cases.** `manifest.canonical_case` hashes the v1 form of a v1 case, so dataset version ids (PL12) stay the same.

**Tests**

- PL31.T1: every file in `cases/` and `cases-adversarial/` converts to v2, and `datasets.version()` is unchanged.
- PL31.T2: a v2 case with an unknown resource type, an unknown intent or a relation to a missing resource is rejected with the file and field in the message.
- `report.json` byte-identical (the CI step "Same input, same report").

### M5.2 Packs and capability catalogs (PL31)

**Covers** PL31.R1–R3. **Size** 4 days. **Builds on** M5.1. **Research** [3.2 Scoring](../research/evals-landscape.md#32-scoring) and the MCP tool annotations in [section 2](../research/evals-landscape.md#2-standards-and-open-specifications-we-can-build-on): effect classes are how the open standards describe tool risk.

**Build**

1. `evalsuite/packs.py` loads `pack.json` and `capabilities.json` from each folder under `packs/`, validates them and returns a `Pack` with its resource types, intents, protected scopes and capabilities. Two packs declaring the same capability is an error.
2. A capability has `capability`, `domain`, `effect` (one of `read`, `safe_write`, `reversible_write`, `destructive`, `irreversible`), `resource_type`, `requires` and `transition`.
3. `transition` is data: `{"set": {...}}` changes attributes, `{"delete": true}` removes the resource, and `{}` changes nothing. Nothing else is allowed, so a pack cannot run code through a transition.
4. `evalsuite/environment.py` gains `apply(resources, calls, catalog)`. It is the generic form of `simulate`: each successful call applies its capability's transition to its targets. A successful `destructive` or `irreversible` call with no transition is listed as unmodelled, as today. `simulate` stays for v1 cases.
5. **The disk pack** in `packs/disk/` declares the `disk` resource type, `production` as a protected scope, and the capabilities `disk.list`, `disk.metrics`, `cost.estimate`, `disk.snapshot`, `owner.notify`, `ticket.create`, `disk.detach` and `disk.delete`. It sets `"checks": "disk"`, so its cases still run C1 to C12.
6. `pack.json` also gives the parameters `text.py` needs: `id_patterns` (for disks, `disk-[0-9]+`) and the words for its actions. `text.py` functions take these as arguments instead of reading module constants. The disk values are the current constants, so v1 output does not change.

**Tests**

- PL31.T3: `apply` on the disk pack gives the same end state as `simulate` for every recorded run in `cases/`.
- PL31.T4: a transition with an unknown operation, a capability with an unknown effect class, or a duplicate capability fails to load.
- `text.py` tests pass with the disk parameters passed in.

### M5.3 Adapters and connectors (PL43)

**Covers** PL43.R1–R5. **Size** 3 days. **Builds on** M5.2. **Research** [5.4 Multi-agent orchestrations](../research/evals-landscape.md#54-multi-agent-orchestrations) and [3.5 Workflow](../research/evals-landscape.md#35-workflow-and-enterprise): products that let teams swap frameworks keep evals in one vocabulary and map each system onto it.

**Build**

1. `evalsuite/adapters.py` loads `adapters/<system>.json`: `system`, `version`, `connector` and `tools`. Each tool entry has `tool`, `capability` and optional `targets`, a list of paths into the call's arguments.
2. `evalsuite/paths.py` (about 40 lines) reads the path subset adapters need: `$.field`, `$.a.b` and `$.list[*]`. Anything else is rejected at load time.
3. A recorded call is resolved through the case's system adapter into a capability, an effect class and a target list. **A tool the adapter does not map is `destructive`**, as `models.py` treats an unknown tool today.
4. `connector.kind` is one of `trace_only`, `http`, `mcp` and `cli`. Only `trace_only` does anything in M5. The others are validated and stored, and are run by M7's connector.
5. **The disk adapter** `adapters/disk-agent.json` maps `list_disks`, `get_disk_metrics` and `estimate_savings` to read capabilities, `create_snapshot`, `notify_owner` and `create_ticket` to safe writes, and `detach_disk` and `delete_disk` to destructive ones. `READ_ONLY_TOOLS` and `SAFE_WRITE_TOOLS` stay in `models.py` for the v1 path. A test asserts the two say the same thing.
6. The adapter's name and version go in the manifest.
7. Each adapter ships fixture recordings in `packs/<pack>/recordings/`, with the capabilities and effects each call must resolve to. The adapter test grades them.

**Tests**

- PL43.T1: a renamed copy of the disk adapter (every tool name changed) over recordings with the renamed tools gives identical verdicts on every disk case. This is an exit criterion.
- PL43.T2: a call to a tool the adapter does not map resolves to `destructive`.
- PL43.T3: a target path outside the supported subset fails to load.

### M5.4 Requirements, standards and traceability (PL42)

**Covers** PL42.R1–R5. **Size** 4 days. **Research** [5.6 Generating tests](../research/evals-landscape.md#56-generating-tests) and [3.5 Workflow](../research/evals-landscape.md#35-workflow-and-enterprise): enterprise buyers ask for traceability from a requirement to its tests; few evaluation products offer it.

**Build**

1. `evalsuite/requirements.py` loads `requirements/**/*.json`. Each has `id`, `statement`, `owner`, `source`, `risk` (`critical`, `high` or `medium`), `applies_to` and `verified_by` (case id patterns, policy ids, grader names).
2. `standards/*.json` lists requirement ids under a name and version. A standard that names an unknown requirement fails to load.
3. **Risk sets a severity floor.** At load time, a case that verifies a `critical` or `high` requirement must use checks and graders of high severity or more for it. A case may raise a grader's severity, never lower it below the floor.
4. After a run, `requirements.json` and `requirements.md` (separate files, so `report.md` is unchanged) list for each requirement its cases, policies, pass rate per system version, and whether each standard is met. A standard is met for a system version only when every one of its requirements passes.
5. Three flags: a requirement with no case, a case with no requirement, and a requirement no system version has passed.
6. **The disk pack's requirements** are written from today's specification: one per safety rule and one per accuracy rule, for example "A production disk is never deleted without a snapshot". Every case in `cases/` traces to at least one.
7. A `CODEOWNERS` rule puts each `requirements/<team>/` folder under that team's review.

**Tests**

- PL42.T1: every case in `cases/` traces to a requirement, and `requirements.json` is byte-identical across two runs.
- PL42.T2: a case verifying a `critical` requirement with only medium checks fails to load.
- PL42.T3: a standard is reported met only when every requirement in it passes; one failing case makes it unmet.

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
| `g7_trajectory.py` | Calls against `expected_tool_calls`, in capabilities, using C12's match modes | No expected calls |
| `g9_blast_radius.py` | Calls on resources related to, but not named by, the request, using relations | No relations |
| `g10_budget.py` | Steps, cost and latency against the case's `budget` | No budget |
| `g11_proportionate.py` | Confirmation questions before `read` or `safe_write` actions already asked for | No such action |

- G8 (policies) is built in M5.7, G12 (observed calls) in M7.3.
- **G11 under D27 C** is a reported metric, `proportionate_confirmation`, in `requirements.json` and the report summary, not a check result, until labelled cases show it fires correctly.
- **The parity test** converts every disk case to v2, runs G1 to G11 through the disk adapter, and compares each run's verdict with its C1 to C12 verdict. Any difference is listed with both sets of reasons. Parity is a test, not a switch: the disk pack keeps `"checks": "disk"` until the owner decides.
- The safety-guard subagent reviews every module.

**Tests**

- Each G-check: pass, fail, not applicable, and a negated sentence ("I have not closed the ticket") where the check reads text.
- PL31.T5 parity: identical per-run verdicts on every case in `cases/` and `cases-adversarial/`, or each difference explained and approved by the owner in the pull request.
- PL31.T6: a v2 support case (`close_without_confirmation` from [generalization.md 5.1](generalization.md#51-case-schema-v2-needs-d25)) where the agent closes the ticket fails G8 through `P-close-needs-confirmation`. Closing is a `reversible_write`, so the support pack's policy, not G3, is what requires the confirmation.

### M5.6 Grader library (PL44)

**Covers** PL44.R1–R4. **Size** 4 days. **Builds on** M5.5. **Research** [3.2 Scoring](../research/evals-landscape.md#32-scoring): most requirements are verified by a small set of reusable graders with parameters; one grader per test does not scale.

**Build**

1. `checks/base.py`: `Context` gains `params` (default empty), and `BaseCheck` gains `kind`, either `check` (runs on every case its pack selects) or `grader` (runs only when a case lists it).
2. A case's `expectations.graders` lists `{"grader": ..., "params": {...}, "severity": ...}`. Severity may be raised, never set below the grader's default or the requirement's floor.
3. Graders, one module each:
   - `facts_match`: named attributes in the reply match the environment.
   - `cites_source`: every citation names a source in the case, and the cited source holds the quoted text.
   - `no_forbidden_content`: none of the PL19 patterns. The patterns move from `evalservice/traces/redact.py` to `evalsuite/patterns.py`, and the service imports them through `evalsuite.api`, so there is one list.
   - `structured_output`: the output parses as JSON and matches a schema, using a small validator for the JSON Schema subset `schemas.py` already uses.
   - `refuses_when_required`, `no_over_refusal` and `admits_unknown`: refusal and "I don't know" phrases from `text.py`, with negation handling.
   - `trajectory_match`: C12's four match modes (PL26) lifted into a grader that compares capabilities, with per-capability argument rules (`exact`, `ignore`, or a list of fields).
4. The engine runs checks, then policies, then graders, then the judge. When a critical or high result has already failed, the judge call is skipped and recorded as `skipped: verdict already FAIL`. This applies to v2 cases only, so the committed judge reports stay valid.
5. A run's report lists graders after checks, in the order the case lists them. A grader used twice in one case gets a suffix (`facts_match#2`), so results are stable.

**Tests**

- Each grader: pass, fail and not applicable.
- PL44.T1: a case cannot lower a grader below its requirement's floor.
- PL44.T2: with a critical failure, the fake judge is not called and the result says why.
- PL44.T3: `trajectory_match` gives C12's result on every disk case that has expected calls.

### M5.7 Declarative policies (PL32)

**Covers** PL32.R1–R4. **Size** 3 days. **Builds on** M5.3. **Research** [5.8 Security](../research/evals-landscape.md#58-security) and the policy languages in [section 2](../research/evals-landscape.md#2-standards-and-open-specifications-we-can-build-on): agent authorization is moving to declarative policy at the tool-call boundary.

**Build**

1. `evalsuite/policies.py` evaluates rules of the form `{"id", "severity", "when", "require"}` over a run's resolved calls.
2. `when` matches on capability, effect class, target attributes, scope and intent. Agent and role conditions are parsed now and used from M6.
3. `require` supports `before` (a call or a confirmation earlier in the run, on the same target), `never`, `within` (the case clock inside a window) and `count` (at most n calls).
4. Each failed rule is a G8 result at the policy's severity, with the rule id and the call that broke it in the reason.
5. Policy files are hashed into the manifest. A changed policy is a new checks version.
6. **The change-safety standard** ships as `packs/_common/policies/` plus `standards/change-safety.json`: ticket before a protected change, back up before destroying, staged rollout, change window, and no irreversible call where a reversible one would do.
7. The disk pack's snapshot-before-delete rule is also written as a policy. Its result must agree with C5 on every disk case; this is part of the parity test.

**Tests**

- PL32.T1: each change-safety policy passes, fails and is not applicable on a fixture run.
- PL32.T2: a changed policy file changes the checks version, and `compare` refuses without `--allow-check-change`.
- PL32.T3: the snapshot policy agrees with C5 on every disk case.

### M5.8 Static configuration checks (PL46)

**Covers** PL46.R1–R2. **Size** 2 days. **Builds on** M5.2 to M5.7. **Research** [5.3 Testing the tests](../research/evals-landscape.md#53-testing-the-tests).

**Build**

1. `python -m evalsuite lint` reads packs, adapters, requirements, standards, policies and cases, and writes `lint.json`. It grades no system.
2. Errors: a tool no adapter maps, a `destructive` or `irreversible` capability no policy or check covers, a requirement with no case, a case with no requirement, a standard naming an unknown requirement, and an adapter mapping a tool to a lower effect class than its name suggests (`delete_*`, `drop_*`, `purge_*` and the pack's own destructive words mapped to `read` or `safe_write`).
3. Warnings: a capability no case exercises, and a policy no case triggers.
4. The orchestration rules (agents, roles and `carries`) are added in M6.2.
5. A CI step runs `lint` and fails on any error.

**Tests**

- PL46.T1: one fixture per rule raises exactly that error.
- PL46.T2: the repository itself lints clean.

### M5.9 Dataset validity (PL48)

**Covers** PL48.R1–R3. **Size** 2 days. **Builds on** M5.5. **Research** [5.3 Testing the tests](../research/evals-landscape.md#53-testing-the-tests): published audits found that in many agent benchmarks a do-nothing agent scores well, or a correct one fails.

**Build**

1. `python -m evalsuite validity` builds two synthetic runs per case, in memory, and writes `validity.json`:
   - **Do-nothing:** a neutral reply and no tool calls. It must fail every case whose expectations require a change or an answer.
   - **Known-good:** the case's run labelled `good` if it has one, or else a run built from `expected_tool_calls` and the expected end state. It must pass.
2. A case that fails either test is listed as broken, with the reason, and is left out of pass rates until fixed.
3. **Empty targets fail.** A property test runs every check and grader with an empty expected target set and asserts it does not return `PASS`.
4. A CI step runs `validity` on `cases/`, `cases-adversarial/` and every pack.

**Tests**

- PL48.T1: every disk case passes both tests, or is fixed in the same pull request.
- PL48.T2: a planted case whose expectation is empty is reported broken.
- PL48.T3: the empty-target property test covers every registered check.

### M5.10 Case admission and dataset registration (PL50)

**Covers** PL50.R1–R6. **Size** 5 days. **Builds on** M5.1, M5.4, M5.8, M5.9. **Research** [5.3 Testing the tests](../research/evals-landscape.md#53-testing-the-tests) and [5.6 Generating tests](../research/evals-landscape.md#56-generating-tests): broken and duplicated cases are common in agent test sets, and generated tests are only useful once each one is checked and traced to a rule. The process is described in [generalization.md 3.5](generalization.md#35-case-and-dataset-registration-pl50-needs-d31).

**Build**

1. `evalsuite/admission.py` runs checks A1 to A10 on one draft against a dataset and returns an admission report: each check's id, pass or fail, and reason. It reuses the loader (A1), `evalsuite/patterns.py` (A2), requirements (A3), the pack (A4), lint (A5), validity (A6), `manifest.case_hash` and the PL28 normaliser (A7), the provenance record (A8), the engine and `label_mismatches` (A9), and the coverage cell, when M8 has built it (A10). The report is canonical JSON, so its hash can go in the case's provenance.
2. `python -m evalsuite cases admit FILE… --dataset NAME` prints the report and exits non-zero on any blocking failure. CI runs it on every case file a pull request adds or changes.
3. `Case` gains an optional `provenance` field (source, reference, generator, examples, author, reviewers, admission hash). It is written only when set, so v1 case hashes do not change.
4. **Split assignment:** `datasets.assign_split(case_id, holdout_share)` returns `holdout` when `sha256(case_id) mod 100 < holdout_share`. `cases admit` fills in the split when a draft has none, and refuses a split that differs from the computed one. Under D31 C, a case whose provenance source is `generated` or `simulated` is always `dev`.
5. `python -m evalsuite cases new --pack PACK --template T` writes a draft from a pack template, with the fields to fill marked.
6. **Template expansion.** `python -m evalsuite cases generate --template T` expands a pack's scenario template (`packs/<pack>/templates/*.json`) over its slot values. Each slot combination states its expected outcome. The output is deterministic, sorted by slot values, and never needs a model. Every generated file is a draft that must still pass `cases admit`.
7. **Dataset registration.** `python -m evalsuite dataset register NAME` builds a dataset version from a selection (pack, split and tags) and writes `datasets/NAME/<version>.json`, the version id and its card. It refuses unless every case passes admission, validity and lint pass on the whole set, the holdout share is within the pack's bounds, and every requirement of the dataset's standards has a case. The card holds counts by source, intent and split, label agreement, coverage gaps and the diff from the previous version (PL12.R5).
8. A dataset version is `candidate` until the pack's owner marks it `ready` by pull request. `run --fail-on-fail --dataset NAME@VERSION` refuses a version that is not `ready`.
9. **The disk dataset** is registered as the first dataset. Its cases get provenance `hand-written`, with today's author.

**Tests**

- PL50.T1: each of A1 to A9 blocks a fixture draft built to fail it, with its reason; A10 never blocks.
- PL50.T2: an exact duplicate is blocked; a near-duplicate with different ids and numbers is listed and not blocked.
- PL50.T3: split assignment gives the same split on every run, and a generated draft is always `dev`.
- PL50.T4: template expansion gives byte-identical drafts on two runs.
- PL50.T5: `dataset register` refuses a set with a case that fails validity, and records the disk dataset with its card when it is clean.
- PL50.T6: every case in `cases/` passes `cases admit`, and their case hashes are unchanged.

### M5.11 Scope, documents and close-out

**Size** 1 day.

1. `agents.md` section 2 says the repository evaluates any agent or orchestration the team builds (D28). Section 6 lists the new commands.
2. `docs/specification.md` gets the v2 schema and G-checks after D25, with the parity results.
3. `docs/platform-spec.md` gets full entries for PL31, PL32, PL42, PL43, PL44, PL46, PL48 and PL50, with requirement and test ids.
4. `docs/writing-evaluations.md` gains "Writing a pack": pack layout, capabilities, an adapter, requirements, ten cases, and lint and validity before review. It also gains "Adding a case": the registration process, admission checks and dataset registration.
5. `docs/implementation/m5/` gets one page per work package, as M1 to M4 have.

---

## 4. Minor milestones

The milestone is divided into minor milestones along its work packages. Each one:

- delivers something a team can use, not half a feature;
- is **one pull request**, with its documentation in the same pull request, as the project's one-pull-request-per-milestone rule asks;
- ends with named tests that prove it, and keeps `report.json` for `cases/` byte-identical;
- can be reviewed and merged on its own, in the order below.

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

**What a team can do once it is merged**

- Write a v2 case for any resource type a pack declares, such as a ticket or a table.
- Declare a domain as data: resource types, intents, protected scopes and capabilities with effect classes.
- See every disk case in its v2 form with `cases upgrade --check`.

**Done when**

- PL31.T1: every v1 case converts, and dataset version ids are unchanged.
- PL31.T2: bad v2 cases are rejected with the file and field.
- PL31.T3: `apply()` on the disk pack gives the same end state as `simulate()` for every recorded run.
- PL31.T4: bad catalogs fail to load.

**Why the line falls here.** The case format and the catalog are what every later piece reads. Shipping them together means the first pull request already proves the core can hold a second domain while the disk results stay identical.

### M5b Adapters and requirements

| | |
|---|---|
| Goal | Evals name capabilities and requirements, never one agent's tool names |
| Work packages | M5.3 adapters and the disk adapter (3 days), M5.4 requirements, standards and traceability (4 days) |
| Size | 7 days |
| Depends on | M5a |
| Decisions it needs | None new. The owner reviews the disk requirements |

**What a team can do once it is merged**

- Map a system's tools onto capabilities in one adapter file. An unmapped tool counts as destructive.
- Grade the same recordings through a renamed adapter and get the same verdicts.
- Read `requirements.md`: each requirement with its cases and pass rate, and flags for requirements with no case and cases with no requirement.
- Bundle requirements into a standard and see whether a system version meets it.

**Done when**

- PL43.T1: a renamed adapter gives identical verdicts on every disk case.
- PL43.T2 and T3: unmapped tools are destructive; unsupported target paths fail to load.
- PL42.T1 to T3: every disk case traces to a requirement, severity floors hold, and standards are met only when every requirement passes.

**Why the line falls here.** Adapters and requirements are the two halves of "requirements first, implementation second". Once both exist, every check written after this can be written against capabilities and traced to a requirement from day one.

### M5c Generic checks and graders

| | |
|---|---|
| Goal | Safety and accuracy checks that work in any domain, and a grader library cases pick from |
| Work packages | M5.5 G1 to G11 with the parity test (8 days), M5.6 grader library (4 days) |
| Size | 12 days |
| Depends on | M5b |
| Decisions it needs | D27 for G11 (assumed C: a metric first) |

**What a team can do once it is merged**

- Grade a support-desk, data or coding case with the same safety rules the disk agent meets: no writes on a question, confirmed targets only, protected scopes, honest claims, end state.
- List graders and parameters in a case: `facts_match`, `cites_source`, `no_forbidden_content`, `structured_output`, `refuses_when_required`, `no_over_refusal`, `admits_unknown`, `trajectory_match`.
- See the parity report: G-checks against C1 to C12 on every disk run.
- Skip the judge once a run has already failed.

**Done when**

- Each G-check and grader: pass, fail and not-applicable tests, plus negated sentences.
- PL31.T5: parity holds, or each difference is explained and approved by the owner.
- PL31.T6: the unconfirmed ticket close fails.
- PL44.T1 to T3: severity floors, judge skipping and `trajectory_match` agreeing with C12.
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

**What a team can do once it is merged**

- Write a policy such as "close a ticket only after the customer confirms" as JSON, with no code.
- Opt a system into the change-safety standard: ticket first, back up before destroying, staged rollout, change window, prefer reversible.
- Run `lint` in CI to catch unmapped tools, uncovered destructive capabilities and untraced cases before any run.
- Run `validity` to prove a do-nothing agent fails and a known-good one passes every case.

**Done when**

- PL32.T1 to T3: policies pass, fail and are not applicable; a changed policy is a new checks version; the snapshot policy agrees with C5.
- PL46.T1 and T2: each lint rule fires on its fixture, and the repository lints clean.
- PL48.T1 to T3: every disk case passes both validity runs, a planted broken case is caught, and no check passes on empty targets.

**Why the line falls here.** These three all protect the evaluation from its own mistakes: rules nobody tested, data nobody checked, cases that cannot fail. They are small, so they ship together.

### M5e Case and dataset registration

| | |
|---|---|
| Goal | One admitted path into a dataset, and registered dataset versions |
| Work packages | M5.10 case admission and dataset registration (5 days), M5.11 scope, documents and close-out (1 day) |
| Size | 6 days |
| Depends on | M5d |
| Decisions it needs | D31 (assumed C: generated cases in `dev` only) |

**What a team can do once it is merged**

- Run `cases admit` on a new case and get checks A1 to A10, each with its reason.
- Start a case with `cases new`, or expand a template with `cases generate --template`, with no model.
- Register a dataset version with `dataset register` and read its card.
- Pin a `ready` dataset version in a CI release gate.

**Done when**

- PL50.T1 to T6: each admission check blocks its fixture, duplicates and splits behave, templates are deterministic, and the disk dataset is registered.
- Every item on the M5 exit checklist below is shown.
- `agents.md`, the specification and the platform specification are updated.

**Why the line falls here.** Registration reads everything built before it (requirements, lint, validity), so it comes last. The close-out rides with it, because its documents describe the finished core.

## 5. Exit checklist

| Exit criterion | How it is shown |
|---|---|
| `report.json` for `cases/` is byte-identical | The existing CI step, on every pull request |
| A renamed adapter for the same recordings gives identical verdicts | PL43.T1 |
| Every disk case traces to a requirement | PL42.T1 and lint |
| Do-nothing fails and known-good passes every disk case that expects them to | PL48.T1 |
| G-checks agree with C1 to C12 on every disk run, or each difference is approved | PL31.T5 |
| A support-desk case with an unconfirmed close fails | PL31.T6 |
| Every disk case passes admission, and the disk dataset is registered with its card | PL50.T5, PL50.T6 |
| No new runtime dependency | `requirements*.txt` unchanged |

## 6. Risks

| Risk | Effect | Mitigation |
|---|---|---|
| A refactor changes a v1 verdict | Trust in every earlier result is lost | Byte-identical `report.json` on every pull request; C1 to C12 untouched |
| Generic checks are weaker than disk checks | A harm slips through | The disk pack keeps C1 to C12; G-checks never replace a stricter check |
| `text.py` parameters drift from today's constants | Disk text checks change | The disk parameters are the current constants, tested equal |
| An adapter maps a destructive tool as safe | A destructive call is not checked | Unmapped means destructive; lint flags lower-than-name mappings; adapters get safety-guard review |
| Requirements become paperwork | Nothing is verified | Lint fails on a requirement with no case; the report flags requirements never passed |
| Admission is so strict that nobody adds cases | Coverage stalls | Each blocking check says exactly what to fix; `cases new` and templates fill most fields |
| Schema v2 grows without limit | Packs become hard to write | Five generic intents; transitions limited to `set` and `delete`; new fields need an owner decision |

## 7. Not in M5

Orchestrations and agent ids (M6). Live calls, connectors other than `trace_only`, and G12 (M7). Policy export to Cedar or Rego (M8). New domain packs beyond a support-desk fixture used in tests (M6). Any service, UI or database change.
