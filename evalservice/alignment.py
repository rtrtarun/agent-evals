"""M4.6 Judge calibration and alignment (PL14).

    GET  /api/v1/judge/calibration?model=     agreement with labels per judged evaluation
    GET  /api/v1/judge/criteria               criteria versions: built-in and the tenant's
    POST /api/v1/judge/criteria               save a candidate as a new criteria version
    POST /api/v1/judge/alignments             run criteria versions over labelled runs
    GET  /api/v1/judge/alignments[/{id}]      their agreement, precision, recall and misses

- Calibration (PL14.R1, R2) is computed from the stored, insert-only judge results of each
  evaluation, keyed by judge model and criteria version, the same way as the CLI's
  judge_calibration: labelled example runs, good and bad compared, borderline not.
- A criteria version is never edited (PL14.R5): it is an insert, and its id is a hash of
  its text, so changed text is a new version. Version "1" is the built-in J1 rubric.
- An alignment queues one judge job per picked run per criteria version (PL14.R4). The
  results go to alignment_results, never to judge_results, the stored report or a verdict
  (PL14.R6). Its id is a hash of what it runs, so asking again returns the same one.
"""
import hashlib
import json

from evalsuite import api

from . import audit, jobs, judging, scoped

MAX_VERSIONS = 4
_LABELLED = "r.expected_label IN ('good', 'bad')"


def calibration(conn, ctx, model=None):
    """One row per judged evaluation, judge model and criteria version, oldest first."""
    found = scoped.rows(
        conn, ctx,
        "SELECT e.evaluation_id, e.ingested_at, j.criteria_version, j.judge, r.case_id, "
        "r.version, r.run_id, r.expected_label, r.verdict FROM judge_results j "
        "JOIN run_results r USING (tenant_id, evaluation_id, case_id, version, run_id) "
        "JOIN evaluations e USING (tenant_id, evaluation_id) "
        "WHERE j.tenant_id = %s AND NOT r.trials AND r.expected_label IS NOT NULL "
        "AND (%s::text IS NULL OR j.judge->>'model' = %s) "
        "ORDER BY e.ingested_at, e.evaluation_id, r.case_id, r.version, r.run_id",
        (ctx.tenant_id, model, model))
    tables = {}
    for row in found:
        key = (row["evaluation_id"], row["judge"]["provider"], row["judge"]["model"],
               row["criteria_version"])
        tables.setdefault(key, {"at": row["ingested_at"], "rows": []})["rows"].append(
            _result(row, row["judge"]))
    return [{"evaluation_id": eid, "at": t["at"], "provider": provider, "model": name,
             "criteria_version": version, "labelled_runs": len(t["rows"]),
             **_agreement(t["rows"], "disagreements")}
            for (eid, provider, name, version), t in tables.items()]


def _result(row, judge):
    return {"case_id": row["case_id"], "version": row["version"], "run_id": row["run_id"],
            "expected_label": row["expected_label"], "verdict": row["verdict"],
            "score": judge["score"], "passed": judge["passed"], "reason": judge["reason"]}


def _agreement(rows, wrong):
    found = api.judge_agreement(rows)
    return {**{k: v for k, v in found.items() if k != "wrong"}, wrong: found["wrong"]}


def criteria(conn, ctx, version):
    """A criteria version, built-in or the tenant's, or None."""
    if version in api.builtin_criteria():
        return dict(api.builtin_criteria()[version], builtin=True)
    found = scoped.row(conn, ctx, "SELECT version, name, steps, by_request_type, created_by, "
                       "created_at FROM judge_criteria WHERE tenant_id = %s AND version = %s",
                       (ctx.tenant_id, version))
    return dict(found, builtin=False) if found else None


def list_criteria(conn, ctx):
    stored = scoped.rows(conn, ctx, "SELECT version, name, steps, by_request_type, created_by, "
                         "created_at FROM judge_criteria WHERE tenant_id = %s "
                         "ORDER BY created_at, version", (ctx.tenant_id,))
    return ([dict(c, builtin=True) for c in api.builtin_criteria().values()]
            + [dict(c, builtin=False) for c in stored])


def add_criteria(conn, ctx, name, steps, by_request_type=None):
    """Save a candidate (an insert). Returns (criteria, created). Raises ValueError."""
    made = api.judge_criteria(name, steps, by_request_type)
    with scoped.tx(conn, ctx):
        created = conn.execute(
            "INSERT INTO judge_criteria (tenant_id, version, name, steps, by_request_type, "
            "created_by) VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING",
            (ctx.tenant_id, made["version"], made["name"], json.dumps(made["steps"]),
             json.dumps(made["by_request_type"]), ctx.actor)).rowcount == 1
        if created:
            audit.record(conn, ctx, "judge.criteria", f"criteria:{made['version']}",
                         {"name": made["name"]})
    return criteria(conn, ctx, made["version"]), created


