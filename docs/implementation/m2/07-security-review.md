# M2.6 Security review

**Status: done for the code.** SR-3, SR-4 and SR-5 were then dealt with in [M2.7](08-deploy.md); the re-run on a real VM is still to do. The review itself, with every finding, is [docs/security-review-m2.md](../../security-review-m2.md). This note records what changed in the code because of it.

| | |
|---|---|
| Code | [migrations/0008_service_login.sql](../../../evalservice/migrations/0008_service_login.sql), [db.py](../../../evalservice/db.py) (`owns_schema`, `check_current`, `start`, `set_service_password`), [app.py](../../../evalservice/app.py) (`KnownHost`, `db.start` on start), [config.py](../../../evalservice/config.py) (`allowed_hosts`, `EVALS_ALLOWED_HOSTS`), [`__main__.py`](../../../evalservice/__main__.py) (`service-login`) |
| Tests | [tests/test_team.py](../../../tests/test_team.py) `ServiceLogin` (4); [tests/test_service.py](../../../tests/test_service.py) `WebServing.test_sr2_only_the_services_own_host_names_are_answered` |
| Plan | [m2-team.md M2.6](../../milestones/m2-team.md#m26-security-review) |

## Why

The M2 plan asks for an OWASP ASVS level 2 review before M2 exits, and for every high finding to be fixed. The review found one high (SR-1) and one medium (SR-2) that were cheap to fix now. Both are fixed here, with tests. The lower findings are open, each with a plan, mostly for the deployment in M2.7.

## What changed

### SR-1: a database login for the service

```mermaid
flowchart LR
    OP["operator commands<br/>migrate, ingest, retention,<br/>grant-service-admin, service-login"] -->|owner login| PG[("Postgres")]
    SVC["serve"] -->|"evals_service login<br/>(no privileges of its own)"| PG
    SVC -.->|"SET ROLE"| APP["evals_app<br/>requests"]
    SVC -.->|"SET LOCAL ROLE"| PLAT["evals_platform<br/>tenant admin"]
```

- **`evals_service`** is created by migration 0008, `NOLOGIN NOINHERIT`, as a member of `evals_app` and `evals_platform` only. It owns nothing and has no grant of its own, so `RESET ROLE` leaves it unable to read any table.
- **`python -m evalservice service-login`** turns on its login, with the password from `EVALS_SERVICE_PASSWORD` (at least 16 characters). The password never goes on the command line.
- **`db.start`** runs when the service starts:
  - as the owner, it migrates, as before;
  - as `evals_service`, it checks that every migration file is applied, and refuses to start otherwise. It cannot migrate.
- **A laptop can continue to use the owner,** as `deploy/local` does. The VM (M2.7) must use `evals_service`.

### SR-2: only the service's own host names

The `KnownHost` middleware answers 400 `invalid` to any other `Host`, with the security headers:

| Mode | Host names answered |
|---|---|
| local | `127.0.0.1`, `localhost`, `::1`, any port |
| oidc | the host of `EVALS_PUBLIC_URL`, plus `EVALS_ALLOWED_HOSTS` (comma-separated) |

This closes DNS rebinding against local mode, where a page on another site can otherwise read the loopback service through the developer's browser. Tests that used Starlette's default `testserver` host now use `127.0.0.1:8001`.

## Alternatives

| Option | Why not |
|---|---|
| Keep the owner login and rely on parameterized SQL | One mistake exposes every tenant; the fix is one role and a start check |
| Two service processes, one per role | Removes SR-6 too, but doubles what M2.7 deploys. Recorded as accepted for now |
| Starlette's `TrustedHostMiddleware` | Answers in plain text, not the service's JSON error shape, and has no notion of local mode |
| Check `Origin` instead of `Host` | Not sent on every request (for example a top-level GET), so it cannot stop reads |

## Verification

| Test | Shows |
|---|---|
| `ServiceLogin.test_the_service_starts_and_serves_as_evals_service` | `owns_schema` is false; `start` passes; an evaluation is stored and listed through the API |
| `ServiceLogin.test_reset_role_leaves_no_privilege` | Nine escapes are each refused with `InsufficientPrivilege`. Examples: `RESET ROLE` and then a read of results or audit rows; DDL; a write to `schema_migrations`; `SET ROLE evals_retention`; an update of results or audit rows; `ALTER ROLE … SUPERUSER` |
| `ServiceLogin.test_it_refuses_to_start_on_an_old_schema` | An absent `0007_reviews` stops the start, and the error names the file |
| `ServiceLogin.test_a_short_password_is_refused` | Under 16 characters is refused |
| `WebServing.test_sr2_only_the_services_own_host_names_are_answered` | `evil.test`, `127.0.0.1.evil.test`, `evil.test:8001` and an empty host give 400. Loopback names in any case and port give 200. In OIDC mode, the public host and an extra host give 200; loopback and others give 400 |

Totals: 218 tests. Without the optional packages and a database, 84 skip: 75 of them are service tests, and 69 of those need Postgres. Vitest (33) and Playwright (22) are unchanged by this stage.

## Left for M2.7

These were SR-3, SR-4 and SR-5 in the review. [M2.7](08-deploy.md) added:

- a default hourly limit;
- a JSON log line for each 401 and 403;
- a sweep of `sessions` and `oidc_logins` in `retention`.

Still open: rate limits at the proxy, and `pip-audit` in CI.
