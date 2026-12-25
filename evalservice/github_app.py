"""Draft pull requests for reviews, through the tenant's GitHub App (PL11.R3, M2.5).

A review that disagrees with a verdict, or asks for a case change, proposes a change to the
cases repository. This module turns that proposal into a draft pull request:

    1. a JWT for the App (RS256, 9 minutes), signed with the tenant's private key
    2. an installation token for the tenant's installation
    3. a branch review/<review_id> from the base branch
    4. one commit: the case file with the new expected_label, or a note file
    5. a draft pull request, which a person must review and merge

It never merges, and it never changes anything in the service: the verdict and the stored
report stay as they were. The App needs only Contents and Pull requests write access on
the one repository. Credentials come from vault.read and are never logged or returned.
"""
import base64
import json
import posixpath
import re
import time

API = "https://api.github.com"
HEADERS = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28",
           "User-Agent": "agent-evals-service"}
NOTES = "review-notes"
SAFE_NAME = re.compile(r"^[A-Za-z0-9_-][A-Za-z0-9_.-]{0,127}$")


class GithubError(Exception):
    """GitHub refused a step. The message names the step and the status, never a secret."""


def app_jwt(app_id, private_key, now=None):
    from joserfc import jwt
    from joserfc.jwk import RSAKey
    issued = int(now if now is not None else time.time()) - 60   # allow for clock drift
    claims = {"iat": issued, "exp": issued + 600, "iss": str(app_id)}
    return jwt.encode({"alg": "RS256"}, claims, RSAKey.import_key(private_key))


def open_draft(http, github, review, proposal):
    """Open the draft pull request for one review. github: the decrypted integration
    values. review: the stored review row. Returns the pull request's html_url."""
    repo, base = github["repository"], github["base_branch"]
    if not SAFE_NAME.match(review["case_id"]):   # it becomes part of a repository path
        raise GithubError(f"case id {review['case_id']!r} cannot name a file")

    def call(step, method, path, token, **kwargs):
        response = http.request(method, f"{API}{path}", headers={
            **HEADERS, "Authorization": f"Bearer {token}"}, **kwargs)
        if response.status_code >= 300:
            raise GithubError(f"{step}: GitHub answered {response.status_code}")
        return response.json() if response.content else {}

    signed = app_jwt(github["app_id"], github["private_key"])
    token = call("installation token", "POST",
                 f"/app/installations/{github['installation_id']}/access_tokens", signed)["token"]
    head = call("base branch", "GET", f"/repos/{repo}/git/ref/heads/{base}", token)
    branch = f"review/{review['review_id']}"
    call("branch", "POST", f"/repos/{repo}/git/refs", token,
         json={"ref": f"refs/heads/{branch}", "sha": head["object"]["sha"]})

    path, content, sha = _change(call, token, repo, branch, github["cases_path"], review,
                                 proposal)
    commit = {"message": f"Review {review['review_id']}: {review['decision']} on "
                         f"{review['case_id']}", "branch": branch,
              "content": base64.b64encode(content.encode("utf-8")).decode("ascii")}
    if sha:
        commit["sha"] = sha
    call("commit", "PUT", f"/repos/{repo}/contents/{path}", token, json=commit)

    pull = call("pull request", "POST", f"/repos/{repo}/pulls", token, json={
        "title": commit["message"], "head": branch, "base": base, "draft": True,
        "body": _body(review, proposal, path)})
    return pull["html_url"]


def _change(call, token, repo, branch, cases_path, review, proposal):
    """(path, new content, sha of the file replaced or None)."""
    if proposal.get("expected_label"):
        path = f"{cases_path}/{review['case_id']}.json"
        found = call("case file", "GET", f"/repos/{repo}/contents/{path}?ref={branch}", token)
        case = json.loads(base64.b64decode(found["content"]))
        runs = [r for r in case.get("runs", []) if r.get("run_id") == review["run_id"]
                and r.get("version") == review["version"]]
        if len(runs) == 1:
            runs[0]["expected_label"] = proposal["expected_label"]
            return path, json.dumps(case, indent=2, ensure_ascii=False) + "\n", found["sha"]
    path = f"{NOTES}/{review['case_id']}-{review['review_id']}.md"
    return path, _body(review, proposal, None), None


def _body(review, proposal, path):
    item = review["run_id"] or "(all runs)"
    lines = [f"Review `{review['review_id']}` of evaluation `{review['evaluation_id']}`.", "",
             f"- Case: `{review['case_id']}`, version `{review['version']}`, run `{item}`",
             f"- Decision: `{review['decision']}`",
             f"- Reviewer: `{review['reviewer']}`"]
    if proposal.get("expected_label"):
        lines.append(f"- Proposed expected_label: `{proposal['expected_label']}`")
    if path:
        lines.append(f"- Changed: `{path}`")
    lines += ["", "Reviewer's note:", "", "```text", review["note"].replace("```", "'''"),
              "```", "", "Opened as a draft by the evaluation service. The stored verdict is "
              "unchanged; merging this changes the cases, and the next evaluation shows the "
              "effect."]
    return "\n".join(lines) + "\n"


