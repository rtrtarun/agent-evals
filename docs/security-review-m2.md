# M2 security review

A review of the M2 service (`evalservice/`) and UI (`web/`) against OWASP ASVS 4.0.3, level 2. It covers the areas the M2 plan names: authentication, sessions, access control, input handling and logging. It also covers the parts M2 added: the database roles, secrets and the GitHub App.

| | |
|---|---|
| Scope | Branch `feat/m2-team` up to M2.6: migrations 0003–0008, `evalservice/`, `web/src/` |
| Method | Code reading against the ASVS chapters below, then a test for each finding that could be fixed. Two findings came from writing those tests. No external scanner, fuzzer or penetration test was run |
| Not yet covered | The deployed VM (M2.7): TLS, firewall, Caddy, the secret store and backups. The plan asks for the cross-tenant suite (PL1.T1) and the role suite (PL2.T1) to run again there |
| Result | **No open high findings.** One high (SR-1) and one medium (SR-2) were found and fixed in this stage. Four lower findings are open, each with a plan |

## Findings

| ID | Severity | Status | Finding |
|---|---|---|---|
| SR-1 | High | **Fixed** (migration 0008, `db.start`) | The service logged in to Postgres as the database owner |
| SR-2 | Medium | **Fixed** (`app.KnownHost`) | No check of the Host header: DNS rebinding could reach a local-mode service through the developer's browser |
| SR-3 | Medium | Open, accepted until M4 | `POST /evaluations` grades in the request; one call can hold a worker for seconds |
| SR-4 | Low | Open: M2.7 | Failed sign-ins and refused requests are not recorded beyond the web server's access log |
| SR-5 | Low | Open: M2.7 | Unauthenticated `GET /auth/login` writes a row; abandoned sessions are deleted only when presented |
| SR-6 | Low | Accepted | `evals_service` may become `evals_platform`, so a SQL injection, if one existed, could reach every tenant |
| SR-7 | Info | Note for later | The Langfuse host is stored but never called. When it is, block private addresses (SSRF) |

### SR-1 High, fixed: the service logged in as the database owner

**What.** `db.connect` connected with `EVALS_DATABASE_URL`, the owner's login, and ran `SET ROLE evals_app`. `SET ROLE` limits a session but does not lock it. Any SQL that reached the server could run `RESET ROLE` and act as the owner:

- The owner owns every table, so row-level security does not apply to it. Every tenant's rows could be read.
- It could update or delete stored results and audit rows, and run DDL.

No injection path was found (see V5), so this was a missing second line of defence, not an open door. It was rated high because one mistake would expose every tenant.

**Fix.** Migration `0008_service_login.sql` adds `evals_service`:

- It is created `NOLOGIN NOINHERIT` and holds no privilege of its own. It may only `SET ROLE` to `evals_app` (requests) or `evals_platform` (tenant administration).
- `python -m evalservice service-login` gives it a login. It reads the password from `EVALS_SERVICE_PASSWORD`, never the command line, and requires at least 16 characters.
- On start, the service migrates if it owns the schema. As `evals_service`, it only checks that every migration is applied (`db.start`), and refuses to start otherwise.
- Operator commands (`migrate`, `ingest`, `retention`, `grant-service-admin`) keep the owner's login. They are not reachable over HTTP.

**Tests** (`tests/test_team.py` `ServiceLogin`):

- The service starts and stores an evaluation as `evals_service`.
- With that login, each of these is refused with `InsufficientPrivilege`:
  - after `RESET ROLE`, reading `run_results` or `audit_events`, `CREATE TABLE`, and writing `schema_migrations`;
  - `SET ROLE evals_retention`;
  - updating results as `evals_app`;
  - updating audit rows or dropping a table as `evals_platform`;
  - `ALTER ROLE … SUPERUSER`.
- A schema with a missing migration stops the start.
- A short password is refused.

**Deploy (M2.7).** The VM must run `serve` with the `evals_service` URL. The owner's password stays with the operator.

### SR-2 Medium, fixed: no Host check (DNS rebinding)

