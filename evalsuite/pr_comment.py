"""Pull-request comment with the results (PL24). Standard library only.

    body = render(result, comparison, artifact_url)
    action, comment_id = upsert(body, "owner/repo", 12, token)   # "created" or "updated"

One comment per pull request, found again by a hidden marker and edited on each push
(PL24.R2). Recorded responses are untrusted, so any case text is escaped (PL24.R5).
"""
import html
import json
import urllib.error
import urllib.request

MARKER = "<!-- infra-agent-evals -->"
LIMIT = 60_000  # characters; GitHub refuses comments over 65,536
API_VERSION = "2022-11-28"


class CommentError(Exception):
    """The comment could not be read or written. Callers warn and carry on."""


_MARKDOWN = str.maketrans({c: "\\" + c for c in "\\*_[]~|!"})


def escape(text):
    """Make untrusted text inert in Markdown: no HTML, links, emphasis, code spans or
    table breaks, no @mentions or #references that notify people, and one line only."""
    text = html.escape(str(text).translate(_MARKDOWN), quote=False).replace("`", "\u02cb")
    return " ".join(text.replace("@", "@\u200b").replace("#", "#\u200b").split())


def _ids(entries):
    return ", ".join(escape(e["case_id"]) for e in entries) or "none"


def render(result, comparison=None, artifact_url=None, title="Agent evals"):
    """The comment body: counts, label mismatches, comparison classes and a link."""
    verdicts = result["summary"]["verdicts"]
    lines = [MARKER, f"## {escape(title)}", "",
             "| PASS | BORDERLINE | FAIL | Label mismatches |", "|---|---|---|---|",
             f"| {verdicts['PASS']} | {verdicts['BORDERLINE']} | {verdicts['FAIL']} "
             f"| {len(result['label_mismatches'])} |"]
    if result["label_mismatches"]:
        lines += ["", "**Label mismatches:**", ""]
        lines += [f"- {escape(m['case_id'])} {escape(m['version'])} {escape(m['run_id'])}: "
                  f"label {escape(m['label'])}, verdict {m['verdict']}"
                  for m in result["label_mismatches"]]
    if comparison:
        lines += ["", f"**{escape(comparison['base'])} to {escape(comparison['new'])}:**", "",
                  f"- Regressions: {_ids(comparison['regressions'])}",
                  f"- Improvements: {_ids(comparison['improvements'])}",
                  f"- Acceptable variations: {_ids(comparison['acceptable_variations'])}"]
    if artifact_url:
        lines += ["", f"Full reports: [workflow run]({artifact_url}), artifact `eval-reports`."]
    body = "\n".join(lines) + "\n"
    if len(body) > LIMIT:
        body = body[:LIMIT - 80].rsplit("\n", 1)[0] + "\n\n(Cut to fit; see the full reports.)\n"
    return body


def _call(method, url, token, payload=None, opener=urllib.request.urlopen):
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(url, data=data, method=method, headers={
        "Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": API_VERSION, "User-Agent": "infra-agent-evals",
        "Content-Type": "application/json"})
    try:
        with opener(request, timeout=30) as response:
            return json.loads(response.read() or b"null")
    except urllib.error.HTTPError as error:
        raise CommentError(f"GitHub API {method} {url}: HTTP {error.code}") from error
    except (urllib.error.URLError, OSError, ValueError) as error:
        raise CommentError(f"GitHub API {method} {url}: {error}") from error


def find(repo, number, token, api="https://api.github.com", opener=urllib.request.urlopen):
    """The id of our earlier comment on this pull request, or None."""
    for page in range(1, 51):  # up to 5,000 comments
        url = f"{api}/repos/{repo}/issues/{number}/comments?per_page=100&page={page}"
        comments = _call("GET", url, token, opener=opener) or []
        for comment in comments:
            if MARKER in (comment.get("body") or ""):
                return comment["id"]
        if len(comments) < 100:
            return None
    return None


def upsert(body, repo, number, token, api="https://api.github.com",
           opener=urllib.request.urlopen):
    """Edit our comment if it exists, else create it. Returns (action, comment id)."""
    existing = find(repo, number, token, api, opener)
    if existing:
        _call("PATCH", f"{api}/repos/{repo}/issues/comments/{existing}", token, {"body": body},
              opener)
        return "updated", existing
    made = _call("POST", f"{api}/repos/{repo}/issues/{number}/comments", token, {"body": body},
                 opener)
    return "created", made["id"]


def pull_request(event_path):
    """(number, is_fork) from the GitHub event file of a pull_request event."""
    with open(event_path, encoding="utf-8") as handle:
        event = json.load(handle)
    pr = event["pull_request"]
    head = (pr.get("head") or {}).get("repo") or {}
    base = (pr.get("base") or {}).get("repo") or {}
    return pr["number"], head.get("full_name") != base.get("full_name")
