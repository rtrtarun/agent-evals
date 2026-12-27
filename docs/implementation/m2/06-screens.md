# M2 screens: S8, S9, S14, S15, S16 and the tenant switcher

**Status: built.** These screens use the routes from M2.1 to M2.5. They are tested against a fake API (Vitest) and against the real service in local mode (Playwright). Sign-in through a real identity provider is tried only against the mock provider in `tests/test_team.py`.

| | |
|---|---|
| Code | [web/src/App.tsx](../../../web/src/App.tsx) (layout, sign-in redirect, tenant switcher), [web/src/api/client.ts](../../../web/src/api/client.ts) (hooks, CSRF), [pages/](../../../web/src/pages/): `SignIn`, `ReviewQueue`, `Audit`, `Members`, `Settings`, `SettingsAdmin`; [components/ReviewPanel.tsx](../../../web/src/components/ReviewPanel.tsx) |
| Tests | [web/src/pages/team.test.tsx](../../../web/src/pages/team.test.tsx) (12 tests). [web/e2e/ui.spec.ts](../../../web/e2e/ui.spec.ts): new screens in the axe and layout scan, the S9 page, and the S8 review flow |
| Plan | [m2-team.md, PR 6](../../milestones/m2-team.md), and the screen table in [platform-spec.md section 9](../../platform-spec.md) |

## Why

M1's UI was read-only, and in one tenant. M2 adds people, roles and tenants, and the UI must show them:

- Sign in, and choose a tenant.
- Hide what a role cannot do.
- Send the CSRF token on every write.
- Give reviewers, maintainers and admins their screens.

The rule from M1 still holds: the UI shows what `/api/v1` returns and computes no verdict or count (PL23.R1).

## High-level design

```mermaid
flowchart TB
    L["Layout: GET /me"] -->|401| S9["/signin (S9)"]
    L -->|"signed in, no tenant"| TP["tenant picker (S9, step 2)"]
    L -->|"tenant chosen"| SH["top bar: evaluation, tenant switcher, account<br/>nav filtered by me.actions"]
    SH --> S8["/review (S8)"]
    SH --> S3["/runs/... (S3) + review panel"]
    SH --> S14["/audit (S14)"]
    SH --> S15["/members (S15)"]
    SH --> S16["/settings (S16)"]
    W["every write"] -->|"X-CSRF-Token from /me"| API[("/api/v1")]
```

- **`/me` drives the layout.** A 401 sends the browser to `/signin?return_to=<where it was>`. A person with no tenant chosen sees the tenant picker. Anyone else sees the screens that their role permits. If `/me` fails any other way, for example against an M1 service, the read screens work as before.
- **A hidden control is not a refusal.** The navigation and the write controls use `me.actions`, the permission table the server computes. The server still checks every call (PL2.T1).

## Low-level design

### Sign-in and session (`App.tsx`, `SignIn.tsx`, `client.ts`)

- **S9 sign-in.** One button, a link to `/api/v1/auth/login?return_to=…`. `return_to` is kept only if it is a path on this site; the server checks again (`safe_return_to`). The callback's error codes (`provider`, `request`, `state`, `claims`, `token`) are shown in plain words.
- **Tenant picker.** A signed-in person with no tenant chosen gets one button per tenant. Or they get a note to ask an admin to add them.
- **Tenant switcher.** A select in the top bar, shown for people in two or more tenants. A choice calls `PUT /me/tenant` and then **resets every cached query**, because each one belonged to the old tenant. API keys and local mode have one tenant, which is shown as text.
- **Sign out.** `POST /auth/logout`, then the token is forgotten and the cache reset.
- **CSRF.** An openapi-fetch middleware adds `X-CSRF-Token` to every request other than GET, HEAD and OPTIONS. `/me` gives the token. **A write made before `/me` has answered waits for it.** Without the wait, a fast click after a page load was refused with 403. The end-to-end test found this, and a unit test now covers it.

### S8 review queue and the S3 review panel (PL11)

- **The groups come from `GET /evaluations/{id}/review-queue`:** borderline, non-deterministic, judge flags. Each heading shows the API's count, and an empty group says so.
- **Each item:**
  - links to its run (S3), or for a trial group to the runs list filtered by case and version;
  - shows the number of reviewers, and "reviewers disagree" when their latest decisions differ (PL11.R5);
  - has a "Review" button that opens the current reviews and the form in place.
- **The form:** the decision (agree, disagree, the case needs a change) and a note.
  - A proposed `expected_label` appears only for a disagree on one run, as the API says.
  - The form says the verdict will not change.
  - After a save, it shows the draft's status: opened (with a link), not configured, or failed with the reason.
