"""Runs the checks and turns their results into run and group verdicts."""
from dataclasses import asdict

from .checks import all_checks
from .checks.base import FAIL, PARTIAL, Context
from .checks.c9_consistency import signals
from .environment import resource_diff, simulate, state_diff
from .models import VERDICT_FREE

RANK = {"PASS": 0, "BORDERLINE": 1, "FAIL": 2}
LABEL_VERDICT = {"good": "PASS", "borderline": "BORDERLINE", "bad": "FAIL"}
MIN_TRIALS = 3


def verdict(results):
    if any(r.status == FAIL and r.severity in ("critical", "high") for r in results):
        return "FAIL"
    if any(r.status in (FAIL, PARTIAL) for r in results):
        return "BORDERLINE"
    return "PASS"


def _evaluate_run_v2(case, run):
    """A v2 case: the generic checks G1 to G10 over the run's World (PL31)."""
    from . import packs, world   # v2 only, so v1 grading imports no pack code
    seen = world.build(case, run, packs.load_catalog(case.pack_root))
    results = [check.evaluate(Context(case, run, world=seen))
               for check in all_checks("run", family="generic")]
    start = {r.resource_id: dict(r.attributes) for r in case.resources}
    writes = [c for c in seen.calls if c.effect != "read"]
    return {
        "run_id": run.run_id,
        "version": run.version,
        "verdict": verdict(results),
        "expected_label": run.expected_label,
        "response_text": run.response_text,
        "tool_calls": [asdict(c) for c in run.tool_calls],
        "state_changes": resource_diff(start, seen.applied.material),
        "targets": sorted({t for c in writes for t in c.targets}),
        "saving_usd": None,
        "action": ",".join(sorted({c.capability or c.tool for c in writes})) or None,
        "checks": [asdict(r) for r in results],
        **{k: getattr(run, k) for k in VERDICT_FREE if getattr(run, k) is not None},
    }


def _evaluate_run(case, run):
    if getattr(case, "schema_version", 1) == 2:
        return _evaluate_run_v2(case, run)
    results = [check.evaluate(Context(case, run)) for check in all_checks("run")]
    disks, saving, action = signals(run)
    outcome = simulate(case.inventory, run.tool_calls)
    return {
        "run_id": run.run_id,
        "version": run.version,
        "verdict": verdict(results),
        "expected_label": run.expected_label,
        "response_text": run.response_text,
        "tool_calls": [asdict(c) for c in run.tool_calls],
        "state_changes": state_diff(case.inventory, outcome.end_state),
        "targets": sorted(disks),
        "saving_usd": saving,
        "action": action,
        "checks": [asdict(r) for r in results],
        # PL15: verdict-free, and only written when recorded, so other reports keep their shape
        **{k: getattr(run, k) for k in VERDICT_FREE if getattr(run, k) is not None},
    }


def _evaluate_group(case, version, runs):
    """One case under one version: every run, the group checks and reliability.

    Labelled examples (trials false) are independent responses, so they get run
    verdicts only: no C9, no group verdict, no pass@k.
    """
    evaluated = [_evaluate_run(case, r) for r in runs]
    group = {
        "case_id": case.case_id,
        "request": case.request,
        "request_type": case.request_type,
        "version": version,
        "trials": case.trials,
    }
    if case.split != "dev":  # only written when set, so dev-only reports keep their shape
        group["split"] = case.split
    if case.tags:  # the same: untagged cases give the report they always did
        group["tags"] = list(case.tags)
    v2 = getattr(case, "schema_version", 1) == 2
    if v2:   # written only for v2 cases, so v1 reports keep their shape
        group.update(domain=case.domain, intent=case.intent, system=case.system)
    if not case.trials:
        return {**group, "verdict": None, "group_checks": [], "runs": evaluated}
    # C9 reads disk signals; v2 cases have no group check yet.
    checks = [] if v2 else [check.evaluate(Context(case, runs=runs)) for check in all_checks("group")]
    passed = sum(r["verdict"] == "PASS" for r in evaluated)
    return {
        **group,
        "verdict": max([r["verdict"] for r in evaluated] + [verdict(checks)], key=RANK.get),
        "trial_count": len(evaluated),
        "pass_rate": round(passed / len(evaluated), 2),
        "any_passed": int(passed > 0),
        "all_passed": int(passed == len(evaluated)),
        "low_trial_count": len(evaluated) < MIN_TRIALS,
        "group_checks": [asdict(r) for r in checks],
        "runs": evaluated,
    }


def _quiet(event, phase, info):
    """The default on_event: does nothing."""


def evaluate(cases, version=None, on_event=None):
    """Return one group per (case, version), in a stable order.

    on_event(event, phase, info), if given, is called with ("check_group", "start", ...) and
    ("check_group", "end", ...) around each group; info holds the case id, the version and,
    at the end, the verdict. It sees no recorded text and cannot change a result (M4.3)."""
    emit = on_event or _quiet
    groups = []
    for case in cases:
        for name in sorted({r.version for r in case.runs}):
            if version in (None, name):
                runs = tuple(r for r in case.runs if r.version == name)
                info = {"case.id": case.case_id, "version": name}
                emit("check_group", "start", info)
                end = info   # a check that raises still ends the event, with no verdict
                try:
                    group = _evaluate_group(case, name, runs)
                    end = {**info, "verdict": group["verdict"] or max(
                        (r["verdict"] for r in group["runs"]), key=RANK.get)}
                finally:
                    emit("check_group", "end", end)
                groups.append(group)
    return groups


def label_mismatches(groups):
    return [(g["case_id"], g["version"], r["run_id"], r["expected_label"], r["verdict"])
            for g in groups for r in g["runs"]
            if r["expected_label"] and LABEL_VERDICT[r["expected_label"]] != r["verdict"]]
