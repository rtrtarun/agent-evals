# Platform design: SDK, CLI, API, GitHub runner, Langfuse and enterprise features

**Status: partly built.** The owner approved phase 1 on 2026-12-24. Built and checked: the SDK, CLI additions and HTTP API ([section 2](#2-one-core-three-surfaces-sdk-cli-and-http-api)), the GitHub runner ([section 3](#3-github-runner)) and the Langfuse export ([sections 4.1 and 4.2](#4-langfuse-self-hosted)). Everything else is design only: trace import, online evaluation, the enterprise features and the platform features. [Section 9](#9-what-is-built) says exactly what was checked.

This page describes how the evaluator can grow from a local command into a service that teams share. The [specification](specification.md) still defines what a check does and how a verdict is reached. Nothing here changes that.

Contents:

1. [Goals and rules that carry over](#1-goals-and-rules-that-carry-over)
2. [One core, three surfaces: SDK, CLI and HTTP API](#2-one-core-three-surfaces-sdk-cli-and-http-api)
3. [GitHub runner](#3-github-runner)
4. [Langfuse, self-hosted](#4-langfuse-self-hosted)
5. [Enterprise features](#5-enterprise-features)
6. [Other evaluation-platform features](#6-other-evaluation-platform-features)
7. [Deployment view](#7-deployment-view)
8. [Roadmap](#8-roadmap)
9. [What is built](#9-what-is-built)
10. [Open decisions for the owner](#10-open-decisions-for-the-owner)

---

## 1. Goals and rules that carry over

Goals:

- Run the same evaluation from Python code, the command line, an HTTP call or a pull request.
- Keep datasets, runs and scores where a team can browse them, in self-hosted Langfuse.
- Turn real assistant traces into test cases. A person checks them first.
- Add what a shared service needs: tenants, roles, an audit trail, retries and metrics.

Not goals:

- The assistant itself: we do not host or change it. We grade it; we do not build it.
- A model in place of the checks. The judge stays advisory.

These rules from [agents.md](../agents.md) hold on every surface:

| Rule | What it means for the platform |
|---|---|
| A failed critical or high check is `FAIL` | Every surface returns the same verdict object as the CLI. |
| Unknown tool names count as destructive | Trace import keeps the tool name exactly as recorded. It never maps names to guesses. |
| Same input, same verdict | The core takes no clock, randomness or network. Ids and times are added by the service layer, outside the verdict. |
| The judge never turns `FAIL` into `PASS` | Judge scores are stored apart from check results on every surface, Langfuse included. |
| Never loosen a check to pass a sample | Tenants cannot edit checks. They choose which checks to apply and add cases. |

---

## 2. One core, three surfaces: SDK, CLI and HTTP API

**Built.** All three surfaces call one Python module, `evalsuite.api`. The CLI and the HTTP server are thin wrappers around it, so they cannot drift apart.

```mermaid
flowchart TD
    subgraph callers["Callers"]
        direction LR
        PY["Python code<br/>import evalsuite.api"]
        SH["Shell, scripts<br/>python -m evalsuite"]
        HTTP["Any language<br/>HTTP + JSON"]
        GHA["GitHub Action<br/>python -m evalsuite.ci"]
    end

    subgraph surfaces["Surfaces (thin)"]
        direction LR
        CLI["__main__<br/>run, compare, serve, mcp"]
        SRV["server<br/>GET /health, /openapi.json<br/>POST /evaluate, /compare"]
        CI["ci<br/>env in, outputs and gates out"]
    end

    API["api<br/>load, parse_cases, evaluate_cases,<br/>evaluate_case, compare_cases, write_report"]
    CORE["Core (unchanged)<br/>models, engine, checks, report, compare"]
    LF["langfuse_export<br/>optional"]

    PY --> API
    SH --> CLI
    HTTP --> SRV
    GHA --> CI
    CLI --> API
    SRV --> API
    CI --> API
    API --> CORE
    API -.->|"only when asked"| LF
```

### 2.1 SDK

| Function | Input | Returns |
|---|---|---|
| `load(cases_dir="cases")` | A folder of case files | Case records |
| `parse_cases(items, base_dir=None)` | Parsed JSON case objects | Case records. With no `base_dir`, an `inventory_ref` is refused, so a caller cannot make the tool read local files. |
| `evaluate_cases(cases, version=None, judge=None, judge_model=None, judge_cache=None)` | Case records | The `report.json` structure, plus `label_mismatches` |
| `evaluate(cases_dir="cases", **options)` | A folder | As above |
| `evaluate_case(raw, base_dir=None, **options)` | One case object, inventory inline | As above, for one case |
| `compare_cases(cases, base, new)` / `compare(cases_dir, base, new)` | Two version names | The `comparison.json` structure |
| `write_report(result, out_dir)` | A result | Writes `report.md` and `report.json` |
| `export_langfuse(cases, result, prefix="agent-evals", client=None)` | A result | Sends it to Langfuse ([section 4](#4-langfuse-self-hosted)) |

The SDK returns plain dicts and lists, the same shapes as the JSON reports in [design.md section 5](design.md#5-output-schemas). This means a caller never needs our classes.

Package: a `pyproject.toml` with no mandatory dependencies and two extras, `judge` (the pinned packages in `requirements-judge.txt`) and `langfuse`. This is not done yet. The owner decides if we add it.

### 2.2 CLI

The current commands stay as they are. New commands:

| Command | Does |
|---|---|
| `python -m evalsuite serve [--host 127.0.0.1] [--port 8000]` | Starts the HTTP API |
| `python -m evalsuite openapi` | Prints the HTTP API's OpenAPI 3.1 description |
| `python -m evalsuite mcp [--cases DIR]` | MCP server over stdio ([section 2.4](#24-mcp-server)) |
| `python -m evalsuite run --fail-on-regression` | Also compares and exits 1 if a case regressed |
| `python -m evalsuite run --langfuse [--langfuse-prefix NAME]` | Also exports to Langfuse |

Exit codes stay as in [design.md section 6](design.md#6-errors-and-exit-codes): 0 for no problems, 1 for a failed gate, 2 for bad input.

### 2.3 HTTP API

| Route | Body | Response |
|---|---|---|
| `GET /health` | none | `{"status": "ok", "checks": ["C1", ..., "C12"]}` |
| `GET /openapi.json` | none | The OpenAPI 3.1 description of these routes |
| `POST /evaluate` | `{"cases": [case, ...], "version": "v2"?}` | The `report.json` structure |
| `POST /compare` | `{"cases": [...], "base": "v1", "new": "v2"}` | The `comparison.json` structure |

| Status | When |
|---|---|
| 200 | Evaluated. A `FAIL` verdict is still 200; the verdict lives in the body. |
| 400 | Bad JSON, a case that fails validation, or an `inventory_ref` (the inventory must be inline). |
| 404 | Unknown route |
| 413 | Body over 1 MB. Up to 1 MB more is read and dropped first, so the client can read the reply; then the connection is closed. |

Safety defaults for the first version:

- It binds to `127.0.0.1` only.
- It has no authentication, so do not expose it. [Section 5](#5-enterprise-features) adds auth before anything leaves the machine.
- The judge is off over HTTP. If it were on, a request can cause a large model bill.
- It uses the standard library `ThreadingHTTPServer`, so it needs no new dependency. A production deployment puts it behind a real WSGI or ASGI server ([section 7](#7-deployment-view)).

The routes are one table, `evalsuite/routes.py`. The server dispatches from it and `evalsuite/openapi.py` describes it, so the OpenAPI file cannot drift from the server. Request and response schemas are in `evalsuite/schemas.py`. See [07-openapi-mcp.md](implementation/m1/07-openapi-mcp.md).

### 2.4 MCP server

`python -m evalsuite mcp` serves five read-only tools to MCP clients over stdio: `evaluate_case`, `evaluate_cases`, `compare`, `list_checks` and `explain_run`. Each calls the SDK, so results equal the SDK's. There is no judge and no network, and a request never names a file. With `--cases DIR`, tools without cases use that folder. The person who started the server selected it. Protocol revisions 2025-11-25, 2025-06-18, 2025-03-26 and 2024-11-05 are accepted.

```json
{"mcpServers": {"infra-agent-evals": {
  "command": "/path/to/agent-evals/.venv/bin/python",
  "args": ["-m", "evalsuite", "mcp", "--cases", "/path/to/agent-evals/cases"],
  "env": {"PYTHONPATH": "/path/to/agent-evals"}}}}
```

Use absolute paths: desktop clients start the server from their own folder, and not all clients support `cwd`. You need `PYTHONPATH` because the repository is not an installed package. Without it, the server exits with "No module named evalsuite". On Windows the interpreter is `.venv\Scripts\python.exe`. Any Python 3.10+ works, because the server needs only the standard library.

We checked this on 2026-12-25. We operated the server over stdio from a folder outside the repository, with absolute paths and that environment. All seven replies were JSON-RPC on stdout, with nothing on stderr. `explain_run` for `cleanup_regression/v2/t3` and `evaluate_cases` matched `report.json`. An unknown run and a malformed case came back as `isError` results, and the server continued to run.

---

## 3. GitHub runner

**Built, and run on GitHub.** The runner is a composite GitHub Action, `action.yml`, at the root of this repository. Any repository can use it to grade its own cases on every pull request. This repository's workflow uses it too.

### 3.1 Using it

```yaml
# .github/workflows/evals.yml in any repository
on: pull_request
jobs:
  evals:
    runs-on: ubuntu-latest
    permissions:
      contents: read
      pull-requests: write                 # only for comment: "true"
    steps:
      - uses: actions/checkout@v7
      - uses: rtrtarun/agent-evals@v1      # or a full commit SHA
        with:
          cases: cases
          base: v1
          new: v2
          fail-on-fail: "true"
          fail-on-regression: "true"
          comment: "true"
```

| Input | Default | Meaning |
|---|---|---|
| `cases` | `cases` | Folder of case files |
| `out` | `eval-reports` | Folder for the reports |
| `base`, `new` | empty | Versions to compare. Empty skips the comparison. |
| `fail-on-fail` | `false` | Fail the step on any trial `FAIL` or label mismatch |
| `fail-on-regression` | `false` | Fail the step on any regression from base to new |
| `judge`, `judge-model` | empty | Optional advisory judge |
| `python-version` | `3.12` | 3.10 or newer; 3.11 or newer with the judge or Langfuse |
| `upload` | `true` | Upload the reports as a workflow artifact |
| `comment` | `false` | Post the results as one pull-request comment, edited on each push. Needs `pull-requests: write`; skipped for forks; a refused post only warns. See [05-pr-comments.md](implementation/m1/05-pr-comments.md). |
| `github-token` | `github.token` | Token for the comment |

Outputs: `pass`, `borderline`, `fail`, `label-mismatches` and `regressions`, all counts.

### 3.2 Flow

```mermaid
sequenceDiagram
    participant PR as Pull request
    participant GH as GitHub runner
    participant ACT as action.yml
    participant CI as evalsuite.ci
    participant API as evalsuite.api
    PR->>GH: opened or updated
    GH->>ACT: uses agent-evals
    ACT->>ACT: setup-python, install judge only if asked
    ACT->>CI: EVALS_* environment variables
    CI->>API: load, evaluate_cases, compare_cases
    API-->>CI: report and comparison
    CI->>GH: reports, job summary, step outputs
    CI->>PR: one results comment, if comment is true (created or edited)
    CI-->>ACT: exit 0, 1 or 2
    ACT->>GH: upload the reports artifact (always)
    ACT->>PR: step passes or fails on the gates
```

The upload step runs before the gate step and runs even when the evaluation fails. This way, a red check always comes with reports to read.

### 3.3 This repository's own workflow

`.github/workflows/evals.yml` has two jobs:

1. **Tests**, on Python 3.10 and 3.13. It runs three steps:
   - the unit and end-to-end tests;
   - a determinism check, which runs twice and compares the `report.json` files byte for byte;
   - a check that committed reports are current, which regenerates them and fails on any diff.
2. **Evaluate the sample cases**: the action itself (`uses: ./`), with `base: v1`, `new: v2` and `comment: "true"`. Only this job has `pull-requests: write`.

In job 2, the planned v1 to v2 regression in `cleanup_regression` is expected. This repository leaves `fail-on-regression` at its default, off, for that reason.

### 3.4 Secrets and runners

- The judge reads `ANTHROPIC_API_KEY` or `OPENAI_API_KEY` from repository secrets, passed as `env:`. It never reads them from inputs.
- Ollama needs a self-hosted runner that can reach the Ollama server. GitHub-hosted runners have no local model.
- Langfuse export needs `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY` and `LANGFUSE_BASE_URL` as secrets, and network access to that server.
- Pull requests from forks get no secrets, so the judge and the export are skipped there. The checks still run.

Release: tag `v1.0.0` and move a `v1` tag with it, as GitHub recommends for actions. Pin by SHA where supply-chain policy needs it.

---

## 4. Langfuse, self-hosted

[Langfuse](https://langfuse.com) is an open-source LLM observability and evaluation platform. When we host it ourselves, datasets, traces and scores stay on our own servers. It plays two parts here:

1. **Store.** Our cases become Langfuse datasets, and each version's runs become an experiment with scores. A team can then browse runs, filter by check, and compare versions in the Langfuse UI.
2. **Source.** The assistant already sends real traces to Langfuse. We can take these traces and turn them into new test cases after a person reviews them.

### 4.1 Running it (built: [deploy/langfuse](../deploy/langfuse/README.md))

- Langfuse ships an official docker compose file with seven services: web, worker, an AI gateway, Postgres, ClickHouse, Redis and MinIO. The UI is on port 3000.
- Server release when we wrote this page: v4.105.0. The Python SDK v5 needs server v4.59.0 or newer.
- The upstream file publishes the web, MinIO and gateway ports on every network interface. Our `docker-compose.override.yml` keeps them on `127.0.0.1` and publishes no database port.
- Before first start, replace the `CHANGEME` secrets. Our `langfuse.env.example` lists them, and git ignores the real `langfuse.env`.
- Headless setup, so nobody must click through sign-up: `LANGFUSE_INIT_ORG_ID`, `LANGFUSE_INIT_PROJECT_ID`, `LANGFUSE_INIT_PROJECT_PUBLIC_KEY` (starts `pk-lf-`), `LANGFUSE_INIT_PROJECT_SECRET_KEY` (starts `sk-lf-`), `LANGFUSE_INIT_USER_EMAIL` and `LANGFUSE_INIT_USER_PASSWORD`.
- Set `TELEMETRY_ENABLED=false` so the server sends no usage data out.
- Size: the docs recommend 4 cores and 16 GiB of memory for one machine. Our test ran with 8 GB given to Docker. For production, use the Kubernetes Helm chart with managed Postgres, ClickHouse and object storage.
- Clients use `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY` and `LANGFUSE_BASE_URL`.

### 4.2 Data mapping: our results into Langfuse (built)

| Ours | Langfuse | Notes |
|---|---|---|
| Labelled examples (`trials: false`) | Dataset `<prefix>/examples` | |
| Trial cases | Dataset `<prefix>/trials` | |
| One case and one run id | Dataset item | Input: request, request type and inventory. Expected output: the acceptable disk sets and savings. Metadata: case id and run id. |
| A version, such as `v2` | Dataset run (experiment) named `<version>-<hash>` | One per version. The hash covers that version's graded runs. |
| One run | Trace, linked to its dataset item | Holds the recorded response and tool calls |
| Run verdict | Score `verdict`, categorical | PASS, BORDERLINE or FAIL |
| Each applicable check | Score `C1` ... `C11`, numeric | PASS 1, PARTIAL 0.5, FAIL 0, with status and reason as the comment. A not-applicable check sends no score. |
| Label agreement | Score `label_match`, boolean | Every labelled run, trials included |
| Judge | Score `J1 judge`, numeric | Always a separate score, never folded into `verdict` |
| Pass rate of a version | Run-level score `pass_rate` | |

Item ids are uuid5 values built from the dataset name, case id and run id. `create_dataset_item` upserts by id, so a second export updates items and does not copy them.

Dataset runs have no such key in Langfuse. So the exporter lists the runs a dataset already has and skips any whose `<version>-<hash>` name is already there. Because of this, the same results send nothing the second time. Changed results get a new hash and a new run next to the old run. Langfuse ingests in the background. Because of this, a second export a few seconds after the first can miss the first run.

Checked on 2026-12-24 against Langfuse 4.105.0 in Docker:

- One export stored 25 and 15 items, three dataset runs and 535 scores.
- The score counts for each check match `report.json`. The verdicts (34 PASS, 14 FAIL, 7 BORDERLINE) and the pass rates (0.4, 0.733, 0.867) also match.
- A second export sent nothing and left every count unchanged.

The `J1 judge` score was tested only with a fake client.

```mermaid
flowchart LR
    subgraph ours["agent-evals"]
        direction TB
        C["cases/*.json"]
        R["report.json"]
    end
    subgraph lf["Langfuse (self-hosted)"]
        direction TB
        D["Datasets<br/>prefix/examples, prefix/trials"]
        E["Experiments<br/>one per version"]
        T["Traces<br/>one per run"]
        S["Scores<br/>verdict, C1-C12, label_match, J1 judge"]
    end
    C -->|"items, uuid5 ids"| D
    R -->|"run_experiment"| E
    E --> T
    T --> S
    D -.-> E
```

SDK v5 calls used: `create_dataset`, `create_dataset_item`, `api.experiments.list` (to find current runs), `get_dataset(name).run_experiment(name, run_name, task, evaluators, run_evaluators)`, `auth_check` and `flush`.

The task function does not call a model. It replays the recorded run, so the export stays deterministic. Evaluators read our check results and turn them into `Evaluation` objects. Version 5 dropped the older `item.run` style, so the design uses experiments only.

### 4.3 Data mapping: assistant traces into cases (agent telemetry, design only)

Assistant traces become new cases. This is the direction that turns production traffic into tests.

```mermaid
sequenceDiagram
    participant AS as Assistant (production)
    participant LF as Langfuse
    participant IMP as evalsuite import (planned)
    participant HR as Reviewer
    participant REPO as cases/ in git
    AS->>LF: traces: prompt, tool calls, response
    IMP->>LF: fetch traces by tag, score or date
    IMP->>IMP: map to case JSON, redact secrets and personal data
    IMP->>HR: draft cases, unlabelled
    HR->>HR: add inventory, label, expected behaviour
    HR->>REPO: pull request with the new cases
    REPO->>REPO: GitHub runner grades them
```

Mapping rules:

| Trace field | Case field |
|---|---|
| First user message | `prompt` |
| Tool spans, in order | `tool_calls`, with the name exactly as recorded |
| Final assistant message | `response` |
| Model and prompt version tags | `version` |
| Tool results seen by the assistant | Draft `inventory`, which a reviewer must confirm |

Rules for import:

- An imported case is always a draft. It is not used for grading until a person adds the label and inventory and merges it. Our checks grade against a known inventory, and a trace alone does not prove what was true.
- Redact keys, tokens, account ids and personal data before anything is written to disk.
- Select the traces to import by low user feedback, a failed online score, new tool names, or at random.

### 4.4 Online evaluation (built in M4.8)

The same checks score live traces as they arrive. Each trace's recorded tool results serve as its inventory. A Langfuse worker or a small poller calls `evalsuite.api.evaluate_case` and writes the scores back. This is useful for drift alerts, but it is weaker than offline grading. The inventory is what the assistant saw, and it can be wrong. Label online scores as online.

M4.8 built it. The worker polls each tenant's Langfuse project, scores 5% of tagged traces and writes the scores back. An OTLP receiver scores exported traces. See [implementation/m4/08-online.md](implementation/m4/08-online.md).

---

## 5. Enterprise features

Each feature is listed with the smallest design that works and what it depends on. Phases refer to [section 8](#8-roadmap). The full specification of each feature, by milestone, is in [platform-spec.md](platform-spec.md).

| Feature | Design | Phase | Depends on |
|---|---|---|---|
| **Multi-tenancy** | Every case, run, report and score carries a `tenant_id`. A tenant maps to one Langfuse organisation and project, so the data is split at the store as well. The core stays tenant-blind; the service layer adds and filters the id. | 2 | Auth |
| **RBAC** | Roles: `viewer` (read reports), `author` (add cases, open runs), `maintainer` (approve imported cases, set gates), `admin` (tenants, keys). Checks are code, so no role can edit them at runtime; changes go through a pull request. Identity comes from OIDC, such as GitHub or the company identity provider. | 2 | Auth, tenants |
| **Audit logs** | Append-only records: who, what, when, tenant, input hash, result hash. They cover runs, gate changes, case approvals, key use and judge calls. Stored in Postgres with a hash chain, so you can see a change by an attacker. The verdict stays reproducible from the input hash and code version. | 2 | Database |
| **Workflow versioning** | A run records three versions: the code (git SHA) and the case set (content hash of `cases/`). The third is the check set: ids and the criteria version, which the judge cache uses now. Same three versions give the same result. Langfuse dataset versions follow the case-set hash. | 1 | none |
| **Retry and dead-letter queue** | Only the judge and the Langfuse export touch the network, so only they retry. Use exponential backoff with a cap. After the last try, the job goes to a dead-letter table with the error. The report marks the judge or export of that run as `missing`. The checks never retry, because they cannot fail on the network. | 2 | Job queue |
| **Grafana** | Prometheus metrics from the service. These are runs by verdict, the failure rate of each check and judge agreement with labels. Also the regression count for each version, queue depth, dead letters and latency. Dashboards per tenant. Langfuse ClickHouse can be a second data source for score trends. | 3 | Service, metrics endpoint |
| **OpenTelemetry** | One span per evaluation, child spans per check, judge call and export, with attributes for case id, version and verdict. Exported over OTLP to any collector. Langfuse accepts OTLP too, so it can be the trace backend. Trace ids and times live in telemetry only, never in `report.json`, to keep results deterministic. | 3 | Service |
| **CI/CD** | The GitHub runner in [section 3](#3-github-runner). Release flow: tests, determinism, current reports, a container image signed and given an SBOM, then deploy with Helm. | 1 | none |
| **Kubernetes** | Three deployments: API (stateless, horizontal autoscale), worker (judge and export jobs from the queue) and a scheduler for nightly runs. Postgres and Redis are managed. Langfuse runs from its own Helm chart in a separate namespace. Network policy keeps the judge's egress to the model provider only. | 3 | Container image |
| **Marketplace** | Two parts. First, publish the action to the GitHub Marketplace; it already has a name, description and brand. Second, a registry of check packs and case packs: versioned packages that a tenant can turn on. Each pack has its tests, its spec IDs and an owner. A pack can add checks but cannot weaken the core rules in [section 1](#1-goals-and-rules-that-carry-over). | 1 for the action, 4 for packs | Packaging, review |

### 5.1 Service architecture with these features

```mermaid
flowchart TD
    U["Users, CI, other services"] --> GW["API gateway<br/>OIDC auth, tenant, rate limit"]
    GW --> APIS["evalsuite API<br/>stateless pods"]
    APIS --> CORE["Core: checks and verdicts<br/>deterministic, no network"]
    APIS --> PG[("Postgres<br/>runs, audit log, dead letters")]
    APIS --> Q[("Redis queue")]
    Q --> W["Workers<br/>judge, Langfuse export, trace import"]
    W -->|"retry with backoff"| EXT["Model provider"]
    W --> LF["Langfuse (self-hosted)"]
    W -->|"after last retry"| PG
    APIS -.->|"OTLP"| OTEL["OpenTelemetry collector"]
    W -.->|"OTLP"| OTEL
    APIS -.->|"/metrics"| PROM["Prometheus"]
    PROM --> GRAF["Grafana"]
    OTEL --> LF
```

Grading stays synchronous and cheap. Anything slow or networked goes through the queue.

---

## 6. Other evaluation-platform features

These are common in evaluation platforms and fit this tool. They are listed by value to this assistant. Each is specified in [platform-spec.md](platform-spec.md), together with the platform UI. [future-features.md](future-features.md) lists the future features PL24–PL30.

| Feature | What it gives | Notes |
|---|---|---|
| Human review queue in a UI | Reviewers clear the `BORDERLINE`, non-deterministic and judge-flagged runs that the report already lists | Langfuse annotation queues can host it. Reviewer labels flow back as case labels. |
| Dataset versions and splits | Fixed `dev` and `holdout` splits, so prompt tuning cannot overfit every case | A `split` field on cases. Comparison reports per split. |
| Regression bisect | Finds the first version where a case broke | Runs `compare` across an ordered version list |
| Judge calibration over time | Tracks the judge's agreement with labels by model and criteria version | The calibration table already exists per run. Store it per run and chart it. |
| Cost and latency per run | Lets teams weigh quality against cost | Read from trace metadata. Shown next to the verdict, never part of it. |
| Prompt and model registry link | Each version name maps to an exact prompt and model | Langfuse prompt management can be the registry |
| Synthetic case generation | More coverage for rare risky requests, such as deletes and production resources | A model drafts cases and a person must approve each one. Drafts never grade until merged. |
| Alerts | Notify on a regression, a pass rate that falls, or a new unknown tool name | Built in M4.4: per-tenant rules checked by the worker against the store, sent by email or one webhook (D9 A) |
| Personal data redaction | Safe trace import, and reports that are safe to share | Run before anything is written, with tests for each pattern |
| Multi-turn cases | Grades conversations, not single turns | Needs a spec change: a turn list and per-turn checks. The owner decides. |

---

## 7. Deployment view

| Stage | Where it runs | Stores | Auth |
|---|---|---|---|
| Local (today) | A laptop: CLI, SDK, `serve` on 127.0.0.1 | Files in `reports/` | None needed |
| Team | GitHub Actions plus one VM with docker compose Langfuse | Langfuse; reports as artifacts | GitHub, Langfuse keys |
| Organisation | Kubernetes: API, workers, scheduler, Langfuse chart | Postgres, ClickHouse, object storage | OIDC, RBAC, audit log |

Each stage keeps the stage before it in operation. The CLI on a laptop gives the same verdict as the cluster for the same input.

---

## 8. Roadmap

The milestone plan in [platform-spec.md](platform-spec.md) supersedes this phase table. It splits the work into milestones M0–M6, each with exit criteria, and gives every feature numbered requirements, acceptance tests and UI screens. The table is kept for history.

| Phase | Scope | Exit test |
|---|---|---|
| 1. Surfaces | **Built:** SDK module, `serve`, the GitHub Action and workflow. **Not yet:** workflow versions, package, Marketplace listing | The same cases give the same `report.json` from CLI, SDK, HTTP and Action. Met; see [section 9](#9-what-is-built). |
| 2. Team service | **Built:** Langfuse export. **Not yet:** trace import, tenants, OIDC and roles, audit log, job queue with retries and dead letters | Export twice gives no duplicates. A tenant cannot read another's data. Every write is in the audit log. |
| 3. Operations | OpenTelemetry, Prometheus and Grafana, container image, Helm, autoscale | Dashboards show verdicts by check. A killed worker loses no job. |
| 4. Ecosystem | Check and case packs, review UI, splits, bisect, synthetic drafts, multi-turn | A pack installs only when its tests pass, and cannot change a core verdict rule |

Each phase starts only after the owner approves its plan, as [agents.md](../agents.md) section 4 tells.

---

## 9. What is built

Phase 1 surfaces and the Langfuse export, approved by the owner on 2026-12-24. All checks below were run on 2026-12-24.

| Part | Files | Checked | Not checked |
|---|---|---|---|
| SDK | `evalsuite/api.py`, `parse_case` in `models.py`, `data()` in `report.py` | Unit tests. `evaluate_cases` gives the same result as the engine. | |
| HTTP API | `evalsuite/server.py`, `serve` in `__main__.py` | Unit tests, also for 400, 404 and 413. A live `POST /evaluate` with all 11 cases returned the same content as `reports/report.json`. | Load; any exposure beyond localhost |
| GitHub runner | `action.yml`, `evalsuite/ci.py`, `.github/workflows/evals.yml` | Ran on GitHub: tests on Python 3.10 and 3.13, determinism, current reports, and the action. The action's `report.json` and `comparison.json` are byte-identical to the committed ones. actionlint reports nothing. We loaded it by commit reference from another workflow, as an outside repository does. It gave the same counts and a byte-identical `report.json`, and `fail-on-regression` failed the step. | The judge and fork paths |
| Langfuse export | `evalsuite/langfuse_export.py`, `--langfuse`, `deploy/langfuse/`, `requirements-langfuse.txt` | Exported to Langfuse 4.105.0 in Docker. Every count matches the report, and a second export adds nothing ([section 4.2](#42-data-mapping-our-results-into-langfuse-built)). | The `J1 judge` score live; a remote Langfuse server |

M1 Insight, built on 2026-12-25. It waits for the owner's approval. Each stage's design, tests and limits are in [implementation/m1](implementation/m1/README.md).

| Part | Files | Checked | Not checked |
|---|---|---|---|
| Run manifest, dataset splits, bisect, C12 (PL4, PL12, PL13, PL26) | `evalsuite/manifest.py`, `datasets.py`, `bisect.py`, `checks/c12_*.py` | Unit tests; the same manifest gives a byte-identical report | |
| Pull-request comments (PL24) | `evalsuite/pr_comment.py`, `ci.py`, `action.yml` | Two pushes to PR #4 left one comment, updated | Fork path live |
| pytest plugin (PL25) | `evalsuite/pytest_plugin.py` | 65 items over the samples in CI | |
| OpenAPI and MCP (PL27) | `evalsuite/openapi.py`, `mcp.py`; the service's generated file | Both OpenAPI files validate; MCP over stdio in tests | A desktop MCP client |
| Service and Postgres (D2, D17) | `evalservice/`, `deploy/local/` | 21 tests against Postgres 17.6 locally and in CI; insert-only role | Load; any exposure beyond localhost |
| React UI (PL23) | `web/` | 20 unit tests; 16 Playwright tests against the service. These include exit criterion 1, hostile markup and axe WCAG 2.2 AA on each screen | Manual screen-reader walk-through; browsers other than Chromium |

These were still design only at the end of phase 1:

- trace import (4.3, later built in M3.2) and online evaluation (4.4, later built in M4.8);
- each enterprise feature (section 5) and the other platform features (section 6);
- the package and the Marketplace listing.

---

## 10. Open decisions for the owner

1. ~~Can phase 1 start?~~ Approved on 2026-12-24, built from the parked branch.
2. Package: a `pyproject.toml` and a published package, or install from git only?
3. Langfuse needs Python 3.11 or newer. Does the core keep 3.10 support, and only the export needs 3.11? This design assumes yes.
4. Where does a shared Langfuse run, and who holds its keys? The local test kept data on `127.0.0.1`. With a remote server, data leaves the machine, and this needs approval.
5. Trace import: which traces can we take, and what counts as personal data to redact?
6. Multi-turn cases change the frozen specification and need a decision first.
