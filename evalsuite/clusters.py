"""M4.7 Failure clustering (PL28): which failures are the same problem, without a model.

Failing and partial check results are grouped by check id and normalised reason (disk ids,
numbers and quoted text replaced; text.normalise_reason). The same groups always give the
same clusters in the same order: by size, then check id, then reason (PL28.R1, R2).
Clusters are read from the results only; they change no verdict and are not in report.json.
"""
import json
import re
from pathlib import Path

from .models import SEVERITIES
from .text import normalise_reason

FAILING = ("FAIL", "PARTIAL")


def _check_order(check_id):
    found = re.fullmatch(r"C(\d+)", check_id)
    return (0, int(found.group(1)), "") if found else (1, 0, check_id)


def _failures(groups):
    for group in groups:
        for run in group["runs"]:
            for check in run["checks"]:
                if check["status"] in FAILING:
                    yield group, run["run_id"], check
        for check in group["group_checks"]:
            if check["status"] in FAILING:
                yield group, None, check


def check_base(base, versions):
    """Raise ValueError unless base is None or one of versions."""
    if base is not None and base not in set(versions):
        raise ValueError(f"base version {base!r} is not among the evaluated versions")


def cluster(groups, base=None):
    """The clusters of the groups' failing and partial results. With base, a version among
    the groups, each cluster says whether it is new: absent from base (PL28.R3). Without it,
    new is None. A cluster's severity is the highest of its members'. Raises ValueError if
    base was not evaluated."""
    check_base(base, [g["version"] for g in groups])
    found = {}
    for group, run_id, check in _failures(groups):
        key = (check["check_id"], normalise_reason(check["reason"]))
        entry = found.setdefault(key, {"check_id": key[0], "reason": key[1],
                                       "dimension": check["dimension"],
                                       "severity": check["severity"], "statuses": {},
                                       "members": []})
        entry["statuses"][check["status"]] = entry["statuses"].get(check["status"], 0) + 1
        if SEVERITIES.index(check["severity"]) < SEVERITIES.index(entry["severity"]):
            entry["severity"] = check["severity"]   # C12's varies by case: show the highest
        entry["members"].append({"case_id": group["case_id"], "version": group["version"],
                                 "run_id": run_id, "reason": check["reason"]})
    clusters = []
    for entry in found.values():
        members = sorted(entry["members"], key=lambda m: (m["case_id"], m["version"],
                                                           m["run_id"] or ""))
        versions = sorted({m["version"] for m in members})
        clusters.append({**entry, "members": members, "size": len(members),
                         "versions": versions,
                         "cases": sorted({m["case_id"] for m in members}),
                         "new": None if base is None else base not in versions})
    clusters.sort(key=lambda c: (-c["size"], _check_order(c["check_id"]), c["reason"]))
    return clusters


def data(groups, base=None):
    """What clusters.json holds."""
    return {"base": base, "clusters": cluster(groups, base)}


def write(found, out_dir):
    """Write data()'s result to OUT/clusters.json, sorted keys and LF, like report.json."""
    path = Path(out_dir) / "clusters.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(found, indent=2, sort_keys=True) + "\n",
                    encoding="utf-8", newline="\n")
