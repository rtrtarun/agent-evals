"""M3.3 Drafts inbox and approval (PL21.R5, PL17.R3; screens S10 and S11).

    GET  /api/v1/drafts                    author: the inbox, newest first
    GET  /api/v1/drafts/{id}               author: one draft with its case
    PUT  /api/v1/drafts/{id}               author: fill in or confirm the fields to confirm
    POST /api/v1/drafts/{id}/approve       maintainer: open a pull request adding the case
    POST /api/v1/drafts/{id}/reject        author: with a reason
    POST /api/v1/drafts/{id}/sync          author: ask GitHub whether the pull request merged
    POST /api/v1/github/webhook            GitHub: a pull request closed (signed)

A draft moves draft -> proposed -> merged, or to rejected. Only a merged case reaches an
evaluation, from the cases repository: nothing here grades a draft (PL21.R5). Approval
needs an empty to_confirm list and a case the loader accepts. It opens a pull request
that adds {cases_path}/{case_id}.json on the branch draft/<draft_id>; a person still
reviews and merges it in GitHub. The service never merges.

GitHub reports the outcome by webhook, signed with the App's webhook secret, or an
author asks with sync. Every change writes one audit row in the same transaction.
"""
import hashlib
import hmac
import json

from evalsuite import api

from . import audit, github_app, scoped, vault
from .scoped import TenantContext

COLUMNS = ("draft_id, source, source_kind, trace_ref, status, redactions, to_confirm, job_id, "
           "created_by, created_at, updated_at, pr_url, pr_number, reason, decided_by, "
           "decided_at, body->>'case_id' AS case_id, body->'tags' AS tags")
CLOSED_REASON = "the pull request was closed without merging"
WEBHOOK_ACTOR = "github:webhook"
EDITABLE = {"request_type": "request_type", "expectations": "expectations",
            "inventory": "inventory"}


class Conflict(Exception):
    """The draft is not in a state that allows this; 409."""


class Unverified(Exception):
    """A webhook whose signature matches no tenant's secret; 401."""


def listing(conn, ctx, status=None, source=None, limit=200):
    where, params = ["tenant_id = %s"], [ctx.tenant_id]
    for column, value in (("status", status), ("source", source)):
        if value:
            where.append(f"{column} = %s")
            params.append(value)
    return scoped.rows(conn, ctx, f"SELECT {COLUMNS} FROM draft_cases WHERE "
                       f"{' AND '.join(where)} ORDER BY created_at DESC, draft_id LIMIT %s",
                       (*params, limit))


def get(conn, ctx, draft_id, lock=False):
    return scoped.row(conn, ctx, f"SELECT {COLUMNS}, body FROM draft_cases WHERE tenant_id = %s "
                      f"AND draft_id = %s{' FOR UPDATE' if lock else ''}",
                      (ctx.tenant_id, draft_id))


def _open(conn, ctx, draft_id, statuses):
    """The draft, locked, if its status is one of statuses; else LookupError or Conflict."""
    found = get(conn, ctx, draft_id, lock=True)
    if found is None:
        raise LookupError(f"no draft {draft_id}")
    if found["status"] not in statuses:
        raise Conflict(f"draft {draft_id} is {found['status']}")
    return found


