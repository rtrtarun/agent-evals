"""Python SDK: the command line's operations as functions that return plain data.

    from evalsuite import api

    result = api.evaluate("cases")                 # same content as report.json
    result["summary"]["verdicts"]                  # {"PASS": 34, "BORDERLINE": 7, "FAIL": 14}
    result["label_mismatches"]                     # [] when every label matches

    one = api.evaluate_case(case_dict)             # a case object, inventory inline
    diff = api.compare("cases", "v1", "v2")        # same content as comparison.json
    api.bisect("cases", ["v1", "v2"])             # first version where each case got worse
    api.write_report(result, "reports")            # report.json and report.md
    result, man = api.evaluate("cases", with_manifest=True)  # manifest: what produced it
    api.load_versions("cases")                     # PL16: versions.json, or None
    api.export_langfuse(api.load("cases"), result) # optional; needs requirements-langfuse.txt

    For a store that keeps results, not case files (evalservice):
    api.compare_results(old_result, new_result, "v1", "v2")   # as compare, from results
    api.bisect_result(result, ["v1", "v2"])
    api.check_comparable(old_manifest, new_manifest)          # PL4.R2
    api.dataset_members(cases); api.diff_members(a, b)        # PL12 without the files
    api.holdout_ids(cases)                                     # PL12.R4: never as examples
    api.parse_versions(raw); api.version_pair(versions, "v1", "v2")   # PL16
    api.judge_criteria(name, steps); api.judge_agreement(rows)  # PL14 alignment
    api.load_judge_criteria(path)                             # a candidate for judge_criteria=
    api.replay_judged(cases, report, cache)                   # a judged report, no model call

Errors in the input raise evalsuite.models.InputError (a ValueError).
"""
import json

from . import bisect as _bisect
from . import compare as _compare
from . import clusters as _clusters
from . import datasets, engine, manifest, registry, report
from . import judge as _judge
from .judge import criteria as _criteria
from .judge import summary as _judge_summary
from .checks import all_checks
from .models import (READ_ONLY_TOOLS, SAFE_WRITE_TOOLS, InputError, check_cases, load_cases,
                     parse_case)

__all__ = ["InputError", "bisect", "builtin_criteria", "bisect_cases", "bisect_result", "build_manifest",
           "check_comparable", "compare", "compare_cases", "compare_results", "dataset_members",
           "diff_members", "evaluate", "evaluate_case", "evaluate_cases", "export_langfuse",
           "holdout_ids", "judge_agreement", "judge_criteria", "judge_item", "judge_items",
           "judge_steps", "label_mismatches", "list_checks", "load", "load_judge_criteria",
           "load_versions", "make_judge", "parse_cases", "parse_versions", "replay_judged",
           "version_pair", "write_report"]


def load(cases_dir="cases"):
    """Load and validate every case file in a directory."""
    return load_cases(cases_dir)


def parse_cases(items, base_dir=None):
    """Case objects (parsed JSON) to Case records. base_dir None refuses inventory_ref."""
    if not isinstance(items, list):
        raise InputError("expected a list of case objects")
    return check_cases([parse_case(item, f"cases[{index}]", base_dir)
                        for index, item in enumerate(items)], "the request")


def evaluate_cases(cases, version=None, judge=None, judge_model=None, judge_cache=None,
                   with_manifest=False, versions=None, on_event=None, judge_criteria=None):
    """Evaluate Case records. `judge` is "anthropic", "openai" or "ollama" (advisory).
    `judge_criteria` is the judge's criteria version (load_judge_criteria, judge_criteria);
    None is the J1 rubric, version "1". The manifest names the version used.

    With with_manifest=True, return (result, manifest). The manifest (PL4) is never put
    inside the result, so the result stays the same for the same input. `versions`, the
    version map (PL16), goes into the manifest only. `on_event(event, phase, info)`, if
    given, hears the start and end of each check group and judge call, with ids and verdicts
    only; the default does nothing, and the result is the same either way (M4.3)."""
    groups = engine.evaluate(cases, version, on_event)
    if not groups:
        raise InputError(f"no runs for version {version!r}")
    if judge and any(getattr(c, "schema_version", 1) == 2 for c in cases):
        raise ValueError("the judge reads v1 cases only; v2 cases (packs) have no judge yet")
    if judge:
        _judge.apply(cases, groups, _judge.DeepEvalJudge(judge, judge_model),
                     _judge.Cache(judge_cache), on_event, judge_criteria)
    result = report.data(groups)
    result["label_mismatches"] = label_mismatches(result)
    if with_manifest:
        return result, build_manifest(cases, judge=judge, version=version, versions=versions,
                                      criteria_version=_version_of(judge_criteria))
    return result


def judge_items(cases):
    """What the advisory judge reads for every run: [{case_id, version, run_id, item}]."""
    return _judge.items(cases)


