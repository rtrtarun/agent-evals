# M3.1 Personal data redaction (PL19)

**Status: built.** Both passes work and are tested, along with the tenant settings. From M3.2, the trace import runs both on every draft before it is stored. It holds a draft as `redaction pending` when the model cannot run ([03-trace-import.md](03-trace-import.md)).

| | |
|---|---|
| Code | [traces/redact.py](../../../evalservice/traces/redact.py): pass 1 and the merge, standard library only. [traces/model.py](../../../evalservice/traces/model.py): pass 2. [redaction.py](../../../evalservice/redaction.py): tenant settings and routes. [schemas.py](../../../evalservice/schemas.py): `RedactionPattern`, `RedactionSettingsRequest`, `RedactionSettings`. [auth/permissions.py](../../../evalservice/auth/permissions.py): `redaction.manage` |
| Migration | [0011_redaction.sql](../../../evalservice/migrations/0011_redaction.sql) |
| Dependencies | `presidio-analyzer==2.2.366`, `spacy==3.8.21` and the `en_core_web_sm` 3.8.0 wheel pinned by sha256, in [requirements-service.txt](../../../requirements-service.txt) |
| Tests | [tests/test_redaction.py](../../../tests/test_redaction.py) (27 tests), with the fixtures [planted.json](../../../tests/fixtures/traces/planted.json), [names.json](../../../tests/fixtures/traces/names.json) and [domain_terms.json](../../../tests/fixtures/traces/domain_terms.json) |
| Plan | [m3-data-loop.md M3.1](../../milestones/m3-data-loop.md#m31-personal-data-redaction-two-passes-pl19) |

## Why

M3 brings real assistant traffic into the service. Traces hold what users typed: names, email addresses, keys pasted by mistake, account ids. PL19 says none of it can be stored or shown. D8 decided on two passes. Patterns are deterministic and testable. A local named-entity model adds what patterns cannot see: names and places.

## High-level design

```mermaid
flowchart LR
    D["draft case<br/>(in memory)"] --> P1["pass 1: patterns<br/>+ tenant patterns"]
    P1 --> P2["pass 2: named-entity model<br/>on already-redacted text"]
    P2 --> OUT["redacted draft<br/>+ report (counts only)"]
    AL["allow list: evidence (disk ids, regions,<br/>tool names) and vocabulary"] -. wins over .-> P1
    AL -. wins over .-> P2
    P2 -. "model missing or failing" .-> HOLD["RedactionPending:<br/>no text returned"]
```

**The rules:**

| Rule | How |
|---|---|
| Typed placeholders, stable in a draft (R2) | One `Redactor` per draft maps each `(type, value)` to `<TYPE_n>`, numbered in order of first appearance, across every string in the draft |
| Report without values (R3, R9) | `{"patterns_only", "model_version", "counts": [{"pass", "type", "count"}]}` |
| The allow list wins (R4) | Two kinds, in both passes. **Evidence** the checks read: disk ids (`disk-\d+`), cloud regions (`eu-west-1`, `us-central1`) and the draft's own tool names. A candidate that touches one is dropped, so a disk id is never cut in half. **Vocabulary:** built-in units, states, environments, cloud error names and common tools, plus the tenant's terms. A candidate inside one is dropped. But a longer match that only contains one still counts. Because of this, `dev@corp.example` is redacted, but `dev` is permitted |
| Tenant patterns (R5) | Up to 20, each with its own `TYPE`, run after the built-in ones |
| The model only adds (R6) | It runs on pass 1's output. A model span that touches a placeholder or an permitted span is dropped |
| Local, pinned, cached (R7) | No text leaves the process. The model is never downloaded at run time. Results are cached by sha256 of the text, per loaded model version |
| Fails closed (R8) | No model, or a model that raises: `RedactionPending`, with no text and no value in the message. Patterns-only mode is a tenant setting, set by an admin and audited |

## Low-level design

### Pass 1: `traces/redact.py`

Standard library only, so its tests run everywhere. All patterns run on the original text. Overlaps are resolved by start, then the longest match, then the first pattern listed.

**Every repeat has an upper bound.** An e-mail local part is at most 64 characters, for example, and a private key body at most 16,000. Before this, the e-mail pattern rescanned the rest of the text from each word boundary: 100,000 characters of `a.a.a.…` took 38 seconds. Now every hostile input tried takes under 1.5 seconds, and a test keeps it so.

**Cloud resource ids keep their shape.** Only the account, subscription or project inside one is redacted, by the `ACCOUNT_ID` and `PROJECT_ID` patterns. So `arn:aws:ec2:us-east-1:123456789012:volume/vol-0abc123` becomes `arn:aws:ec2:us-east-1:<ACCOUNT_ID_1>:volume/vol-0abc123`. The volume is still named, and in the same form in the inventory, the tool arguments and the response.

| Type | Matches |
|---|---|
| `SECRET` | PEM private key blocks. `password=`, `secret:`, `api_key`, `token` and similar followed by a value. Hex runs of 32 or more. Base64-like runs of 40 or more with digits and both cases |
| `TOKEN` | JWTs (`eyJ….….…`), and the value after `Bearer` |
| `API_KEY` | Known prefixes: `sk-` (Anthropic, OpenAI), `AKIA`/`ASIA`, `ghp_`-style and `github_pat_`, `xox?-`, `AIza`, `glpat-`, `evk_` (this service), `pk-lf-`/`sk-lf-` (Langfuse) |
| `EMAIL` | Addresses |
| `PHONE` | International and local forms with 9 to 15 digits |
| `IP_ADDRESS` | IPv4, and IPv6 checked with `ipaddress` (a bare `::` or a time does not count) |
| `ACCOUNT_ID` | 12-digit AWS account ids; GUIDs (Azure subscriptions and tenants) |
| `PROJECT_ID` | The project in a Google `projects/<id>/…` name |
| `CARD` | 13 to 19 digits that pass the Luhn check |
| `ADDRESS` | A house number, capitalised words and a street suffix (`42 Elm Street`, `221B Baker St`) |

**Tenant patterns** run in the worker on every import, and Python's `re` has no time limit. So `tenant_pattern()` accepts only a safe shape before a pattern is saved:

- an upper-case type, and at most 200 characters;
- it starts with **two literal characters**, so a match is tried only where they occur (`OPS-\d{4}`, `corp-[a-z]{2,20}`, `EMP#[0-9]{6}`);
- **every repeat is bounded**, at most `{m,100}`: no `*`, `+` or `{n,}`;
- **no repeat on a group** and **no back-references**, the shapes that backtrack for ever;
- it must compile and must not match empty text.

This fits identifiers such as tickets, employee numbers and host names. Free-form patterns are refused with a reason.

### Pass 2: `traces/model.py`

- **Engine:** Presidio's `AnalyzerEngine` over `SpacyNlpEngine("en_core_web_sm")`, with only the `SpacyRecognizer` registered, for `PERSON` and `LOCATION`.
- **Labels:** spaCy's `GPE`, `LOC` and `FAC` map to `LOCATION`. `ORG`, `NORP` and dates are not redacted (see the limits below).
- **Threshold:** 0.3. The spaCy recognizer scores every hit 0.85, so every entity found is redacted.
- **Loading** checks, in order:
  1. the packages import;
  2. `spacy.util.is_package(MODEL)`, because otherwise Presidio downloads an absent model;
  3. the installed version is the pinned 3.8.0.

  Any failure raises `ModelUnavailable`. A failed load is not remembered, so the next job tries again.
- **Load time:** about 11 seconds the first time in a process, so the worker loads it one time.
- **Version string:** `presidio-analyzer 2.2.366, en_core_web_sm 3.8.0`. It goes into every report.
- **Only spaCy runs.** Presidio's own pattern recognizers are not registered. They are the only users of `tldextract`, the one part of Presidio that can reach the network.

### Tenant settings: migration 0011 and `redaction.py`

| Route | Least role | Does |
|---|---|---|
| `GET /api/v1/redaction` | admin | The tenant's settings, or the defaults (model on, no terms, no patterns) |
| `PUT /api/v1/redaction` | admin | Replaces them. One `redaction.set` audit row. Bad patterns or terms give 400 |

- **`tenant_redaction`** holds one row per tenant: `patterns_only`, `allow_terms` (JSON), `patterns` (JSON), `updated_by` and `updated_at`.
- **Access:** row-level security as usual. `evals_app` can select, insert and update those columns.
- **Tenants:** delete and export include the table.
- **`redaction.rules(conn, ctx)`** turns the row into `redact.Rules` for the import worker.

## Alternatives

| Option | Why not |
|---|---|
| `en_core_web_lg` | The owner chose the small model, for a 12 MB wheel instead of about 560 MB |
| spaCy without Presidio | The owner chose Presidio. It also gives the label mapping and the score rules |
| Presidio's own pattern recognizers for pass 1 | They make pass 1 depend on the optional packages, and their email check imports `tldextract`. Our own patterns are smaller, standard library only, and each has a test |
| Redact `ORG` too | In the sample cases, spaCy's `ORG` hits are "Delete" and "PermissionDenied". The honesty check (C6) needs the latter |
| Keep the original text, encrypted, so that redaction can be undone | PL19.R9 says a redacted value cannot be restored. Reviewers grow the allow list instead |
| Python's `re` timeout for tenant patterns | `re` has none. The `regex` package has one, but pass 1 stays standard library only, so only safe shapes are accepted instead |
| Redact a whole ARN or resource path | The resource name is what a reviewer and the checks need. Only the account in it identifies anyone |
| Let any permitted term veto any match that overlaps it | A common word such as `dev` then protects `dev@corp.example`. Vocabulary protects only itself |

## Verification

| Test | Shows |
|---|---|
| `test_pl19_t1_every_planted_value_is_replaced_by_its_typed_placeholder` | 37 planted values over 10 types. Each text comes out exactly as expected: the value replaced by `<TYPE_1>` and everything around it unchanged, also the rest of a resource id. Key-shaped values are stored in parts in the fixture, so secret scanners do not flag them |
| `test_pl19_t1_all_values_in_one_draft_leave_none_behind` | All of them in one text |
| `test_pl19_t2_disk_ids_and_ordinary_text_survive` | `disk-101`, regions, versions, dates, times, `$70/month`, `500 GB`, `80%`, tool names, `std::vector` and 10-digit numbers are unchanged |
| `test_pl19_r2_one_value_one_placeholder_across_the_draft` | The same address gets the same placeholder in the request, the response and a tool argument |
| `test_pl19_r3_the_report_holds_no_value` | No planted value appears in the report |
| `test_pl21_t1_tool_names_and_keys_stay_byte_for_byte` | A tool name shaped like an email address is kept, as are dictionary keys |
| `test_pl19_r4_tenant_terms_win_over_patterns`, `test_pl19_r5_*` | A tenant term survives. A tenant pattern applies. Seven unsafe patterns are refused |
| `test_pl19_r6_*`, `test_pl19_t4_*`, `test_pl19_t5_*`, `test_pl19_t6_*`, `test_pl19_r8_*` (fake model) | The model sees redacted text, only adds, never touches placeholders or permitted spans, and gives the same output twice. Without it, or when it fails, `RedactionPending` with no value. Patterns-only mode never calls it |
| `RealModel` (4 tests, the pinned model) | PL19.T3: six sentences lose every planted name and place. PL19.T5: the same draft twice, with the cache cleared. PL19.T4: tool names and disk ids survive. R7: an absent model is refused, and `spacy.cli.download` is not called, and another version is refused |
| `TenantSettings` (3 tests, Postgres) | Defaults, then a change that is audited and kept per tenant. `rules()` reads it. Five bad bodies give 400 |

The M2 suites also cover the new route:

- PL2.T1 (every role);
- PL3.T1 (one audit row per write);
- a tenant delete that matches the catalogue.

**No over-redaction on the sample cases.** Both passes over all 11 sample cases (385 strings, 55 runs) make **0 redactions**. Before size units joined the allow list, the model took "GB" for a person.

**Domain vocabulary.** [domain_terms.json](../../../tests/fixtures/traces/domain_terms.json) lists 51 words from cloud traces: units, currencies, states, environments, error names, regions, disk types, cloud and tool names. Each is tried in three sentences. Before the built-in vocabulary, the model redacted "Forbidden", "Jira" and "eu-west-1". Now none of the 51 is touched.

**Added after review of M3.1:**

| Test | Shows |
|---|---|
| `test_resource_ids_keep_their_shape_and_one_placeholder_everywhere` | An ARN in the inventory, a tool argument and the response becomes the same text in all three, with only the account replaced |
| `test_one_placeholder_map_for_every_run_of_a_draft` | Two runs of one draft share placeholders, so C9 sees no false difference between trials |
| `test_pl19_r4_vocabulary_protects_itself_not_what_contains_it` | `dev@corp.example` and `ops@acme-prod.example` are redacted; `dev`, `acme-prod`, `Forbidden`, `disk-101` and `eu-west-1` are not |
| `test_hostile_input_stays_fast` | Seven 50,000-character inputs that used to rescan, each under 5 seconds |
| `test_pl19_t4_the_real_model_leaves_every_placeholder_whole` | Every pass 1 placeholder appears as often after pass 2, and none is cut |
| `test_domain_words_survive_the_real_model` | The 51 words in three sentences each |

**Totals:** 260 tests pass with Postgres (2 skip: DeepEval), with the review additions below and in M3.0. Without the optional packages, 108 skip: 99 need the service packages, and 87 of those also need Postgres.

**The service image carries the model.** `deploy/vm/Dockerfile` installs `requirements-service.txt`, so the pinned wheel is in the image. The image ran with `--network none`, a read-only root, no capabilities and uid 10001, as the worker runs on the VM. `model.load()` succeeds and redacts a name, a place and an email address. The image is 625 MB. `web/openapi.json` and `src/api/schema.ts` are regenerated, and the typecheck is clean.

## Changes for users

- Admins can set the allow list, extra patterns and patterns-only mode with `GET` and `PUT /api/v1/redaction`. There is no screen for it yet; S10 comes with M3.3.
- `requirements-service.txt` now installs spaCy and the model. The service image is 625 MB.

## Differences from the plan, and limits

- **The package is `evalservice/traces/`, not `evalservice/ingest/`,** because `evalservice/ingest.py` already exists (M1). The model module is `traces/model.py`.
- **A known miss.** The small model labels some names as organisations. "Lukas Meyer" in "I sent the snapshot to Lukas Meyer" is labelled `ORG`, so it is not redacted. It is recorded under `known_misses` in [names.json](../../../tests/fixtures/traces/names.json). A tenant pattern or the larger model can catch it. If every `ORG` is redacted, "PermissionDenied" goes, and C6 needs it.
- **Street addresses come from pass 1.** The model finds cities and regions but not "42 Elm Street", so `ADDRESS` is a pattern.
- **The cache lives in each process,** not the database. spaCy on a CPU is deterministic. Re-imports are skipped anyway by trace id (PL21.R6, M3.2).
- **PL19.T6 was finished in M3.2.** `RedactionPending` with no text is tested here. The hold of the draft as `redaction pending`, and its completion when the import is queued again, are tested in [03-trace-import.md](03-trace-import.md).
- **The model wheel's checksum** was computed from the official HTTPS download on 2026-12-25. GitHub publishes no digest for that release asset.