def edit(conn, ctx, draft_id, change):
    """Fill in fields of the draft's case, and confirm others as they are. A field filled
    in, or confirmed, leaves to_confirm. change: request_type, expectations, inventory,
    labels ({run_id: label or None}), confirmed_disk_ids, confirm ([field])."""
    with scoped.tx(conn, ctx):
        found = _open(conn, ctx, draft_id, ("draft",))
        body, pending = dict(found["body"]), {c["field"] for c in found["to_confirm"]}
        unknown = sorted(set(change.get("confirm") or ()) - pending)
        if unknown:
            raise ValueError(f"not waiting to be confirmed: {', '.join(unknown)}")
        done = set(change.get("confirm") or ())
        for key, field in EDITABLE.items():
            if change.get(key) is not None:
                body[key] = change[key]
                done.add(field)
        if change.get("confirmed_disk_ids") is not None:
            body["confirmed_disk_ids"] = change["confirmed_disk_ids"]
        labels = change.get("labels") or {}
        runs = [dict(run) for run in body.get("runs", [])]
        missing = sorted(set(labels) - {run["run_id"] for run in runs})
        if missing:
            raise ValueError(f"no run {', '.join(missing)} in this draft")
        for run in runs:
            if run["run_id"] in labels:
                run.pop("expected_label", None)
                if labels[run["run_id"]] is not None:
                    run["expected_label"] = labels[run["run_id"]]
        body["runs"] = runs
        if runs and all(run.get("expected_label") for run in runs):
            done.add("expected_label")
        to_confirm = [c for c in found["to_confirm"] if c["field"] not in done]
        conn.execute("UPDATE draft_cases SET body = %s, to_confirm = %s, updated_at = now() "
                     "WHERE tenant_id = %s AND draft_id = %s",
                     (json.dumps(body), json.dumps(to_confirm), ctx.tenant_id, draft_id))
        audit.record(conn, ctx, "draft.edit", f"draft:{draft_id}", change)
    return get(conn, ctx, draft_id)


def case_text(body):
    return json.dumps(body, indent=2, ensure_ascii=False) + "\n"


def _pr_body(draft, ctx):
    lines = [f"Draft `{draft['draft_id']}` ({draft['source']}, from {draft['source_kind']}), "
             f"approved by `{ctx.actor}` in the evaluation service.", "",
             "Personal data was redacted before the draft was stored. What was replaced, by "
             "type and count:", ""]
    for count in (draft["redactions"] or {}).get("counts", []):
        lines.append(f"- {count['type']}: {count['count']} ({count['pass']} pass)")
    if not (draft["redactions"] or {}).get("counts"):
        lines.append("- nothing")
    lines += ["", "Merging adds the case; the next evaluation grades it. The service does not "
              "merge."]
    return "\n".join(lines) + "\n"


def approve(conn, ctx, settings, http, draft_id):
    """Open the pull request and mark the draft proposed. Raises Conflict when something
    is still to confirm or the case does not load, LookupError for no draft, and
    github_app.GithubError when GitHub refuses."""
    found = get(conn, ctx, draft_id)
    if found is None:
        raise LookupError(f"no draft {draft_id}")
    if found["status"] != "draft":
        raise Conflict(f"draft {draft_id} is {found['status']}")
    if found["to_confirm"]:
        raise Conflict("confirm these first: "
                       + ", ".join(c["field"] for c in found["to_confirm"]))
    try:
        api.parse_cases([found["body"]])
    except api.InputError as error:
        raise Conflict(f"the case does not load: {error}") from error
    github = vault.read(conn, ctx, settings, "github")
    if github is None:
        raise Conflict("set up the GitHub integration first (Settings)")
    url, number = github_app.open_case_pr(http, github, found, case_text(found["body"]),
                                          _pr_body(found, ctx))
    with scoped.tx(conn, ctx):
        _open(conn, ctx, draft_id, ("draft",))
        conn.execute("UPDATE draft_cases SET status = 'proposed', pr_url = %s, pr_number = %s, "
                     "decided_by = %s, decided_at = now(), updated_at = now() "
                     "WHERE tenant_id = %s AND draft_id = %s",
                     (url, number, ctx.actor, ctx.tenant_id, draft_id))
        audit.record(conn, ctx, "draft.approve", f"draft:{draft_id}", {"pr_url": url})
    return get(conn, ctx, draft_id)


