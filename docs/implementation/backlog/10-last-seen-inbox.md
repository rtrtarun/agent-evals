# B10 Members "last seen" and a review inbox (S15, PL11)

**Status: built.** Two gaps the M2 screens note left:

- S15 lists when each member was last seen in the tenant.
- A new screen, the review inbox, gathers the review queues of every dataset's newest evaluation into one list.

| | |
|---|---|
| Last seen | Migration [0030_last_seen.sql](../../../evalservice/migrations/0030_last_seen.sql) (`memberships.last_seen_at`, `evals_member_seen`); `seen` and its calls in [sessions.py](../../../evalservice/auth/sessions.py); the column in `/members` ([accounts.py](../../../evalservice/accounts.py), `Member` in [schemas.py](../../../evalservice/schemas.py)); the column on S15 ([Members.tsx](../../../web/src/pages/Members.tsx)) |
| Inbox | `inbox` and `GET /api/v1/review-inbox` in [reviews.py](../../../evalservice/reviews.py); `InboxItem` and `ReviewInbox` in schemas.py; `useReviewInbox` and the screen [ReviewInbox.tsx](../../../web/src/pages/ReviewInbox.tsx), "Review inbox" in the navigation |
| Tests | 2 in [test_team.py](../../../tests/test_team.py) with Postgres, and the inbox in its PL1.T1 list; 2 new web tests and 2 new checks in an existing one, in [team.test.tsx](../../../web/src/pages/team.test.tsx) |

## 1. Last seen

- **Where it is kept.** Sessions already record `last_seen`, but an expired session is deleted, and with it the date. `memberships.last_seen_at` keeps it per tenant. It survives sign-out and expiry.
- **When it is written.** In the same places the session is touched:
  - on each request, at most once a minute (`TOUCH_AFTER`);
  - at sign-in, when the person has one tenant;
  - on a tenant switch.
  
  It is the request time, to the minute.
- **How it is written.** Through `evals_member_seen(user, tenant, at)`, a `SECURITY DEFINER` function that sets that one column, and only forward in time.
  - The app role's grants on `memberships` stay as they were: `UPDATE` on `role` only.
  - A row policy that let a person update their own row would also have let them change their own role, so this route was chosen.
- **API keys** do not count: they are not members.
- **Not recorded** shows for members with no request since this was deployed.

## 2. The review inbox

`GET /api/v1/review-inbox?status=open|all` (`read`):

- **Which evaluations.** The newest evaluation of each dataset, newest first. Older evaluations of a dataset are left out, because their items come back in the newer one.
- **Which items.** Those of each evaluation's queue, as `GET /evaluations/{id}/review-queue` builds it, so the inbox computes nothing the queue does not. Each item carries the evaluation, the dataset, its reviewer count, whether reviewers disagree, and whether the caller has reviewed it.
- **Open** (the default) keeps an item when both hold:
  - the caller has not reviewed it;
  - it has fewer than two reviewers (PL11.R5 asks for two), or its reviewers' latest decisions differ.
  
  An item two people agree on drops out for everyone. A disagreement stays open for anyone who has not yet given a view.
- **The caller** is the audit actor: a person, an API key, or `local`.
- **Size.** At most 500 items are returned, with `total` and `truncated`.

The screen lists the items with a link to the run (or to the trial group's runs) and to that evaluation's queue, where the review form is. It shows what the API returns and decides nothing.

## 3. Alternatives

- **Last seen from `sessions.last_seen`.** It is lost when the session expires, which is when it matters most.
- **A per-user `last_seen`.** S15 is per tenant: someone active in one tenant may not have opened this one for months.
- **Reviewing from the inbox.** The form stays on S8, which shows the item's reviews and draft pull requests in context. The inbox links there.
- **Every evaluation in the inbox.** Re-running the same dataset would list each item once per run.

## 4. Verification

| Test | Shows |
|---|---|
| `test_b10_members_show_when_they_were_last_seen` (Postgres) | A tenant switch records it; a request within the minute does not write; a request after a stale touch does; an older time never replaces a newer one; `evals_app` can still update only `role` on `memberships` |
| `test_b10_the_inbox_gathers_open_items_of_each_datasets_newest_evaluation` (Postgres) | In a fresh tenant with three evaluations of two datasets: only the two newest are read, newest first, with every queue item; after one review the reviewer no longer sees the item and the other still does; two agreeing reviewers close an item for a third person, and a disagreement keeps it open; `all` lists everything with `reviewed_by_me`; an unknown status is 400 |
| PL1.T1 | The inbox of one tenant shows nothing of another |
| Web | The inbox lists the API's items with run and queue links, asks for `open` then `all`, and says when nothing waits; S15 shows the time, or "not recorded" |
