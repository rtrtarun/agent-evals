# M2 security review

A review of the M2 service (`evalservice/`) and UI (`web/`) against OWASP ASVS 4.0.3, level 2. It covers the areas that the M2 plan names: authentication, sessions, access control, input validation and logs. It also covers the parts M2 added: the database roles, secrets and the GitHub App.

| | |
|---|---|
| Scope | Branch `feat/m2-team` up to M2.7: migrations 0003–0009, `evalservice/`, `web/src/`, `deploy/vm/` |
| Method | A code review against the ASVS chapters below, then a test for each finding that we can fix. Two findings came from those tests. No external scanner, fuzzer or penetration test was run |
| Not yet covered | A real VM: Let's Encrypt on a public name, the provider's firewall, a real identity provider and object storage. The `deploy/vm` stack ran as a trial on the developer's machine (see the last section). The plan asks for the cross-tenant suite (PL1.T1) and the role suite (PL2.T1) to run again on the VM |
| Result | **No open high findings.** SR-1 (high) and SR-2 (medium) were fixed in M2.6. SR-4 and SR-5 were fixed in M2.7, and SR-3 got its default limit. What stays open: rate limits at the proxy, `pip-audit`, and the accepted SR-6. SR-7 was addressed in M3.2 |

## Findings

| ID | Severity | Status | Finding |
|---|---|---|---|
| SR-1 | High | **Fixed** (migration 0008, `db.start`) | The service logged in to Postgres as the database owner |
| SR-2 | Medium | **Fixed** (`app.KnownHost`) | No check of the Host header: DNS rebinding can reach a local-mode service through the developer's browser |
| SR-3 | Medium | **Mitigated** (M2.7: a default hourly limit); the rest waits for M4 | `POST /evaluations` grades in the request; one call can hold a worker for seconds |
| SR-4 | Low | **Fixed** (M2.7: `app.refused`) | Failed sign-ins and refused requests are not recorded beyond the web server's access log |
| SR-5 | Low | **Fixed** (M2.7: migration 0009, `retention`) | Unauthenticated `GET /auth/login` writes a row; abandoned sessions are deleted only when presented |
| SR-6 | Low | Accepted | `evals_service` can become `evals_platform`. Because of this, a SQL injection, if one existed, can reach all tenants |
| SR-7 | Info | Addressed in M3.2 | The Langfuse host is stored but never called. When it is, block private addresses (SSRF) |

### SR-1 High, fixed: the service logged in as the database owner

**What.** `db.connect` connected with `EVALS_DATABASE_URL`, the owner's login, and ran `SET ROLE evals_app`. `SET ROLE` limits a session but does not lock it. Any SQL that reached the server can run `RESET ROLE` and act as the owner:

- The owner owns every table, so row-level security does not apply to it. An attacker can read the rows of all tenants.
- It can update or delete stored results and audit rows, and run DDL.

We found no injection path (see V5). Because of this, this was an absent second line of defence, not an open door. We rated it high because one mistake can expose all tenants.

**Fix.** Migration `0008_service_login.sql` adds `evals_service`:

- It is created `NOLOGIN NOINHERIT` and holds no privilege of its own. It can only `SET ROLE` to `evals_app` (requests) or `evals_platform` (tenant administration).
- `python -m evalservice service-login` gives it a login. It reads the password from `EVALS_SERVICE_PASSWORD`, never the command line. The password must have at least 16 characters.
- On start, the service migrates if it owns the schema. As `evals_service`, it only checks that every migration is applied (`db.start`), and refuses to start otherwise.
- Operator commands (`migrate`, `ingest`, `retention`, `grant-service-admin`) keep the owner's login. They are not reachable over HTTP.

**Tests** (`tests/test_team.py` `ServiceLogin`):

- The service starts and stores an evaluation as `evals_service`.
- With that login, each of these is refused with `InsufficientPrivilege`:
  - after `RESET ROLE`: a read of `run_results` or `audit_events`, `CREATE TABLE`, and a write to `schema_migrations`;
  - `SET ROLE evals_retention`;
  - an update to results as `evals_app`;
  - an update to audit rows, or a dropped table, as `evals_platform`;
  - `ALTER ROLE … SUPERUSER`.
- If a schema does not have a migration, the service does not start.
- A short password is refused.

**Deploy (M2.7).** The VM must run `serve` with the `evals_service` URL. The owner's password stays with the operator.

### SR-2 Medium, fixed: no Host check (DNS rebinding)

**What.** Local mode trusts any loopback client as the admin of tenant `local`, and it serves only 127.0.0.1. But a web page on `evil.test` can make its own name resolve to 127.0.0.1 (DNS rebinding). The developer's browser then sends that page's requests to the local service.