def make_judge(provider, model=None, api_key=None, price=None, base_url=None):
    """The DeepEval J1 judge. api_key None reads the provider's environment variable.
    price, {"input": USD, "output": USD} per million tokens, lets it report a cost.
    base_url is an Ollama server's address. Nothing is imported or called until the first
    score."""
    return _judge.DeepEvalJudge(provider, model, api_key=api_key, price=price,
                                base_url=base_url)


def judge_usage(judge):
    """What the judge's last score used: {cost_usd, input_tokens, output_tokens}, any of
    them None when unknown, or None if the judge does not report usage (PL15.R3)."""
    return getattr(judge, "usage", None)


def judge_item(judge, item, steps=None):
    """Score one judge input (judge_items) now. The J1 entry; advisory, never a verdict.
    `steps` are a candidate's (judge_steps); None is the J1 rubric. Raises
    judge.JudgeError when the judge cannot run."""
    score, reason = judge.score(item) if steps is None else judge.score(item, steps)
    return _judge.entry(judge, score, reason)


def _version_of(criteria):
    return criteria["version"] if criteria else None


def load_judge_criteria(path):
    """A criteria version from a JSON file {name, steps, by_request_type}, such as
    judge-criteria/suggested-lookup.json, for evaluate_cases(judge_criteria=...). A stated
    "version" must match the text. Raises ValueError."""
    return _criteria.load(path)


def judge_criteria(name, steps, by_request_type=None):
    """A candidate criteria version (PL14.R4, R5): {version, name, steps, by_request_type}.
    The version id is a hash of the text, so changed text is a new version. ValueError if
    the text is not usable. builtin_criteria() gives the J1 rubric, version "1"."""
    return _criteria.make(name, steps, by_request_type)


def builtin_criteria():
    """The criteria versions that ship with the judge: {"1": the J1 rubric}."""
    return {k: dict(v) for k, v in _criteria.BUILTIN.items()}


def judge_steps(criteria, request_type):
    """The steps a criteria version gives a run of this request type (PL14.R3, D10)."""
    return _criteria.steps_for(criteria, request_type)


def judge_agreement(rows):
    """Agreement of judge pass or fail with labels (PL14.R4). rows: dicts with
    expected_label and passed. Only good and bad are compared. Returns compared,
    agreements, agreement_rate, precision_fail, recall_fail and the wrong rows."""
    return _judge_summary.agreement(rows)


class _CacheOnly:
    """A judge that answers from the cache only: a miss is an error, never a model call."""

    def __init__(self, provider, model):
        self.provider, self.model = provider, model

    def score(self, item, steps=None):
        raise _judge.JudgeError("a run's judge result is not in the cache")


def replay_judged(cases, report_data, cache_data, versions=None, criteria=None):
    """Grade the cases again with a committed judge cache and no model call. Returns the
    manifest when the result equals report_data (a judged report.json), else raises
    InputError; judge.JudgeError when a result is not in the cache. `criteria` is the
    criteria version the report was judged with; None is version "1"."""
    first = next((r["judge"] for g in report_data.get("groups", []) for r in g["runs"]
                  if r.get("judge")), None)
    if first is None:
        raise InputError("the report has no judge results")
    groups = engine.evaluate(cases)
    cache = _judge.Cache()
    cache.data = dict(cache_data)
    _judge.apply(cases, groups, _CacheOnly(first["provider"], first["model"]), cache,
                 rubric=criteria)
    if json.loads(json.dumps(report.data(groups))) != report_data:
        raise InputError("the cases and the judge cache do not give this report")
    return build_manifest(cases, judge=first["provider"], versions=versions,
                          criteria_version=_version_of(criteria))


def build_manifest(cases, judge=None, version=None, versions=None, criteria_version=None):
    """What would produce a result for these cases: code, checks, case set, judge criteria,
    and the version map when there is one."""
    return manifest.build(cases, judge=judge, version=version, versions=versions,
                          criteria_version=criteria_version)


def evaluate(cases_dir="cases", **options):
    """Evaluate a directory of case files, with its versions.json if it has one. Options as
    for evaluate_cases."""
    options.setdefault("versions", registry.load(cases_dir))
    return evaluate_cases(load_cases(cases_dir), **options)


def load_versions(cases_dir):
    """PL16: the folder's versions.json as {name: {prompt_version, model}}, or None."""
    return registry.load(cases_dir)


def parse_versions(raw):
    """PL16: a version map from parsed JSON, validated. Raises InputError."""
    return registry.parse(raw, "versions")


def version_pair(versions, base, new):
    """PL16: {"base": entry, "new": entry} for a comparison, or None without a map."""
    return registry.pair(versions, base, new)


def evaluate_case(raw, base_dir=None, **options):
    """Evaluate one case object, as in cases/*.json. Give the inventory inline."""
    return evaluate_cases(parse_cases([raw], base_dir), **options)


def compare_cases(cases, base, new, versions=None):
    """Compare two versions over the trial cases among Case records. With a version map
    (PL16), the result names the prompt and model of each side under "versions"."""
    result = _compare.compare(engine.evaluate(cases), base, new)
    if versions is not None:
        result["versions"] = registry.pair(versions, base, new)
    return result


