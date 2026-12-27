# B8 Integrations: SIEM stream, annotation-queue mirror, SCIM (PL3.R5, PL11.R6, PL2.R5)

Three "should" requirements that connect the service to systems around it. Each is its own commit.

| Part | Requirement | Status |
|---|---|---|
| B8.1 SIEM stream | PL3.R5 | **Built** |
| B8.2 Langfuse annotation-queue mirror | PL11.R6 | **Built** |
| B8.3 SCIM user sync | PL2.R5 | **Built** |

## B8.1 Audit log to a SIEM (PL3.R5)

**Status: built.** When the operator sets `EVALS_SIEM_URL`, the worker sends every tenant's new audit rows to it, in chain order, at least one time.

| | |
|---|---|
| Code | [evalservice/siem.py](../../../evalservice/siem.py) (`line`, `post`, `forward`, `forward_all`); `siem_url` and `siem_authorization` in [config.py](../../../evalservice/config.py); the call in the worker tick ([__main__.py](../../../evalservice/__main__.py)); `siem_cursors` in the keep-on-delete and export lists of [tenants.py](../../../evalservice/tenants.py) |
| Migration | [0026_siem.sql](../../../evalservice/migrations/0026_siem.sql): `siem_cursors` and `evals_audit_tenants()` |
| Deploy | `EVALS_SIEM_URL` and `EVALS_SIEM_AUTHORIZATION` in [vm.env.example](../../../deploy/vm/vm.env.example) and the worker in [docker-compose.yml](../../../deploy/vm/docker-compose.yml) |
| Tests | [tests/test_siem.py](../../../tests/test_siem.py): 3 without a database (format, refused post, settings), 3 with Postgres |

### Why

The audit chain proves that the service did not change a row. It cannot prove that the database owner did not rewrite the whole chain ([03-audit-log.md](../m2/03-audit-log.md), limits). A copy in a log store the service cannot write to closes that gap. Security teams also want audit events next to their other logs.

### Design

```mermaid
flowchart LR
    W["worker tick<br/>(every minute)"] --> T["evals_audit_tenants()"]
    T --> F["forward, per tenant<br/>rows after siem_cursors.seq,<br/>at most 500"]
    F -->|"POST, one HEC event per line<br/>Authorization: EVALS_SIEM_AUTHORIZATION"| S["SIEM<br/>(Splunk HEC, Vector, Fluent Bit, Logstash)"]
    S -->|2xx| C[("siem_cursors.seq = last row")]
    S -.->|"error: logged, cursor kept"| W
```

- **What is sent.** Each row as `{"time", "source": "agent-evals", "sourcetype": "agent-evals:audit", "event": {tenant_id, seq, at, actor, action, target, input_hash, prev_hash, hash}}`. That is the HTTP Event Collector's event format. A row holds only the hash of its input, never the input, so nothing secret leaves. A test plants a secret in an audited input and checks it is not in any post.
- **Order and delivery.** A chain's rows commit in seq order, because the head is locked while a row is added. So a read of rows after the cursor never skips one. The post runs outside a transaction. The cursor moves only after a 2xx. A failure is logged as `siem.failed` with the status, never the reply. The same rows go again on the next tick. Because of this, a SIEM can see a row two times. `tenant_id` and `seq` identify it.
- **Across tenants.** The forwarder lists chains with a `SECURITY DEFINER` function that returns ids only, as the online poll does. It reads each chain as that tenant, under row-level security. `tenants.py` stays the only module that leaves the tenant scope.
- **Deletes.** `siem_cursors` is kept when a tenant is deleted, like the chain, so the `tenant.delete` row is still sent.
- **Settings.** `EVALS_SIEM_URL` must be http or https with no user name. The operator sets it, so a private address is permitted, such as a Vector container on the VM. `EVALS_SIEM_AUTHORIZATION` is sent as the whole header value and is not shown in the settings' repr.

### Alternatives

- **Syslog.** Rejected: plain syslog has no delivery receipt, so at-least-once is impossible, and TLS syslog needs certificates on both ends. Every common SIEM has an HTTP input.
- **Send each row as it is written.** Rejected: it puts a network call inside every write's transaction, or loses rows when the SIEM is down. The tick adds at most a minute of delay.
- **A SIEM per tenant.** Not built: the operator's security team runs one log store. Rows carry `tenant_id`, so the SIEM can route them.

### Verification

