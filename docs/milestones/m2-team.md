# M2 Team: implementation plan

**Status: M2.1 to M2.7 and the screens are built** on branch `feat/m2-team`; see [docs/implementation/m2/](../implementation/m2/README.md). The deployment, [deploy/vm](../../deploy/vm/README.md), runs on any Linux VM. We tried it on the developer's machine. A deploy to a real VM needs the owner's host and credentials. At that time, data leaves the machine for the first time.

What each feature must do is in [platform-spec.md section 6](../platform-spec.md#6-m2-team-accounts-tenants-review). This page says how to build it.

| | |
|---|---|
| Goal | Several teams share one service. Each sees only its own data. People sign in, have roles and record reviews. Every write is in a tamper-evident audit log. |
| Features | PL1, PL2, PL3, PL11; screens S8, S9, S14, S15, S16 and the tenant switcher |
| Runs where | One VM (D5), behind TLS. This is the first time data leaves the developer's machine. |
| New runtime dependencies | Sign-in and encryption libraries in `evalservice/` (D17). The service, Postgres and the React app already exist from M1. `evalsuite/` stays standard library only. |
| Rough size | 7 engineer-weeks |

---

## 1. Entry gate

| Item | Needed for | Status |
|---|---|---|
| Owner signs off M1 and approves M2 | Everything | |
| Approval for data to leave the machine | Deploy (M2.7) | Necessary under [agents.md](../../agents.md) section 1 |
| D4 Identity provider | M2.3 | **Decided: A, the company OIDC provider.** The IT team must register the app. |
| D5 Where the service runs, who holds keys | M2.7 | **Decided: A, one VM for M2–M4** |
| D6 Retention for runs, drafts, audit | M2.4, M2.5 | **Decided: A, runs 1 year, drafts 90 days, audit 7 years** |
| D17 Service stack | M1 and M2 | **Decided: A** |

**D17 Service stack (decided: A).** Because D2 put Postgres in M1, the stack is in place from M1:

- **Web:** FastAPI on uvicorn. It produces OpenAPI 3.1 itself, so PL27.R1 stays checked.
- **Postgres:** psycopg 3, with plain SQL migrations applied by a small runner. There is no ORM, so tenant filters stay visible in the SQL.
- **OIDC:** Authlib.
- **Secrets:** `cryptography` (Fernet), with the key from the VM's secret store.

All pinned in `requirements-service.txt`. The core never imports them.

---

## 2. Design choices

- **Two packages.**
  - `evalsuite/` is the tenant-blind grading core (PL1.R4), unchanged in behaviour.
  - `evalservice/`, started in M1 with Postgres and the read API, gains everything multi-user: auth, tenants, audit and review. It calls only `evalsuite.api`.
  - `web/`, the React app from M1, gains the M2 screens.
- **Tenant scope in one place.** Every query goes through `evalservice/db/scoped.py`, which takes a `TenantContext` and adds `tenant_id = %s`. Routes never build tenant filters themselves (PL1.R1). Postgres row-level security is the second guard: each transaction runs `SET LOCAL app.tenant_id`, and the policies compare against it.
- **The tenant comes from the credential.** It comes from the session cookie or API key, never from the body or URL alone (PL1.R2).
- **Another tenant's id gives 404.** A row from another tenant is never revealed by a 403.
- **Every write runs in one transaction with its audit row.** If the audit insert fails, the write is rolled back.
- **Verdicts are stored as graded.** No table has a writable verdict column for any route: run results are insert-only from the grader.

Layout:

```
evalservice/
  app.py                 from M1; M2 adds sign-in, the role guard and the error shape
  config.py              settings from environment
  db/                    from M1; M2 adds scoped queries
  db/migrations/0002_team.sql …
  auth/                  oidc.py, sessions.py, api_keys.py, permissions.py
  tenants.py             PL1 routes, export, delete
  audit.py               PL3 chain, verify
  reviews.py             PL11 queue and reviews, draft pull requests
  github_app.py          opens draft pull requests (PL11.R3)
deploy/vm/               docker compose: service, postgres, caddy (TLS)
web/                     React app from M1: adds S8, S9, S14, S15, S16 and the tenant switcher
```

---

## 3. Work packages

### M2.1 Tenant scoping on the M1 service

**Covers** the team half of the shared model in [spec section 3](../platform-spec.md#3-shared-model): users, memberships, sessions, API keys, reviews, audit events and tenant secrets. It builds on the M1 service, which already has Postgres, migrations, `tenant_id` on every table and a `local` tenant. **Size** 3 days.

**Build**

1. `0002_team.sql`: the new tables, and row-level security policies on every tenant table, old and new.
2. `scoped.py`: `select`, `insert` and `get_or_404`. Each takes a `TenantContext`. Each transaction runs `SET LOCAL app.tenant_id` from the caller's credential.
3. `POST /api/v1/evaluations` (author), the first write route. It calls `evalsuite.api.evaluate_cases` in the request and stores the result and the manifest. Grading stays synchronous; jobs come in M4.
4. We rename the M1 `local` tenant, and it becomes the first real tenant. No data moves.

**Tests:** the migration applies on an M1 database with data and keeps every row. Every table has RLS on (a test queries `pg_policies`). An evaluation stored and read back gives a `report.json` byte-identical to the CLI's.

### M2.2 Multi-tenancy (PL1)

**Covers** PL1.R1–R6, PL1.T1–T3. **Size** 5 days.

**Build**

1. Tenant routes: `GET/POST/DELETE /api/v1/tenants` (admin of the service).
2. `GET /tenants/{id}/export` streams a tar of every row as JSON lines and every stored object.
3. Delete removes all rows and objects except audit events, which follow D6.
4. Langfuse keys per tenant: encrypted with Fernet in `tenant_secrets`, and decrypted only inside the export or import call (PL1.R3).
5. Lower priority: a limits table for each tenant (evaluations per hour, judge spend per day, storage). The service checks it before each action (PL1.R5).
6. Tenant switcher in the top bar for users with more than one membership.

**Tests:**

- PL1.T1: a cross-tenant suite creates tenants A and B with data. It calls every list and detail route as A, with B's ids, and expects 404 every time. It is generated from the route table, so new routes are covered automatically.
- PL1.T2: delete, then count rows per table; only audit rows remain.
- PL1.T3: the same cases in A and B give identical verdicts.

### M2.3 Accounts, roles and API keys (PL2)

**Covers** PL2.R1–R5, PL2.T1–T3. **Size** 6 days. **Needs** D4.

**Build**

1. OIDC sign-in (authorization code with PKCE) through Authlib. A user is created on first sign-in from `sub`, email and name. No passwords are stored (PL2.R1).
2. Sessions: the service runs the OIDC flow and sets the session, so the React app never holds a token. The session is a server-side row with an HttpOnly, Secure, SameSite=Lax cookie that expires after 8 hours of inactivity. Write routes check a CSRF token, which the app sends in a header.
3. API keys (PL2.R2):
   - A key is a prefix and 32 random bytes. The service shows it one time.
   - Only the prefix and a sha256 of the key are stored. Lookup is by prefix, and the comparison is constant-time.
   - Each key is tied to one tenant and one role, and has an optional expiry.
   - The service rejects revoked keys immediately. The check reads the database, with no cache longer than 30 seconds, so PL2.T2's one-minute limit holds.
4. `permissions.py`: the permission table from the spec as data, `{action: minimum role}`. One dependency, `require(action)`, guards each route. There is no action to edit checks or verdicts (PL2.R4).
5. Lower priority: SCIM 2.0 `Users` and `Groups` endpoints, if D4's provider supports it (PL2.R5).
6. Screens S9 (sign in, tenant picker), S15 (members and roles) and the S16 API keys tab. Controls a role cannot use are hidden, and the server refuses them anyway.

**Tests:**

- PL2.T1: a table-driven test of each route by each role. It expects 2xx or 403, as the table says.
- PL2.T2: revoke a key. The service rejects it in 60 seconds or less.
- PL2.T3: a route-table scan finds no route that updates a run result.
- OIDC is tested against a local mock provider; no real provider is used in CI.

### M2.4 Audit log (PL3)

**Covers** PL3.R1–R5, PL3.T1–T3. **Size** 4 days.

**Build**

1. `audit.record(ctx, action, target, input)` runs in the caller's transaction.
   - The row holds the actor, action, target, tenant, time and `input_hash`. `input_hash` is the sha256 of the canonical JSON input.
   - It also holds `prev_hash`, and `hash` = sha256 of (canonical row + `prev_hash`).
2. One chain per tenant. The chain head row is locked with `SELECT … FOR UPDATE`, so concurrent writes stay in order.
3. The audit table has no update or delete grant for the service's database user (PL3.R3). Only the retention job, under a separate role, can delete rows older than D6's limit.
4. `POST /api/v1/audit/verify` and `python -m evalservice audit-verify` walk the chain and report the first broken row (PL3.R4).
5. Lower priority: forward each row to a SIEM endpoint when one is configured (PL3.R5).
6. Screen S14: filters, plus a "Verify chain" button.

**Tests:**

- PL3.T1: each write route creates exactly one audit row. The test uses the same route table as PL1.T1.
- PL3.T2: change one stored row directly in SQL. `verify` fails at that row.
- PL3.T3: a viewer gets 403.
- Concurrency: 50 parallel writes leave a valid chain.

### M2.5 Human review (PL11)

**Covers** PL11.R1–R6, PL11.T1–T3. **Size** 6 days.

**Build**

1. `GET /evaluations/{id}/review-queue` reads the queue the report already holds (`review_queue` in `report.json`), grouped by reason (PL11.R1).
2. `POST /reviews` stores `agree`, `disagree` or `needs case change` with a note, plus an audit row (PL11.R2).
3. On `disagree` or `needs case change`, `github_app.py` opens a draft pull request against the cases repository (PL11.R3):
   - The pull request carries a proposed `expected_label` change, or a note file.
   - The GitHub App's credentials belong to the tenant and are encrypted like the Langfuse keys.
   - The verdict and the stored report are never touched.
4. S8 review queue. S3 gets the review panel (PL11.R4). It shows request, response, tool calls, inventory, checks and judge reason side by side.
5. Lower priority: two reviewers for each item, with disagreements shown (PL11.R5). A copy to a Langfuse annotation queue (PL11.R6).

**Tests:**

- PL11.T1: the sample evaluation shows 10 items: 7 borderline, 3 non-deterministic, 0 judge flags.
- PL11.T2: `disagree` leaves the stored report byte-identical and creates one draft pull request; GitHub is replaced by a fake in tests.
- PL11.T3: one audit row per review.

### M2.6 Security review

**Size** 3 days. Before exit, review the service against OWASP ASVS level 2 for authentication, sessions, access control, input validation and logs. Record findings in `docs/security-review-m2.md` and fix every high one before exit. Run the cross-tenant suite and the role suite one more time on the deployed VM.

### M2.7 Deploy on one VM (D5)

**Size** 3 days. **Needs** data-leaves-machine approval.

**Build**

1. `deploy/vm/docker-compose.yml`:
   - `evalservice` and `postgres` with a volume, plus Caddy for automatic TLS.
   - Postgres has no public port, as in the pattern of `deploy/langfuse`.
2. Secrets come from an env file outside git, as with `deploy/langfuse/langfuse.env`.
3. A nightly `pg_dump` goes to object storage with encryption, and we test a restore one time before exit.
4. A runbook in `deploy/vm/README.md` covers start, stop, upgrade, backup, restore and key rotation.

---

## 4. Order and pull requests

| PR | Work packages | Merge after |
|---|---|---|
| 1 | M2.1 tenant scope, row-level security, first write route | Entry gate |
| 2 | M2.3 auth and roles (the guard is needed by every later route) | PR 1, D4 |
| 3 | M2.2 tenants, export, delete, limits | PR 2 |
| 4 | M2.4 audit log | PR 2 |
| 5 | M2.5 review and draft pull requests | PRs 3, 4 |
| 6 | React screens S8, S9, S14, S15, S16 and the tenant switcher | PRs 2–5 |
| 7 | M2.7 VM deploy and runbook | PR 6, approval |
| 8 | M2.6 fixes, docs and close-out | PR 7 |

---

## 5. Exit checklist

| Exit criterion ([spec](../platform-spec.md#6-m2-team-accounts-tenants-review)) | How it is shown |
|---|---|
| 1. Two tenants see no data across tenants | PL1.T1 cross-tenant suite, in CI and on the VM |
| 2. Each role does exactly what the table permits | PL2.T1 role suite |
| 3. The audit log records each write, and the chain shows each unauthorized change | PL3.T1, PL3.T2 |
| 4. A reviewer clears the sample queue in S8, and no verdict changes | PL11.T1, PL11.T2, plus a manual run on the VM |
| Core rules | `evalsuite` tests unchanged and green; stored reports byte-identical to the CLI |
| Security | `docs/security-review-m2.md` with no open high findings |

## 6. Risks

| Risk | Effect | Mitigation |
|---|---|---|
| A route forgets the tenant filter | Data leaks between tenants | One scoped query layer, row-level security underneath, and a cross-tenant suite built from the route table |
| Audit chain contention under load | Slow writes | One chain per tenant; measure with 50 parallel writers; use batches in the chain only if necessary |
| OIDC differs between providers | Sign-in breaks for a new provider | Test against a mock provider in CI and the chosen provider on the VM |
| GitHub App permissions too broad | A leaked key can change repositories | Ask only for contents and pull requests on the cases repository; keys encrypted per tenant |
| Dependencies grow | The "standard library only" rule erodes | The rule stays for `evalsuite/`; `evalservice/` dependencies are pinned and listed in D17 |

## 7. Not in M2

Trace import and drafts (M3). Background jobs: grading stays in the request, and the judge runs only from the CLI until M4. Metrics and alerts (M4). Kubernetes (M5).
