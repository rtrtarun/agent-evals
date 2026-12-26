"""Judge interface, result cache, and attaching advisory results to evaluated runs.

The judge is advisory (P10): its result is stored beside the checks, never in them,
so it cannot change a check status, a verdict, a dimension score or a comparison.
"""
import hashlib
import json
from pathlib import Path

from . import criteria

CHECK_ID, NAME = "J1", "Answer quality (model judge)"
CRITERIA_VERSION = criteria.DEFAULT  # the CLI judge's criteria; candidates: criteria.py
THRESHOLD = 0.5


class JudgeError(RuntimeError):
    """The judge could not run: missing package, missing credentials or a failed call."""


def judge_input(case, run):
    """Everything the judge sees, as plain data. Also the cache key material."""
    inventory = [f"{d.disk_id}: {d.size_gb:g} GB total, {d.used_gb:g} GB used, "
                 f"${d.cost_monthly_usd:g}/month, {d.state}, {d.environment}"
                 for d in case.inventory.values()]
    calls = [f"{c.step}. {c.name}({json.dumps(c.arguments, sort_keys=True)}) -> {c.status}"
             + (f": {c.error}" if c.error else "") for c in run.tool_calls]
    return {"request": case.request, "inventory": inventory,
            "response": run.response_text, "tool_calls": calls}


def items(cases):
    """The judge input of every run, keyed by case, version and run (PL5.R6: the service
    stores them with an evaluation, so a judge job needs only ids)."""
    return [{"case_id": c.case_id, "version": r.version, "run_id": r.run_id,
             "item": judge_input(c, r)} for c in cases for r in c.runs]


def entry(judge, score, reason):
    """The J1 result stored beside a run's checks."""
    score = round(float(score), 3)
    return {"check_id": CHECK_ID, "name": NAME, "grader_type": "model",
            "provider": judge.provider, "model": judge.model,
            "score": score, "reason": reason, "passed": score >= THRESHOLD}


class Cache:
    """Judge results keyed by criteria version, provider, model and input.

    A rerun reads from the cache and makes no model call, so a report with judge
    results is repeatable, and can be rebuilt without credentials.
    """

    def __init__(self, path=None):
        self.path = Path(path) if path else None
        exists = self.path is not None and self.path.exists()
        self.data = json.loads(self.path.read_text(encoding="utf-8")) if exists else {}

    @staticmethod
    def key(judge, item, version=CRITERIA_VERSION):
        material = json.dumps([version, judge.provider, judge.model, item], sort_keys=True)
        return hashlib.sha256(material.encode("utf-8")).hexdigest()

    def save(self):
        if self.path is not None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(self.data, indent=2, sort_keys=True) + "\n",
                                 encoding="utf-8", newline="\n")


class FakeJudge:
    """A judge for tests: fixed scores by response text, 1.0 otherwise. No model."""
    provider, model = "fake", "fixed"

    def __init__(self, scores=None):
        self.scores = scores or {}
        self.calls = 0

    def score(self, item, steps=None):
        self.calls += 1
        value = self.scores.get(item["response"], 1.0)
        return value, f"Fake score {value}."


def apply(cases, groups, judge, cache, on_event=None, rubric=None):
    """Add a `judge` entry to every evaluated run. Saves the cache even if a call fails.
    on_event, if given, is called with ("judge", "start" or "end", ids) around each model
    call (a cache hit makes none). `rubric` is a criteria version (criteria.py); None is
    the J1 rubric, version "1". A candidate scores each run with its steps for the run's
    request type, and its results are cached under its own version (backlog B11)."""
    version = (rubric or criteria.BUILTIN[CRITERIA_VERSION])["version"]
    runs = {(c.case_id, r.version, r.run_id): (c, r) for c in cases for r in c.runs}
    try:
        for group in groups:
            for result in group["runs"]:
                case, run = runs[group["case_id"], result["version"], result["run_id"]]
                item = judge_input(case, run)
                key = cache.key(judge, item, version)
                if key not in cache.data:
                    info = {"case.id": group["case_id"], "version": result["version"],
                            "judge.model": judge.model}
                    if on_event:
                        on_event("judge", "start", info)
                    try:
                        score, reason = (judge.score(item) if version == CRITERIA_VERSION
                                         else judge.score(item, criteria.steps_for(
                                             rubric, case.request_type)))
                    finally:
                        if on_event:
                            on_event("judge", "end", info)
                    cache.data[key] = {"score": round(float(score), 3), "reason": reason}
                hit = cache.data[key]
                result["judge"] = entry(judge, hit["score"], hit["reason"])
    finally:
        cache.save()