Same-origin rules let the page read the answers, also `/me` with the local CSRF token. Because of this, the page can also write. The service never looked at the Host header, which in such a request still says `evil.test`.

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

**Done in M2.7.**

- `EVALS_DEFAULT_EVALUATIONS_PER_HOUR` applies to every tenant without its own limit. `deploy/vm` sets it to 60.
- A service admin can still set a tenant's own limit, or lift it with `null`. A lifted limit beats the default.
- **Test:** `Tenants.test_sr3_a_default_limit_covers_tenants_without_their_own`.

**Still open.**

- **A rate limit at the proxy.** The standard Caddy build has no rate-limit module. The runbook says to use the provider's load balancer or WAF, or a Caddy build with one.
- **M4:** grading moves to jobs, with a queue per tenant.

### SR-4 Low, open: failed authentication is not recorded

**What.**

- The audit log records each change (PL3), but not refused requests. Examples are a bad API key (401), an absent CSRF token (403) or a role refusal (403).
- uvicorn's access log has the status code and path, but no actor. ASVS 7.1.3 and 7.2.1 ask for authentication decisions to be logged.

**Done in M2.7.**

- Every 401 and 403 writes one JSON line to the `evalservice.security` logger: `event` (`request.refused`), `status`, `method`, `path`, `credential` and `client`.
- `credential` is one of these, and never the key or the cookie:
  - `key:<key id>`;
  - `malformed authorization header`;
  - `session cookie`;
  - `none`.
- `serve` prints these lines to stderr, so `docker compose logs service` shows them next to Caddy's JSON access log.
- **Test:** `Accounts.test_sr4_a_refused_request_is_logged_without_its_secret`. It covers a revoked key, no credential, and a role refusal. It checks that no line holds the key's secret.

### SR-5 Low, open: rows that grow without a sign-in

**What.**

- Each unauthenticated `GET /auth/login` stores one sign-in try. Each call first deletes tries older than 10 minutes, but a flood can still add rows more quickly.
- A session that is never presented again is not deleted until someone presents it.

**Done in M2.7.**

- Migration 0009 gives `evals_retention` policies on `sessions` and `oidc_logins` that match only dead rows:
  - sessions idle for 8 hours or older than 7 days;
  - sign-in tries older than 10 minutes.
- `retention` sweeps both, and `deploy/vm` runs it daily.
- **Test:** `AuditLog.test_sr5_retention_sweeps_dead_sessions_and_sign_in_attempts`. Old and idle sessions and a stale try go; a live session and a new try stay.

**Still open:** a rate limit on `/api/v1/auth/` at the proxy, as for SR-3. Between sweeps, a flood can still add rows.

### SR-6 Low, accepted: `evals_service` can become `evals_platform`

Tenant administration needs `evals_platform`, and it runs in the same process. Because of this, a SQL injection, if one existed, can still `SET ROLE evals_platform` and read or delete any tenant's rows. But it cannot:

- change stored results;
- change or delete audit rows;
- run DDL;
- act as the owner.

**Why it is accepted:**

- All SQL takes parameters.
- Dynamic SQL text comes only from constants in code. These are the table lists in `tenants.py` and `retention.py`, and the column lists in `audit.py`. Also the filter clauses that `store.py`, `audit.py` and `reviews.py` make from fixed column names. Values always go in as parameters.

A separate process with its own login for tenant administration can remove this. The cost is a second deployable.

### SR-7 Info: SSRF when Langfuse export moves to the service

Tenant admins store a Langfuse host (https only). The service does not call it yet. When it does, resolve the host and refuse private, loopback and link-local addresses, so a tenant cannot make the service call the VM's own network. The GitHub API host is fixed, and the OIDC issuer is operator configuration, so neither is affected.

**Addressed in M3.2** ([03-trace-import.md](implementation/m3/03-trace-import.md)). The trace import resolves the host before any request and refuses every non-public address, unless the operator names the host in `EVALS_PRIVATE_SOURCE_HOSTS`. It does not follow redirects. What remains: `httpx` resolves the name again to connect. Because of this, the DNS rebinding gap between the check and the connection is still open.

M4.4 applies the same check to alert webhooks ([04-alerts.md](implementation/m4/04-alerts.md)). They have their own allow list, `EVALS_PRIVATE_WEBHOOK_HOSTS`. The same rebinding gap remains. M4.8's online poll, trace reads and score write-back use the same Langfuse client. Because of this, they make the same check on every call ([08-online.md](implementation/m4/08-online.md)).

## Checked and found sound

### V1 Architecture

- Each request's tenant comes from its credential, never from the body or URL (PL1.R2).
- It is enforced twice: by row-level security, and by `tenant_id = %s` in every query.
- Only `tenants.py` leaves the tenant scope; a test enforces this.

