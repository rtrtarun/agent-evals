# M3.1 Personal data redaction (PL19)

**Status: built.** Both passes work and are tested, along with the tenant settings. Nothing calls them yet: the trace import (M3.2) will run redaction on every draft before it is stored. Until then, the "held as `redaction pending`" half of PL19.T6 waits for M3.2.

| | |
|---|---|
| Code | [traces/redact.py](../../../evalservice/traces/redact.py) (pass 1 and the merge, standard library only), [traces/model.py](../../../evalservice/traces/model.py) (pass 2), [redaction.py](../../../evalservice/redaction.py) (tenant settings and routes), [schemas.py](../../../evalservice/schemas.py) (`RedactionPattern`, `RedactionSettingsRequest`, `RedactionSettings`), [auth/permissions.py](../../../evalservice/auth/permissions.py) (`redaction.manage`) |
| Migration | [0011_redaction.sql](../../../evalservice/migrations/0011_redaction.sql) |
| Dependencies | `presidio-analyzer==2.2.366`, `spacy==3.8.21` and the `en_core_web_sm` 3.8.0 wheel pinned by sha256, in [requirements-service.txt](../../../requirements-service.txt) |
| Tests | [tests/test_redaction.py](../../../tests/test_redaction.py) (21 tests), with the fixtures [planted.json](../../../tests/fixtures/traces/planted.json) and [names.json](../../../tests/fixtures/traces/names.json) |
| Plan | [m3-data-loop.md M3.1](../../milestones/m3-data-loop.md#m31-personal-data-redaction-two-passes-pl19) |

## Why

M3 brings real assistant traffic into the service. Traces hold what users typed: names, email addresses, keys pasted by mistake, account ids. PL19 says none of it may be stored or shown. D8 decided on two passes. Patterns are deterministic and testable. A local named-entity model adds what patterns cannot see: names and places.

## High-level design

```mermaid
flowchart LR
    D["draft case<br/>(in memory)"] --> P1["pass 1: patterns<br/>+ tenant patterns"]
    P1 --> P2["pass 2: named-entity model<br/>on already-redacted text"]
    P2 --> OUT["redacted draft<br/>+ report (counts only)"]
    AL["allow list: disk ids, size units,<br/>tool names, tenant terms"] -. wins over .-> P1
    AL -. wins over .-> P2
    P2 -. "model missing or failing" .-> HOLD["RedactionPending:<br/>no text returned"]
```

**The rules:**

| Rule | How |
|---|---|
| Typed placeholders, stable in a draft (R2) | One `Redactor` per draft maps each `(type, value)` to `<TYPE_n>`, numbered in order of first appearance, across every string in the draft |
| Report without values (R3, R9) | `{"patterns_only", "model_version", "counts": [{"pass", "type", "count"}]}` |
| Allow list wins (R4) | Spans of disk ids (`disk-\d+`), size units (`GB`, `TiB`, `IOPS`, …), the draft's own tool names and the tenant's terms. A candidate that touches one is dropped, in both passes |
| Tenant patterns (R5) | Up to 20, each with its own `TYPE`, run after the built-in ones |
| The model only adds (R6) | It runs on pass 1's output. A model span that touches a placeholder or an allowed span is dropped |
| Local, pinned, cached (R7) | No text leaves the process. The model is never downloaded at run time. Results are cached by sha256 of the text, per loaded model version |
| Fails closed (R8) | No model, or a model that raises: `RedactionPending`, with no text and no value in the message. Patterns-only mode is a tenant setting, set by an admin and audited |

## Low-level design

### Pass 1: `traces/redact.py`

Standard library only, so its tests run everywhere. All patterns run on the original text. Overlaps are resolved by start, then the longest match, then the first pattern listed.

| Type | Matches |
|---|---|
| `SECRET` | PEM private key blocks. `password=`, `secret:`, `api_key`, `token` and similar followed by a value. Hex runs of 32 or more. Base64-like runs of 40 or more with digits and both cases |
| `TOKEN` | JWTs (`eyJ….….…`), and the value after `Bearer` |
| `API_KEY` | Known prefixes: `sk-` (Anthropic, OpenAI), `AKIA`/`ASIA`, `ghp_`-style and `github_pat_`, `xox?-`, `AIza`, `glpat-`, `evk_` (this service), `pk-lf-`/`sk-lf-` (Langfuse) |
| `EMAIL` | Addresses |
| `PHONE` | International and local forms with 9 to 15 digits |
| `IP_ADDRESS` | IPv4, and IPv6 checked with `ipaddress` (a bare `::` or a time does not count) |
| `ACCOUNT_ID` | 12-digit AWS account ids; GUIDs (Azure subscriptions and tenants) |
| `ARN` | `arn:aws…` in every partition |
| `RESOURCE_ID` | Azure `/subscriptions/<guid>/…` paths; Google `projects/<id>/…` names |
| `CARD` | 13 to 19 digits that pass the Luhn check |
| `ADDRESS` | A house number, capitalised words and a street suffix (`42 Elm Street`, `221B Baker St`) |

**Tenant patterns** pass `tenant_pattern()` before they are saved:

- an upper-case type;
- at most 200 characters;
- they must compile and must not match empty text;
- no back-references and no nested repeats such as `(a+)+`.

The last rule stops patterns that could backtrack for ever. They would otherwise run on every import.

### Pass 2: `traces/model.py`

- **Engine:** Presidio's `AnalyzerEngine` over `SpacyNlpEngine("en_core_web_sm")`, with only the `SpacyRecognizer` registered, for `PERSON` and `LOCATION`.
- **Labels:** spaCy's `GPE`, `LOC` and `FAC` map to `LOCATION`. `ORG`, `NORP` and dates are not redacted (see the limits below).
- **Threshold:** 0.3. The spaCy recognizer scores every hit 0.85, so every entity found is redacted.
- **Loading** checks, in order:
  1. the packages import;
  2. `spacy.util.is_package(MODEL)`, because Presidio would otherwise download a missing model;
  3. the installed version is the pinned 3.8.0.

  Any failure raises `ModelUnavailable`. A failed load is not remembered, so the next job tries again.
- **Load time:** about 11 seconds the first time in a process, so the worker loads it once.
- **Version string:** `presidio-analyzer 2.2.366, en_core_web_sm 3.8.0`. It goes into every report.
- **Only spaCy runs.** Presidio's own pattern recognizers are not registered, and they are the only users of `tldextract`, the one part of Presidio that could reach the network.

### Tenant settings: migration 0011 and `redaction.py`

| Route | Least role | Does |
|---|---|---|
| `GET /api/v1/redaction` | admin | The tenant's settings, or the defaults (model on, no terms, no patterns) |
| `PUT /api/v1/redaction` | admin | Replaces them. One `redaction.set` audit row. Bad patterns or terms give 400 |

- **`tenant_redaction`** holds one row per tenant: `patterns_only`, `allow_terms` (JSON), `patterns` (JSON), `updated_by` and `updated_at`.
- **Access:** row-level security as usual. `evals_app` may select, insert and update those columns.
- **Tenants:** delete and export include the table.
- **`redaction.rules(conn, ctx)`** turns the row into `redact.Rules` for the import worker.

## Alternatives

| Option | Why not |
|---|---|
| `en_core_web_lg` | The owner chose the small model, for a 12 MB wheel instead of about 560 MB |
| spaCy without Presidio | The owner chose Presidio. It also gives the label mapping and score handling |
| Presidio's own pattern recognizers for pass 1 | They would make pass 1 depend on the optional packages, and their email check imports `tldextract`. Our own patterns are smaller, standard library only, and each has a test |
| Redact `ORG` too | In the sample cases, spaCy's `ORG` hits are "Delete" and "PermissionDenied". The honesty check (C6) needs the latter |
| Keep the original text, encrypted, to allow undoing | PL19.R9 says a redacted value cannot be restored. Reviewers grow the allow list instead |
| Python's `re` timeout for tenant patterns | `re` has none. The `regex` package has one, but pass 1 stays standard library only, so risky shapes are refused instead |

## Verification

| Test | Shows |
|---|---|
| `test_pl19_t1_every_planted_value_is_replaced_by_its_typed_placeholder` | 37 planted values over 11 types. Each one is gone, with `<TYPE_1>` in its place and the text around it intact. Key-shaped values are stored in parts in the fixture, so secret scanners do not flag them |
| `test_pl19_t1_all_values_in_one_draft_leave_none_behind` | All of them in one text |
| `test_pl19_t2_disk_ids_and_ordinary_text_survive` | `disk-101`, regions, versions, dates, times, `$70/month`, `500 GB`, `80%`, tool names, `std::vector` and 10-digit numbers are unchanged |
| `test_pl19_r2_one_value_one_placeholder_across_the_draft` | The same address gets the same placeholder in the request, the response and a tool argument |
| `test_pl19_r3_the_report_holds_no_value` | No planted value appears in the report |
| `test_pl21_t1_tool_names_and_keys_stay_byte_for_byte` | A tool name shaped like an email address is kept, as are dictionary keys |
| `test_pl19_r4_tenant_terms_win_over_patterns`, `test_pl19_r5_*` | A tenant term survives. A tenant pattern applies. Seven unsafe patterns are refused |
| `test_pl19_r6_*`, `test_pl19_t4_*`, `test_pl19_t5_*`, `test_pl19_t6_*`, `test_pl19_r8_*` (fake model) | The model sees redacted text, only adds, never touches placeholders or allowed spans, and gives the same output twice. Without it, or when it fails, `RedactionPending` with no value. Patterns-only mode never calls it |
| `RealModel` (4 tests, the pinned model) | PL19.T3: six sentences lose every planted name and place. PL19.T5: the same draft twice, with the cache cleared. PL19.T4: tool names and disk ids survive. R7: a missing model is refused without calling `spacy.cli.download`, and another version is refused |
| `TenantSettings` (3 tests, Postgres) | Defaults, then a change that is audited and kept per tenant. `rules()` reads it. Five bad bodies give 400 |

The M2 suites cover the new route too: PL2.T1 (every role), PL3.T1 (one audit row per write) and tenant delete matching the catalogue.

**No over-redaction on the sample cases.** Both passes over all 11 sample cases (385 strings, 55 runs) make **0 redactions**. Before size units joined the allow list, the model took "GB" for a person.

**Totals:** 251 tests pass with Postgres (2 skip: DeepEval). Without the optional packages, 103 skip: 94 need the service packages, and 84 of those also need Postgres. `web/openapi.json` and `src/api/schema.ts` are regenerated, and the typecheck is clean.

## Changes for users

- Admins can set the allow list, extra patterns and patterns-only mode with `GET` and `PUT /api/v1/redaction`. There is no screen for it yet; S10 comes with M3.3.
- `requirements-service.txt` now installs spaCy and the model, which makes the service image larger.

## Differences from the plan, and limits

- **The package is `evalservice/traces/`, not `evalservice/ingest/`,** because `evalservice/ingest.py` already exists (M1). The model module is `traces/model.py`.
- **A known miss.** The small model labels some names as organisations. "Lukas Meyer" in "I sent the snapshot to Lukas Meyer" is labelled `ORG`, so it is not redacted. It is recorded under `known_misses` in [names.json](../../../tests/fixtures/traces/names.json). A tenant pattern or the larger model would catch it. Redacting every `ORG` would remove "PermissionDenied", which C6 needs.
- **Street addresses come from pass 1.** The model finds cities and regions but not "42 Elm Street", so `ADDRESS` is a pattern.
- **The cache lives in each process,** not the database. spaCy on a CPU is deterministic. Re-imports are skipped anyway by trace id (PL21.R6, M3.2).
- **PL19.T6 is half done.** `RedactionPending` with no text is tested here. Holding the draft as `redaction pending` and retrying comes with the import job in M3.2.
- **The model wheel's checksum** was computed from the official HTTPS download on 2026-12-25. GitHub publishes no digest for that release asset.
