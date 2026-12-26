"""Human review: the queue, reviews, and the draft changes they propose (PL11, M2.5).

    GET  /api/v1/evaluations/{id}/review-queue   viewer: the report's queue, grouped, with reviews
    POST /api/v1/reviews                         author: agree, disagree or needs_case_change
    GET  /api/v1/reviews/{review_id}             viewer: one review and its draft pull request
    GET  /api/v1/review-inbox?status=open        viewer: open items across evaluations (B10)

The queue is the one evalsuite wrote into the report (human_review_queue); the service
computes no item of its own. A review is stored beside the results and never changes them:
reviews and draft_changes reference an evaluation, and the service has no UPDATE on any
result table (PL2.R4). Each review writes one audit row, in the same transaction (PL11.T3).

disagree and needs_case_change also store a draft change. If the tenant has set up its
GitHub App (vault.py), github_app.py opens a draft pull request after the review commits,
so a slow or failing GitHub never loses a review; the draft's status says what happened.
Several people may review one item (PL11.R5): the queue shows how many did, and whether
their latest decisions differ.

The inbox (backlog B10) gathers the queues of each dataset's newest evaluation, so a
reviewer need not open every evaluation. An item is open for the caller when they have not
reviewed it, and it has fewer than WANTED reviewers or their latest decisions differ. Older
evaluations of a dataset are left out: their items come back in the newer one.
"""
import json
import secrets
from typing import Literal

from . import audit, github_app, scoped, vault

KINDS = {"borderline": "Borderline verdicts", "non_deterministic": "Non-deterministic trials",
         "judge_flags": "Judge flags on a pass"}
DRAFTS = ("disagree", "needs_case_change")
WANTED = 2   # reviewers per item (PL11.R5)
INBOX_LIMIT = 500


def kind(reason):
    if reason == "NON_DETERMINISTIC_TRIALS":
        return "non_deterministic"
    return "judge_flags" if reason == "JUDGE_FLAGS_PASS" else "borderline"


def _key(case_id, version, run_id):
    return case_id, version, run_id or ""


def queue(conn, ctx, eid):
    """The evaluation's review queue grouped by kind, each item with its reviews. None if
    there is no such evaluation in ctx's tenant."""
    with scoped.tx(conn, ctx):
        found = conn.execute("SELECT report->'human_review_queue' AS queue FROM evaluations "
                             "WHERE tenant_id = %s AND evaluation_id = %s",
                             (ctx.tenant_id, eid)).fetchone()
        if found is None:
            return None
        reviews = _reviews(conn, ctx.tenant_id, "r.evaluation_id = %s", (eid,))
    by_item = {}
    for review in reviews:
        by_item.setdefault(_key(review["case_id"], review["version"], review["run_id"]),
                           []).append(review)
    groups = {k: [] for k in KINDS}
    for entry in found["queue"] or []:
        mine = by_item.get(_key(entry["case_id"], entry["version"], entry["run_id"]), [])
        latest = {}
        for review in mine:   # oldest first, so the last one per reviewer wins
            latest[review["reviewer"]] = review["decision"]
        groups[kind(entry["review_reason"])].append({
            **entry, "kind": kind(entry["review_reason"]), "reviews": mine,
            "reviewers": len(latest), "disagreement": len(set(latest.values())) > 1})
    return {"evaluation_id": eid, "total": sum(len(items) for items in groups.values()),
            "counts": {k: len(items) for k, items in groups.items()},
            "groups": [{"kind": k, "title": title, "items": groups[k]}
                       for k, title in KINDS.items()]}


