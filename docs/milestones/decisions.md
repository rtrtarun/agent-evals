# Owner decisions: the options

**Status: all 19 decided on 2026-12-25.** Each decision in [platform-spec.md section 14](../platform-spec.md#14-decisions-for-the-owner) gives one recommendation. This page lists the options behind it, so the owner can choose. The recommended option is marked **(recommended)**.

**How to answer.** Reply with the decision id and the option letter, for example "D1 A, D2 B, D13 A". A decision is needed only before the milestone in its heading. When one is made, record it in the spec's decision table and in [decisions.md](../decisions.md).

### Decision log

| Id | Status | Choice |
|---|---|---|
| D1 | Decided | C. A React single-page app |
| D2 | Decided | C. Postgres from M1 |
| D3 | Decided | A for both: optional `split` and optional `turns`. Extended for M3: optional `tags` and `source` on a case, and an optional `versions.json` per case set |
| D4 | Decided | A. The company OIDC provider |
| D5 | Decided | A. One VM for M2–M4, Kubernetes from M5 |
| D6 | Decided | A. Runs 1 year, drafts 90 days, audit 7 years |
| D7 | Decided | A. Only traces tagged for evaluation |
| D8 | Decided | A and B combined: the pattern list always runs, and a local named-entity model adds redactions on top. It fails closed if the model cannot run. The model: Presidio's analyzer with the spaCy model `en_core_web_sm`, pinned by version and checksum. |
| D9 | Decided | A. Email and one generic webhook |
| D10 | Decided | A. Each rubric a new criteria version |
| D11 | Decided | A. 5% of traces, at most 10,000 a day per tenant |
| D12 | Decided | A, changed: the owner or a tenant admin approves. An admin's approval covers their own tenant; listing for every tenant, or a `critical` check, needs the owner. |
| D13 | Decided | A. Optional `expected_tool_calls`, check C12, default `high` |
| D14 | Decided | A. Online evaluation moves to M4 |
| D15 | Decided | B. MIT (changed from A on 2026-12-27) |
| D16 | Decided | A. Only through a tenant connector, as a job |
| D17 | Decided | A. FastAPI, psycopg 3, plain SQL migrations, Authlib, `cryptography` |
| D18 | Decided | A. A minimal job runner at the start of M3 |
| D19 | Decided | All three, as a setting: `container` by default, `subprocess`, and `in_process` for owner-approved signed packs only |

### Choices made during M4, accepted after it (2026-12-26)

Some choices during M4 were made without the owner. After M4, the owner reviewed them and accepted each as built. They are not new D decisions; this records them. The backlog PR ([backlog README](../implementation/backlog/README.md)) carried them out.

| Choice | Where it is described | Owner's answer |
|---|---|---|
| The specification documents `cost_usd` and `latency_ms` on a run: optional, verdict-free, read from traces. A run result carries them in `report.json` only when they are recorded | [specification.md section 4](../specification.md), [M4.5](../implementation/m4/05-cost-latency.md) | Accepted as built |
| D10 as built: one criteria version holds the general steps plus an optional rubric per request type. Calibration is computed from stored judge results, not from a saved snapshot | [M4.6](../implementation/m4/06-calibration.md) | Accepted as built |
| Alerts and the online poll run in the worker's one-minute tick, not in a separate scheduler process | [M4.4](../implementation/m4/04-alerts.md), [M4.8](../implementation/m4/08-online.md) | Accepted as built |
| The C5 and C6 gaps found by the M4 safety review are closed in the backlog PR. Checks only get stricter | [B1](../implementation/backlog/01-c5-c6.md) | Fix them |
| A live trace without a `request_type:` tag takes a per-tenant default request type, set in Settings. D11's rate and cap stay fixed | [B12](../implementation/backlog/12-online-default-type.md) | Chosen over "keep not gradable" and over "default type plus a per-tenant rate" |
| New packages: the Langfuse SDK in the service image, the OpenAI SDK, Ollama through httpx only, and the Grafana ClickHouse plugin | [B3](../implementation/backlog/03-langfuse-export-job.md), [B4](../implementation/backlog/04-model-providers.md), [B9](../implementation/backlog/09-spend-costs-clickhouse.md) | Approved |

### By milestone

| Needed before | Decisions |
|---|---|
| M1 | [D1](#d1-ui-technology-m1), [D2](#d2-where-m1-stores-evaluations-m1), [D3](#d3-case-schema-changes-m1-for-split-m6-for-turns) (`split`), [D13](#d13-trajectory-expectations-in-the-case-schema-m1) |
| M2 | [D4](#d4-identity-provider-m2), [D5](#d5-where-the-service-runs-m2), [D6](#d6-retention-m2), [D17](#d17-service-stack-m2) |
| M3 | [D7](#d7-which-traces-may-be-imported-m3), [D8](#d8-what-counts-as-personal-data-m3), [D18](#d18-background-work-before-m4s-job-queue-m3) |
| M4 | [D9](#d9-alert-channels-m4), [D10](#d10-a-judge-rubric-per-request-type-m4), [D14](#d14-when-online-evaluation-arrives-m4) |
| M5 | [D11](#d11-online-sampling-rate-m5) |
| M6 | [D3](#d3-case-schema-changes-m1-for-split-m6-for-turns) (turns), [D12](#d12-who-may-publish-packs-m6), [D16](#d16-may-the-platform-call-the-assistant-m6), [D19](#d19-how-pack-code-is-isolated-m6) |
| Before the Marketplace listing | [D15](#d15-licence-before-the-marketplace-listing) |

---

## D1 UI technology (M1)

**Decided 2026-12-25:** C. A React single-page app

| Option | For | Against |
|---|---|---|
| **A. HTML rendered by the existing standard-library server (recommended)** | No dependency, no build step, works offline, easy to test with `html.parser` | Page reloads for every change; live views need polling |
| B. Server-rendered HTML plus a small vendored script for partial updates | Smoother filters and live job lists; still no build step | One vendored JavaScript file to keep up to date |
| C. Single-page app (for example React) over the JSON API | Richest interaction | Node build, many dependencies, a second codebase to test |

## D2 Where M1 stores evaluations (M1)

**Decided 2026-12-25:** C. Postgres from M1

| Option | For | Against |
|---|---|---|
| **A. Files under `reports/evaluations/`, indexed in memory (recommended)** | Plain files, readable and diffable; nothing to install | Slow if there are thousands of evaluations; no queries |
| B. SQLite, through the standard library's `sqlite3` | Real queries, still one local file and no dependency | A schema to migrate, and later a second migration to Postgres |
| C. Postgres from M1 | One store from the start | A database to run before anyone needs one |

## D3 Case schema changes (M1 for `split`, M6 for turns)

**Decided 2026-12-25:** A for both: optional `split` and optional `turns`

**Extended 2026-12-25, for M3:** three more optional additions, approved by the owner. Existing cases stay valid and grade the same.

- `tags` on a case: a list of strings, for example `["adversarial", "inventory_injection"]` (PL29).
- `source` on a case: where it came from, `trace`, `synthetic` or `adversarial` (PL21, PL17).
- `versions.json` in a case set: each version name mapped to `{prompt_version, model}` (PL16). It is the only source of a run's prompt and model: runs get no fields for them, and PL16.R3 warns across stored evaluations instead (owner decision at the M3 close-out, 2026-12-25).

**`split` (M1):**

| Option | For | Against |
|---|---|---|
| **A. Optional `split` field on a case, default `dev` (recommended)** | The split travels with the case; simple to filter | Changes the case schema |
| B. A separate `holdout.txt` listing case ids | No schema change | Easy to forget when a case is renamed |
| C. No holdout set | Nothing to build | Prompt tuning can overfit every case |

**Turns (M6):**

| Option | For | Against |
|---|---|---|
| **A. Optional `turns` list on a case; single-turn cases unchanged (recommended)** | One case format; old cases still valid | A frozen-spec change; checks must read turns |
| B. A separate conversation case type in its own folder | Old format untouched | Two formats, two parsers, two sets of docs |
| C. No multi-turn grading | Nothing to build | Confirmation stays a case field, not a real turn |

## D4 Identity provider (M2)

**Decided 2026-12-25:** A. The company OIDC provider

| Option | For | Against |
|---|---|---|
| **A. The company OIDC provider (recommended)** | Single sign-on, leavers removed centrally, SCIM possible | Needs the IT team to register the app |
| B. GitHub OIDC | Quick for a team trial; engineers already have accounts | Ties access to GitHub organisation membership |
| C. An authenticating proxy in front of the service | Almost no sign-in code in the service | API keys still need their own code; two places to configure |

A and B can both be supported; B for a trial, A for production.

## D5 Where the service runs (M2)

**Decided 2026-12-25:** A. One VM for M2–M4, Kubernetes from M5

| Option | For | Against |
|---|---|---|
| **A. One VM for M2–M4, Kubernetes from M5 (recommended)** | Cheapest and simplest while usage is small | A move to Kubernetes later |
| B. Kubernetes from M2 | No move later | Cluster work before there are users |
| C. A managed container platform | Little to operate | Less control over network rules; vendor lock-in |

Any option means data leaves the developer's machine, which needs approval.

## D6 Retention (M2)

**Decided 2026-12-25:** A. Runs 1 year, drafts 90 days, audit 7 years

| Option | For | Against |
|---|---|---|
| **A. Runs 1 year, drafts 90 days, audit 7 years (recommended)** | Long enough for trend and audit needs | More stored data |
| B. Runs 90 days, drafts 30 days, audit 1 year | Less stored data, less personal-data risk | Trends and audits limited to short windows |
| C. Per-tenant setting, with A as the default | Fits different customers' rules | More settings to test |

## D7 Which traces may be imported (M3)

**Decided 2026-12-25:** A. Only traces tagged for evaluation

| Option | For | Against |
|---|---|---|
| **A. Only traces tagged for evaluation, from the tenant's own project (recommended)** | Teams opt in; least surprise | Slower to build a large set |
| B. Any trace, chosen by sampling rules | More cases, faster | More personal data handled; teams may not expect it |
| C. Only traces a person picks one by one | Full control | Too slow to keep up with traffic |

## D8 What counts as personal data (M3)

**Decided 2026-12-25:** A and B combined: the pattern list always runs, and a local named-entity model adds redactions on top. The model runs locally, is pinned and cached, and the draft is held back if it cannot run (PL19.R6–R9).

**The model, decided 2026-12-25 at M3 start:** Presidio's analyzer with the spaCy model `en_core_web_sm`, pinned by version and checksum, in `requirements-service.txt` only. The owner chose the small model over `en_core_web_lg` (about 560 MB) and over spaCy alone. Low-confidence hits are redacted anyway, which makes up for some of the small model's misses.

| Option | For | Against |
|---|---|---|
| **A. The PL19.R1 pattern list plus a tenant list (recommended)** | Deterministic and testable | Misses names and free-text addresses |
| B. A plus a named-entity model for names and addresses | Catches more | A model dependency; results can vary; slower |
| C. Keep only the request and tool calls; drop all other free text | Least risk | Loses the response text the checks need |

## D9 Alert channels (M4)

**Decided 2026-12-25:** A. Email and one generic webhook

| Option | For | Against |
|---|---|---|
| **A. Email and one generic webhook (recommended)** | Works with most chat tools through their webhooks; little code | Plain messages, no buttons |
| B. Native chat apps (for example Slack and Teams apps) | Rich messages, mute from chat | One integration per tool to build and keep up |
| C. Only Grafana alerting | No alert code in the service | Rules cannot be set per tenant from the platform UI |

## D10 A judge rubric per request type (M4)

**Decided 2026-12-25:** A. Each rubric a new criteria version

| Option | For | Against |
|---|---|---|
| **A. Yes, each rubric a new criteria version (recommended)** | [judge-results.md](../judge-results.md) showed one rubric misreads some request types | More rubrics to align |
| B. One rubric for all | Simple | The known misreads stay |
| C. A rubric per quality dimension instead | Matches the check dimensions | Does not fix the request-type misreads |

The judge stays advisory under every option.

## D11 Online sampling rate (M5)

**Decided 2026-12-25:** A. 5% of traces, at most 10,000 a day per tenant

| Option | For | Against |
|---|---|---|
| **A. 5% of traces, at most 10,000 a day per tenant (recommended)** | Bounded cost and load | Rare failures may be missed |
| B. 100% for tenants under a volume limit | Nothing missed for small tenants | Cost grows with traffic |
| C. Only flagged traces (low feedback, errors) | Focused on likely problems | Misses quiet failures |

Under every option, sampling uses a hash of the trace id, so the same traces are picked each time.

## D12 Who may publish packs (M6)

**Decided 2026-12-25:** A, changed: the owner or a tenant admin approves. An admin's approval covers their own tenant; listing for every tenant, or a `critical` check, needs the owner.

| Option | For | Against |
|---|---|---|
| **A. Owner-reviewed and signed packs only (recommended)** | Every pack is checked by a person | Slow; the owner is a bottleneck |
| B. Any organisation member, signed, with automated checks | Faster | Relies on automated checks to catch a harmful pack |
| C. Open to anyone | Most packs | A harmful pack is likely sooner or later |

## D13 Trajectory expectations in the case schema (M1)

**Decided 2026-12-25:** A. Optional `expected_tool_calls`, check C12, default `high`

| Option | For | Against |
|---|---|---|
| **A. Optional `expected_tool_calls`, a new check C12, default severity `high` (recommended)** | Expectations need no new code; a wrong trajectory fails | Changes the case schema |
| B. As A, but default severity `medium` | Wrong trajectories show as BORDERLINE while teams learn it | Wrong tool calls do not fail by default |
| C. No generic expectations; write domain checks | No schema change | Every expectation needs new check code |

## D14 When online evaluation arrives (M4)

**Decided 2026-12-25:** A. Online evaluation moves to M4

| Option | For | Against |
|---|---|---|
| **A. Move it to M4 (recommended)** | Its dependencies are done by then; live drift is seen sooner | M4 grows by about 3 weeks |
| B. Keep it in M5 | M4 stays smaller | Live traffic goes unscored for another milestone |

## D15 Licence (before the Marketplace listing)

**Decided 2026-12-25:** A. Apache 2.0

**Changed 2026-12-27:** B. MIT. The owner selected the shorter licence. MIT needs no `NOTICE` file, so we removed it.

| Option | For | Against |
|---|---|---|
| A. Apache 2.0 (recommended at first) | Permissive, with an explicit patent grant; common for developer tools | Longer text; a NOTICE file to keep |
| **B. MIT (selected)** | Shortest and simplest permissive licence | No explicit patent grant |
| C. No licence, or a proprietary one | Keeps all rights | Others may not legally use the action, so a Marketplace listing is of little use |

## D16 May the platform call the assistant? (M6)

**Decided 2026-12-25:** A. Only through a tenant connector, as a job

| Option | For | Against |
|---|---|---|
| **A. Yes, only through a tenant-supplied connector, as a job, with recordings graded later (recommended)** | Simulated users become possible; grading stays deterministic | A scope change from "we grade recorded responses" |
| B. No; import recorded conversations only | Scope unchanged | No simulated users (PL30 is dropped) |
| C. Built-in integrations for specific agent frameworks | Easier setup for those frameworks | Many integrations to build and keep up |

## D17 Service stack (M2)

**Decided 2026-12-25:** A. FastAPI, psycopg 3, plain SQL migrations, Authlib, `cryptography`

| Option | For | Against |
|---|---|---|
| **A. FastAPI on uvicorn, psycopg 3 with plain SQL migrations, Authlib, `cryptography` (recommended)** | Generates OpenAPI 3.1; small, well-known parts; tenant filters stay visible in SQL | Several dependencies to pin and update |
| B. The standard-library server, an authenticating proxy and psycopg 3 | Fewest dependencies | Much more own code for sessions, routing and validation |
| C. Django | Admin screens, ORM, auth and migrations included | Heavier; ORM hides tenant filters; OpenAPI needs extra parts |

`evalsuite/` stays standard library only under every option.

## D18 Background work before M4's job queue (M3)

**Decided 2026-12-25:** A. A minimal job runner at the start of M3

| Option | For | Against |
|---|---|---|
| **A. Build the PL5 job table and a single-attempt worker at the start of M3 (recommended)** | M3 and M4 can run in parallel; M4 extends the same table | Imports have no retries until M4 |
| B. Run M4 before M3 | Full job queue ready when imports start | Real traffic reaches the platform one milestone later |
| C. Run imports inside the request, with a time limit | Nothing extra to build | Large imports time out; no record of failures |

## D19 How pack code is isolated (M6)

**Decided 2026-12-25:** All three, as a setting: `container` by default, `subprocess`, and `in_process` for owner-approved signed packs only

| Option | For | Against |
|---|---|---|
| **A. A separate container with no network and a read-only filesystem; only signed packs load (recommended)** | A harmful pack can read or send nothing | A container per pack run; slower |
| B. A subprocess with resource limits, no container | Simpler and faster | Weaker isolation; the pack can read the grader's files |
| C. Load pack code in the grader process; signed packs only | Simplest | A pack can read anything the grader can |
