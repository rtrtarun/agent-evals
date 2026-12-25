# M1.6 Pull-request comments (PL24)

**Status: built, and verified on GitHub (PL24.T1, pull request #4).** Code: [evalsuite/pr_comment.py](../../../evalsuite/pr_comment.py), with the call in [evalsuite/ci.py](../../../evalsuite/ci.py) (`_comment`), and inputs in [action.yml](../../../action.yml). Tests: [tests/test_pr_comment.py](../../../tests/test_pr_comment.py). Spec: [PL24](../../platform-spec.md#pl24-pull-request-comments-f1).

## Why

The action already wrote a job summary. A reviewer only sees it after opening the workflow run, which is two clicks from the pull request, so most reviewers never look. A comment puts the counts, label mismatches and regressions where the review happens.

Two things make the naive version bad:

- **A comment per push floods the pull request.** Ten pushes would leave ten stale tables. So there is one comment, found again and edited each time.
- **Case text is untrusted.** Recorded responses and case ids come from files in the pull request. Posted unescaped, they could add links, images, `@mentions` that notify people, or break the table.

## High-level design

```mermaid
sequenceDiagram
    participant CI as evalsuite.ci
    participant PC as pr_comment
    participant GH as GitHub REST API
    CI->>CI: evaluate, write reports and summary (unchanged)
    alt EVALS_COMMENT is true and the event is a pull request
        CI->>PC: pull_request(event file): number, is fork?
        alt fork
            CI->>CI: notice, skip
        else same repository
            CI->>PC: render(result, comparison, run link)
            PC->>GH: GET issue comments, page by page
            alt a comment holds the marker
                PC->>GH: PATCH that comment
            else none
                PC->>GH: POST a new comment
            end
            GH-->>CI: ok, or HTTP error, which becomes a warning
        end
    end
    CI-->>CI: exit code from the gates only
```

The comment is a side effect at the end of `ci.main`. It runs after the reports, summary and step outputs are written, and it cannot change the exit code.

## Low-level design

**Render** (`render(result, comparison=None, artifact_url=None)`):

1. The first line is the hidden marker `<!-- infra-agent-evals -->`. GitHub does not show HTML comments, so it is invisible.
2. A one-row table: PASS, BORDERLINE, FAIL and label-mismatch counts.
3. Each label mismatch: case, version, run, label and verdict.
4. With a comparison: regressions, improvements and acceptable variations, as case ids.
5. A link to the workflow run, and the artifact name `eval-reports`.
6. If the body is over 60,000 characters, it is cut at a line break with a note. GitHub refuses comments over 65,536.

**Escaping** (`escape`, PL24.R5), applied to every value from a case or report:

| Step | Stops |
|---|---|
| Backslash before `\ * _ [ ] ~ \| !` | Links, images, emphasis, strike-through and table breaks |
| `html.escape` | Raw HTML such as `<img onerror=...>` and `<details>` |
| Backtick to `ˋ` (U+02CB) | Code spans that would swallow the rest of a line |
| Zero-width space after `@` and `#` | `@team` notifications and `#123` cross-references |
| Whitespace collapsed | Newlines that start new Markdown blocks |

Verdicts and counts are produced by the tool and are not escaped.

**Upsert** (`upsert(body, repo, number, token, api, opener)`):

- `find` lists `GET /repos/{repo}/issues/{number}/comments?per_page=100&page=N` until a page has fewer than 100 comments, at most 50 pages. It returns the first comment whose body contains the marker.
- If one is found, `PATCH /repos/{repo}/issues/comments/{id}`; otherwise `POST` to the list URL. Pull-request comments are issue comments in GitHub's API.
- Every request sends `Authorization: Bearer`, `Accept: application/vnd.github+json` and `X-GitHub-Api-Version: 2022-11-28`, with a 30-second timeout.
- Any HTTP error, network error or bad JSON becomes `CommentError`.

**In `ci.py`** (`_comment`): the comment runs only when `EVALS_COMMENT=true`. Each skip prints a notice or a warning and returns:

| Condition | Result |
|---|---|
| `GITHUB_EVENT_NAME` is not `pull_request` or `pull_request_target` | Notice, skip |
| No `GITHUB_REPOSITORY` or `GITHUB_TOKEN` | Warning, skip |
| The event file cannot be read | Warning, skip |
| Head repository differs from base (a fork, PL24.R4) | Notice, skip, no request sent |
| `CommentError`, for example HTTP 403 without `pull-requests: write` (PL24.R3) | Warning naming the permission; exit code and outputs unchanged |

**Action** inputs: `comment` (default `"false"`) and `github-token` (default `github.token`). The token is passed to the step only when `comment` is true, so the default run never has it in its environment.

**Testability:** `ci.main(env, opener=None)` and `upsert(..., opener=...)` take the function that sends requests. Tests pass a fake GitHub API; production uses `urllib.request.urlopen`.

## Alternatives

| Option | Why not |
|---|---|
| A ready-made comment action as a second step | It adds a third-party dependency to every user's workflow, and the step would need the rendered body passed through files. The standard library does it in about 60 lines. |
| A new comment on every push | Floods the pull request; PL24.R2 forbids it |
| Find the comment by its author (the bot) | Other workflows using the same token post as the same bot. The marker is specific to this tool. |
| Fail the step when posting fails | A missing permission is a setup problem, not an evaluation result. PL24.R3 says warn and continue. |
| A pull-request review or check-run annotations | Reviews notify reviewers on each push. Annotations need file and line positions, which case results do not have. |
| Put the whole report in the comment | Too long to read in a pull request. The full reports are one click away. |

## Verification

| Test | Shows |
|---|---|
| `test_counts_marker_and_link` | Marker first, counts row, run link |
| `test_comparison_classes` | Regressions, improvements (`none`), acceptable variations; underscores escaped |
| `test_hostile_text_is_escaped` (PL24.R5) | HTML, code span, link, `@mention`, `#ref`, emphasis and newline all inert; one marker only |
| `test_cut_below_the_limit` | 2,000 mismatches give a body within 60,000 characters, with the note |
| `test_create_then_update_never_two` (PL24.R2) | First call creates, second edits; only one comment holds the marker; bearer token sent |
| `test_finds_marker_past_the_first_page` | Paging finds the comment at position 151 |
| `test_http_error_raises_comment_error` | HTTP errors become `CommentError` |
| `test_posts_once_and_updates` | Through `ci.main`: created, then updated; one comment with the run link |
| `test_403_warns_and_keeps_the_result` (PL24.R3, T2) | Exit code 0, a warning naming `pull-requests: write`, and step outputs identical to a run without commenting |
| `test_fork_skips` (PL24.R4) | No request is sent |
| `test_not_a_pull_request_skips`, `test_off_by_default` | No request is sent |

The full suite passed (106 tests, 2 skipped without DeepEval). Reports are unchanged: this stage does not touch evaluation.

**PL24.T1 on GitHub: passed.** On pull request #4, the first push (merge commit dd80bba) created the comment at 2026-12-25T07:27:53Z as `github-actions[bot]`. The second push (f9e6470) edited it at 07:38:44Z. The pull request had exactly one comment afterwards, so no second one was posted.

## Changes for users

- New action inputs `comment` and `github-token`. Turning it on needs `permissions: pull-requests: write` on the job.
- This repository's `evals` job has `pull-requests: write`, and only that job.
- Nothing changes when `comment` is left at its default.

## Differences from the plan, and limits

- **Markdown escaping goes further than the plan,** which named only `html.escape` and backticks. Links, emphasis, mentions and references are neutralised too, because case files come from the pull request's author.
- **A `github-token` input was added.** The plan read `GITHUB_TOKEN` only. The input lets a user pass a token with more reach, for example a GitHub App token, and keeps the token out of the environment when commenting is off.
- **`pull_request_target` is accepted.** It runs with a write token on forks too, but the fork check still skips them, so a fork never gets a comment.
- **Only the first 50 pages of comments are searched** (5,000 comments). A pull request with more would get a second comment.
- **Two jobs racing** on the same pull request can each find no comment and both post. The next push edits the first one found; the other stays. Workflow `concurrency` groups avoid this.