def inbox(conn, ctx, open_only=True):
    """Review items of each dataset's newest evaluation, newest evaluation first, for the
    caller (ctx.actor). open_only keeps those still waiting for them."""
    with scoped.tx(conn, ctx):
        newest = conn.execute(
            "SELECT DISTINCT ON (dataset_id) evaluation_id, dataset_id, ingested_at "
            "FROM evaluations WHERE tenant_id = %s "
            "ORDER BY dataset_id, ingested_at DESC, evaluation_id", (ctx.tenant_id,)).fetchall()
    newest.sort(key=lambda e: (e["ingested_at"], e["evaluation_id"]), reverse=True)
    items = []
    for evaluation in newest:
        for group in queue(conn, ctx, evaluation["evaluation_id"])["groups"]:
            for item in group["items"]:
                mine = any(r["reviewer"] == ctx.actor for r in item["reviews"])
                waiting = item["reviewers"] < WANTED or item["disagreement"]
                if open_only and (mine or not waiting):
                    continue
                items.append({**{k: evaluation[k] for k in ("evaluation_id", "dataset_id",
                                                            "ingested_at")},
                              **{k: item[k] for k in ("case_id", "version", "run_id",
                                                      "verdict", "review_reason", "kind",
                                                      "reviewers", "disagreement")},
                              "reviewed_by_me": mine})
    return {"total": len(items), "evaluations": len(newest), "wanted": WANTED,
            "truncated": len(items) > INBOX_LIMIT, "items": items[:INBOX_LIMIT]}


def _reviews(conn, tenant, where, params):
    rows = conn.execute(
        "SELECT r.review_id, r.evaluation_id, r.case_id, r.version, r.run_id, r.reviewer, "
        "r.decision, r.note, r.proposed_label, r.created_at, d.draft_id, d.status, d.pr_url, "
        "d.error FROM reviews r LEFT JOIN draft_changes d USING (tenant_id, review_id) "
        f"WHERE r.tenant_id = %s AND {where} ORDER BY r.created_at, r.review_id",
        (tenant, *params)).fetchall()
    return [_shape(r) for r in rows]


def _shape(row):
    draft = {k: row.pop(k) for k in ("draft_id", "status", "pr_url", "error")}
    row["run_id"] = row["run_id"] or None
    return {**row, "draft": draft if draft["draft_id"] else None}


def get(conn, ctx, review_id):
    with scoped.tx(conn, ctx):
        found = _reviews(conn, ctx.tenant_id, "r.review_id = %s", (review_id,))
    return found[0] if found else None


def record(conn, ctx, settings, http, request):
    """Store one review, its audit row and, for disagree or needs_case_change, its draft
    change; then open the draft pull request. request: evaluation_id, case_id, version,
    run_id (None for a whole trial group), decision, note, proposed_label.
    Raises LookupError if the item is not in ctx's tenant."""
    run_id = request.get("run_id") or ""
    review_id = f"rv_{secrets.token_hex(8)}"
    with scoped.tx(conn, ctx):
        _item_exists(conn, ctx.tenant_id, request["evaluation_id"], request["case_id"],
                     request["version"], run_id)
        review = conn.execute(
            "INSERT INTO reviews (tenant_id, review_id, evaluation_id, case_id, version, run_id, "
            "reviewer, decision, note, proposed_label) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, "
            "%s, %s) RETURNING review_id, evaluation_id, case_id, version, run_id, reviewer, "
            "decision, note, proposed_label, created_at",
            (ctx.tenant_id, review_id, request["evaluation_id"], request["case_id"],
             request["version"], run_id, ctx.actor, request["decision"], request["note"],
             request.get("proposed_label"))).fetchone()
        audit.record(conn, ctx, "review.record", f"review:{review_id}", request)
        draft = None
        if review["decision"] in DRAFTS:
            configured = conn.execute("SELECT 1 FROM tenant_secrets WHERE tenant_id = %s AND "
                                      "name = 'github'", (ctx.tenant_id,)).fetchone()
            proposal = {"expected_label": review["proposed_label"] if run_id else None}
            draft = conn.execute(
                "INSERT INTO draft_changes (tenant_id, draft_id, review_id, evaluation_id, "
                "case_id, proposal, status) VALUES (%s, %s, %s, %s, %s, %s, %s) "
                "RETURNING draft_id, status, pr_url, error, proposal",
                (ctx.tenant_id, f"dc_{review_id[3:]}", review_id, review["evaluation_id"],
                 review["case_id"], json.dumps(proposal),
                 "pending" if configured else "not_configured")).fetchone()
    if draft and draft["status"] == "pending":
        draft = _open(conn, ctx, settings, http, review, draft)
    if draft:
        draft.pop("proposal", None)
    return {**review, "run_id": review["run_id"] or None, "draft": draft}