### V2 Authentication

- **OIDC:** authorization code with PKCE (S256). `state` and `nonce` are random. The service stores them as a hash and uses each one time. They expire after 10 minutes.
- **ID token:** the service checks the signature and the issuer. The signature is RS256, PS256 or ES256 from the provider's keys. The issuer comes from discovery. It also checks the audience, the expiry with 60 s leeway, and the nonce. It refuses email addresses that the provider did not confirm.
- **No passwords.** The service stores none.
- **API keys:**
  - 256 random bits, with the prefix `evk_` for secret scanners. The service shows the key one time.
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
- **Another tenant's ids give 404, never 403,** on each route with an id (PL1.T1, now also reviews).
- **No route can change a stored result:** grants and a code scan check this (PL2.T3).
- **Writes are limited:** reviews and their draft changes are insert-only, except four status columns.
- **Service admin** is a database flag set only by an operator command. API keys never have it.
- **At least one admin stays:** the admin rows are locked while a member is removed or demoted.

### V5 Validation, sanitising and encoding

- **Request models** are pydantic with `extra="forbid"`, with lengths, patterns and enums.
- **SQL** always uses parameters (psycopg 3). The few identifiers in f-strings are constants.
- **Recorded text and review notes** show as text. React escapes them, and ESLint bans the HTML-injection APIs. The CSP is `script-src 'self'` with no inline code (M1, PL23.R2).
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
- **Each change** writes an audit row in the same transaction. Each tenant has a hash chain that finds changed, removed and truncated rows (PL3).
- **Secret fields** are masked before the hash.
- **Retention** is enforced by Postgres policies (D6).
- **Refused requests** go into the log from M2.7 (SR-4).

### V8 Data protection

- `Cache-Control: no-store` on `/api/`.
- Tenant export leaves out secrets and credential hashes.
- Tenant delete removes every row but the audit chain.

### V9 Communications

- `Secure` cookies when the public URL is https.
- TLS is Caddy's in `deploy/vm`: automatic certificates, HTTP redirected to HTTPS, and HSTS.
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
- **Dependencies:** exact pins in `requirements-service.txt` and `package-lock.json`. CI runs `npm audit --audit-level=high`. **No Python dependency audit (`pip-audit`) was run.** It is still open: it is a new tool in CI, and the owner must approve it.

## Deployment (M2.7)

### The `deploy/vm` stack

| Area | What `deploy/vm` does |
|---|---|
| Database login | The service connects as `evals_service` (SR-1). Only the one-shot `migrate`, `retention`, `backup` and the on-demand `tools` get the owner's password |
| Network | Postgres and the jobs sit on an internal Docker network with no route out. Only Caddy publishes ports |
| TLS | Caddy: automatic certificates, HTTP→HTTPS, HSTS, `Server` header removed, request bodies capped at 6 MB |
| Host names | Caddy serves only `EVALS_DOMAIN`, and the service checks it again (SR-2) |
| Containers | The service runs as uid 10001, with a read-only root file system, no capabilities and `no-new-privileges`. `.dockerignore` is an allow-list |
| Secrets | `vm.env` and `rclone.env`, outside git. Each container gets only the variables it needs |
| Backups | Nightly `pg_dump` and a roles dump, encrypted with gpg AES256, with a SHA-256 per file. Copied hourly to any rclone backend. Files are mode 600 |
| Restore | `restore.sh check` restores into a scratch database and compares row counts. `restore.sh restore` replaces the live one |

### Trial run on the developer's machine (2026-12-25)

Run with `EVALS_DOMAIN=localhost` and Caddy's own CA; nothing left the machine.

| Checked | Result |
|---|---|
| `migrate` applies 0001–0009 and sets the `evals_service` login | Pass |
| Health over HTTPS, as `evals_service` (`canlogin`, not `inherit`) | Pass |
| CSP, HSTS and `nosniff` headers | Pass |
| 401 without sign-in, and its `request.refused` line | Pass |
| HTTP redirects to HTTPS (308) | Pass |
| A wrong SNI fails TLS. A right SNI with `Host: evil.test` never reaches the service | Pass |
| Only Caddy publishes ports | Pass |
| The service runs as uid 10001 on a read-only root | Pass |
| Encrypted backup; `restore.sh check` with equal counts | Pass |
| Full restore drill: service stopped, restore, start, `audit-verify` intact | Pass |
| Off-site copy through rclone's local backend | Pass |

### Still to run on a real VM

- The full test suite.
- PL1.T1 and PL2.T1 against the deployed service.
- Sign-in through the real identity provider.
- A certificate from Let's Encrypt.
- An off-site copy to the chosen bucket, and one restore from it.
