# M2.1 Tenant scoping and the first write route (PL1.R1, PL1.R2)

**Status: built.**

| | |
|---|---|
| Code | [scoped.py](../../../evalservice/scoped.py), [store.py](../../../evalservice/store.py), [ingest.py](../../../evalservice/ingest.py), [auth/guard.py](../../../evalservice/auth/guard.py), [auth/permissions.py](../../../evalservice/auth/permissions.py), [config.py](../../../evalservice/config.py), [app.py](../../../evalservice/app.py) |
| Migration | [0003_tenancy.sql](../../../evalservice/migrations/0003_tenancy.sql) |
| Tests | [tests/test_team.py](../../../tests/test_team.py) (`TenantScoping`, `UpgradeFromM1`), plus the M1 tests in [tests/test_service.py](../../../tests/test_service.py), now under local mode |
| Plan | [m2-team.md M2.1](../../milestones/m2-team.md#m21-tenant-scoping-on-the-m1-service) |

## Why

M1 stored everything under one tenant, `local`. Every table already had `tenant_id`, and every query filtered on it. But the filter was a constant in two modules, and nothing below the queries enforced it. M2 puts several teams on one server. Then a single forgotten `WHERE tenant_id = %s` leaks one team's cases and results to another, which is the first M2 exit criterion. So the tenant has to come from the credential, and Postgres has to refuse a row of the wrong tenant even when the SQL forgets.

M2 also adds the first write over HTTP. Until now, results arrived only through the local `ingest` command. `POST /api/v1/evaluations` grades cases in the request and stores the result, so it needs a guard. The guard needs a caller identity and a role.

## High-level design

```mermaid
sequenceDiagram
    participant C as Caller
    participant G as auth.require(action)
    participant R as Route
    participant S as store / ingest
    participant PG as Postgres (evals_app)
    C->>G: request + credential
    G->>G: credential to Principal; role allows action?
    G-->>R: TenantContext(tenant, role, actor)
    R->>S: store.runs(conn, ctx, ...)
    S->>PG: BEGIN; set_config('app.tenant_id', ctx.tenant, true)
    S->>PG: SELECT ... WHERE tenant_id = %s
    Note over PG: RLS policy: tenant_id = current_setting('app.tenant_id')
    PG-->>S: only ctx.tenant's rows
```

Tenant isolation has two independent layers:

1. **The data layer.** Every function in `store.py` and `ingest.py` takes a `TenantContext`, runs inside `scoped.tx`, and filters on `ctx.tenant_id` in its SQL. Routes never write a tenant filter.
2. **Row-level security.** Each transaction sets `app.tenant_id` with `set_config(..., true)`, which lasts for that transaction only. The policies compare every row against it, for reads and for writes (`WITH CHECK`). A query with no context set sees no rows, so an absent context fails closed.

## Low-level design

### Migration `0003_tenancy.sql`

- **`users`**: `user_id`, `idp_subject` (unique), `email`, `name` and `service_admin`. Users are global; a user can be in several tenants.
- **`memberships`**: `(tenant_id, user_id, role)`. The role is `viewer`, `author`, `maintainer` or `admin`.
- **New columns:** `tenants.created_at`, and `evaluations.started_by`, which holds the actor. It is NULL for M1 ingests.
- **Row-level security** is on for every table that has a `tenant_id`. Each such table gets two policies:
  - `tenant_isolation TO evals_app`: `tenant_id = current_setting('app.tenant_id', true)`, for reads and writes.
  - `platform TO evals_platform`: every row. It is for the create, export and delete of tenants in M2.2.
- **Extra read policies:** a user sees their own memberships in every tenant (`own_memberships`). For the tenant picker, they also see the tenants they belong to (`member_tenants`). They see `users` rows for themselves and for members of the current tenant.
- **Grants:** `evals_app` gets `SELECT` on `users`, and `SELECT`, `INSERT`, `DELETE` and `UPDATE (role)` on `memberships`. The result tables stay insert-only, as in M1.
- **The new role `evals_platform`** has `SELECT`, `INSERT` and `DELETE` on the tenant tables. Only `scoped.platform_tx` switches to it, with `SET LOCAL ROLE`. A test checks that no module other than `scoped.py` and `tenants.py` names it.

### `scoped.py`

```python
@dataclass(frozen=True)
class TenantContext:
    tenant_id: str; role: str; actor: str          # actor: "user:<id>", "key:<id>", "local", "cli"
    user_id: str | None = None; service_admin: bool = False

with scoped.tx(conn, ctx):          # BEGIN; set_config app.tenant_id, app.user_id (local)
    ...
scoped.rows(conn, ctx, sql, params) / scoped.row(...)
scoped.user_tx(conn, user_id)       # a user, no tenant: own memberships and sessions
scoped.platform_tx(conn)            # SET LOCAL ROLE evals_platform (tenants.py only)
scoped.cli(tenant)                  # the context of an operator command
```

`tx` nests: an inner call becomes a savepoint of the outer transaction. Because of this, a write route can open one transaction for its result and its audit row (M2.4). Store functions continue to open their own.

### Caller identity (`auth/`)

`Authenticator.require(action)` is a FastAPI dependency that returns a `TenantContext`, or raises 401 or 403. The permission table in `auth/permissions.py` is data (`{action: minimum role}`), as the plan asks. Each route also declares its action in its OpenAPI operation as `x-action` and `x-minimum-role`. Because of this, the route tables in the tests and docs come from the app itself.

In this stage there is one kind of caller, **local mode**. The M1 developer workflow, the UI on a laptop and the Playwright tests continue to work in it:

- `EVALS_AUTH=local`, the default when no identity provider is configured.
- Only loopback clients are accepted (`127.0.0.1`, `::1`), and they act as admin of tenant `local`. Any other client gets 401.
- `python -m evalservice serve --host 0.0.0.0` refuses to start in local mode.
- Writes need an `X-CSRF-Token` header that holds a random per-process token, which `GET /me` returns (M2.3). Without it, any web page can make the browser `POST` to `127.0.0.1:8001`. Cross-origin pages cannot read the token. They also cannot send a custom header without a CORS preflight, which the service never answers.

Sign-in and API keys come in M2.3.

### `POST /api/v1/evaluations` (author)

```json
{"cases": [ { ...case object, "inventory": [...] } ], "dataset_id": "cases", "version": null}
```

1. `ingest.from_cases` parses the cases with `api.parse_cases` and no base directory. `inventory_ref` is refused, so a request can never make the service read a file.
2. It grades with `api.evaluate_cases(..., with_manifest=True)`, the same function the CLI uses. Grading stays synchronous; jobs come in M4.
3. `ingest.store(conn, loaded, dataset_id, ctx=ctx)` stores the result under the caller's tenant, with `started_by` set to the actor. This is the same code as the `ingest` command, now scoped.
4. The reply is `201 {"evaluation_id", "outcome": "stored"}`. A second post of the same cases gives `200 … "exists"`, because the id is the hash of the manifest.

The body model forbids unknown fields, so a body that names a tenant is a 400 (PL1.R2). Bodies over `EVALS_MAX_BODY_BYTES` (default 5 MB) get 413 from an ASGI middleware, before FastAPI reads the body. The middleware checks the declared length and counts streamed bytes. At most 500 cases are accepted per request.

### Other changes

- **`GET /health`** needs no credential and returns `{"status": "ok", "auth": "oidc" | "local"}`. It no longer names a tenant.
- **Errors** gain the codes `unauthorized` (401), `forbidden` (403) and `too_large` (413).
- **`Cache-Control: no-store`** is sent on every `/api/` response, which can now carry credentials and tenant data.
- **`db.migrate(url, until=...)`** stops after a named file, so a test can build an M1 database and upgrade it.
- **Command line:** `ingest --tenant` (default `local`), and `serve --auth oidc|local`.

## Alternatives

| Option | Why not |
|---|---|
| Filter in each route | The cause of the leak this stage prevents (PL1.R1) |
| Row-level security alone | One layer. The SQL filter still catches a wrong `set_config`, and the policy catches an absent filter |
| A schema or database per tenant | Migrations multiply, and cross-tenant admin and export get harder. D2 and D17 chose one Postgres with `tenant_id` |
| `BYPASSRLS` for the platform role | Granting it needs a superuser. A policy `TO evals_platform USING (true)` does the same and is visible in the schema |
| Session-level `SET app.tenant_id` | It outlives the transaction and can leak through a future connection pool. `set_config(..., true)` ends with the transaction |
| Upload a report file, not cases | The service must then trust numbers that it did not produce. Grading in the service keeps "same input, same verdict" checkable |

## Verification

| Test | Shows |
|---|---|
| `test_every_tenant_table_has_row_level_security_and_a_policy` | Every table with `tenant_id` (10 now) has RLS on and a `tenant_isolation` policy. The test finds tables from the catalogue, so new ones are covered |
| `test_without_a_context_the_service_role_sees_no_row` | `evals_app` with no context reads no tenant; with `local` it reads one |
| `test_a_row_for_another_tenant_cannot_be_written` | Inserting a row for `other` under `local` raises `InsufficientPrivilege` (`WITH CHECK`) |
| `test_post_evaluations_stores_what_the_sdk_grades` | 201, then 200 `exists`. The stored report is byte-identical (canonical JSON) to `api.evaluate_cases` on the same cases, and its summary and groups equal the CLI's on `cases/`. `started_by` is `local` |
| `test_bad_cases_are_a_400_and_a_file_reference_is_refused` | A malformed case, an `inventory_ref`, and a body that names a tenant each give 400 |
| `test_local_mode_serves_loopback_only_and_writes_need_the_csrf_header` | A non-loopback client gets 401; a write without the header gets 403 |
| `test_a_body_over_the_limit_is_refused_before_it_is_read` | 413 `too_large` |
| `test_only_tenants_py_may_leave_the_tenant_scope` | No other module names `platform_tx` or `evals_platform` |
| `test_the_m2_migrations_keep_every_m1_row` | An M1 database (migrations to `0002`) with data keeps every row after `0003` |

The M1 service tests run unchanged in local mode. Where a test read tables directly as the service role, it now goes through `scoped`, and one test checks that the unscoped read returns nothing.

## Changes for users

- `python -m evalservice serve` now prints `sign-in: local`, and in local mode refuses any host but loopback.
- `python -m evalservice ingest --tenant NAME` stores into a named tenant; the default is `local`.
- `POST /api/v1/evaluations` grades and stores cases over HTTP. In local mode it needs the `X-CSRF-Token` header from `GET /me`.

## Differences from the plan, and limits

- **The layer is `evalservice/scoped.py`**, not `evalservice/db/scoped.py`, because `db.py` is still one module. It gives `tx`, `rows` and `row`, not the plan's `select`, `insert` and `get_or_404`. The store functions keep their SQL, and routes turn `None` into a 404.
- **The `local` tenant keeps its id and name.** The plan said that it becomes the first real tenant, with a new name. A primary key that other tables reference is costly to change, and nothing needs it. An admin can add members to `local` as to any other tenant.
- **Local mode** is not in the plan. It keeps M1's no-sign-in workflow for one developer on loopback, and is refused on any other address.
