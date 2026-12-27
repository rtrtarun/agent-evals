# M3.4 Synthetic case drafts (PL17)

**Status: built, for Anthropic models.** A maintainer fills in a short brief on the Drafts screen. A worker asks the tenant's model for new cases. It shows the model up to three current cases as examples, never a holdout case. It stores what comes back as drafts with source `synthetic`.

The drafts then go through the same review as imported drafts (M3.3). A person confirms them, a maintainer approves, and a merged pull request adds them.

| | |
|---|---|
| Code | [synth.py](../../../evalservice/synth.py) (the prompt, the examples, the model call, storage, the job and the route), [github_app.py](../../../evalservice/github_app.py) (`read_cases`), [evalsuite/api.py](../../../evalsuite/api.py) (`holdout_ids`), [schemas.py](../../../evalservice/schemas.py) (`SynthRequest`, `ModelSecret`), [vault.py](../../../evalservice/vault.py) (the `model` integration) |
| Migration | [0014_synthetic.sql](../../../evalservice/migrations/0014_synthetic.sql) |
| Routes | `POST /api/v1/drafts/generate` (maintainer, `drafts.generate`), `PUT /api/v1/integrations/model` (admin) |
| Screens | "Generate drafts" on [Drafts.tsx](../../../web/src/pages/Drafts.tsx) (S10); the model form in [SettingsAdmin.tsx](../../../web/src/pages/SettingsAdmin.tsx) (S16) |
| Tests | [tests/test_synth.py](../../../tests/test_synth.py) (18 tests); 3 web tests in [drafts.test.tsx](../../../web/src/pages/drafts.test.tsx) and [team.test.tsx](../../../web/src/pages/team.test.tsx) |
| Plan | [m3-data-loop.md M3.4](../../milestones/m3-data-loop.md#m34-synthetic-case-drafts-pl17) |

## Why

Real traffic rarely contains the requests that matter most: deletes, production disks, a request that is easy to misread. PL17 fills that gap with generated cases, but a generated case is a guess. So it is only ever a draft, and a person decides if it becomes a case.

## High-level design

```mermaid
flowchart LR
    F["S10 form<br/>(maintainer)"] -->|"POST /drafts/generate"| J[("jobs<br/>synthetic_drafts")]
    J --> W["worker"]
    GH["cases repository<br/>(GitHub App)"] -->|"read_cases: up to 20 files"| W
    W -->|"pick_examples: drop holdout<br/>and cases that do not load"| P["prompt<br/>fixed text + brief + 3 examples"]
    P --> M["tenant's model<br/>structured output"]
    M --> V["each case: to_draft,<br/>loads with evalsuite?"]
    V --> R["redact_draft"]
    R --> D[("draft_cases<br/>source synthetic")]
    W --> A["audit: synth.generate"]
```

1. **The brief** (PL17.R1):
   - request type and risk (`routine`, `ambiguous` or `risky`);
   - disks per case and environments;
   - how many drafts (1–10) and optional notes.

   It is the job's payload, with a `batch` id that the form makes new after each submit. The same brief and batch is queued one time (PL5.R3), so a double click does not generate twice; a new batch generates again.
2. **Examples, never holdout** (PL17.R2, PL12.R4). If the tenant has a GitHub integration, `read_cases` reads up to 20 case files. They come from its cases folder on the base branch. It inlines an `inventory_ref` as the loader does. `pick_examples` keeps a case only if all of these are true:
   - `evalsuite.api.parse_cases` loads it;
   - `api.holdout_ids` does not name it;
   - it is at most 8,000 characters.

   The first three are used. Without GitHub, the prompt has no examples.
3. **The model** is the tenant's `model` integration: provider, model and API key, stored encrypted like the other secrets. The call uses structured output with `SCHEMA`, so the reply is JSON in the case shape. Tool arguments come back as a JSON string, because a strict schema cannot hold a free-form object; `to_draft` parses them, and anything that is not an object becomes `{}`. Tool names are kept exactly.
4. **Only cases that load are stored.** Each generated case is built into a draft and checked with `parse_cases`. One that does not load is dropped and counted as `refused_by_loader`.
5. **Redaction, then storage.** Each draft goes through `redact_draft`, like an imported trace. If the redaction model cannot run, the job fails and stores nothing. Unlike a trace, a generated case can be made again, so none is held. A draft's `source_kind` is the provider. Its reference is the sha256 of the generated case, so the same output two times is stored one time.
6. **What a person must confirm.** Every synthetic draft starts with `request_type`, `expectations`, `expected_label` and `inventory` to confirm, each with a fixed reason. The run has no label: a person decides if the generated response is good.
7. **The record** (PL17.R4). One audit row, `synth.generate`, per generation. Its data is the provider and model, the sha256 of the prompt, and the example case ids. It also has the input and output tokens, and the counts. Like every audit row (M2.4), the log keeps the hash of that data. The same values, in the clear, are the job's result, which `GET /api/v1/jobs/{id}` returns.

## Low-level design

### The model call

`AnthropicModel.generate` uses the official SDK, pinned in `requirements-service.txt` (and `requirements-judge.txt`) as `anthropic==2.25.0`. It is imported only inside a job, after the tenant's model key is found, so the service and grading never load it; a test checks that in a fresh process.

| Setting | Value | Why |
|---|---|---|
| Model | the tenant's; if it names none, the service's `EVALS_SYNTH_MODEL`, default `claude-sonnet-5-6` | Half the price of Claude Opus 5.6, faster, and no 30-day data retention requirement. A tenant can opt into `claude-opus-5-6`, which needs an organization with 30-day retention |
| `max_tokens` | 16,000 | Room for ten cases and the model's thinking. A reply cut off at the limit fails the job |
| `output_config` | `{"effort": "medium", "format": {"type": "json_schema", "schema": SCHEMA}}` | Medium is the model's default, set on purpose. The schema keeps the reply parseable |
| `betas`, `fallbacks` | `["server-side-fallback-2026-07-01"]`, `"default"` | If the model declines, the API retries on a fallback model in the same call |
| Timeout | 600 s, 2 retries (the SDK's default) | A long reply is normal |

Anything but `stop_reason: end_turn` is an error, each with its own message:

- `refusal`: the model declined, also after the fallback model;
- `schema_enforcement_failed`: the reply did not fit the schema; queue again;
- `max_tokens`: cut off; ask for fewer drafts.

A reply that is not a JSON object is an error too, never a crash. No error message quotes the reply or the provider's message; a status error says only `the model provider answered 401`. A test sends a request through the real SDK to a mock transport and checks the body it sends.

### Migration 0014

`tenant_secrets.name` can now be `model`. Its summary holds the provider and the model. The key is in the ciphertext only.

### Permissions

`drafts.generate` is maintainer, like approval. The `model` integration is set by an admin under Settings, like the others.

## Alternatives

- **Use DeepEval's model wrappers, as the judge does.** Rejected: they wrap a prompt for scoring, not structured output. The SDK's structured output gives a reply that always parses.
- **Examples from the service's stored results.** Rejected: the service stores results, not whole cases. The inventory and expectations exist only in the cases repository.
- **Hold drafts when the redaction model is absent**, as imports do. Rejected: there is no trace to keep a reference to, and the brief can be queued again.
- **Ask for many drafts in many calls.** Deferred: one call for up to ten cases keeps cost and audit simple.

## Verification

| Check | Result |
|---|---|
| `tests/test_synth.py` with Postgres and the SDK | 18 OK |
| Full suite with Postgres | 324 OK, 3 skip (2 DeepEval, 1 because langfuse is installed) |
| Full suite without the optional packages | 324 OK, 151 skip |
| Web | 46 tests OK; typecheck, ESLint and build clean |
| PL17.T1 | Drafts appear with source `synthetic`, status `draft` and source kind `anthropic` |
| PL17.T2 | A holdout case with a marker sentence is in the fake repository, and the captured prompt does not contain it. `pick_examples` drops it in a unit test too |
| PL17.R4 | The audit row's hash equals the hash of the job's result: model, prompt sha256, tokens |
| Redaction | A generated email address is stored as `<EMAIL_1>` |

## Changes for users

- Admins can set a **Model** integration under Settings (Anthropic, a model id and an API key).
- Maintainers see **Generate drafts** on the Drafts screen. The status of the generation shows under the form.
- The service image installs `anthropic` (owner decision at the M3 close-out). Without a tenant model key, nothing calls it.

## Differences from the plan, and limits

- **Anthropic only.** OpenAI and Ollama were deferred to M4 (owner decision), and came in [backlog B4](../backlog/04-model-providers.md). A private or plain-http Ollama server must be in the operator's own `EVALS_OLLAMA_HOSTS`, never only a host a tenant supplies.
- **Cost is recorded as tokens**, not dollars. Prices change, and a price table in the code becomes stale.
- **Data leaves the service.** A generation sends the brief and up to three non-holdout cases to the provider. Those cases are already in the tenant's repository; no trace text is sent.
- **Variants of adversarial templates** came with M3.5 (PL29.R5): the brief's optional `attack`. See [06-adversarial.md](06-adversarial.md).
