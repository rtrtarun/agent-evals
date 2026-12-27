# M3.3 Drafts inbox and approval (S10, S11)

**Status: built.** Drafts from trace import have an inbox (S10) and a review screen (S11). An author fills in or confirms what the draft is absent. A maintainer approves it, which opens a pull request that adds the case to the cases repository. A person merges that pull request in GitHub, and the next evaluation grades the case. The service never merges, and nothing here grades a draft (PL21.R5, PL17.R3).

| | |
|---|---|
| Code | [drafts.py](../../../evalservice/drafts.py) (the inbox, edit, approve, reject, sync and the webhook), [github_app.py](../../../evalservice/github_app.py) (`open_case_pr`, `pull_state`), [schemas.py](../../../evalservice/schemas.py) (`DraftSummary`, `Draft`, `DraftEdit`, `DraftReject` and the case shapes), [vault.py](../../../evalservice/vault.py) (`webhook_secret`), [auth/permissions.py](../../../evalservice/auth/permissions.py) (`drafts.*`) |
| Migration | [0013_draft_review.sql](../../../evalservice/migrations/0013_draft_review.sql) |
| Routes | `GET /api/v1/drafts`, `GET/PUT /api/v1/drafts/{id}`, `POST /api/v1/drafts/{id}/reject`, `POST /api/v1/drafts/{id}/sync` (author); `POST /api/v1/drafts/{id}/approve` (maintainer); `POST /api/v1/github/webhook` (GitHub, signed) |
| Screens | [Drafts.tsx](../../../web/src/pages/Drafts.tsx) (S10), [DraftDetail.tsx](../../../web/src/pages/DraftDetail.tsx) (S11), the webhook secret field in [SettingsAdmin.tsx](../../../web/src/pages/SettingsAdmin.tsx) |
| Tests | [tests/test_drafts.py](../../../tests/test_drafts.py) (13 tests); the audit and tenant isolation tests in [tests/test_team.py](../../../tests/test_team.py) now cover the draft routes; [drafts.test.tsx](../../../web/src/pages/drafts.test.tsx) (10 tests) |
| Plan | [m3-data-loop.md M3.3](../../milestones/m3-data-loop.md#m33-drafts-inbox-and-approval) |

## Why

M3.2 stores redacted drafts, but a draft is not a case: it has no label, no request type and no expectations. PL21.R5 says a draft is graded only after a person approves it and it is merged by pull request. That keeps the cases repository the only source of truth, and review in git keeps the usual history and code owners.

## High-level design

```mermaid
stateDiagram-v2
    [*] --> redaction_pending: import, model unavailable
    [*] --> draft: import, redacted
    redaction_pending --> draft: a later import completes it
    redaction_pending --> rejected: reject (author, reason)
    draft --> draft: edit (author)
    draft --> proposed: approve (maintainer), opens a pull request
    draft --> rejected: reject (author, reason)
    proposed --> merged: webhook or sync, pull request merged
    proposed --> rejected: webhook or sync, closed without merging
```

1. **Fill in, then approve.** M3.2 gave each draft a `to_confirm` list. It has the request type, expectations, the expected label and the inventory. It also has anything that the trace did not give. `PUT /drafts/{id}` sets fields or confirms them as they are. A field leaves the list when it is set or confirmed. The expected label leaves it when every run has one.
2. **Approval checks the case first.** Approve refuses (409) while `to_confirm` is not empty, or when `evalsuite.api.parse_cases` rejects the case. So every pull request adds a case the loader takes.
3. **The pull request.** Approve creates the branch `draft/<draft_id>` from the base branch, adds `{cases_path}/{case_id}.json` and opens a pull request. It refuses (502) if that file already exists on the base branch, so a case is never replaced. The pull request body lists the redaction counts by type, never a value.
4. **The outcome comes back two ways.** GitHub calls `POST /api/v1/github/webhook` when a pull request closes. Or an author presses "Check the pull request", which calls `sync` and asks GitHub. Both end in one function, `settle`, which changes only a `proposed` draft with the same pull request number. A repeat delivery changes nothing.
5. **Every change writes one audit row** in the same transaction: `draft.edit`, `draft.approve`, `draft.reject`, `draft.merge` and `draft.close`. A webhook change is recorded with the actor `github:webhook`.

## Low-level design

### Migration 0013

- Adds `pr_url`, `pr_number`, `reason`, `decided_by` and `decided_at` to `draft_cases`, and lets `evals_app` update them.
- Replaces the body check from 0012. A held draft has no body and can be rejected, so `rejected` can have no body. Every other status pairs as before: `redaction_pending` has no body, the others have one.
- `evals_github_tenants(installation)` is a SECURITY DEFINER function. It is the webhook's only way across tenants: it returns the tenants whose GitHub integration uses that App installation. It reads the clear summary only.

### The webhook

GitHub's request names an App installation, not a tenant. The route:

1. Ignores (204) any event but a closed `pull_request` whose head branch starts with `draft/`.
2. Finds the tenants for the installation with `evals_github_tenants`.
3. For each, reads the tenant's GitHub secret. Compares `X-Hub-Signature-256` with an HMAC-SHA256 of the raw body, in constant time.
4. On a match, checks that the repository is the tenant's, then calls `settle`.
5. Returns 401 if no tenant's secret matches. Nothing changes before a signature matches.

The webhook secret is a new optional field of the GitHub integration, stored encrypted with the private key. Without it the webhook always answers 401, and sync still works.

### Permissions

| Action | Role |
|---|---|
| `drafts.read`: the inbox and a draft | author |
| `drafts.edit`: edit and sync | author |
| `drafts.reject` | author |
| `drafts.approve` | maintainer |

### Screens

- **S10 Drafts** lists drafts with status, source, the fields to confirm and the redaction counts. Status and source filters are in the query string. The nav item shows for roles with `drafts.read`.
- **S11 Draft** shows the request, each run's response and tool calls, the inventory and the expectations. All recorded text is shown as text in `RecordedText`; the tests render an `<img onerror>` string and check that no image appears. It has these controls:
  - the form to fill in fields;
  - Approve for maintainers (off while fields are to confirm);
  - Reject with a reason;
  - "Check the pull request" and the pull request link.

  The link is shown only if it is `https://`.

## Alternatives

- **Webhook only, as planned.** Rejected: a service on a private network, or one without a webhook secret, never sees a merge. Sync costs one route and uses the same `settle`.
- **Merge from the service.** Rejected: PL21.R5 asks for a person's merge. A merge by the App goes around the review that branch protection asks for.
- **One pull request for many drafts.** Deferred: one draft per pull request keeps review and rejection simple. Batches can come with M3.4, when drafts arrive in numbers.
- **Edit the case JSON freely.** Rejected: the form sets only the fields the draft lacks, each checked by a schema with `extra=forbid`. The request and the runs come from the redacted trace and stay as they are.

## Verification

| Check | Result |
|---|---|
| `tests/test_drafts.py` with Postgres | 13 OK |
| Full suite with Postgres | 306 OK, 3 skip (2 DeepEval, 1 because langfuse is installed) |
| Full suite without the optional packages | 306 OK, 139 skip |
| Web: `npm test`, typecheck, ESLint, build | 43 tests OK (10 new); clean |

The tests cover the plan's three:

- approve opens one pull request and writes an audit row;
- a rejected draft cannot be approved;
- an author gets 403 on approve.

They also cover more:

- the case file loads with `evalsuite.api`;
- a current case file is never replaced;
- the webhook refuses an absent or wrong signature and another installation;
- the webhook ignores another repository and repeats;
- sync turns a closed pull request into a rejection.

## Changes for users

- A new **Drafts** screen for authors, maintainers and admins.
- The GitHub integration form has an optional **webhook secret**. To use the webhook, set the same secret in the GitHub App. Subscribe it to pull request events, and point it at `https://<host>/api/v1/github/webhook`.

## Differences from the plan, and limits

- **Sync was added** beside the webhook; see Alternatives.
- **Edits are on S11**, the draft's own screen, not in the S10 list. S10 shows what is left to confirm.
- **S11 is built for drafts.** A merged case's view, for every role, is the cases repository itself, reached by the pull request link. A case view inside the service waits until the service reads cases from git.
- **A proposed draft cannot be rejected in the service.** Close its pull request; the webhook or sync records the rejection.
- **The webhook does not check delivery ids**, so a replayed signed delivery is accepted. It changes nothing: `settle` acts only on a `proposed` draft with the same pull request number.
- **Labels are per run.** A draft has one run (`trace`), so this is one label for now.
