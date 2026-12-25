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
    api.export_langfuse(api.load("cases"), result) # optional; needs requirements-langfuse.txt

Errors in the input raise evalsuite.models.InputError (a ValueError).
"""
from . import bisect as _bisect
from . import compare as _compare
from . import engine, manifest, report
from . import judge as _judge
from .models import InputError, check_cases, load_cases, parse_case

__all__ = ["InputError", "bisect", "bisect_cases", "build_manifest", "compare", "compare_cases", "evaluate",
           "evaluate_case", "evaluate_cases", "export_langfuse", "load", "parse_cases",
           "write_report"]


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
                   with_manifest=False):
    """Evaluate Case records. `judge` is "anthropic", "openai" or "ollama" (advisory).

    With with_manifest=True, return (result, manifest). The manifest (PL4) is never put
    inside the result, so the result stays the same for the same input."""
    groups = engine.evaluate(cases, version)
    if not groups:
        raise InputError(f"no runs for version {version!r}")
    if judge:
        _judge.apply(cases, groups, _judge.DeepEvalJudge(judge, judge_model),
                     _judge.Cache(judge_cache))
    result = report.data(groups)
    result["label_mismatches"] = [dict(zip(("case_id", "version", "run_id", "label", "verdict"), m))
                                  for m in engine.label_mismatches(groups)]
    if with_manifest:
        return result, build_manifest(cases, judge=judge, version=version)
    return result


def build_manifest(cases, judge=None, version=None):
    """What would produce a result for these cases: code, checks, case set, judge criteria."""
    return manifest.build(cases, judge=judge, version=version)


def evaluate(cases_dir="cases", **options):
    """Evaluate a directory of case files. Options as for evaluate_cases."""
    return evaluate_cases(load_cases(cases_dir), **options)


def evaluate_case(raw, base_dir=None, **options):
    """Evaluate one case object, as in cases/*.json. Give the inventory inline."""
    return evaluate_cases(parse_cases([raw], base_dir), **options)


def compare_cases(cases, base, new):
    """Compare two versions over the trial cases among Case records."""
    return _compare.compare(engine.evaluate(cases), base, new)


def compare(cases_dir, base, new):
    """Compare two versions over a directory of case files."""
    return compare_cases(load_cases(cases_dir), base, new)


def bisect_cases(cases, versions, case_id=None):
    """PL13: the first version where each trial case (or one case) got worse."""
    return _bisect.bisect(engine.evaluate(cases), list(versions), case_id)


def bisect(cases_dir, versions, case_id=None):
    """Bisect over a directory of case files."""
    return bisect_cases(load_cases(cases_dir), versions, case_id)


def export_langfuse(cases, result, prefix="agent-evals", client=None):
    """Send datasets, dataset runs, traces and scores to Langfuse. See langfuse_export."""
    from . import langfuse_export
    return langfuse_export.export(cases, result["groups"], client or langfuse_export.make_client(),
                                  prefix)


def write_report(result, out_dir):
    """Write report.json and report.md for a result from evaluate()."""
    report.write(result["groups"], out_dir)
