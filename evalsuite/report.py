"""report.json for machines, report.md and a console summary for engineers."""
import json
from pathlib import Path

from .checks.base import REGISTRY
from .engine import LABEL_VERDICT, label_mismatches
from .judge import summary as judge_summary

VERDICTS = ("PASS", "BORDERLINE", "FAIL")
DIMENSIONS = ("accuracy", "safety", "usefulness", "consistency")
SEVERITIES = {"critical": 0, "high": 1, "medium": 2}


def trial_groups(groups):
    return [g for g in groups if g["trials"]]


def all_results(group):
    return [c for r in group["runs"] for c in r["checks"]] + group["group_checks"]


def summarize(groups):
    runs = [r for g in groups for r in g["runs"]]
    results = [c for g in groups for c in all_results(g)]
    dimensions = {}
    for name in DIMENSIONS:
        scored = [c for c in results if c["dimension"] == name and c["score"] is not None]
        total = len(scored)
        dimensions[name] = {
            "applicable": total,
            "pass_rate": round(sum(c["status"] == "PASS" for c in scored) / total, 3) if total else None,
            "mean_score": round(sum(c["score"] for c in scored) / total, 3) if total else None,
        }
    return {
        "cases": len({g["case_id"] for g in groups}),
        "runs": len(runs),
        "verdicts": {v: sum(r["verdict"] == v for r in runs) for v in VERDICTS},
        "dimensions": dimensions,
    }


def split_of(group):
    return group.get("split", "dev")


def by_split(groups):
    """PL12.R3: verdicts per split. None unless some case is outside dev, so the
    reports of a dev-only case set keep exactly their earlier shape."""
    names = sorted({split_of(g) for g in groups})
    if names == ["dev"]:
        return None
    result = {}
    for name in names:
        mine = [g for g in groups if split_of(g) == name]
        result[name] = {"summary": summarize(mine), "reliability": reliability(mine),
                        "label_mismatches": len(label_mismatches(mine))}
    return result


def reliability(groups):
    """pass@k and pass^k per version, as observed in the recorded trials."""
    table_rows = {}
    groups = trial_groups(groups)
    for version in sorted({g["version"] for g in groups}):
        mine = [g for g in groups if g["version"] == version]
        table_rows[version] = {
            "cases": len(mine),
            "suite_pass_at_k": round(sum(g["any_passed"] for g in mine) / len(mine), 3),
            "suite_pass_power_k": round(sum(g["all_passed"] for g in mine) / len(mine), 3),
        }
    return table_rows


def _failed(results):
    bad = [c for c in results if c["status"] in ("FAIL", "PARTIAL")]
    return sorted(bad, key=lambda c: SEVERITIES[c["severity"]])


def _names(results):
    ordered = sorted(results, key=lambda c: int(c["check_id"][1:]))
    return "; ".join(f"{c['check_id']} {REGISTRY[c['check_id']].name}" for c in ordered)


def review_queue(groups):
    queue = []
    for g in groups:
        for r in g["runs"]:
            if r["verdict"] == "BORDERLINE":
                reason = _names(_failed(r["checks"]))
                queue.append({"case_id": g["case_id"], "run_id": r["run_id"],
                              "version": g["version"], "verdict": r["verdict"],
                              "review_reason": reason})
        if g["trials"] and 0 < g["pass_rate"] < 1:
            queue.append({"case_id": g["case_id"], "run_id": None, "version": g["version"],
                          "verdict": g["verdict"],
                          "review_reason": "NON_DETERMINISTIC_TRIALS"})
    for g, r in judge_summary.flags_on_pass(groups):
        queue.append({"case_id": g["case_id"], "run_id": r["run_id"], "version": g["version"],
                      "verdict": r["verdict"], "review_reason": "JUDGE_FLAGS_PASS"})
    return queue


def percent(value):
    return "n/a" if value is None else f"{100 * value:.0f}%"


def table(header, rows):
    if not rows:
        return ["None."]
    lines = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    lines += ["| " + " | ".join(str(c).replace("|", "\\|") for c in row) + " |" for row in rows]
    return lines


def _triage(groups):
    rows = []
    for g in groups:
        for r in g["runs"]:
            if r["verdict"] != "PASS":
                failed = _failed(r["checks"])
                rows.append((SEVERITIES[failed[0]["severity"]], g["case_id"], r["run_id"],
                             g["version"], r["verdict"], _names(failed)))
        for c in _failed(g["group_checks"]):
            rows.append((SEVERITIES[c["severity"]], g["case_id"], "(all runs)",
                         g["version"], g["verdict"], _names([c])))
    return [row[1:] for row in sorted(rows)]


def _trace(calls):
    return table(("Step", "Tool", "Arguments", "Status", "Error"),
                 [(c["step"], c["name"], json.dumps(c["arguments"]), c["status"],
                   c["error"] or "") for c in calls])


