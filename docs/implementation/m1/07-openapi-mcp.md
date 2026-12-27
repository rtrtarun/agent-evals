# M1.8 OpenAPI and MCP server (PL27)

**Status: built for the core server.** Code: [routes.py](../../../evalsuite/routes.py), [schemas.py](../../../evalsuite/schemas.py), [openapi.py](../../../evalsuite/openapi.py), [mcp.py](../../../evalsuite/mcp.py), and [server.py](../../../evalsuite/server.py), which now dispatches from the route table. Tests: [tests/test_openapi.py](../../../tests/test_openapi.py), [tests/test_mcp.py](../../../tests/test_mcp.py), and the test-only checker [tests/schema_check.py](../../../tests/schema_check.py). Spec: [PL27](../../platform-spec.md#pl27-openapi-and-mcp-server-f4).

FastAPI generates the service's `/api/v1/openapi.json`. It comes with the service in M1.2, and the TypeScript types built from it (PL27.R4) come with the UI in M1.9. They need code that does not exist yet.

## Why

**OpenAPI.** The HTTP API was described only in prose. A client in another language had to read Python to learn the case format. A machine-readable description lets people generate clients, try the API in standard tools, and catch a changed response shape in review. The service and the React UI (M1.2, M1.9) will be built on the same approach.

**MCP.** Code assistants and agent IDEs talk to tools through the Model Context Protocol. With an MCP server, a developer can ask their assistant "grade this case" or "why did run t3 fail?". The assistant then gets the real verdict and check reasons from the tool, not a guess. That is the "meet developers where they work" goal of M1.

The risk in both is **drift**: a description that says one thing while the server does another. The design removes it at the source. A later test for it is then not necessary.

## High-level design

```mermaid
flowchart TB
    MODELS["models.py constants<br/>(request types, states, labels...)"] --> SCH["schemas.py<br/>JSON Schema 2020-12"]
    ROUTES["routes.py<br/>ROUTES table + handlers"]
    SCH --> ROUTES
    ROUTES --> SRV["server.py<br/>dispatch by table"]
    ROUTES --> OA["openapi.py<br/>document()"]
    OA --> GET["GET /openapi.json<br/>python -m evalsuite openapi"]
    SCH --> MCP["mcp.py<br/>tool input/output schemas"]
    MCP --> API["evalsuite.api"]
    SRV --> API
    CLIENT["MCP client<br/>(IDE, assistant)"] -->|"JSON-RPC over stdio"| MCP
```

- **One route table.** The server looks up handlers in `routes.ROUTES`, and the OpenAPI document is built from the same table. A route added to one is added to the other.
- **One set of schemas.** OpenAPI components and MCP tool schemas both come from `schemas.py`. That module builds its enums from the constants in `models.py`, the same constants the loader validates against.
- **The loader stays the authority.** The schemas describe what `models.parse_case` accepts; requests are not validated against them. Because of this, the schemas cannot reject something that the tool accepts, or the reverse, without a failed test (below).

## Low-level design

### Route table and OpenAPI

`Route(method, path, handler, summary, request, response)`. The four routes:

| Route | Request schema | Response |
|---|---|---|
| `GET /health` | none | `Health` |
| `GET /openapi.json` | none | the document |
| `POST /evaluate` | `Case`, or `{"cases": [Case, ...]}` | `Report` |
| `POST /compare` | `{"cases", "base", "new"}` | `Comparison` |

`openapi.document()` returns OpenAPI 3.1.0. Each operation has an `operationId` from its path, a 200 response, and 404. POST operations also have 400 and 413, as the server does. Named schemas go under `components/schemas`, and every use, nested ones included, is replaced by a `$ref`. `dumps()` sorts keys and uses LF, so the same code gives the same bytes. There are no timestamps in it.

`API_VERSION` is `1.0.0`; bump it when a route or schema changes.

### Schemas

JSON Schema 2020-12, the dialect of OpenAPI 3.1. Records the loader builds with `**record` (disks, tool calls, expected calls) are closed with `additionalProperties: false`, because the loader rejects unknown keys there too. A case itself is open, because the loader ignores unknown top-level keys. `Report` and `Comparison` describe their key fields and stay open. Because of this, a new report field does not break clients.

### MCP server

Transport: stdio, one JSON-RPC 2.0 message per line, UTF-8 on both streams whatever the platform's locale, LF only. Only replies go to stdout.

| Method | Reply |
|---|---|
| `initialize` | The protocol version (the client's, if supported, else the newest), `capabilities.tools`, `serverInfo` and short instructions |
| `ping` | `{}` |
| `tools/list` | The five tools |
| `tools/call` | `content` (the JSON as text), `structuredContent` (the object) and `isError` |
| any notification | no reply |
| a batch (an array) | an array of replies, for the 2025-03-26 and older revisions that permit batches |

Supported revisions: **2025-11-25** (newest, the pin), 2025-06-18, 2025-03-26 and 2024-11-05.

**Tools.** Each has `inputSchema` with `additionalProperties: false`, an `outputSchema`, and annotations `readOnlyHint: true`, `destructiveHint: false`, `idempotentHint: true` and `openWorldHint: false`.

| Tool | Arguments | Calls |
|---|---|---|
| `evaluate_case` | `case` | `api.evaluate_cases(api.parse_cases([case]))` |
| `evaluate_cases` | `cases`?, `version`? | `api.evaluate_cases` |
| `compare` | `cases`?, `base`, `new` | `api.compare_cases` |
| `list_checks` | none | the registry: id, name, dimension, severity, scope |
| `explain_run` | `cases`?, `case_id`, `version`, `run_id` | the run's result, plus `failing_checks` |

**Errors**, in two kinds as the protocol asks:

| Problem | Reply |
|---|---|
| Not JSON | JSON-RPC error -32700, `id: null` |
| Not a JSON-RPC 2.0 request, or an empty batch | -32600 |
| Unknown method | -32601 |
| Unknown tool, or `params` not an object | -32602 |
| Bad tool arguments, a case that fails validation, an unknown run | A normal result with `isError: true` and the message as text, so the model can correct itself |

The server continues to read after every error.

**Read-only and local (PL27.R3).**
- No tool writes a file, and there is no judge and no network code.
- Cases are inline: `inventory_ref` is refused, as over HTTP, so a request cannot make the server read a file.
- `--cases DIR` is the one exception. The person who starts the server chooses the folder; a request cannot. Tools given no `cases` use that folder.

## Alternatives

| Option | Why not |
|---|---|
| Hand-written `openapi.yaml` | Drifts from the server: nothing ties them together |
| Generate OpenAPI: move the core server to FastAPI | The core is standard library only (agents.md). FastAPI comes in M1.2, for the service only. |
| Validate requests against the schemas | Two validators that can disagree. The loader already gives precise messages with file and field. |
| The official MCP Python SDK | A third-party dependency (with its own dependencies) for about 160 lines of protocol. The subset used here is small and pinned. |
| MCP over HTTP (streamable HTTP) | Needs authentication and a network listener. Stdio is local by construction, which PL27.R3 asks for. |
| Let a tool take a file path | An assistant can be steered by text in a case or a web page. A tool that reads any path it gets can exfiltrate files. |
| Refuse requests before `initialize` | The protocol tells clients to initialize first, but a lenient server costs nothing here and helps simple scripts |

## Verification

| Test | Shows |
|---|---|
| PL27.T1 `test_pl27_t1_structure_is_valid` | OpenAPI 3.1.0, unique `operationId`s, a 200 on every operation, every `$ref` resolves |
| PL27.T1 `test_pl27_t1_every_route_is_described` | Described routes equal `routes.ROUTES` exactly |
| `test_validates_with_a_third_party_validator` | `openapi-spec-validator` accepts it. Optional: runs only where installed (checked locally with 0.9.0) |
| `test_same_document_every_time` | Same bytes on every call, LF only |
| `test_every_sample_case_fits`, `test_report_and_comparison_fit` | All 11 sample cases (inventory inline), the sample report and the v1-to-v2 comparison fit the schemas |
| `test_the_checker_catches_a_bad_case` | The test checker does reject a bad request type and an unknown disk field |
| `test_the_server_serves_its_description_and_every_route` | A live server returns the same document at `/openapi.json`, and 200 on every route in the table |
| PL27.T2 `test_pl27_t2_an_mcp_client_grades_a_case` | A subprocess `python -m evalsuite mcp`: `initialize`, a notification (no reply), `tools/list` (five tools), `tools/call evaluate_case`; verdicts equal `api.evaluate_case` |
| `test_version_negotiation` | Each supported revision is echoed; an unknown one gets the newest |
| `test_malformed_input_gets_errors_not_a_crash` | Parse error, invalid request, unknown method, unknown tool, bad params, empty batch, each with the right code, then a `ping` still answers |
| `test_bad_tool_input_is_a_tool_error` | Absent, invalid and unknown arguments (such as `judge`) give `isError`, with no structured content |
| `test_a_request_never_names_a_file` | `inventory_ref` is refused |
| `test_evaluate_cases_and_compare_match_the_sdk` | Results equal the SDK's, from the folder and inline; every output fits its tool's `outputSchema` |
| `test_list_checks`, `test_explain_run`, `test_without_a_folder_cases_are_required`, `test_every_tool_is_read_only`, `test_batch` | As named |

`tests/schema_check.py` is a 50-line checker for the JSON Schema keywords `schemas.py` uses, so these tests need no install.

The full suite passed: 131 tests; 8 skip without the optional packages, and 2 in the venv with pytest and the validator. The current HTTP tests pass unchanged after the move to the route table. Reports are unchanged.

## Changes for users

- `GET /openapi.json` on the HTTP API, and `python -m evalsuite openapi` to print it.
- `python -m evalsuite mcp [--cases DIR]`. A client configuration example is in [platform-design.md section 2.4](../../platform-design.md#24-mcp-server).
- `/health` already listed C12; its docs now say so.

## Differences from the plan, and limits

- **The service's OpenAPI and the TypeScript types are not here.** They came with M1.2 and M1.9: see [08-service-store.md](08-service-store.md) and [09-react-ui.md](09-react-ui.md).
- **`openapi-spec-validator` is not pinned or installed in CI.** The structural test and the schema-fit tests always run. The third-party check runs where the package is present. To add it to CI is a new dev dependency, and the owner decides that.
- **Tested against the protocol as written, not a live MCP client.** The subprocess test plays the client. A try from a real assistant (Claude Code, an IDE) is a manual step for the M1 sign-off.
- **No `resources` or `prompts`,** only tools. The report is returned by the tools rather than exposed as a resource; PL27 asks only for tools.
- **`explain_run` evaluates the whole case list** to find one run. For the samples this is instant; for large folders, pass just the one case.
- **`schemas.py` must change with the case format.** Enums follow `models.py` on their own, but a new field must be added by hand. The schema-fit tests fail if a sample case uses a field that a closed schema does not permit. That catches the usual case.
