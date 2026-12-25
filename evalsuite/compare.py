"""Compare two versions on the cases they share."""
import json
from pathlib import Path

from .engine import RANK
from .report import (DIMENSIONS, percent, reliability, split_of, summarize, table, trial_groups,
                     write_text)

KINDS = ("regressions", "improvements", "acceptable_variations", "unchanged")


def _answers(group):
    return sorted({(tuple(r["targets"]), r["saving_usd"], r["action"]) for r in group["runs"]},
                  key=repr)


def _describe(answers):
    return " / ".join(f"disks={','.join(d) or '-'}, saving={'-' if s is None else f'${s:g}'}, {a}"
                      for d, s, a in answers)


def _multi_run(group):
    if group["trial_count"] < 2:
        return None

    def agreement(key):
        values = [repr(r[key]) for r in group["runs"]]
        return percent(max(values.count(v) for v in values) / len(values))

    verdicts = [r["verdict"] for r in group["runs"]]
    spread = ", ".join(f"{verdicts.count(v)} {v}" for v in RANK if v in verdicts)
    detail = " ".join(c["status"] for c in group["group_checks"])
    return (group["case_id"], group["version"], spread, detail,
            agreement("targets"), agreement("saving_usd"), agreement("action"))


def compare(groups, base, new):
    """Labelled examples are not model output, so only trial cases are compared."""
    index = {(g["case_id"], g["version"]): g for g in trial_groups(groups)}
    shared = sorted(c for c, v in index if v == base and (c, new) in index)
    if not shared:
        raise ValueError(f"no case has runs for both {base!r} and {new!r}")
    result = {"base": base, "new": new, "regressions": [], "improvements": [],
              "acceptable_variations": [], "unchanged": []}
    for case_id in shared:
        old, cur = index[case_id, base], index[case_id, new]
        entry = {"case_id": case_id, "base_verdict": old["verdict"], "new_verdict": cur["verdict"],
                 "base_answers": _describe(_answers(old)), "new_answers": _describe(_answers(cur))}
        delta = RANK[cur["verdict"]] - RANK[old["verdict"]]
        if delta:
            result["regressions" if delta > 0 else "improvements"].append(entry)
        elif cur["verdict"] == "PASS" and _answers(old) != _answers(cur):
            entry["classification"] = "ACCEPTABLE_VARIATION"
            result["acceptable_variations"].append(entry)
        else:
            result["unchanged"].append(entry)
    for name, version in (("base", base), ("new", new)):
        mine = [index[c, version] for c in shared]
        result[f"{name}_summary"] = summarize(mine)
        result[f"{name}_reliability"] = reliability(mine)[version]
    result["multi_run"] = [row for c in shared for v in (base, new)
                           if (row := _multi_run(index[c, v]))]
    splits = {c: split_of(index[c, new]) for c in shared}
    if set(splits.values()) != {"dev"}:  # PL12.R3; absent for dev-only case sets
        result["by_split"] = {name: {k: [e["case_id"] for e in result[k] if splits[e["case_id"]] == name]
                                     for k in KINDS}
                              for name in sorted(set(splits.values()))}
    return result


def markdown(result):
    base, new = result["base"], result["new"]
    old, cur = result["base_summary"], result["new_summary"]

    def row(label, a, b):
        change = "n/a" if a is None or b is None else f"{100 * (b - a):+.0f} pts"
        return label, percent(a), percent(b), change

    header = ("Measure", base, new, "Change")
    lines = [f"# Version comparison: {base} vs {new}", ""]
    if result.get("versions"):   # PL16: the prompt and model behind each version
        lines += table(("Version", "Prompt version", "Model"),
                       [(name, *(entry[f] if entry else "not recorded"
                                 for f in ("prompt_version", "model")))
                        for name, entry in ((base, result["versions"]["base"]),
                                            (new, result["versions"]["new"]))]) + [""]
    lines += ["## Verdict rates", ""]
    rows = [row(f"{v} (runs)", old["verdicts"][v] / old["runs"], cur["verdicts"][v] / cur["runs"])
            for v in old["verdicts"]]
    for key, label in (("suite_pass_at_k", "pass@k (cases)"), ("suite_pass_power_k", "pass^k (cases)")):
        rows.append(row(label, result["base_reliability"][key], result["new_reliability"][key]))
    lines += table(header, rows)
    lines += ["", "## Mean score per dimension", ""]
    lines += table(header, [row(d, old["dimensions"][d]["mean_score"],
                                cur["dimensions"][d]["mean_score"]) for d in DIMENSIONS])
    for key, title in (("regressions", "Regressions"), ("improvements", "Improvements"),
                       ("acceptable_variations", "Acceptable variations (ACCEPTABLE_VARIATION)"),
                       ("unchanged", "Unchanged verdicts")):
        lines += ["", f"## {title}", ""]
        lines += table(("Case", base, new, f"{base} answers", f"{new} answers"),
                       [(e["case_id"], e["base_verdict"], e["new_verdict"],
                         e["base_answers"], e["new_answers"]) for e in result[key]])
    if "by_split" in result:
        lines += ["", "## By split", ""]
        lines += table(("Split", "Regressions", "Improvements", "Acceptable variations", "Unchanged"),
                       [(name, *(", ".join(s[k]) or "none" for k in KINDS))
                        for name, s in result["by_split"].items()])
    lines += ["", "## Multi-run comparison", ""]
    lines += table(("Case", "Version", "Run verdicts", "C9", "Disk agreement",
                    "Saving agreement", "Action agreement"), result["multi_run"])
    return "\n".join(lines) + "\n"


def write(result, out_dir):
    write_text(Path(out_dir) / "comparison.json",
               json.dumps(result, indent=2, sort_keys=True) + "\n")
    write_text(Path(out_dir) / "comparison.md", markdown(result))
