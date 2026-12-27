# B4 OpenAI and Ollama providers (PL17, PL5.R6)

**Status: built.** A tenant's model integration can now be Anthropic, OpenAI or an Ollama server. Synthetic drafts and the judge job both use it. The CLI's `--judge openai` and `--judge ollama` already existed; this brings the same choice to the service.

| | |
|---|---|
| Service | `OpenAIModel`, `OllamaModel`, `check_ollama` and `build_model` in [synth.py](../../../evalservice/synth.py); `PROVIDERS`, `judge_model` and the Ollama check in [judging.py](../../../evalservice/judging.py); `judging.judge_model` in [alignment.py](../../../evalservice/alignment.py); `ModelSecret` in [schemas.py](../../../evalservice/schemas.py); `base_url` sealed in [vault.py](../../../evalservice/vault.py); `EVALS_OLLAMA_HOSTS` in [config.py](../../../evalservice/config.py) |
| Core | `make_judge(..., base_url)` in [api.py](../../../evalsuite/api.py) and DeepEval's `OllamaModel(base_url=...)` in [deepeval_judge.py](../../../evalsuite/judge/deepeval_judge.py), imported only when a judge runs |
| UI | The model form in [SettingsAdmin.tsx](../../../web/src/pages/SettingsAdmin.tsx): a provider choice, and a server address in place of the key for Ollama |
| Dependencies | `openai==3.76.1` in `requirements-service.txt`, the same pin as `requirements-judge.txt` (owner approval 2026-12-26). Ollama is called with httpx, so no new package |
| Deploy | `EVALS_OLLAMA_HOSTS` in [vm.env.example](../../../deploy/vm/vm.env.example) and [docker-compose.yml](../../../deploy/vm/docker-compose.yml) |
| Tests | [test_synth.py](../../../tests/test_synth.py): 5 unit tests and 2 against the pinned OpenAI SDK on a mock transport; [test_judge_job.py](../../../tests/test_judge_job.py): 3 with Postgres; [team.test.tsx](../../../web/src/pages/team.test.tsx) |

## 1. Why

M3.4 shipped synthetic drafts with Anthropic only, and M4.1's judge job did the same. The owner deferred OpenAI and Ollama to M4 and approved them for this backlog. Some teams cannot send data to a hosted model at all. An Ollama server on their own network is the only judge they can use.

## 2. High-level design

```mermaid
flowchart LR
    S["Settings: model integration<br/>anthropic | openai | ollama"] --> V["vault: model<br/>(key or base_url sealed)"]
    V --> D["synthetic_drafts job"]
    V --> J["judge job"]
    D -->|anthropic| A["Anthropic SDK<br/>structured output"]
    D -->|openai| O["OpenAI SDK<br/>response_format json_schema"]
    D -->|ollama| H["httpx POST /api/chat<br/>format = SCHEMA"]
    J -->|"all three"| E["DeepEval GEval<br/>(as the CLI's --judge)"]
    H -. "SR-7: https public,<br/>or EVALS_OLLAMA_HOSTS" .-> C["check_ollama"]
    J -. ollama .-> C
```

## 3. Low-level design

- **`ModelSecret`.**
  - `provider` is `anthropic`, `openai` or `ollama`.
  - Anthropic and OpenAI need `api_key`. Ollama takes `base_url` and no key, and `base_url` is accepted for Ollama only.
  - OpenAI and Ollama must name `model`, because the service default (`EVALS_SYNTH_MODEL`) is a Claude model.
  - Model ids can now hold `:`, `_` and `/`, as in `llama3.1:8b`.
  - `base_url` is sealed with the key and not shown in the summary, because a URL can hold a credential.