- **S3 run detail** gains a Review section, with the same panel. It says if the run is in the queue and why.
- **Safety.** Notes are recorded text, shown as text in a `<pre>`, never as HTML. A pull request link is shown only if it starts with `https://` (`SafeLink`); anything else is plain text.
- The form is shown only with `review.record` (author and above).

### S14 audit log (PL3)

- **Rows:** newest first, at most 200, with time, actor, action, target and a short hash.
- **Filters:** actor and action, kept in the URL.
- **"Verify chain"** calls `POST /audit/verify`. It shows "Chain intact: N rows checked", with a note where retention trimmed the start. Or it shows the first broken row and why.

### S15 members (PL2)

- **Add:** a member by email and role. The person must have signed in one time; the server's 404 explains this.
- **Change a role:** a select on each row, which posts the same email with the new role.
- **Remove:** two steps, "Remove" then "Confirm removal of …".
- You cannot remove yourself here. The server also keeps at least one admin.

### S16 settings (PL1, PL2)

Each section appears only with its action:

| Section | Action | Contents |
|---|---|---|
| Tenant | any | Name, id and your role. An export link (`tenant.export`) that downloads the `.tar.gz` with the session cookie |
| API keys | `keys.manage` | Create a key (name, role, expiry in days); the key is shown one time, in a box, with a note to copy it. List with status; revoke |
| Integrations | `integrations.manage` | Summaries only. Forms for the GitHub App (for review pull requests) and Langfuse. The secret fields are never filled back in. Remove |
| All tenants | `tenants.manage` (service admin) | Create a tenant with its first admin. Set the hourly limit. Delete: the button stays disabled until the tenant id is typed, and the server also needs `?confirm=` |

### Accessibility

- Every new screen is in the Playwright axe scan (WCAG 2.2 AA), plus the 1280 × 800 no-sideways-scroll check.
- The scan found the radio buttons below the 24 px target size (WCAG 2.2 SC 2.5.8). Radios and checkboxes are now 24 px.
- Row buttons such as "Review", "Remove" and "Revoke" carry an `aria-label` that names their row.

## Alternatives

| Option | Why not |
|---|---|
| Keep the CSRF token in `localStorage` | Readable by any script that ever runs on the page; module memory is enough, and `/me` restores it on reload |
| Read the role from the session cookie | The cookie is HttpOnly and opaque by design; `/me` is the one source |
| A separate page per review | The queue is worked through item by item; opening the form in place keeps the list in view. S3 has the same panel for a closer look |
| A confirm dialog for deletes | `window.confirm` is easy to click through. To type the tenant id, as the API needs, is harder to do by mistake |

## Verification

| Test | Shows |
|---|---|
| `team.test.tsx` S9 (3) | A 401 goes to `/signin` with the path kept. The error text appears, and `//evil.test` becomes `/`. The tenant picker sends `PUT /me/tenant` |
| `team.test.tsx` top bar (2) | The switcher shows the current tenant. An author sees no Audit, Members or Settings; an admin sees all three |
| `team.test.tsx` S8 (3) | Groups and counts come from the API, and runs link to S3. A disagreement with a label posts the exact body with the CSRF token and links the draft. A viewer gets no form, a note is shown as text, and a `javascript:` URL is not a link |
| `team.test.tsx` S14 (1) | Rows, and a broken chain shown as an alert |
| `team.test.tsx` CSRF (1) | A click made before `/me` answers still sends the token. With the wait removed, this test fails |
| `team.test.tsx` S15, S16 (2) | Adding a member posts email and role. A new key is shown one time; Settings shows only the permitted sections |
| `e2e/ui.spec.ts` | S8, S14, S15, S16 and S9 pass axe and fit 1280 × 800. **Exit criterion 4:** S8 shows the report's 10 items (7 and 3). A disagreement recorded through the UI leaves the summary unchanged. The audit log has the `review.record` row, and the chain checks |

Totals: 33 Vitest tests and 22 Playwright tests. All pass, as do typecheck and lint.

## Limits

- **The review queue is per evaluation.** There was no inbox across evaluations; backlog B10 added one ([10-last-seen-inbox.md](../backlog/10-last-seen-inbox.md)).
- **Members showed no "last seen".** The spec's S15 lists it. Backlog B10 added `memberships.last_seen_at` and the column ([10-last-seen-inbox.md](../backlog/10-last-seen-inbox.md)).
- **No alert channels in S16.** Alerts came in M4.4 (PL18) with their own screen, S13 ([04-alerts.md](../m4/04-alerts.md)), not in S16.
- **On Windows, run Vitest from a path with an upper-case drive letter** (`C:\…`). From `c:\…`, Vite loads vitest twice and every suite fails with "failed to find the current suite". CI on Linux is not affected.
