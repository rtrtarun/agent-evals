"""M4.1 The advisory judge as a job (PL5.R6, D3).

    POST /api/v1/evaluations/{id}/judge     queue one judge job per run without a result;
                                            body {"criteria_version"}, optional (B11)

The worker runs the CLI's own judge, DeepEval GEval through evalsuite.api (make_judge,
judge_item), with the tenant's model integration key and EVALS_JUDGE_MODEL. What the judge
reads for each run was stored with the evaluation (judge_inputs), so a job's payload is
ids, the provider and the model, never recorded text.

- The judge is advisory (P10). Its result goes into judge_results beside the run, an
  insert, and never changes a check, a verdict or the stored report.
- A run's judge is `done` (a result is stored), `pending` (its job is queued or running),
  `missing` (its job ended dead, discarded or failed) or null (never asked for). Missing is
  never shown as a pass or a fail (PL5.R6).
- Idempotent (PL5.R3): the job key is the sha256 of the evaluation, run, provider, model and
  criteria version, and a job whose result is already stored ends without a model call.
- A judge error is stored as its type name only: a provider's message could quote the run.
- A criteria version (backlog B11) may be named: built-in "1" (the default, the J1 rubric)
  or one of the tenant's saved versions. The job scores with that version's steps for the
  run's request type, and judge_results records the version. A run keeps one judge result,
  so a run already judged is not judged again with another version; compare versions over
  the same runs with an alignment. A default job's payload has no criteria_version, so its
  key and payload are what they were before B11.
- An alignment's jobs (M4.6, alignment.py) carry an alignment id and a criteria version.
  They score with that version's steps for the run's request type and store into
  alignment_results; they never change a run's own judge result or status.
"""
import hashlib
import json

from evalsuite import api
from evalsuite.judge import base as judge_base

from . import audit, jobs, scoped, spend, tracing, vault

PROVIDERS = ("anthropic", "openai", "ollama")   # ModelSecret's providers (backlog B4)
_RUN = ("tenant_id = %s AND evaluation_id = %s AND case_id = %s AND version = %s "
        "AND run_id = %s")


class NotJudgeable(Exception):
    """The evaluation cannot be judged as asked: the message says why."""


class UnknownCriteria(ValueError):
    """The criteria version asked for is neither built-in nor the tenant's."""


def key(payload):
    parts = ["judge", payload["evaluation_id"], payload["case_id"], payload["version"],
             payload["run_id"], payload["provider"], payload["model"],
             payload.get("criteria_version", judge_base.CRITERIA_VERSION)]
    if payload.get("alignment_id"):   # an alignment's job; a plain one keeps its old key
        parts.append(payload["alignment_id"])
    material = json.dumps(parts, sort_keys=True)
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


def queue(conn, ctx, settings, eid, criteria_version=None):
    """Queue a judge job for every run of evaluation eid that has no judge result, and
    audit it, together. Returns {"queued", "existing", "provider", "model",
    "criteria_version", "jobs"}, or None if there is no such evaluation. Raises
    NotJudgeable, or UnknownCriteria for a version that is not built-in or the tenant's."""
    version = criteria_version or judge_base.CRITERIA_VERSION
    with scoped.tx(conn, ctx):
        if conn.execute("SELECT 1 FROM evaluations WHERE tenant_id = %s AND evaluation_id = %s",
                        (ctx.tenant_id, eid)).fetchone() is None:
            return None
        from . import alignment
        if alignment.criteria(conn, ctx, version) is None:
            raise UnknownCriteria(f"unknown criteria version {version}")
        config = _model(conn, ctx, settings)
        runs = conn.execute(
            "SELECT i.case_id, i.version, i.run_id, j.judge IS NOT NULL AS judged "
            "FROM judge_inputs i LEFT JOIN judge_results j USING (tenant_id, evaluation_id, "
            "case_id, version, run_id) WHERE i.tenant_id = %s AND i.evaluation_id = %s "
            "ORDER BY i.case_id, i.version, i.run_id", (ctx.tenant_id, eid)).fetchall()
        if not runs:
            raise NotJudgeable(f"evaluation {eid} was stored without judge inputs (before "
                               "M4.1); store it again to add them")
        found = {"queued": 0, "existing": 0, "provider": config["provider"],
                 "model": judge_model(config, settings), "criteria_version": version,
                 "jobs": []}
        for run in (r for r in runs if not r["judged"]):
            payload = {"evaluation_id": eid, "case_id": run["case_id"],
                       "version": run["version"], "run_id": run["run_id"],
                       "provider": found["provider"], "model": found["model"]}
            if version != judge_base.CRITERIA_VERSION:
                payload["criteria_version"] = version
            job, made = jobs.enqueue(conn, ctx, "judge", payload, key=key(payload))
            found["queued" if made else "existing"] += 1
            found["jobs"].append(job["job_id"])
        if found["queued"]:
            audit.record(conn, ctx, "judge.queue", f"evaluation:{eid}",
                         {k: found[k] for k in ("queued", "provider", "model",
                                                "criteria_version")})
    return found