**What.** Local mode trusts any loopback client as the admin of tenant `local`, and it serves only 127.0.0.1. But a web page on `evil.test` can make its own name resolve to 127.0.0.1 (DNS rebinding). The developer's browser then sends that page's requests to the local service. Same-origin rules allow the page to read the answers, including `/me` with the local CSRF token, and so to write. The service never looked at the Host header, which in such a request still says `evil.test`.

**Fix.** The `KnownHost` middleware answers 400 to a Host that is not the service's own:

- local mode: `127.0.0.1`, `localhost` and `::1`, any port;
- OIDC mode: the host of `EVALS_PUBLIC_URL`, plus `EVALS_ALLOWED_HOSTS`, for example a health check by container name.

The 400 carries the usual security headers. **Test:** `WebServing.test_sr2_only_the_services_own_host_names_are_answered` covers a rebinding host, a look-alike (`127.0.0.1.evil.test`), an empty host, upper case, IPv6 and OIDC mode.

### SR-3 Medium, open: grading in the request

**What.** `POST /evaluations` takes up to 500 cases and 5 MB, and grades them before it answers. An author, or a leaked author key, can keep workers busy.

**Mitigations now:**

- The body limit (413).
- An API key's role and tenant limit what it can do.
- The per-tenant hourly limit (PL1.R5). It is off unless a service admin sets it.

**Plan.**

- **M2.7:** set a default hourly limit for every tenant, and rate-limit `/api/v1/evaluations` at Caddy.
- **M4:** grading moves to jobs, with a queue per tenant.

### SR-4 Low, open: failed authentication is not recorded

**What.**

- The audit log records every change (PL3), but not refused requests: a bad API key (401), a missing CSRF token (403) or a role refusal (403).
- uvicorn's access log has the status code and path, but no actor. ASVS 7.1.3 and 7.2.1 ask for authentication decisions to be logged.

**Plan (M2.7).**

- A structured log line for every 401 and 403: time, path, the credential type, the key id or user id when known, and the client address. Never the key or the cookie.
- Ship it with the Caddy logs.

### SR-5 Low, open: rows that grow without a sign-in

**What.**

- Each unauthenticated `GET /auth/login` stores one sign-in attempt. Each call first deletes attempts older than 10 minutes, but a flood can still add rows faster.
- A session that is never presented again is not deleted until someone presents it.

**Plan (M2.7).**

- A rate limit on `/api/v1/auth/` at Caddy.
- A `sessions` sweep in the `retention` command.

### SR-6 Low, accepted: `evals_service` can become `evals_platform`

Tenant administration needs `evals_platform`, and it runs in the same process. So a SQL injection, if one existed, could still `SET ROLE evals_platform` and read or delete any tenant's rows. Even then it could not:

- change stored results;
- change or delete audit rows;
- run DDL;
- act as the owner.

**Why it is accepted:**

- All SQL takes parameters.
- Dynamic SQL text comes only from constants in code: the table lists in `tenants.py` and `retention.py`, the column lists in `audit.py`, and the filter clauses built in `store.py`, `audit.py` and `reviews.py` from fixed column names. Values always go in as parameters.

A separate process with its own login for tenant administration would remove this, at the cost of a second deployable.

### SR-7 Info: SSRF when Langfuse export moves to the service

Tenant admins store a Langfuse host (https only). The service does not call it yet. When it does, resolve the host and refuse private, loopback and link-local addresses, so a tenant cannot make the service call the VM's own network. The GitHub API host is fixed, and the OIDC issuer is operator configuration, so neither is affected.

## Checked and found sound

### V1 Architecture

- Each request's tenant comes from its credential, never from the body or URL (PL1.R2).
- It is enforced twice: by row-level security, and by `tenant_id = %s` in every query.
- Only `tenants.py` leaves the tenant scope; a test enforces this.

### V2 Authentication

