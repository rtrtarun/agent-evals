# M2.2 Tenants: create, export, delete, secrets and limits (PL1)

**Status: built.** The tenant switcher in the top bar comes with the UI stage.

| | |
|---|---|
| Code | [tenants.py](../../../evalservice/tenants.py), [vault.py](../../../evalservice/vault.py), the limit check in [app.py](../../../evalservice/app.py), commands in [`__main__.py`](../../../evalservice/__main__.py) |
| Migration | [0006_tenants.sql](../../../evalservice/migrations/0006_tenants.sql) |
| Tests | [tests/test_team.py](../../../tests/test_team.py) `Tenants` (8 tests), and `AuditLog` for the new write routes |
| Plan | [m2-team.md M2.2](../../milestones/m2-team.md#m22-multi-tenancy-pl1) |

## Why

M2.1 kept tenants apart, but tenants were still made by hand in SQL. A shared service needs four more things:

- Someone who can create a tenant and hand it to its first admin.
- A way to take a tenant's data out in full, for a customer who leaves or an auditor who asks, and to delete it in full (PL1.R6).
- A place for each tenant's own Langfuse and GitHub credentials that no one reading the database can use (PL1.R3).
- A cap on how much one tenant can ask of a shared server (PL1.R5).

PL1.T1, the cross-tenant test, belongs here too. Only now does every kind of tenant object exist that a route could leak.

## High-level design

```mermaid
flowchart TB
    SA["service admin<br/>(users.service_admin)"] -->|"POST/GET/DELETE /tenants<br/>PUT /tenants/{id}/limits"| T["tenants.py<br/>platform_tx: SET LOCAL ROLE evals_platform"]
    TA["tenant admin"] -->|"GET /tenants/{own}/export"| T
    TA -->|"PUT/GET/DELETE /integrations"| V["vault.py<br/>Fernet, sealed to tenant + name"]
    T --> PG[("Postgres")]
    V --> PG
    T -->|"one row per action,<br/>in the tenant's chain"| A["audit_events<br/>(kept after delete)"]
    KEY["EVALS_SECRET_KEY<br/>(outside the database)"] -.-> V
```

- **Only `tenants.py` leaves the tenant scope.** It works as `evals_platform`, whose policies see every tenant. A test fails if any other module names that role.
- **Every tenant action is audited in that tenant's own chain:** create, limits, export and delete. A deleted tenant's chain ends with `tenant.delete`, and stays.

## Low-level design

### Migration `0006_tenants.sql`

| Table | Columns | Notes |
|---|---|---|
| `tenant_secrets` | `tenant_id`, `name` (`langfuse` or `github`), `summary` (jsonb), `ciphertext`, `updated_by`, `updated_at` | Row-level security. `evals_app` may read and write its own tenant's rows |
| `tenant_limits` | `tenant_id`, `evaluations_per_hour` (NULL means no limit), `updated_by`, `updated_at` | `evals_app` reads; only `evals_platform` writes |

### Tenants (`tenants.py`)

| Route | Who | Does |
|---|---|---|
| `GET /tenants` | service admin | Each tenant with its member and evaluation counts and its limit |
| `POST /tenants {tenant_id, name, admin_email}` | service admin | Creates the tenant and makes the person its admin. They must have signed in once (404 otherwise); 409 if the tenant exists. `tenant_id` is lower case, digits and dashes |
| `DELETE /tenants/{id}?confirm={id}` | service admin | Without the matching `confirm`, 400. Deletes every row of the tenant from 13 tables, children first, and keeps `audit_events` and `audit_heads`. Returns the counts. Sessions that had chosen it lose their tenant (the foreign key sets it to NULL) |
| `PUT /tenants/{id}/limits {evaluations_per_hour}` | service admin | Sets the limit, or removes it with `null` |
| `GET /tenants/{id}/export` | that tenant's admin, or a service admin | A `.tar.gz`, described below. Another tenant's id gives 404 to a tenant admin, never 403 (PL1.T1) |

**Service admins** are people with `users.service_admin`. No route can set it: the operator runs `python -m evalservice grant-service-admin EMAIL [--revoke]`, which uses the owner connection. API keys are never service admins. In local mode the developer is one.

**The export** holds:

- `<tenant>/index.json`, with the format name and the row count per file;
- one `<table>.jsonl` per tenant table, in key order;
- `users.jsonl` for the tenant's members (id, email, name).

It never contains a secret or a credential hash: `api_keys` is exported without `key_sha256`, `tenant_secrets` without `ciphertext`, and sessions are not exported. The `tenant.export` audit row is written first, in the same transaction, so the archive contains the record of its own export. The archive is built in memory, which is fine at M2's sizes; see the limits.

**The table lists are checked against the database.** `DELETE_ORDER` plus `KEPT_ON_DELETE`, and `EXPORT`, must each equal the set of tables that have a `tenant_id`, read from the catalogue. A later migration that adds a tenant table fails the test until export and delete cover it.

### Secrets (`vault.py`)

- **Key:** `EVALS_SECRET_KEY` is one or more Fernet keys, comma-separated, read from the environment. On the VM it comes from the secret store (D5). Without it, the secret routes answer 503.
- **Encryption:** Fernet (AES-128-CBC with HMAC-SHA256) through `MultiFernet`. The first key encrypts, and every key can decrypt.
- **Sealed to the row:** the plaintext is `{"tenant", "name", "values"}`, and `decrypt` refuses a token whose tenant or name differs from the row. Someone who copies one tenant's ciphertext into another tenant's row gets `SecretUnreadable`, not the other tenant's credentials.
- **What is stored in clear:** `summary` holds the Langfuse host and public key, or the GitHub app id, installation id, repository, branch and cases path. `GET /integrations` returns only the summary.
- **Who decrypts:** only `vault.read()`, called by the code that talks to the other service. The GitHub App in M2.5 is the first. The service does not yet export to Langfuse itself; the CLI's `--langfuse` keeps using local environment variables.
- **Rotation:** set `EVALS_SECRET_KEY=new,old`, run `python -m evalservice rotate-secret-key`, then remove the old key.
- **Audit:** `integration.set` and `integration.remove`, with the secret fields masked in `input_hash`.

| Route | Who | Body |
|---|---|---|
| `GET /integrations` | admin | Names and summaries |
| `PUT /integrations/langfuse` | admin | `host` (https), `public_key`, `secret_key` |
| `PUT /integrations/github` | admin | `app_id`, `installation_id`, `repository` (`owner/name`), `base_branch`, `cases_path`, `private_key` (PEM) |
| `DELETE /integrations/{name}` | admin | 204, or 404 |

### Limits (PL1.R5)

`POST /evaluations` checks the limit before grading. It counts the tenant's `evaluation.start` audit rows of the last hour. Repeats count, since they still cost a grading. At the limit the reply is `429 rate_limited` with `Retry-After: 3600`. The other two limits in the plan are left out: judge spend per day needs the judge in the service (M4), and storage needs object storage. Judge spend came in [M4.5](../m4/05-cost-latency.md), and storage, measured in Postgres, in [backlog B7](../backlog/07-storage-limit.md).

## Alternatives

| Option | Why not |
|---|---|
| Store secrets in clear with database encryption at rest | A database dump or backup would hold usable credentials |
| One Fernet key per tenant | More keys to keep without more safety: the service needs them all at once. Sealing the plaintext to the tenant stops cross-tenant reuse |
| Postgres `pgcrypto` | The key would travel in SQL and could appear in the statement log |
| Soft delete (a `deleted_at` flag) | PL1.R6 asks for deletion in full, and soft-deleted rows would stay in every backup |
| Export as a database dump | Not readable without Postgres, and would include other tenants' rows or need per-table filters anyway |
| A separate counter table for limits | The audit log already has one row per start, and is append-only |

## Verification

| Test | Shows |
|---|---|
| `test_a_service_admin_creates_and_lists_tenants` | A tenant admin and an admin API key get 403. An unknown first admin gives 404 and creates nothing. 201, then 409 on a repeat. The list shows 1 member. The new admin's role is `admin`, and their chain starts with `tenant.create` by the service admin |
| `test_pl1_t1_no_route_shows_another_tenants_rows` | **PL1.T1.** Tenant "theirs" has an evaluation of a case unique to it, a dataset, a key, a member and an integration. The admin of "ours" calls every route with an id in its path (all methods), with those ids: 404 every time. None of those ids appears in six list routes. The routes come from the app |
| `test_pl1_t2_deleting_a_tenant_keeps_only_its_audit_rows` | **PL1.T2.** No `confirm` gives 400. After the delete, a count of every tenant table finds rows only in `audit_events` and `audit_heads`. The chain still verifies and ends with `tenant.delete`. The delete and export lists equal the catalogue. The former admin gets 403 |
| `test_pl1_r6_an_admin_exports_their_tenant_without_secrets` | The `.tar.gz` and its file name; `run_results` rows are present; `sk-never`, `key_sha256`, `ciphertext` and `token_sha256` appear nowhere; every row is acme's; the last audit row is the export itself. A maintainer gets 403, acme's admin asking for globex gets 404, and the service admin can export globex |
| `test_pl1_t3_the_same_cases_give_the_same_verdicts_in_two_tenants` | **PL1.T3.** The stored reports are byte-identical (canonical JSON) |
| `test_pl1_r3_secrets_are_encrypted_bound_to_their_row_and_rotatable` | The summary has no secret, and the ciphertext does not contain it. `read` decrypts. Decrypting as another tenant raises `SecretUnreadable`. After rotation the new key alone decrypts. Without a key, 503 |
| `test_pl1_r5_an_hourly_limit_stops_new_evaluations` | With a limit of 2, the third call gets 429 `rate_limited` with `Retry-After`. Removing the limit lets it through |
| `test_granting_service_admin_is_an_owner_command` | 403, then 200 after `grant_service_admin` (email matched case-insensitively) |
| `test_pl3_t1_each_write_route_adds_exactly_one_row` (M2.4, extended) | The 6 new write routes each add one row in the right chain: `integration.set` and `integration.remove` in acme's, and `tenant.create`, `tenant.limits` and `tenant.delete` in the new tenant's |

Totals: 204 tests. Without the optional packages and a database, 70 skip: 61 of them are service tests, and 56 of those need Postgres.

## Changes for users

- **Operators:** `grant-service-admin EMAIL`, `rotate-secret-key`, and the `EVALS_SECRET_KEY` setting.
- **Service admins:** create, delete and cap tenants.
- **Tenant admins:** export their tenant, and store Langfuse and GitHub credentials.

## Differences from the plan, and limits

- **The export is built in memory and sent in one piece,** not streamed. That suits M2 data sizes on one VM. With object storage (M4/M5) it becomes a job that writes the archive to storage and returns a link.
- **Two of the three limits are left out** (PL1.R5 is a should): judge spend needs the judge in the service, and storage needs object storage. Both are built now: judge spend in M4.5, and storage in [backlog B7](../backlog/07-storage-limit.md), which measures rows in Postgres instead.
- **The service does not yet call Langfuse with the stored keys.** They are ready for when it does. The CLI export is unchanged.
- **A tenant admin cannot rename the tenant.** Only the service admin manages tenants, and there is no rename route yet; none was asked for.
