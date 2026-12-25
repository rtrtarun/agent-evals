"""Regression bisect (PL13): the first version where a case got worse.

    bisect(groups, ["v1", "v2", "v3"])                # every trial case
    bisect(groups, ["v1", "v2", "v3"], "savings")     # one case

Versions are walked in the order given. Each step reuses compare.compare, so a
regression here means exactly what it means in a comparison report: the case's
verdict got worse. An acceptable variation (different answer, still PASS) is not
a regression (PL13.R2). Cases missing from a version are compared across the gap.
"""
from . import compare as _compare
from .report import trial_groups


def _verdicts(groups):
    return {(g["case_id"], g["version"]): g["verdict"] for g in trial_groups(groups)}


def bisect(groups, versions, case_id=None):
    """One entry per trial case, in case_id order:
    {case_id, first_bad, last_good, timeline: [{version, verdict}]}.
    first_bad is None when the case never regressed along the given versions."""
    if len(versions) < 2:
        raise ValueError("give at least two versions, oldest first")
    if len(set(versions)) != len(versions):
        raise ValueError("each version may appear only once")
    verdicts = _verdicts(groups)
    known = {v for _, v in verdicts}
    unknown = [v for v in versions if v not in known]
    if unknown:  # a typo must not read as "no regression"
        raise ValueError(f"no trial results for version {', '.join(map(repr, unknown))}")
    cases = sorted({c for c, _ in verdicts} if case_id is None else {case_id})
    if case_id is not None and not any(c == case_id for c, _ in verdicts):
        raise ValueError(f"no trial case {case_id!r}")
    pair_cache = {}

    def regressed(case, old, new):
        if (old, new) not in pair_cache:
            result = _compare.compare(groups, old, new)
            pair_cache[old, new] = {e["case_id"] for e in result["regressions"]}
        return case in pair_cache[old, new]

    out = []
    for case in cases:
        present = [v for v in versions if (case, v) in verdicts]
        entry = {"case_id": case, "first_bad": None, "last_good": None,
                 "timeline": [{"version": v, "verdict": verdicts[case, v]} for v in present]}
        for old, new in zip(present, present[1:]):
            if regressed(case, old, new):
                entry["first_bad"], entry["last_good"] = new, old
                break
        out.append(entry)
    return out


def lines(result):
    """One line per case, for the command line."""
    def timeline(entry):
        return " -> ".join(f"{t['version']} {t['verdict']}" for t in entry["timeline"])
    return [f"{e['case_id']}: " + (f"first bad {e['first_bad']} (after {e['last_good']})"
                                   if e["first_bad"] else "no regression") + f"  [{timeline(e)}]"
            for e in result]