def _model(conn, ctx, settings):
    try:
        config = vault.read(conn, ctx, settings, "model")
    except (vault.SecretsOff, vault.SecretUnreadable) as error:
        raise NotJudgeable(f"the model integration cannot be read "
                           f"({type(error).__name__})") from error
    if config is None:
        raise NotJudgeable("no model integration is set for this tenant (Settings)")
    if config.get("provider") not in PROVIDERS:
        raise NotJudgeable(f"the judge job supports {', '.join(PROVIDERS)} only")
    return config


def judge_model(config, settings):
    """The judge's model: EVALS_JUDGE_MODEL for Anthropic, the integration's model for
    OpenAI and Ollama (their tenants must name one, and the service has no default)."""
    return settings.judge_model if config["provider"] == "anthropic" else config["model"]


def install(settings, make=None):
    """Register the judge handler. make(provider, model, api_key, base_url=None) builds the
    judge; tests pass one that returns evalsuite's FakeJudge. The default judge is priced
    from the settings' price table, so its calls count against a daily limit (PL15.R3)."""
    build = make or (lambda provider, model, key, base_url=None: api.make_judge(
        provider, model, key, settings.price(model), base_url))

    @jobs.handler("judge")
    def judge(conn, ctx, payload):
        ids = (ctx.tenant_id, payload["evaluation_id"], payload["case_id"],
               payload["version"], payload["run_id"])
        aligned = payload.get("alignment_id")
        if aligned:
            stored = conn.execute(f"SELECT judge FROM alignment_results WHERE {_RUN} "
                                  "AND alignment_id = %s AND criteria_version = %s",
                                  (*ids, aligned, payload["criteria_version"])).fetchone()
        else:
            stored = conn.execute(f"SELECT judge FROM judge_results WHERE {_RUN}",
                                  ids).fetchone()
        if stored is not None:   # a second run of the same job: nothing to do (PL5.R3)
            return {"score": stored["judge"]["score"], "already_stored": True}
        row = conn.execute(f"SELECT item FROM judge_inputs WHERE {_RUN}", ids).fetchone()
        if row is None:
            raise jobs.JobError("the run has no judge input", retry=False)
        version = payload.get("criteria_version", judge_base.CRITERIA_VERSION)
        steps = (_steps(conn, ctx, payload, ids)
                 if aligned or version != judge_base.CRITERIA_VERSION else None)
        try:
            config = _model(conn, ctx, settings)
        except NotJudgeable as error:
            raise jobs.JobError(str(error), retry=False) from error
        if config["provider"] != payload["provider"]:
            raise jobs.JobError(f"the model integration is now {config['provider']}, not "
                                f"{payload['provider']}; queue the judge again", retry=False)
        extra = {}
        if payload["provider"] == "ollama":   # SR-7 for the tenant's Ollama server (B4)
            from .synth import ModelError, check_ollama
            try:
                check_ollama(config["base_url"], settings.ollama_hosts)
            except ModelError as error:
                raise jobs.JobError(str(error), retry="does not resolve" in str(error)) \
                    from error
            extra = {"base_url": config["base_url"]}
        spend.check(conn, ctx, payload["model"], settings.price(payload["model"]))
        try:
            judge = build(payload["provider"], payload["model"], config.get("api_key"), **extra)
            with tracing.span("judge", {"evaluation.id": payload["evaluation_id"],
                                        "case.id": payload["case_id"],
                                        "version": payload["version"],
                                        "judge.provider": payload["provider"],
                                        "judge.model": payload["model"]}):
                entry = api.judge_item(judge, row["item"], steps)
        except judge_base.JudgeError as error:
            cause = error.__cause__ or error
            raise jobs.JobError(f"the {payload['provider']} judge could not score the run "
                                f"({type(cause).__name__})",
                                retry=not isinstance(cause, ImportError)) from error
        if aligned:
            conn.execute("INSERT INTO alignment_results (tenant_id, evaluation_id, case_id, "
                         "version, run_id, alignment_id, criteria_version, judge) VALUES "
                         "(%s, %s, %s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING",
                         (*ids, aligned, payload["criteria_version"],
                          json.dumps(entry, sort_keys=True)))
        else:
            conn.execute("INSERT INTO judge_results (tenant_id, evaluation_id, case_id, "
                         "version, run_id, judge, criteria_version) VALUES "
                         "(%s, %s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING",
                         (*ids, json.dumps(entry, sort_keys=True), version))
        spend.record(conn, ctx, ctx.actor.removeprefix("job:"), payload["evaluation_id"],
                     payload["model"], api.judge_usage(judge))
        return {"score": entry["score"], "passed": entry["passed"]}

    return judge