| Test | Shows |
|---|---|
| `test_pl3_r5_a_row_is_an_hec_event_with_no_input` | The event fields equal the row, and the time is the row's time |
| `test_pl3_r5_a_refused_post_names_the_status_only` | The authorization header is sent. A 503 is "the SIEM answered 503" |
| `test_pl3_r5_the_url_is_checked_and_the_header_is_not_shown` | ftp, a user name and a bare host are refused. An http URL on the VM is accepted. The header is not in the repr |
| `test_pl3_r5_every_chain_is_sent_in_order_once` (Postgres) | Two tenants' rows are sent in seq order. A second pass sends nothing. A new row is sent alone. The cursors end at 4 and 2. The planted secret is in no post |
| `test_pl3_r5_a_failed_post_is_sent_again` (Postgres) | A 500 is logged and moves no cursor. The next pass sends both rows |
| `test_pl3_r5_batches_and_no_url_sends_nothing` (Postgres) | No URL, no post. With a batch of 2, five rows go as 2, 2, 1 |

`docker compose config` accepts the VM file with the new settings.

### Limits

- Not sent to a live SIEM. The format follows the HEC documentation and is tested against a fake HTTP client.
- One endpoint for every tenant.
- DNS rebinding is not relevant: the operator sets the URL.

## B8.2 Review queue to a Langfuse annotation queue (PL11.R6)

**Status: built.** A maintainer can send an evaluation's review queue to an annotation queue in the tenant's Langfuse project. Because of this, reviewers who work in Langfuse see the same items.

| | |
|---|---|
| Core | `review_targets` and `mirror` in [evalsuite/langfuse_export.py](../../../evalsuite/langfuse_export.py), `mirror_reviews` in [api.py](../../../evalsuite/api.py); the SDK is passed in, as for the export |
| Service | `queue_mirror`, `review_queue`, the `langfuse_annotation` handler and `POST /api/v1/evaluations/{id}/review-queue/mirror` in [exports.py](../../../evalservice/exports.py); `MirrorRequest` in [schemas.py](../../../evalservice/schemas.py); the job kind in [jobs.py](../../../evalservice/jobs.py) |
| Migration | [0027_annotation_mirror.sql](../../../evalservice/migrations/0027_annotation_mirror.sql): the job kind |
| UI | "Mirror to Langfuse" on S8 ([ReviewQueue.tsx](../../../web/src/pages/ReviewQueue.tsx)) for roles with `export.start`; the job kind on S12 |
| Tests | [tests/test_annotation_mirror.py](../../../tests/test_annotation_mirror.py): 5 standard library, 1 through the pinned SDK on a mock transport, 2 with Postgres; the route in the PL1.T1 and PL3.T1 registries of [test_team.py](../../../tests/test_team.py); 1 web test |

### Design

```mermaid
flowchart LR
    R["report.human_review_queue"] --> T["review_targets<br/>(dataset, run label) → item ids"]
    T --> X["experiments.list_items<br/>item id → trace id"]
    X --> Q["annotation_queues.create_queue_item<br/>objectType TRACE"]
    E["B3 export (first)"] -.->|"stable item ids,<br/>run label = version + hash"| X
```

- **How the trace is found.** The B3 export gives every run a stable dataset item id: a UUID of dataset, case and run. It gives every version a run label: the version plus a hash of its runs. The mirror computes both from the stored report and the export inputs. It then reads the experiment's items from Langfuse to get each run's trace id. No trace id is stored in the service.
- **What is mirrored.** One queue entry per run. An item with no run id is the set of non-deterministic trials of a group. It names every run of that group, and each run is added one time.
- **The queue.** It is named or given by id. It must already exist. A queue in Langfuse needs the score configs that its reviewers fill in, and the tenant chooses them there. An absent queue is a dead letter that says so.
- **Idempotent.** The job key is the evaluation, the host and the queue. The mirror also skips traces already in the queue, so a second run adds nothing.
- **Counts.** The job result counts `runs`, `added`, `already` and `not_exported`. `not_exported` counts runs with no trace: export the evaluation first.
- **One way.** Scores given in Langfuse do not come back, and reviews in the service are not changed. PL11.R3 still holds: no verdict changes.
- **Safety.** SR-7 and the error rules are the export's. A private host must be in `EVALS_PRIVATE_SOURCE_HOSTS`, and an SDK error is stored by type only.
- **Permission.** `export.start` (maintainer), audited as `review.mirror`.

### Alternatives