# -- M3.3 approved drafts: a pull request that adds one case file ------------------------------

DRAFT_BRANCH = "draft/"


def _session(http, github):
    """call(step, method, path, missing_ok=False, **kwargs) with an installation token. With
    missing_ok, a 404 gives None instead of an error."""
    def raw(step, method, path, token, missing_ok=False, **kwargs):
        response = http.request(method, f"{API}{path}", headers={
            **HEADERS, "Authorization": f"Bearer {token}"}, **kwargs)
        if missing_ok and response.status_code == 404:
            return None
        if response.status_code >= 300:
            raise GithubError(f"{step}: GitHub answered {response.status_code}")
        return response.json() if response.content else {}

    signed = app_jwt(github["app_id"], github["private_key"])
    token = raw("installation token", "POST",
                f"/app/installations/{github['installation_id']}/access_tokens", signed)["token"]
    return lambda step, method, path, **kwargs: raw(step, method, path, token, **kwargs)


def open_case_pr(http, github, draft, case_text, body):
    """Open a pull request that adds the approved draft as {cases_path}/{case_id}.json, on
    the branch draft/<draft_id>. Refuses to replace a case file that exists. Returns
    (html_url, number). It never merges."""
    repo, base = github["repository"], github["base_branch"]
    case_id = draft["case_id"]
    if not SAFE_NAME.match(case_id):
        raise GithubError(f"case id {case_id!r} cannot name a file")
    call = _session(http, github)
    path = f"{github['cases_path']}/{case_id}.json"
    if call("case file", "GET", f"/repos/{repo}/contents/{path}?ref={base}",
            missing_ok=True) is not None:
        raise GithubError(f"{path} already exists on {base}")
    head = call("base branch", "GET", f"/repos/{repo}/git/ref/heads/{base}")
    branch = f"{DRAFT_BRANCH}{draft['draft_id']}"
    call("branch", "POST", f"/repos/{repo}/git/refs",
         json={"ref": f"refs/heads/{branch}", "sha": head["object"]["sha"]})
    title = f"Add case {case_id} from draft {draft['draft_id']}"
    call("commit", "PUT", f"/repos/{repo}/contents/{path}", json={
        "message": title, "branch": branch,
        "content": base64.b64encode(case_text.encode("utf-8")).decode("ascii")})
    pull = call("pull request", "POST", f"/repos/{repo}/pulls", json={
        "title": title, "head": branch, "base": base, "body": body})
    return pull["html_url"], pull["number"]


def read_cases(http, github, limit=20):
    """M3.4: up to limit case files from {cases_path} on the base branch, as parsed JSON,
    in name order. An inventory_ref inside the repository is read and inlined, as the
    loader does with files. A file that is not JSON, or whose inventory cannot be read, is
    skipped. The caller removes holdout cases before any of them reach a model (PL12.R4)."""
    repo, base, folder = github["repository"], github["base_branch"], github["cases_path"]
    call = _session(http, github)
    files = {}

    def read(path):
        if path not in files:
            found = call("case file", "GET", f"/repos/{repo}/contents/{path}?ref={base}",
                         missing_ok=True)
            try:
                files[path] = json.loads(base64.b64decode(found["content"]))
            except (KeyError, TypeError, ValueError):
                files[path] = None
        return files[path]

    listing = call("cases folder", "GET", f"/repos/{repo}/contents/{folder}?ref={base}",
                   missing_ok=True) or []
    names = sorted(e["path"] for e in listing if isinstance(e, dict) and e.get("type") == "file"
                   and str(e.get("name", "")).endswith(".json")
                   and e.get("name") != "versions.json")   # the version map (PL16), not a case
    cases = []
    for path in names[:limit]:
        case = read(path)
        if not isinstance(case, dict):
            continue
        ref = case.get("inventory_ref")
        if isinstance(ref, str):
            target = posixpath.normpath(posixpath.join(folder, ref))
            inventory = None if target.startswith(("..", "/")) else read(target)
            if not isinstance(inventory, list):
                continue
            case = {k: v for k, v in case.items() if k != "inventory_ref"} | {
                "inventory": inventory}
        cases.append(case)
    return cases


def pull_state(http, github, number):
    """'merged', 'closed' or 'open' for one pull request of the cases repository."""
    pull = _session(http, github)("pull request", "GET",
                                  f"/repos/{github['repository']}/pulls/{int(number)}")
    if pull.get("merged"):
        return "merged"
    return "closed" if pull.get("state") == "closed" else "open"