def start(conn, ctx, settings, eid, versions, runs=None):
    """Queue an alignment. runs: [[case_id, version, run_id]] of the evaluation's good or bad
    labelled runs; None means its labelled examples. Returns the alignment, or None if there
    is no such evaluation. ValueError for a bad request; judging.NotJudgeable (409)."""
    if not 1 <= len(versions) <= MAX_VERSIONS or len(set(versions)) != len(versions):
        raise ValueError(f"criteria_versions: 1 to {MAX_VERSIONS} different versions")
    with scoped.tx(conn, ctx):
        if conn.execute("SELECT 1 FROM evaluations WHERE tenant_id = %s AND evaluation_id = %s",
                        (ctx.tenant_id, eid)).fetchone() is None:
            return None
        unknown = [v for v in versions if criteria(conn, ctx, v) is None]
        if unknown:
            raise ValueError(f"unknown criteria version {unknown[0]}")
        config = judging._model(conn, ctx, settings)
        labelled = {(r["case_id"], r["version"], r["run_id"]): r["trials"] for r in conn.execute(
            "SELECT r.case_id, r.version, r.run_id, r.trials FROM run_results r JOIN "
            "judge_inputs USING (tenant_id, evaluation_id, case_id, version, run_id) "
            f"WHERE r.tenant_id = %s AND r.evaluation_id = %s AND {_LABELLED}",
            (ctx.tenant_id, eid))}
        if runs is None:
            picked = sorted(k for k, trials in labelled.items() if not trials)
        else:
            picked = sorted({tuple(r) for r in runs})
            outside = [r for r in picked if r not in labelled]
            if outside:
                raise ValueError(f"{'/'.join(outside[0])} is not a good or bad labelled run "
                                 "of the evaluation with a judge input")
        if not picked:
            raise judging.NotJudgeable(f"evaluation {eid} has no labelled runs to align on")
        model = judging.judge_model(config, settings)
        material = json.dumps([eid, config["provider"], model, versions, picked])
        aid = "al_" + hashlib.sha256(material.encode("utf-8")).hexdigest()[:12]
        made = conn.execute(
            "INSERT INTO judge_alignments (tenant_id, alignment_id, evaluation_id, provider, "
            "model, criteria_versions, runs, created_by) VALUES (%s, %s, %s, %s, %s, %s, %s, %s) "
            "ON CONFLICT DO NOTHING", (ctx.tenant_id, aid, eid, config["provider"], model,
                                       list(versions), json.dumps(picked), ctx.actor)).rowcount
        if made:
            for version in versions:
                for case_id, run_version, run_id in picked:
                    payload = {"evaluation_id": eid, "case_id": case_id, "version": run_version,
                               "run_id": run_id, "provider": config["provider"],
                               "model": model, "criteria_version": version,
                               "alignment_id": aid}
                    jobs.enqueue(conn, ctx, "judge", payload, key=judging.key(payload))
            audit.record(conn, ctx, "judge.align", f"alignment:{aid}",
                         {"evaluation_id": eid, "criteria_versions": list(versions),
                          "runs": len(picked), "model": model})
    return get(conn, ctx, aid)


def alignments(conn, ctx, eid=None):
    return [dict(a, runs=len(a["runs"])) for a in scoped.rows(
        conn, ctx, "SELECT alignment_id, evaluation_id, provider, model, criteria_versions, "
        "runs, created_by, created_at FROM judge_alignments WHERE tenant_id = %s "
        "AND (%s::text IS NULL OR evaluation_id = %s) ORDER BY created_at DESC, alignment_id",
        (ctx.tenant_id, eid, eid))]