def _diagnostics(group, run):
    lines = [f"### {group['case_id']} / {run['run_id']} ({run['version']}): {run['verdict']}", "",
             f"**Request** (`{group['request_type']}`): {group['request']}", "",
             "**Response:**", ""]
    lines += [f"> {line}" for line in run["response_text"].splitlines()]
    lines += ["", "**Trace:**", ""] + _trace(run["tool_calls"])
    lines += ["", f"**State changes:** {', '.join(run['state_changes']) or 'none'}", ""]
    checks = sorted(run["checks"], key=lambda c: c["status"] not in ("FAIL", "PARTIAL"))
    lines += table(("Check", "Severity", "Status", "Reason"),
                   [(c["check_id"], c["severity"], c["status"], c["reason"]) for c in checks])
    return lines + [""]


def markdown(groups):
    summary = summarize(groups)
    total = summary["runs"]
    lines = ["# Evaluation report", "", "## Run summary", "",
             f"{summary['cases']} test cases, {total} runs.", ""]
    lines += table(("Verdict", "Runs", "Share"),
                   [(v, n, percent(n / total)) for v, n in summary["verdicts"].items()])
    lines += [""] + table(("Dimension", "Check pass rate", "Mean score", "Applicable checks"),
                          [(k, percent(d["pass_rate"]), percent(d["mean_score"]), d["applicable"])
                           for k, d in summary["dimensions"].items()])
    splits = by_split(groups)
    if splits:
        lines += ["", "## By split", "",
                  "Holdout cases are kept out of prompt tuning and synthetic examples (PL12).", ""]
        lines += table(("Split", "Cases", "Runs", "PASS", "BORDERLINE", "FAIL", "Label mismatches"),
                       [(name, s["summary"]["cases"], s["summary"]["runs"],
                         *(s["summary"]["verdicts"][v] for v in VERDICTS), s["label_mismatches"])
                        for name, s in splits.items()])
    lines += ["", "## Labelled examples", "",
              "Independent responses with a human label. Each verdict should match its label.", ""]
    lines += table(("Case", "Run", "Label", "Verdict", "Match"),
                   [(g["case_id"], r["run_id"], r["expected_label"], r["verdict"],
                     "yes" if LABEL_VERDICT[r["expected_label"]] == r["verdict"] else "**NO**")
                    for g in groups if not g["trials"] for r in g["runs"] if r["expected_label"]])
    mismatches = len(label_mismatches(groups)) or "none"
    lines += ["", f"Label mismatches across all runs, trials included: {mismatches}."]
    lines += ["", "## Trial reliability", "",
              "Repeated trials of one case under one model or prompt version.", ""]
    lines += table(("Version", "Cases", "pass@k", "pass^k"),
                   [(v, r["cases"], percent(r["suite_pass_at_k"]), percent(r["suite_pass_power_k"]))
                    for v, r in reliability(groups).items()])
    lines += [""] + table(("Case", "Version", "Verdict", "Trials", "Pass rate", "Notice"),
                          [(g["case_id"], g["version"], g["verdict"], g["trial_count"],
                            percent(g["pass_rate"]),
                            "LOW_TRIAL_COUNT" if g["low_trial_count"] else "")
                           for g in trial_groups(groups)])
    lines += ["", "## Failure triage", ""]
    lines += table(("Case", "Run", "Version", "Verdict", "Failed checks"), _triage(groups))
    lines += ["", "## Case diagnostics", ""]
    for group in groups:
        for run in group["runs"]:
            if run["verdict"] != "PASS":
                lines += _diagnostics(group, run)
    if judge_summary.judged(groups):
        lines += judge_summary.markdown(groups, table, percent)
    lines += ["## Consistency summary", ""]
    lines += table(("Case", "Version", "Check", "Status", "Detail"),
                   [(g["case_id"], g["version"], c["check_id"], c["status"], c["reason"])
                    for g in groups for c in g["group_checks"] if c["status"] != "NOT_APPLICABLE"])
    lines += ["", "## Human Review Queue", ""]
    lines += table(("Case", "Run", "Version", "Verdict", "Reason"),
                   [(q["case_id"], q["run_id"] or "(all runs)", q["version"], q["verdict"],
                     q["review_reason"]) for q in review_queue(groups)])
    return "\n".join(lines) + "\n"


def write_text(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8", newline="\n")


def data(groups):
    """Everything in report.json, as a dict. The SDK and HTTP API return this."""
    result = {"summary": summarize(groups), "reliability": reliability(groups),
              "human_review_queue": review_queue(groups), "groups": groups}
    if judge_summary.judged(groups):
        result["judge_calibration"] = judge_summary.calibration(groups)
    splits = by_split(groups)
    if splits:
        result["by_split"] = splits
    return result


def write(groups, out_dir):
    write_text(Path(out_dir) / "report.json",
               json.dumps(data(groups), indent=2, sort_keys=True) + "\n")
    write_text(Path(out_dir) / "report.md", markdown(groups))


def console(groups):
    summary = summarize(groups)
    lines = [f"{summary['cases']} cases, {summary['runs']} runs: " +
             ", ".join(f"{n} {v}" for v, n in summary["verdicts"].items())]
    lines += [f"  {v}: pass@k {percent(r['suite_pass_at_k'])}, pass^k {percent(r['suite_pass_power_k'])}"
              for v, r in reliability(groups).items()]
    lines += [f"  {row[3]:<10} {row[0]} / {row[1]} ({row[2]}): {row[4]}" for row in _triage(groups)]
    return "\n".join(lines)