def reject(conn, ctx, draft_id, reason):
    """A draft or a held draft is rejected, with the reason. A proposed one is not: close
    its pull request, and the webhook or sync records that."""
    with scoped.tx(conn, ctx):
        _open(conn, ctx, draft_id, ("draft", "redaction_pending"))
        conn.execute("UPDATE draft_cases SET status = 'rejected', reason = %s, decided_by = %s, "
                     "decided_at = now(), updated_at = now() WHERE tenant_id = %s AND "
                     "draft_id = %s", (reason, ctx.actor, ctx.tenant_id, draft_id))
        audit.record(conn, ctx, "draft.reject", f"draft:{draft_id}", {"reason": reason})
    return get(conn, ctx, draft_id)


def settle(conn, ctx, draft_id, number, state):
    """Record a proposed draft's pull request as merged or closed. Returns True if the
    draft changed; anything else (another pull request, an open one) is left alone."""
    if state not in ("merged", "closed"):
        return False
    with scoped.tx(conn, ctx):
        found = get(conn, ctx, draft_id, lock=True)
        if found is None or found["status"] != "proposed" or found["pr_number"] != number:
            return False
        if state == "merged":
            conn.execute("UPDATE draft_cases SET status = 'merged', updated_at = now() "
                         "WHERE tenant_id = %s AND draft_id = %s", (ctx.tenant_id, draft_id))
        else:
            conn.execute("UPDATE draft_cases SET status = 'rejected', reason = %s, "
                         "updated_at = now() WHERE tenant_id = %s AND draft_id = %s",
                         (CLOSED_REASON, ctx.tenant_id, draft_id))
        audit.record(conn, ctx, "draft.merge" if state == "merged" else "draft.close",
                     f"draft:{draft_id}", {"pr_number": number})
    return True


def sync(conn, ctx, settings, http, draft_id):
    """Ask GitHub about a proposed draft's pull request, for a service GitHub cannot reach."""
    found = get(conn, ctx, draft_id)
    if found is None:
        raise LookupError(f"no draft {draft_id}")
    if found["status"] != "proposed":
        raise Conflict(f"draft {draft_id} is {found['status']}")
    github = vault.read(conn, ctx, settings, "github")
    if github is None:
        raise Conflict("set up the GitHub integration first (Settings)")
    settle(conn, ctx, draft_id, found["pr_number"],
           github_app.pull_state(http, github, found["pr_number"]))
    return get(conn, ctx, draft_id)


def signature(secret, raw):
    return "sha256=" + hmac.new(secret.encode("utf-8"), raw, hashlib.sha256).hexdigest()


def webhook(conn, settings, event, sent_signature, raw):
    """Handle one GitHub webhook delivery. Returns 'applied' or 'ignored'; raises
    Unverified when the signature matches no tenant's webhook secret."""
    if event != "pull_request":
        return "ignored"
    try:
        payload = json.loads(raw)
    except ValueError as error:
        raise Unverified("the body is not JSON") from error
    pull = payload.get("pull_request") or {}
    ref = ((pull.get("head") or {}).get("ref") or "")
    installation = str((payload.get("installation") or {}).get("id") or "")
    if payload.get("action") != "closed" or not ref.startswith(github_app.DRAFT_BRANCH) \
            or not installation:
        return "ignored"
    with conn.transaction():
        tenants = [r["tenant_id"] for r in conn.execute(
            "SELECT tenant_id FROM evals_github_tenants(%s)", (installation,)).fetchall()]
    for tenant in tenants:
        ctx = TenantContext(tenant, "admin", WEBHOOK_ACTOR)
        try:
            github = vault.read(conn, ctx, settings, "github")
        except (vault.SecretsOff, vault.SecretUnreadable):
            continue
        secret = (github or {}).get("webhook_secret")
        if not secret or not hmac.compare_digest(signature(secret, raw), sent_signature or ""):
            continue
        if (payload.get("repository") or {}).get("full_name") != github["repository"]:
            return "ignored"
        draft_id = ref[len(github_app.DRAFT_BRANCH):]
        changed = settle(conn, ctx, draft_id, pull.get("number"),
                         "merged" if pull.get("merged") else "closed")
        return "applied" if changed else "ignored"
    raise Unverified("no tenant's webhook secret matches the signature")


