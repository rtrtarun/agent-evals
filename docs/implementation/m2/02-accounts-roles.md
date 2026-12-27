# M2.3 Sign-in, sessions, API keys and roles (PL2)

**Status: built.** Tested against a mock OIDC provider. The real provider (D4 A, the company's) needs IT to register the app before it can be tried; see the limits below.

| | |
|---|---|
| Code | [auth/oidc.py](../../../evalservice/auth/oidc.py), [auth/sessions.py](../../../evalservice/auth/sessions.py), [auth/api_keys.py](../../../evalservice/auth/api_keys.py), [auth/permissions.py](../../../evalservice/auth/permissions.py), [auth/guard.py](../../../evalservice/auth/guard.py), [accounts.py](../../../evalservice/accounts.py) |
| Migration | [0004_accounts.sql](../../../evalservice/migrations/0004_accounts.sql) |
| Tests | [tests/test_team.py](../../../tests/test_team.py) `Accounts` (13 tests) |
| Pins | [requirements-service.txt](../../../requirements-service.txt): `authlib==1.10.0`, `joserfc==1.8.0`, `cryptography==51.0.1` (D17) |
| Plan | [m2-team.md M2.3](../../milestones/m2-team.md#m23-accounts-roles-and-api-keys-pl2) |

## Why

M2.1 put a guard on every route, but the only caller it knew was a developer on loopback. A shared server needs three things:

- People who sign in with the company identity provider, with no password stored by the service (PL2.R1).
- Scripts and CI that call it with a key tied to one tenant and one role (PL2.R2).
- One permission table that every route is checked against (PL2.R3). No action edits a check or a verdict (PL2.R4).

An error in any of these has direct costs. A leaked session token or key gives a tenant's data away. An open redirect after sign-in helps phishing attacks. An absent CSRF check lets another site act as the signed-in person.

## High-level design

```mermaid
sequenceDiagram
    participant B as Browser (React app)
    participant S as evalservice
    participant DB as Postgres
    participant I as Identity provider (OIDC)
    B->>S: GET /api/v1/auth/login?return_to=/runs
    S->>DB: INSERT oidc_logins (sha256(state), verifier, nonce, return_to)
    S-->>B: 302 to I/authorize?code_challenge=S256(verifier)&state&nonce
    B->>I: sign in
    I-->>B: 302 /api/v1/auth/callback?code&state
    B->>S: GET /api/v1/auth/callback
    S->>DB: DELETE oidc_logins WHERE sha256(state) RETURNING (used once)
    S->>I: POST /token (code, verifier, client secret)
    I-->>S: id_token
    S->>S: verify signature (JWKS), iss, aud, exp, nonce
    S->>DB: evals_sign_in(sub, email, name); INSERT sessions (sha256(token), csrf)
    S-->>B: 302 /runs + Set-Cookie __Host-evals_session (HttpOnly, Secure, SameSite=Lax)
    B->>S: GET /api/v1/me (cookie)
    S-->>B: user, tenants, role, actions, csrf_token
    B->>S: POST ... (cookie + X-CSRF-Token)
```

Every request is resolved to a `Principal` by `guard.Authenticator.principal`. Credentials are tried in this order:

1. **`Authorization: Bearer evk_…`.** An API key. A key that is presented and fails is a 401; the guard does not fall back to the cookie.
2. **The session cookie.** A signed-in person.
3. **Local mode.** Loopback only (M2.1).

`require(action)` then checks the role against the permission table and checks CSRF. It returns the `TenantContext` that the data layer uses.

## Low-level design

### Migration `0004_accounts.sql`

| Table | Holds | Access for `evals_app` |
|---|---|---|
| `sessions` | `token_sha256` (key), `user_id`, `active_tenant`, `csrf_token`, `created_at`, `last_seen` | Own sessions only (policy on `app.user_id`). `UPDATE` only on `active_tenant` and `last_seen` |
| `oidc_logins` | `sha256(state)`, PKCE verifier, nonce, `return_to`, time | Select, insert, delete; not tenant data |
| `api_keys` | `key_id`, tenant, name, role, `key_sha256`, `created_by`, `expires_at`, `revoked_at` | Tenant-isolated. `UPDATE` only on `revoked_at` |

The column is `sessions.active_tenant`, not `tenant_id`, because a session is not tenant data. It points at the tenant the person chose, and is cleared if that tenant is deleted.

Before the caller is known there is no context to scope by. So four `SECURITY DEFINER` functions each do one narrow thing. The user that runs migrations owns them. They are revoked from `PUBLIC`, and granted to `evals_app` only:

| Function | Returns |
|---|---|
| `evals_session(token_sha256)` | One session and its user, by exact hash |
| `evals_api_key(key_id)` | One key row by id. The caller compares the hash |
| `evals_sign_in(subject, email, name)` | Upserts the user on sign-in and returns `user_id` |
| `evals_user_by_email(email)` | At most two users with that email, so the caller can refuse an ambiguous add |

### OIDC (`auth/oidc.py`)

- **Discovery.** `{issuer}/.well-known/openid-configuration` is fetched over HTTPS only and cached. Its `issuer` must equal the configured issuer.
- **`start()`** creates three random values:
  - `state`, 32 bytes, of which only its sha256 is stored;
  - `nonce`, 32 bytes;
  - a PKCE `code_verifier`, 64 bytes, whose S256 challenge comes from Authlib's `create_s256_code_challenge`.

  It also deletes any sign-in try older than 10 minutes.
- **`finish()`:**
  1. It deletes the try row with `RETURNING`, so a state is used one time, even when the sign-in fails.
  2. It exchanges the code with `client_secret_basic` and the verifier.
  3. It checks the ID token with joserfc. Only `RS256`, `PS256` and `ES256` are accepted, never `none` or HMAC. The checks are on these claims:
   - `iss`, exactly as discovery publishes it;
   - `aud`, the client id;
   - `exp`, with 60 s leeway;
   - `sub`;
   - the `nonce` of this try.
  4. A token with an unknown key fetches the provider's keys again, at most every minute. Because of this, the provider can rotate keys.
  5. An `email` is necessary. `email_verified: false` is refused.
- **The user subject** is `"{issuer} {sub}"`, so two providers cannot collide.
- **`return_to`** must be a path on this site. `//host`, a full URL or a backslash becomes `/`, so the service cannot be used as an open redirect.
- **Failures** redirect to `/signin?error=state|token|claims|provider|request`, with no cookie set.

### Sessions (`auth/sessions.py`)

- **The token** is 32 random bytes, and only its sha256 is stored. It goes in the cookie `__Host-evals_session`, with `HttpOnly`, `Secure`, `SameSite=Lax` and `Path=/`. The `__Host-` prefix stops a subdomain that tries to set it or change its scope. Over plain http on a laptop the cookie is named `evals_session` and is not `Secure`.
- **Expiry:** 8 hours without a request, and 7 days at most. An expired session is deleted when it is next seen. `last_seen` is written at most every minute.
- **The role is read again on every request** from `memberships`. A member removal or role change has an effect on the next request.
- **CSRF:** each session has its own random token. `GET /me` returns it, and every write must send it back as `X-CSRF-Token`; it is compared in constant time. `SameSite=Lax` covers the cross-site `POST`, and the header covers the rest.
- **Tenant choice:** with exactly one membership, the session starts in that tenant. With more, the person picks one with `PUT /me/tenant` (screen S9). Until then, tenant routes answer 403 "choose a tenant first".

### API keys (`auth/api_keys.py`)

- **Format:** `evk_<12 hex key_id>_<43-character secret>`, which is 32 random bytes.
- **Storage:** only `key_id` and `sha256(key)`. The key is returned one time, by `POST /api-keys`.
- **Lookup:** by `key_id` through `evals_api_key`. The hash is compared with `hmac.compare_digest`.
- **Every request reads the row**, with no cache. A revoked key is refused on the next request; the plan permitted up to a minute (PL2.T2). An expired key is refused too.
- **A key's scope:** one tenant and one role. It cannot switch tenant, is never a service admin, and its audit actor is `key:<key_id>`.

### The permission table (`auth/permissions.py`)

| Action | Least role | Routes |
|---|---|---|
| `read` | viewer | every M1 read route |
| `evaluation.start` | author | `POST /evaluations` |
| `review.record` | author | `POST /reviews` (M2.5) |
| `audit.read` | maintainer | `/audit`, `/audit/verify` (M2.4) |
| `members.manage` | admin | `/members` |
| `keys.manage` | admin | `/api-keys` |
| `integrations.manage` | admin | `/integrations/*` (M2.2) |
| `tenant.export` | admin | `/tenants/{id}/export` (M2.2) |
| `tenants.manage` | service admin (a person; never a key) | `/tenants` (M2.2) |
| `public`, `signed-in` | none, or any credential | `/health`, `/auth/*`, `/me` |

Each route carries `x-action` and `x-minimum-role` in its OpenAPI operation. `GET /me` returns `actions`, the actions that the caller's role permits, so the app can hide controls (S15). The server refuses them anyway.

### Routes (`accounts.py`)

| Route | Who | Does |
|---|---|---|
| `GET /auth/login?return_to=` | anyone | 302 to the provider. 404 in local mode |
| `GET /auth/callback` | anyone | Finishes sign-in, then 302 with the cookie, or 302 to `/signin?error=` |
| `POST /auth/logout` | signed in | Deletes the session and clears the cookie. 204 |
| `GET /me` | signed in | User, `via`, tenant, role, tenants, actions, `csrf_token` |
| `PUT /me/tenant` | a person | Switches tenant if they are a member there; 404 otherwise. 400 for a key or local mode |
| `GET /members` | admin | Members with email, name and role |
| `POST /members {email, role}` | admin | Adds a member (201) or changes their role (200). The person must have signed in one time. An ambiguous email gives 409 |
| `DELETE /members/{user_id}` | admin | 204. A demotion or removal of the last admin gives 409. All admin rows are locked first, so two admins who demote each other cannot both succeed |
| `GET /api-keys` | admin | Keys without secrets |
| `POST /api-keys {name, role, expires_in_days?}` | admin | 201, with `key` shown one time |
| `DELETE /api-keys/{key_id}` | admin | Revokes: 204, or 404 if there is no live key |

## Alternatives

| Option | Why not |
|---|---|
| Authlib's Starlette client (`authlib.integrations.starlette_client`) | It keeps the OIDC state in a signed cookie through Starlette's `SessionMiddleware`, and needs `itsdangerous`. A row in `oidc_logins` is single-use, needs no extra secret, and can be deleted |
| `authlib.jose` | Deprecated in Authlib 1.10 in favour of joserfc, which Authlib itself depends on |
| JWTs as session cookies | They cannot be revoked before they expire. A server-side row can, and the role is read again each request |
| Storing the React app's token in `localStorage` | Readable by any script that runs in the page. An HttpOnly cookie is not |
| Caching API key lookups | The plan permitted 30 seconds. One indexed lookup per request is cheap, and makes revocation immediate |
| Linking a member by email before they sign in | Email from one provider is not proof of the same person at another. Members are added after their first sign-in. Backlog B8.3 makes one exception: a user pushed by SCIM waits for a sign-in with that email from the same provider |
| SCIM (PL2.R5, lower priority) | Not built in M2.3. Built later as backlog B8.3: SCIM 2.0 `Users` under `/api/v1/scim/v2`, with an admin API key. See [backlog/08-integrations.md](../backlog/08-integrations.md#b83-scim-provisioning-pl2r5) |

## Verification

13 tests in `Accounts`, all against a fresh Postgres database and a mock provider. The provider has a real RSA key behind `httpx.MockTransport`. Its token endpoint checks the client secret, the redirect URI, and that S256(verifier) equals the challenge.

| Test | Shows |
|---|---|
| `test_pl2_r1_sign_in_uses_pkce_and_sets_a_hardened_cookie` | The authorize URL carries S256 PKCE, state, nonce, client id and scope. The callback returns to `/runs`. The cookie is `__Host-`, `HttpOnly`, `Secure`, `SameSite=Lax`, `Path=/`. Only the token hash is stored, and `users` has no password column |
| `test_a_sign_in_is_used_once_and_bad_tokens_are_refused` | A reused state gives `error=state`. A token with the wrong nonce, audience or issuer, or one that has expired, gives `error=token`, with no cookie |
| `test_return_to_never_leaves_the_site` | `//evil.example/x`, `https://evil.example` and `/\evil.example` all return to `/` |
| `test_sessions_expire_after_8_idle_hours_and_end_on_sign_out` | After 9 idle hours the cookie gives 401 and the row is gone. After sign-out the cookie gives 401 |
| `test_writes_with_a_cookie_need_the_csrf_header` | 403 without the header, 201 with it |
| `test_a_person_in_two_tenants_picks_one_and_sees_only_it` | "choose a tenant first" until `PUT /me/tenant`. Then the role of that tenant applies, `actions` follows it, and an unknown tenant gives 404 |
| `test_pl2_t1_every_route_by_every_role` | **PL2.T1.** Every tenant-role route (19) is called by all 4 roles, each through a session and through an API key: 403 exactly where the table says. The routes come from the app, so new routes are covered automatically |
| `test_pl2_r2_keys_are_shown_once_stored_hashed_and_expire` | The key format; listing never returns the key; only the hash is stored; an expired key and a key with one wrong character give 401 |
| `test_pl2_t2_a_revoked_key_stops_on_the_next_request` | **PL2.T2.** 200, revoke, then 401 on the very next request |
| `test_a_key_has_one_tenant_and_no_service_powers` | A key cannot switch tenant, is not a service admin, and has no user |
| `test_pl2_t3_no_route_can_change_a_stored_result` | **PL2.T3.** `evals_app` has no `UPDATE`, `DELETE` or `TRUNCATE` on any result table. No service module other than `tenants.py` contains SQL that updates or deletes them |
| `test_members_are_added_by_email_and_one_admin_always_stays` | An unknown email gives 404. The add is case-insensitive. The new viewer gets 403 on writes; a promotion returns 200; a removal applies on the next request; the last admin cannot be demoted or removed (409) |
| `test_sign_in_routes_are_off_in_local_mode` | Login gives 404, and `/me` shows local admin |

Totals: 186 tests. Without the optional packages and a database, 52 skip: 43 of them are service tests, and 38 of those need Postgres. In the venv with a test database, 2 skip (DeepEval).

## Changes for users

- **Configuration:** `EVALS_OIDC_ISSUER`, `EVALS_OIDC_CLIENT_ID`, `EVALS_OIDC_CLIENT_SECRET` and `EVALS_PUBLIC_URL`. With an issuer set, `serve` uses sign-in, and can then listen on other hosts.
- **App registration with the provider:** the redirect URI is `{EVALS_PUBLIC_URL}/api/v1/auth/callback`, with the scopes `openid email profile`.
- **CI and scripts** send `Authorization: Bearer evk_…`. An admin creates keys with `POST /api/v1/api-keys`; screen S16 comes with the UI stage.

## Differences from the plan, and limits

- **Not tried with a real provider.** It runs against a mock that behaves like the standard. Before deployment, IT must register the app with the D4 provider. Then someone must try a sign-in on the VM (M2.7).
- **No SCIM in M2.3** (PL2.R5 is lower priority). Backlog B8.3 added it: [backlog/08-integrations.md](../backlog/08-integrations.md#b83-scim-provisioning-pl2r5).
- **No refresh tokens.** The session is the service's own. When it ends after 8 idle hours, the person signs in again. If the provider session is alive, they usually type nothing.
- **A key continues to work after the admin who made it leaves.** It belongs to the tenant, not the person. Admins see `created_by` and can revoke it.
- **`evals_user_by_email` tells an admin if an email has signed in to the service at all,** in any tenant. That is needed to add the person, and only admins can call it.