def _item_exists(conn, tenant, eid, case_id, version, run_id):
    """A run, or (run_id '') a trial group, of the evaluation. Anything else is a 404, and
    another tenant's item looks exactly like a missing one (PL1.T1)."""
    if run_id:
        sql = "AND run_id = %s"
        params = (tenant, eid, case_id, version, run_id)
    else:
        sql, params = "AND trials", (tenant, eid, case_id, version)
    if not conn.execute("SELECT 1 FROM run_results WHERE tenant_id = %s AND evaluation_id = %s "
                        f"AND case_id = %s AND version = %s {sql} LIMIT 1", params).fetchone():
        item = f"{case_id}/{version}/{run_id}" if run_id else f"trial group {case_id}/{version}"
        raise LookupError(f"no {item} in evaluation {eid}")


def _open(conn, ctx, settings, http, review, draft):
    """Open the draft pull request and store the outcome on the draft (opened or failed)."""
    status, url, error = "failed", None, None
    try:
        github = vault.read(conn, ctx, settings, "github")
        if github is None:
            raise github_app.GithubError("the GitHub integration was removed")
        url = github_app.open_draft(http, github, review, draft["proposal"])
        status = "opened"
    except (vault.SecretsOff, vault.SecretUnreadable, github_app.GithubError) as failure:
        error = str(failure)
    except Exception as failure:   # a network error, or an answer without the expected fields
        error = f"GitHub: {type(failure).__name__}"
    with scoped.tx(conn, ctx):
        return conn.execute(
            "UPDATE draft_changes SET status = %s, pr_url = %s, error = %s, updated_at = now() "
            "WHERE tenant_id = %s AND draft_id = %s RETURNING draft_id, status, pr_url, error",
            (status, url, error, ctx.tenant_id, draft["draft_id"])).fetchone()


def register(app, auth, conn):
    from fastapi import Depends
    from starlette.exceptions import HTTPException

    from . import schemas
    from .auth.permissions import openapi as action

    settings = app.state.settings

    def http():
        return app.state.http

    @app.get("/api/v1/evaluations/{eid}/review-queue", response_model=schemas.ReviewQueue,
             **action("read"))
    def review_queue(eid: str, c=Depends(conn), ctx=Depends(auth.require("read"))):
        found = queue(c, ctx, eid)
        if found is None:
            raise HTTPException(404, f"no evaluation {eid}")
        return found

    @app.get("/api/v1/review-inbox", response_model=schemas.ReviewInbox, **action("read"))
    def review_inbox(status: Literal["open", "all"] = "open", c=Depends(conn),
                     ctx=Depends(auth.require("read"))):
        """Backlog B10: the review items of each dataset's newest evaluation. open: those
        you have not reviewed that still want a reviewer, or whose reviewers disagree."""
        return inbox(c, ctx, open_only=status == "open")

    @app.post("/api/v1/reviews", response_model=schemas.Review, status_code=201,
              **action("review.record"))
    def record_review(body: schemas.ReviewRequest, c=Depends(conn),
                      ctx=Depends(auth.require("review.record"))):
        """Never changes a verdict or the stored report. disagree and needs_case_change
        propose a change to the cases as a draft pull request (see draft.status)."""
        try:
            return record(c, ctx, settings, http(), body.model_dump())
        except LookupError as error:
            raise HTTPException(404, str(error)) from error

    @app.get("/api/v1/reviews/{review_id}", response_model=schemas.Review, **action("read"))
    def get_review(review_id: str, c=Depends(conn), ctx=Depends(auth.require("read"))):
        found = get(c, ctx, review_id)
        if found is None:
            raise HTTPException(404, f"no review {review_id}")
        return found