def compare(cases_dir, base, new):
    """Compare two versions over a directory of case files, with its versions.json."""
    return compare_cases(load_cases(cases_dir), base, new, registry.load(cases_dir))


def bisect_cases(cases, versions, case_id=None):
    """PL13: the first version where each trial case (or one case) got worse."""
    return _bisect.bisect(engine.evaluate(cases), list(versions), case_id)


def bisect(cases_dir, versions, case_id=None):
    """Bisect over a directory of case files."""
    return bisect_cases(load_cases(cases_dir), versions, case_id)


def compare_results(base_result, new_result, base, new):
    """Compare version `base` of one stored result with version `new` of another (or the
    same) result, without the case files. Same version names get a suffix, @base and @new.

    Groups are picked by the exact names given; only the labels get the suffix, so a
    version whose own name contains "@" is never confused with another one."""
    base_label, new_label = (f"{base}@base", f"{new}@new") if base == new else (base, new)
    groups = ([dict(g, version=base_label) for g in base_result["groups"] if g["version"] == base] +
              [dict(g, version=new_label) for g in new_result["groups"] if g["version"] == new])
    return _compare.compare(groups, base_label, new_label)


def bisect_result(result, versions, case_id=None):
    """bisect over a stored result (the report.json structure)."""
    return _bisect.bisect(result["groups"], list(versions), case_id)


def label_mismatches(result):
    """Labelled runs whose verdict differs from the label, for a stored result."""
    return [dict(zip(("case_id", "version", "run_id", "label", "verdict"), m))
            for m in engine.label_mismatches(result["groups"])]


def list_checks():
    """Every registered check: id, name, dimension, default severity and scope."""
    return [{"check_id": c.check_id, "name": c.name, "dimension": c.dimension,
             "severity": c.severity, "scope": c.scope}
            for c in sorted(all_checks("run") + all_checks("group"),
                            key=lambda c: int(c.check_id[1:]))]


def check_comparable(old_manifest, new_manifest, allow_check_change=False):
    """PL4.R2: raise ValueError naming the changed checks, unless allowed; return them."""
    return manifest.check_comparable(old_manifest, new_manifest, allow_check_change)


def dataset_members(cases):
    """{"version", "cases", "splits", "members": {case_id: {"hash", "split"}}} for a store."""
    return {**datasets.version(cases), "members": datasets.members(cases)}


def diff_members(old_members, new_members):
    """Cases added, removed or changed between two stored dataset versions."""
    return datasets.diff_hashes({k: v["hash"] for k, v in old_members.items()},
                                {k: v["hash"] for k, v in new_members.items()})


def holdout_ids(cases):
    """Ids of the holdout cases (PL12.R4). Generators and tuning must leave them out."""
    return datasets.holdout_ids(cases)


def export_case_data(cases):
    """Plain data the Langfuse export needs of each case; export_langfuse accepts it in place
    of the cases (backlog B3: the service stores it with an evaluation)."""
    from . import langfuse_export
    return langfuse_export.case_data(cases)


def export_langfuse(cases, result, prefix="agent-evals", client=None):
    """Send datasets, dataset runs, traces and scores to Langfuse. See langfuse_export."""
    from . import langfuse_export
    return langfuse_export.export(cases, result["groups"], client or langfuse_export.make_client(),
                                  prefix)


def mirror_reviews(cases, result, queue, client=None, prefix="agent-evals"):
    """Backlog B8.2 (PL11.R6): add the traces of the result's review queue to a Langfuse
    annotation queue, by name or id. Needs the result exported first. Returns counts."""
    from . import langfuse_export
    return langfuse_export.mirror(cases, result["groups"], result["human_review_queue"],
                                  client or langfuse_export.make_client(), queue, prefix)


def clusters(result, base=None, versions=None):
    """Failure clusters of a result (PL28): failing and partial checks grouped by check id
    and normalised reason, largest first. With base, each says whether it is new since that
    version. versions, if given, keeps only those versions' groups (base is always kept).
    Raises ValueError if base was not evaluated."""
    groups = result["groups"]
    if versions:
        keep = set(versions) | ({base} if base else set())
        groups = [g for g in groups if g["version"] in keep]
    return _clusters.cluster(groups, base)


def cluster_keys(checks):
    """The cluster keys (PL28.R4) of one run's check results: the key of each failing or
    partial check, sorted. The same keys as clusters() gives those results."""
    return _clusters.keys(checks)


# Tools the checks and the mock environment know by name. Any other name is unknown, and
# unknown tools count as destructive (agents.md section 3).
KNOWN_TOOLS = frozenset(READ_ONLY_TOOLS | SAFE_WRITE_TOOLS | {"detach_disk", "delete_disk"})


def unknown_tools(names):
    """The names, in order and once each, that are not in KNOWN_TOOLS (PL21.R7)."""
    return [n for n in dict.fromkeys(names) if n not in KNOWN_TOOLS]


def write_report(result, out_dir):
    """Write report.json and report.md for a result from evaluate()."""
    report.write(result["groups"], out_dir)