def _steps(conn, ctx, payload, ids):
    """The steps of an alignment job's criteria version for the run's request type."""
    from . import alignment
    found = alignment.criteria(conn, ctx, payload["criteria_version"])
    if found is None:
        raise jobs.JobError(f"no criteria version {payload['criteria_version']}", retry=False)
    run = conn.execute(f"SELECT request_type FROM run_results WHERE {_RUN}", ids).fetchone()
    return api.judge_steps(found, run["request_type"])


def status_of(conn, ctx, eid, case_id, version, run_id):
    """The judge status of one run when it has no result: pending, missing or None."""
    found = scoped.row(
        conn, ctx, "SELECT bool_or(status IN ('queued', 'running')) AS pending, "
        "bool_or(status IN ('dead', 'discarded', 'failed')) AS missing FROM jobs "
        "WHERE tenant_id = %s AND kind = 'judge' AND NOT payload ? 'alignment_id' "
        "AND payload->>'evaluation_id' = %s "
        "AND payload->>'case_id' = %s AND payload->>'version' = %s AND payload->>'run_id' = %s",
        (ctx.tenant_id, eid, case_id, version, run_id))
    if found and found["pending"]:
        return "pending"
    if found and found["missing"]:
        return "missing"
    return None


def register(app, auth, conn):
    from typing import Optional

    from fastapi import Body, Depends, Response
    from starlette.exceptions import HTTPException

    from . import schemas
    from .auth.permissions import openapi as action

    @app.post("/api/v1/evaluations/{eid}/judge", response_model=schemas.JudgeQueued,
              status_code=202, **action("judge.start"))
    def start_judge(eid: str, response: Response,
                    body: Optional[schemas.JudgeStart] = Body(None), c=Depends(conn),
                    ctx=Depends(auth.require("judge.start"))):
        """Queue the advisory judge (DeepEval, as the CLI's --judge anthropic) for every run
        without a judge result. Each run is one job; the run shows pending until it ends.
        criteria_version picks the rubric: "1" by default, or one of the tenant's versions."""
        try:
            with tracing.span("judge.queue", {"evaluation.id": eid, "tenant": ctx.tenant_id}):
                found = queue(c, ctx, app.state.settings, eid,
                              body.criteria_version if body else None)
        except NotJudgeable as error:
            raise HTTPException(409, str(error)) from error
        except UnknownCriteria as error:
            raise HTTPException(400, str(error)) from error
        if found is None:
            raise HTTPException(404, f"no evaluation {eid}")
        response.headers["Location"] = "/api/v1/jobs?kind=judge"
        return found