- **Store trace ids at export.** The SDK's `run_experiment` does not return them per item in a form the export keeps. A read by item id needs no new table. It also works for evaluations exported before this change.
- **Create the queue.** Rejected: it needs score config ids, which belong to the tenant's Langfuse setup.
- **Pull Langfuse scores back as reviews.** Not built: a review here can open a pull request (PL11.R3). That decision must stay in the service.

### Verification

| Test | Shows |
|---|---|
| `test_pl11_r6_every_queued_run_has_its_export_item` | Every target is an item of the export run that matches. Trials items name every run of the group, each one time |
| `test_pl11_r6_adds_each_trace_once` | Exported runs are added as `TRACE` to the right queue. One already present is skipped. Runs of an unexported dataset are `not_exported`. A second mirror adds nothing |
| `test_pl11_r6_the_queue_must_exist_and_may_be_named_by_id` | An unknown queue is an error that names it. The id works as well as the name |
| `test_pl11_r6_errors_other_than_not_found_are_raised` | Only a 404 means "not exported" |
| `test_pl11_r6_through_the_sdk` | The pinned SDK's calls: list queues, list queue items, get the dataset, list experiment items by run label, post `{"objectId", "objectType": "TRACE"}` |
| `test_pl11_r6_the_route_queues_a_mirror_job` (Postgres) | 409 without an integration, 404 for another evaluation, 400 without a queue, 202 one time and then `queued: false`; the job adds the traces |
| `test_pl11_r6_a_missing_queue_is_a_dead_letter_that_says_why` (Postgres) | The dead letter names the absent queue |
| Web | The form posts `{queue}` and shows the job; a viewer does not see it |

### Limits

- Not run against a live Langfuse. The SDK calls are tested on a mock transport.
- The evaluation must be exported first, to the same Langfuse project.
- Dataset names hold a slash (`agent-evals/examples`). The SDK puts the name in the path unencoded, as the B3 export already does. This is not checked against a live server.

## B8.3 SCIM provisioning (PL2.R5)

**Status: built.** A tenant's identity provider can add, change, deactivate and remove members through SCIM 2.0 `Users`. Because of this, a person who leaves the company loses access, and no admin must do it by hand.

| | |
|---|---|
| Code | [evalservice/scim.py](../../../evalservice/scim.py): the parser (`from_body`, `patched`), storage and memberships (`save`, `remove`, `claim`, `listing`) and the routes; the claim at sign-in in [accounts.py](../../../evalservice/accounts.py); `scim_users` in the delete and export lists of [tenants.py](../../../evalservice/tenants.py) |
| Migration | [0028_scim.sql](../../../evalservice/migrations/0028_scim.sql): `scim_users` and `evals_scim_claim(user_id, email)` |
| Routes | Under `/api/v1/scim/v2`: `ServiceProviderConfig`, `ResourceTypes`, `Schemas`, and `Users` (list with filter and pages, create, get, replace, patch, delete). All need `members.manage` (admin) |
| Tests | [tests/test_scim.py](../../../tests/test_scim.py): 5 parser tests, 7 with Postgres; the routes in the PL1.T1, PL2.T1 and PL3.T1 registries of [test_team.py](../../../tests/test_team.py) |

### Setting it up

1. An admin of the tenant creates an API key with the admin role (S16).
2. In the identity provider's SCIM app, the base URL is `{EVALS_PUBLIC_URL}/api/v1/scim/v2` and the bearer token is that key.
3. Map the user's email to `userName` or to the primary `emails` value. Map the app role to `roles`: `viewer`, `author`, `maintainer` or `admin`. With no role, a user is a viewer.

One SCIM app serves one tenant, because the key belongs to one tenant.

### Design

```mermaid
flowchart LR
    P["identity provider"] -->|"POST /Users<br/>admin API key"| S["scim_users row<br/>(tenant, email, role, active)"]
    S -->|"account with this email exists"| M["membership with the role"]
    S -->|"no account yet"| W["row waits"]
    W -->|"first sign-in, same email<br/>evals_scim_claim"| M
    P -->|"PATCH active=false, DELETE"| X["membership removed"]
```