- **Synthetic drafts.**
  - `OpenAIModel` calls `chat.completions.create` with a `json_schema` response format, the same `SCHEMA` and `max_completion_tokens`. A finish reason other than `stop` is an error: `length` is "cut off" and `content_filter` is "declined". Errors name the status only, never the reply.
  - `OllamaModel` posts to `<base_url>/api/chat` with `stream: false` and `format: SCHEMA`. It uses its own httpx client with a 600-second timeout. Token counts come from `prompt_eval_count` and `eval_count`.
  - Neither SDK is imported until a job runs. A test checks that the service loads neither `anthropic` nor `openai` at start.
- **The judge job.**
  - Anthropic keeps `EVALS_JUDGE_MODEL`. OpenAI and Ollama use the integration's model (`judging.judge_model`), and alignments use the same rule.
  - The handler refuses a job if its queued provider is not the integration's current provider. Because of this, a key never goes with the wrong provider. After a change to the integration, queue the job again.
  - For Ollama, DeepEval's `OllamaModel` gets the tenant's `base_url`.
- **SR-7.** `check_ollama` runs before every Ollama call, for drafts and for the judge.
  - The URL must be https and resolve only to public addresses, unless the operator lists its host name in `EVALS_OLLAMA_HOSTS`. A listed host can also use plain http, because a local Ollama has no TLS.
  - The list is Ollama's own, as the M4 plan says. A tenant cannot aim "Ollama" at a private Langfuse host from `EVALS_PRIVATE_SOURCE_HOSTS`.

## 4. Alternatives

- **The `ollama` Python package in the service.** Rejected by the owner: one POST with httpx, already pinned, does the same.
- **One operator-pinned `OLLAMA_BASE_URL` for every tenant,** as the M4 plan sketched. This is safer, but tenants with their own public Ollama cannot use it. The allow-list keeps private hosts under the operator's control and lets public https hosts through, as for Langfuse hosts.
- **OpenAI's strict structured output.** Not used: strict mode also needs every optional field in the `required` list. `SCHEMA` is already strict in its own way (no extra properties), and the loader refuses anything that does not fit.

## 5. Verification

- **Unit:**
  - `build_model` picks the right client with the tenant's model.
  - `ModelSecret` refuses eight wrong shapes. Examples: an absent key, an absent model, a stray `base_url`, a URL with a user name, and a non-http scheme.
  - `check_ollama` passes public https and listed hosts, and refuses plain http, private addresses and other schemes.
  - The Ollama request carries the schema and the messages. Its failures say what went wrong, but do not quote the reply.
- **OpenAI SDK, against a mock transport:** the request goes to `/v1/chat/completions` with the tenant's model and the schema. Errors and cut-offs name no reply text.
- **Judge job (Postgres):**
  - OpenAI and Ollama integrations queue jobs with their own model, and the handler gets the key or base URL.
  - A private Ollama server is a dead letter that names `EVALS_OLLAMA_HOSTS`.
  - A job queued for another provider is refused.
- **UI:** the form sends `{provider, model, api_key}` for Anthropic and `{provider, model, base_url}` for Ollama, with no key field.
- **Full suite:** 508 tests, 2 skipped with every package and the database. With system Python, 238 skip.

## 6. Changes for users

- In Settings, choose the provider under "Model, for synthetic drafts and the judge".
- For Ollama, give the server address. An operator must list a private or plain-http server in `EVALS_OLLAMA_HOSTS`.
- An OpenAI or Ollama judge uses the model named in the integration. There is no price table for those models. Because of this, the judge's spend is counted in tokens only, unless the operator adds prices in `EVALS_MODEL_PRICES`.

## 7. Limits

- Not called against live OpenAI or Ollama servers. The OpenAI tests use the pinned SDK on a mock transport, and Ollama uses a fake HTTP client. The CLI's Ollama judge was run live in M1 (`reports/judge-ollama/`).
- Small local models often ignore parts of the schema. Drafts the loader refuses are dropped and counted, as in M3.4.
- DNS rebinding between `check_ollama` and the call is not caught, as for Langfuse and webhook hosts.
