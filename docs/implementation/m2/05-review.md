# M2.5 Human review and draft pull requests (PL11)

**Status: built.** The S8 queue screen and the S3 review panel come with the UI stage. A mirror to a Langfuse annotation queue (PL11.R6, lower priority) is not built here. It came in [backlog B8.2](../backlog/08-integrations.md#b82-review-queue-to-a-langfuse-annotation-queue-pl11r6).

| | |
|---|---|
| Code | [reviews.py](../../../evalservice/reviews.py), [github_app.py](../../../evalservice/github_app.py), new models in [schemas.py](../../../evalservice/schemas.py) |
| Migration | [0007_reviews.sql](../../../evalservice/migrations/0007_reviews.sql) |
| Tests | [tests/test_team.py](../../../tests/test_team.py) `Reviews` (9 tests), plus PL1.T1 and PL3.T1 extended to the new routes |
| Plan | [m2-team.md M2.5](../../milestones/m2-team.md#m25-human-review-pl11) |

## Why

Each evaluation already puts the runs that need a person's eye into a queue. These are borderline verdicts, trial groups that both pass and fail, and passes that the judge flags. Until now that queue was a table at the end of `report.md`, and nothing recorded what a person thought of it.

M2.5 lets people work through the queue in the service. The hard rule is PL11.R3: a review never changes a verdict. A person who thinks the grade is wrong proposes a change to the **cases**, as a draft pull request. The next evaluation shows the effect, and the history stays in git.

## High-level design

```mermaid
flowchart LR
    R["reviewer<br/>(author or above)"] -->|"GET /evaluations/{id}/review-queue"| Q["reviews.queue:<br/>report.human_review_queue<br/>+ stored reviews"]
    R -->|"POST /reviews"| W["reviews.record"]
    W -->|"one transaction"| DB[("reviews<br/>draft_changes<br/>audit_events")]
    W -->|"after commit, if disagree<br/>or needs_case_change"| G["github_app.open_draft"]
    V["vault.read('github')"] --> G
    G -->|"App JWT, installation token,<br/>branch, commit, draft PR"| GH["GitHub<br/>cases repository"]
    G -->|"status, pr_url, error"| DB
    E[("evaluations<br/>run_results")] -. "read only" .-> Q
```

- **The queue comes from the report.** `evalsuite` decides what goes into it, as before. The service groups it and adds the reviews; it computes no item of its own.
- **A review sits beside the results, never in them.** `reviews` and `draft_changes` reference an evaluation. The service still has no `UPDATE` or `DELETE` on any result table (PL2.T3 checks this).
- **GitHub is called after the review is committed.** A slow or failed GitHub call can never lose a review. The draft change records what happened.

## Low-level design

### Migration `0007_reviews.sql`

| Table | Columns | Notes |
|---|---|---|
| `reviews` | `tenant_id`, `review_id`, `evaluation_id`, `case_id`, `version`, `run_id` (`''` for a trial group), `reviewer`, `decision`, `note`, `proposed_label`, `created_at` | Insert-only for the service. Foreign key to `evaluations` |
| `draft_changes` | `tenant_id`, `draft_id`, `review_id`, `evaluation_id`, `case_id`, `proposal` (jsonb), `status`, `pr_url`, `error`, `created_at`, `updated_at` | The service can update only `status`, `pr_url`, `error` and `updated_at` (column grants) |

Both tables have these protections:

- row-level security;
- the `platform` policy for tenant export and delete;
- a D6 `retention` policy that follows their evaluation. They go when the evaluation is more than a year old.

`tenants.DELETE_ORDER`, `tenants.EXPORT` and `retention.TABLES` list them before the result tables, because they reference evaluations. The catalogue test from M2.2 fails if they are absent.

`run_id` is `''`, not NULL, for a trial group. That keeps it in the index and matches how `check_results` stores group checks. The API shows it as `null`, as the report does.

### Routes (`reviews.py`)

| Route | Least role | Does |
|---|---|---|
| `GET /evaluations/{id}/review-queue` | viewer | The report's queue in three groups (`borderline`, `non_deterministic`, `judge_flags`), with counts. Each item carries its reviews (oldest first), the number of reviewers, and `disagreement` |
| `GET /review-inbox?status=open\|all` | viewer | Added in backlog B10: the queues of each dataset's newest evaluation in one list. Open means not reviewed by you, with fewer than two reviewers or a disagreement ([10-last-seen-inbox.md](../backlog/10-last-seen-inbox.md)) |
| `POST /reviews` | author | Stores a review and one `review.record` audit row, in one transaction. 201 with the review and its draft change, if any |
| `GET /reviews/{review_id}` | viewer | One review with its draft change's status |

**The request** is `evaluation_id`, `case_id`, `version`, `run_id` (null for a trial group), `decision` (`agree`, `disagree` or `needs_case_change`), `note` (1 to 5,000 characters) and `proposed_label`. Unknown fields are refused. `proposed_label` is permitted only on a `disagree` of one run, so it always names one `expected_label` to change.

**What can be reviewed:** any run of the evaluation, or any trial group. The item need not be in the queue, because the S3 run screen gets the same review panel (PL11.R4). An item that does not exist, or belongs to another tenant, is a 404, with no audit row.

**Kind of each queue item:**

| `review_reason` in the report | Group |
|---|---|
| `NON_DETERMINISTIC_TRIALS` | `non_deterministic` |
| `JUDGE_FLAGS_PASS` | `judge_flags` |
| anything else: the names of the failed checks of a borderline run | `borderline` |

**Two reviewers (PL11.R5).** Anyone with the role can review an item, and again later. The queue counts distinct reviewers and compares each reviewer's latest decision: `disagreement` is true when they differ. Nothing is enforced; the screen shows items with fewer than two reviewers, or a disagreement, as still open.

### Draft changes and the GitHub App (`github_app.py`)

`disagree` and `needs_case_change` store a draft change in the same transaction as the review:

| Status | Meaning |
|---|---|
| `not_configured` | The tenant has no GitHub integration. The proposal is kept and can be acted on by hand |
| `pending` | Set up; the service opens the pull request now. Only seen if the service stops mid-call |
| `opened` | `pr_url` is the draft pull request |
| `failed` | `error` names the step and GitHub's status, for example `pull request: GitHub answered 422`. It never holds a secret |

**Opening the pull request:**

1. Read the tenant's GitHub App credentials with `vault.read` (M2.2). They are decrypted only here.
2. Sign a JWT for the App with RS256, valid for 10 minutes. Issue it 60 seconds in the past, for clock drift. This is GitHub's own limit.
3. Exchange it for an installation token: `POST /app/installations/{id}/access_tokens`.
4. Branch `review/<review_id>` from the head of the base branch.
5. Commit one file on that branch:
   - **`disagree` with a `proposed_label`:** the case file `<cases_path>/<case_id>.json`, with that run's `expected_label` changed. It is rewritten with 2-space indentation, like the sample cases.
   - **Otherwise**, or if the run cannot be found in the file: a note file `review-notes/<case_id>-<review_id>.md`.
6. Open a **draft** pull request against the base branch. Its body names the evaluation, case, version, run, decision, reviewer and proposed label. The reviewer's note goes in a fenced text block.

The service never merges. A person reviews the draft like any other change to the cases.

**What the GitHub App needs:** Contents (read and write) and Pull requests (read and write), on the cases repository only. It is set up per tenant with `PUT /integrations/github` (M2.2).

**Safety:**

- A `case_id` that cannot be a file name is refused before any call. Examples are `/`, `..`, a dot at the start, or more than 128 characters. Because of this, a stored case id cannot write in another part of the repository.
- The reviewer's note is untrusted text. It goes into a fenced block, with any fence inside it broken, so it cannot close the block.
- Errors are reduced to the step and the status code, or the exception's type for network errors. Response bodies and credentials are never stored.

## Alternatives

| Option | Why not |
|---|---|
| Let a review change the verdict or `expected_label` in the database | PL11.R3 and the core rule: verdicts come only from checks, and stored results are insert-only |
| Open the pull request inside the review's transaction | A slow GitHub holds a database transaction, and a GitHub failure loses the review |
| A background job for pull requests | No job runner until M4. The call is short, and its outcome is stored either way |
| A personal access token instead of a GitHub App | Tied to one person, broader access, and long-lived. App tokens last an hour and cover one installation |
| Edit the case file as text, not as JSON | Fragile. The parser and writer keep the sample files' layout, and change only the one field |
| A foreign key from `reviews` to `run_results` | A trial group has no run row. The item check in `reviews.record` covers both kinds |

## Verification

| Test | Shows |
|---|---|
| `test_pl11_t1_the_sample_evaluation_has_10_items_in_three_groups` | **PL11.T1.** The sample cases give 10 items: 7 borderline, 3 non-deterministic, 0 judge flags. The items equal the report's `human_review_queue`. Group items have `run_id` null. A viewer can read the queue; an unknown evaluation is 404 |
| `test_pl11_t2_disagree_opens_one_draft_pull_request_and_changes_no_result` | **PL11.T2.** The stored report, its hash and every `run_results` row are byte-identical before and after. GitHub (a fake) gets one draft pull request from `review/<id>` to `main`. The commit replaces `cases/savings.json` with only `no-next-step`'s label changed. `GET /reviews/{id}` returns the same review |
| `test_needs_case_change_on_a_trial_group_proposes_a_note_file` | A trial-group review commits `review-notes/underused_flaky-<id>.md`, a new file |
| `test_pl11_t3_one_audit_row_per_review` | **PL11.T3.** Three reviews, three `review.record` rows, each with the reviewer as actor and `review:<id>` as target |
| `test_pl11_r5_two_reviewers_and_their_disagreement_show_in_the_queue` | Two reviewers who differ show `reviewers: 2, disagreement: true`. When one changes their mind, the latest decisions agree again |
| `test_a_failing_github_keeps_the_review_and_says_why` | GitHub refuses the pull request: still 201, the draft is `failed` with `pull request: GitHub answered 422`, and the private key is not in the reply |
| `test_without_a_github_app_the_draft_is_kept_as_not_configured` | A tenant with no integration gets `not_configured`, and GitHub is not called |
| `test_reviews_are_checked_before_they_are_stored` | A viewer gets 403. An unknown run, a group of a case without trials, or an unknown evaluation gives 404. A label on an `agree`, a label on a group, an unknown field and an empty note each give 400. None adds an audit row |
| `test_the_service_cannot_change_or_delete_a_review` | `evals_app` has only SELECT and INSERT on both tables, plus UPDATE on the four status columns of `draft_changes` |
| PL1.T1 (extended) | Another tenant's review id and evaluation give 404 on the new routes, and a review of their run is a 404 |
| PL3.T1 (extended) | `POST /reviews` adds exactly one row |

The fake GitHub checks the App JWT's signature with the App's key, and the installation token on every later call.

Totals: 213 tests. Without the optional packages and a database, 79 skip: 70 of them are service tests, and 65 of those need Postgres.

## Changes for users

- **Reviewers (author and above):** record agree, disagree or needs case change on any queue item or run.
- **Tenant admins:** set up the GitHub App to turn disagreements into draft pull requests.
- **Everyone with access:** see who reviewed what, and where reviewers differ.

## Differences from the plan, and limits

- **No Langfuse annotation queue (PL11.R6, lower priority).** The service does not call Langfuse yet (see M2.2). It fits as a second consumer of the same review rows. Built in [backlog B8.2](../backlog/08-integrations.md#b82-review-queue-to-a-langfuse-annotation-queue-pl11r6) as a job that reads the report's queue.
- **A `failed` draft is not retried.** The review and the proposal are kept, so a retry route or job can be added; M4's job runner is the natural place.
- **One file per pull request.** A reviewer who wants several cases changed records several reviews.
- **GitHub.com only.** The API host is fixed. GitHub Enterprise Server needs the host in the integration settings.
- **Reviews cannot be edited or withdrawn.** A later review by the same person supersedes the earlier one in the queue; both stay, as in the audit log.