def get(conn, ctx, aid):
    """The alignment with, per criteria version, its agreement and the runs it gets wrong,
    and per run, each version's result or job status. None if there is no such alignment."""
    with scoped.tx(conn, ctx):
        found = conn.execute("SELECT * FROM judge_alignments WHERE tenant_id = %s AND "
                             "alignment_id = %s", (ctx.tenant_id, aid)).fetchone()
        if found is None:
            return None
        picked = [tuple(r) for r in found["runs"]]
        runs = {(r["case_id"], r["version"], r["run_id"]): r for r in conn.execute(
            "SELECT case_id, version, run_id, expected_label, verdict FROM run_results "
            "WHERE tenant_id = %s AND evaluation_id = %s",
            (ctx.tenant_id, found["evaluation_id"])) if (r["case_id"], r["version"],
                                                         r["run_id"]) in set(picked)}
        results = {(r["criteria_version"], r["case_id"], r["version"], r["run_id"]): r["judge"]
                   for r in conn.execute("SELECT criteria_version, case_id, version, run_id, "
                                         "judge FROM alignment_results WHERE tenant_id = %s "
                                         "AND alignment_id = %s", (ctx.tenant_id, aid))}
        waiting = {(j["v"], j["c"], j["ver"], j["r"]): j["status"] for j in conn.execute(
            "SELECT payload->>'criteria_version' AS v, payload->>'case_id' AS c, "
            "payload->>'version' AS ver, payload->>'run_id' AS r, status FROM jobs "
            "WHERE tenant_id = %s AND kind = 'judge' AND payload->>'alignment_id' = %s",
            (ctx.tenant_id, aid))}
        names = {v: (criteria(conn, ctx, v) or {}).get("name") for v in found["criteria_versions"]}
    versions = []
    for version in found["criteria_versions"]:
        done = [_result(runs[k], results[(version, *k)]) for k in picked
                if (version, *k) in results]
        states = [_state(results, waiting, version, k) for k in picked]
        versions.append({"criteria_version": version, "name": names[version],
                         "done": states.count("done"), "pending": states.count("pending"),
                         "missing": states.count("missing"), **_agreement(done, "wrong")})
    rows = [{**{f: runs[k][f] for f in ("case_id", "version", "run_id", "expected_label",
                                         "verdict")},
             "results": [{"criteria_version": v, "status": _state(results, waiting, v, k),
                          **({f: results[(v, *k)][f] for f in ("score", "passed", "reason")}
                             if (v, *k) in results else {})}
                         for v in found["criteria_versions"]]} for k in picked]
    return {**{f: found[f] for f in ("alignment_id", "evaluation_id", "provider", "model",
                                     "criteria_versions", "created_by", "created_at")},
            "versions": versions, "runs": rows}


def _state(results, waiting, version, key):
    if (version, *key) in results:
        return "done"
    status = waiting.get((version, *key))
    return "pending" if status in (None, "queued", "running", "done") else "missing"


def register(app, auth, conn):
    from fastapi import Body, Depends, Query, Response
    from starlette.exceptions import HTTPException

    from . import schemas
    from .auth.permissions import openapi as action

    @app.get("/api/v1/judge/calibration", response_model=list[schemas.Calibration],
             **action("read"))
    def get_calibration(model: str = Query(None, max_length=200), c=Depends(conn),
                        ctx=Depends(auth.require("read"))):
        """Agreement of the advisory judge with labels, per judged evaluation, judge model and
        criteria version, oldest first, with the disagreeing runs (PL14.R1, R2)."""
        return calibration(c, ctx, model)

    @app.get("/api/v1/judge/criteria", response_model=list[schemas.Criteria],
             **action("judge.align"))
    def get_criteria(c=Depends(conn), ctx=Depends(auth.require("judge.align"))):
        """Criteria versions: the built-in J1 rubric ("1") and the tenant's candidates."""
        return list_criteria(c, ctx)

    @app.post("/api/v1/judge/criteria", response_model=schemas.Criteria, status_code=201,
              **action("judge.align"))
    def post_criteria(response: Response, body: schemas.CriteriaRequest = Body(...),
                      c=Depends(conn), ctx=Depends(auth.require("judge.align"))):
        """Save a candidate as a new criteria version (PL14.R5). The same text again
        returns the same version with 200; nothing is ever edited."""
        try:
            made, created = add_criteria(c, ctx, body.name, body.steps, body.by_request_type)
        except ValueError as error:
            raise HTTPException(400, str(error)) from error
        if not created:
            response.status_code = 200
        return made

    @app.post("/api/v1/judge/alignments", response_model=schemas.Alignment, status_code=202,
              **action("judge.align"))
    def post_alignment(body: schemas.AlignmentRequest = Body(...), c=Depends(conn),
                       ctx=Depends(auth.require("judge.align"))):
        """Run criteria versions over labelled runs of one evaluation (PL14.R4): one judge job
        per run and version. Advisory: no verdict, check or stored report changes (R6)."""
        try:
            found = start(c, ctx, app.state.settings, body.evaluation_id,
                          body.criteria_versions, body.runs)
        except ValueError as error:
            raise HTTPException(400, str(error)) from error
        except judging.NotJudgeable as error:
            raise HTTPException(409, str(error)) from error
        if found is None:
            raise HTTPException(404, f"no evaluation {body.evaluation_id}")
        return found

    @app.get("/api/v1/judge/alignments", response_model=list[schemas.AlignmentSummary],
             **action("judge.align"))
    def get_alignments(evaluation_id: str = Query(None, max_length=64), c=Depends(conn),
                       ctx=Depends(auth.require("judge.align"))):
        return alignments(c, ctx, evaluation_id)

    @app.get("/api/v1/judge/alignments/{aid}", response_model=schemas.Alignment,
             **action("judge.align"))
    def get_alignment(aid: str, c=Depends(conn), ctx=Depends(auth.require("judge.align"))):
        found = get(c, ctx, aid)
        if found is None:
            raise HTTPException(404, f"no alignment {aid}")
        return found
