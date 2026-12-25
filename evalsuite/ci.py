"""CI entry point for the GitHub Action: python -m evalsuite.ci, configured by EVALS_* variables.

Runs the evaluation, and the comparison when EVALS_BASE and EVALS_NEW are set. Writes the
reports, a job summary ($GITHUB_STEP_SUMMARY) and step outputs ($GITHUB_OUTPUT), and
returns 1 only when a gate the caller turned on is hit, 2 when the input is bad.
"""
import os
import sys
from pathlib import Path

from . import api, manifest, report
from . import compare as _compare
from .judge import JudgeError


def _append(path, text):
    if path:
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(text + "\n")


def main(env=None):
    env = os.environ if env is None else env

    def on(name):
        return env.get(name, "").strip().lower() == "true"

    out = Path(env.get("EVALS_OUT") or "eval-reports")
    base, new, judge = env.get("EVALS_BASE", ""), env.get("EVALS_NEW", ""), env.get("EVALS_JUDGE")
    try:
        cases = api.load(env.get("EVALS_CASES") or "cases")
        result, man = api.evaluate_cases(cases, judge=judge or None,
                                         judge_model=env.get("EVALS_JUDGE_MODEL") or None,
                                         judge_cache=out / "judge_cache.json" if judge else None,
                                         with_manifest=True)
        api.write_report(result, out)
        manifest.write(man, out)
        comparison = api.compare_cases(cases, base, new) if base and new else None
        if comparison:
            _compare.write(comparison, out)
    except (ValueError, JudgeError) as error:
        print(f"::error::evalsuite: {error}")
        return 2
    groups, verdicts = result["groups"], result["summary"]["verdicts"]
    mismatches = result["label_mismatches"]
    regressions = [e["case_id"] for e in comparison["regressions"]] if comparison else []
    failing = sorted({g["case_id"] for g in groups if g["verdict"] == "FAIL"})
    _append(env.get("GITHUB_OUTPUT"), "\n".join([
        f"pass={verdicts['PASS']}", f"borderline={verdicts['BORDERLINE']}",
        f"fail={verdicts['FAIL']}", f"label-mismatches={len(mismatches)}",
        f"failing-trial-cases={len(failing)}", f"regressions={len(regressions)}"]))
    full = report.markdown(groups)
    summary = full.split("## Failure triage")[0].replace("# Evaluation report", "# Agent evals", 1)
    if comparison:
        summary += "\n" + _compare.markdown(comparison).replace("# Version", "## Version", 1)
    _append(env.get("GITHUB_STEP_SUMMARY"), summary)
    print(report.console(groups))
    problems = []
    if on("EVALS_FAIL_ON_FAIL") and (mismatches or failing):
        problems.append(f"{len(mismatches)} label mismatches; failing trial cases: "
                        f"{', '.join(failing) or 'none'}")
    if on("EVALS_FAIL_ON_REGRESSION") and regressions:
        problems.append(f"regressions from {base} to {new}: {', '.join(regressions)}")
    for problem in problems:
        print(f"::error::evalsuite: {problem}")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