def register(app, auth, conn):
    from fastapi import Depends, Query, Request, Response
    from starlette.concurrency import run_in_threadpool
    from starlette.exceptions import HTTPException

    from . import schemas
    from .auth.permissions import PUBLIC
    from .auth.permissions import openapi as action

    settings = app.state.settings

    def found(value, draft_id):
        if value is None:
            raise HTTPException(404, f"no draft {draft_id}")
        return value

    def run(work):
        try:
            return work()
        except LookupError as error:
            raise HTTPException(404, str(error)) from error
        except Conflict as error:
            raise HTTPException(409, str(error)) from error
        except ValueError as error:
            raise HTTPException(400, str(error)) from error
        except (vault.SecretsOff, vault.SecretUnreadable) as error:
            raise HTTPException(503, str(error)) from error
        except github_app.GithubError as error:
            raise HTTPException(502, str(error)) from error

    @app.get("/api/v1/drafts", response_model=list[schemas.DraftSummary],
             **action("drafts.read"))
    def drafts(status: schemas.DraftStatus = Query(None),
               source: schemas.DraftSource = Query(None),
               c=Depends(conn), ctx=Depends(auth.require("drafts.read"))):
        """S10: the drafts inbox, newest first (at most 200)."""
        return listing(c, ctx, status, source)

    @app.get("/api/v1/drafts/{draft_id}", response_model=schemas.Draft, **action("drafts.read"))
    def draft(draft_id: str, c=Depends(conn), ctx=Depends(auth.require("drafts.read"))):
        """S11: one draft and its case."""
        return found(get(c, ctx, draft_id), draft_id)

    @app.put("/api/v1/drafts/{draft_id}", response_model=schemas.Draft, **action("drafts.edit"))
    def edit_draft(draft_id: str, body: schemas.DraftEdit, c=Depends(conn),
                   ctx=Depends(auth.require("drafts.edit"))):
        """Fill in fields to confirm, or confirm them as they are."""
        change = {k: v for k, v in body.model_dump().items() if v is not None}
        return run(lambda: edit(c, ctx, draft_id, change))

    @app.post("/api/v1/drafts/{draft_id}/approve", response_model=schemas.Draft,
              **action("drafts.approve"))
    def approve_draft(draft_id: str, c=Depends(conn),
                      ctx=Depends(auth.require("drafts.approve"))):
        """Open a pull request that adds the case to the cases repository."""
        return run(lambda: approve(c, ctx, settings, app.state.http, draft_id))

    @app.post("/api/v1/drafts/{draft_id}/reject", response_model=schemas.Draft,
              **action("drafts.reject"))
    def reject_draft(draft_id: str, body: schemas.DraftReject, c=Depends(conn),
                     ctx=Depends(auth.require("drafts.reject"))):
        return run(lambda: reject(c, ctx, draft_id, body.reason))

    @app.post("/api/v1/drafts/{draft_id}/sync", response_model=schemas.Draft,
              **action("drafts.edit"))
    def sync_draft(draft_id: str, c=Depends(conn), ctx=Depends(auth.require("drafts.edit"))):
        """Ask GitHub whether the draft's pull request was merged or closed."""
        return run(lambda: sync(c, ctx, settings, app.state.http, draft_id))

    @app.post("/api/v1/github/webhook", status_code=204, **action(PUBLIC))
    async def github_webhook(request: Request, c=Depends(conn)):
        """GitHub App webhook: a draft's pull request was merged or closed. Checked with
        the App's webhook secret (X-Hub-Signature-256) before anything changes."""
        raw = await request.body()
        try:
            await run_in_threadpool(webhook, c, settings,
                                    request.headers.get("X-GitHub-Event", ""),
                                    request.headers.get("X-Hub-Signature-256", ""), raw)
        except Unverified as error:
            raise HTTPException(401, "signature does not match") from error
        return Response(status_code=204)