- **OIDC:** authorization code with PKCE (S256). `state` and `nonce` are random, stored as a hash, used once and expire after 10 minutes.
- **ID token:** checked for signature (RS256, PS256 or ES256 from the provider's keys), issuer (taken from discovery and compared), audience, expiry with 60 s leeway, and nonce. Unverified email addresses are refused.
- **No passwords.** The service stores none.
- **API keys:**
  - 256 bits of randomness, prefixed for secret scanners (`evk_`), shown once.
  - Stored as SHA-256 and compared in constant time.
  - Can expire (at most 366 days); revocation applies on the next request (PL2.T2).

### V3 Sessions

- **The cookie:** `__Host-evals_session`, with `HttpOnly`, `Secure`, `SameSite=Lax` and `Path=/`.
- **Storage:** a random 256-bit token; only its SHA-256 is stored.
- **Lifetime:** 8 hours idle and 7 days at most.
- **Each sign-in creates a new session,** so there is no session fixation.
- **Sign-out** deletes the session on the server.
- **CSRF:** each session has its own token, which must be sent as `X-CSRF-Token` on every unsafe method. The UI waits for it before a write.
- **Local mode** has a token per process.

### V4 Access control

- **The permission table is data:** `x-action` and `x-minimum-role` on each route. Every route is tested by every role, through both a session and a key (PL2.T1).
- **Another tenant's ids give 404, never 403,** on every route with an id (PL1.T1, now including reviews).
- **No route can change a stored result:** grants and a code scan check this (PL2.T3).
- **Writes are limited:** reviews and their draft changes are insert-only, except four status columns.
- **Service admin** is a database flag set only by an operator command. API keys never have it.
- **At least one admin stays:** the admin rows are locked while a member is removed or demoted.

### V5 Validation, sanitising and encoding

- **Request models** are pydantic with `extra="forbid"`, with lengths, patterns and enums.
- **SQL** always uses parameters (psycopg 3). The few f-string identifiers are constants.
- **Recorded text and review notes** are shown as text: React escaping, an ESLint ban on the HTML-injection APIs, and the CSP `script-src 'self'` with no inline code (M1, PL23.R2).
- **Links the service stored** (pull request URLs) are links only if they are `https://`.
- **GitHub:**
  - A `case_id` must be a plain file name before it becomes a repository path.
  - The reviewer's note goes into a fenced block, with any fence inside it broken.
  - Errors keep only the step and the status code.

### V6 Cryptography

- **Tenant secrets:**
  - Fernet (AES-128-CBC + HMAC-SHA256) under `EVALS_SECRET_KEY`, which lives outside the database. Rotation is supported.
  - Each plaintext is sealed to its tenant and name, so a copied ciphertext is refused.
- **GitHub App JWTs:** RS256, valid 10 minutes.
- **Randomness:** `secrets` throughout.

### V7 Errors and logging

- **Errors** have one JSON shape and no stack traces.
- **Every change** writes an audit row in the same transaction, in a hash chain per tenant that detects changed, removed and truncated rows (PL3).
- **Secret fields** are masked before hashing.
- **Retention** is enforced by Postgres policies (D6).
- **The gap is SR-4.**

### V8 Data protection

- `Cache-Control: no-store` on `/api/`.
- Tenant export leaves out secrets and credential hashes.
- Tenant delete removes every row but the audit chain.

### V9 Communications

- `Secure` cookies when the public URL is https.
- TLS itself is M2.7 (Caddy).
- Outbound calls to the identity provider must use https.

### V12 Files

- The UI is served only from inside `web/dist`: path traversal is tested (M1).
- The service reads no files named in requests: `inventory_ref` is refused.

### V13 API

- Bodies over 5 MB give 413 before they are read.
- `Cache-Control: no-store` on `/api/`.
- Unknown `/api/` paths are JSON 404s, never the UI.

### V14 Configuration

- **Headers:** CSP with `default-src 'self'`, `frame-ancestors 'none'`, `object-src 'none'` and `form-action 'none'`; `nosniff`; `Referrer-Policy: no-referrer`.
- **Local mode** refuses to listen on anything but loopback.
- **Dependencies:** exact pins in `requirements-service.txt` and `package-lock.json`. CI runs `npm audit --audit-level=high`. **No Python dependency audit (`pip-audit`) was run;** add it to CI in M2.7.

## Re-run on the VM (M2.7)

- The full test suite.
- PL1.T1 and PL2.T1 against the deployed service.
- A check that the service's database login is `evals_service`, and that the Host check rejects the VM's IP address.