- **Accounts still come from sign-in** (PL2.R1). SCIM never creates a user. A pushed person who has signed in before is bound immediately by email. Otherwise the row waits. The first sign-in with that email binds it and grants the role, in every tenant that pushed it. The email match is case-insensitive.
- **The row says what the membership is.** Active gives the role; inactive or deleted gives none. A role or active change applies on the member's next request.
- **The last-admin rule holds.** A deactivation, demotion or delete that leaves the tenant without an admin gets 409, and nothing changes.
- **One audit row per write:** `scim.user_create`, `scim.user_replace`, `scim.user_patch`, `scim.user_delete`; and `scim.claim` in each tenant at sign-in, with the person as actor.
- **What providers send.** PATCH accepts the forms that Entra ID and Okta use:
  - `Replace` with a capital letter;
  - `"False"` as text;
  - `roles[primary eq "True"].value` and `emails[type eq "work"].value` paths;
  - a replace with no path and an object.

  Attributes the service does not keep (name parts, title, phone numbers) are accepted and dropped.
- **Filters.** `userName eq "…"` (case-insensitive) and `externalId eq "…"`, the two that providers use to find a user before they create one. Any other filter gets 400 `invalidFilter`.
- **Errors** use the SCIM error body (`urn:ietf:params:scim:api:messages:2.0:Error`, with `scimType`), as `application/scim+json`. An absent or wrong key still gets the service's own 401 or 403.
- **Tenant data.** `scim_users` is under RLS, is deleted with the tenant, and is in the tenant export.

### Alternatives

- **SCIM Groups for roles.** Not offered. Four fixed groups need group-membership PATCH semantics for little gain. Entra ID and Okta can both send an app role as `roles`. The plan said "if D4's provider supports it".
- **Create the user at SCIM push time.** Rejected: `users.idp_subject` is the OIDC subject, and SCIM does not carry it in a standard way. `externalId` is the provider's directory id, not always the `sub` of the sign-in token.
- **Bind by `externalId` instead of email.** Same reason. M2.3 already uses email to add a member. Here the email comes from the same provider that signs the person in.
- **A SCIM-only bearer token.** An admin API key already has one tenant, an expiry, revocation and an audit trail. A separate secret adds a second credential type with none of those.

### Verification

| Test | Shows |
|---|---|
| `test_pl2_r5_a_bare_user_is_an_active_viewer_with_userName_as_email` | The defaults |
| `test_the_primary_email_and_role_win` | The primary email and role are taken; `"false"` as text works; the role is case-insensitive |
| `test_bad_values_are_refused_with_a_scim_type` | Empty name, not an email, unknown role, a non-boolean `active` and wrong `schemas` each give 400 with the right `scimType` |
| `test_patch_as_providers_send_it` | The Entra ID and Okta forms listed above; an unkept attribute changes nothing |
| `test_patch_refuses_what_it_cannot_do` | An unknown op, no operations, a remove of `userName`, and a no-path replace without an object |
| `test_pl2_r5_a_pushed_user_waits_for_their_first_sign_in` (Postgres) | 201 with `Location` and the SCIM media type; no member until sign-in; sign-in with the email in other case gives the pushed role; one `scim.claim` row; the row is bound to the account |
| `test_pl2_r5_someone_who_signed_in_before_is_a_member_at_once` (Postgres) | Bound by the primary email, with the role |
| `test_pl2_r5_deactivating_or_deleting_removes_the_member` (Postgres) | Deactivate removes the member, activate restores it, PUT changes the role, DELETE removes it, a later GET is a SCIM 404; one audit row per write |
| `test_pl2_r5_filter_and_pages` (Postgres) | Both filters, `startIndex` and `count`, and 400 `invalidFilter` |
| `test_pl2_r5_a_taken_userName_and_a_bad_role_are_refused` (Postgres) | 409 `uniqueness`, case-insensitive; 400 `invalidValue` |
| `test_pl2_t1_only_an_admin_credential_may_provision` (Postgres) | A maintainer key gets 403; the discovery routes answer an admin key |
| `test_pl2_r5_the_last_admin_cannot_be_deprovisioned` (Postgres) | A deactivation, demotion or delete of the only admin gives 409, and nothing changes |
| PL1.T1, PL2.T1, PL3.T1 in `test_team.py` | Another tenant's SCIM user is 404 on every route and absent from the list; every role is refused or permitted as the table says; each write adds exactly one audit row |

### Limits

- Not tried with a real Entra ID or Okta tenant. The request shapes follow their documentation and are tested as data.
- A bind by email trusts the sign-in provider's email, as a member add does. A sign-in with an email marked unverified is already refused. But a sign-in with no `email_verified` claim is accepted.
- No Groups, no bulk operations, no ETags, and no sort. `ServiceProviderConfig` says so.
- A deactivation removes the person's membership, not their session. Their next request in that tenant is refused, because the role is read from the database on every request.
- No screen. The identity provider is where these members are managed; S15 shows them as members after they are bound.
