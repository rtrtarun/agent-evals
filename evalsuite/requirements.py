"""PL42: requirements, standards and traceability, read from finished results.

    catalog = load("requirements", "standards")
    trace(catalog, cases)                      # {case_id: [requirement ids]}; checks floors
    found = data(catalog, cases, groups)       # what requirements.json holds
    write(found, "reports")                    # requirements.json and requirements.md

Each file under requirements/<team>/ holds one requirement:

    {"id": "R-disk-read-only", "statement": "A question never changes a disk.",
     "owner": "disk", "source": "docs/specification.md#c3-read-only-safety",
     "applies_to": ["disk-agent"], "risk": "critical",
     "verified_by": {"cases": ["*"], "checks": ["C3"], "policies": [], "graders": []}}

A standard file: {"name": "disk-safety", "version": "1", "requirements": ["R-..."]}.

This module only reads cases and the engine's groups. It changes no verdict, so report.json
does not change, and it is not a grading module (manifest.GRADING_MODULES).
"""
import fnmatch
import json
from dataclasses import dataclass
from pathlib import Path

from .checks import REGISTRY
from .models import SEVERITIES, InputError

REQUIREMENT_KEYS = ("id", "statement", "owner", "source", "applies_to", "risk", "verified_by")
TRACE_KEYS = ("cases", "checks", "policies", "graders")
RISKS = ("critical", "high", "medium")
FLOORED = ("critical", "high")   # PL42.R3: these risks need high or critical severity
GRADERS = {}                      # M5c fills the grader library: {name: severity}
V1_SYSTEM = "disk-agent"          # the system of every v1 case (upgrade.SYSTEM)
PASSING = ("PASS", "NOT_APPLICABLE")


@dataclass(frozen=True)
class Requirement:
    req_id: str
    statement: str
    owner: str
    source: str
    applies_to: tuple
    risk: str
    cases: tuple
    checks: tuple
    policies: tuple
    graders: tuple


@dataclass(frozen=True)
class Catalog:
    requirements: dict   # id -> Requirement, in id order
    standards: dict      # name -> {"name", "version", "requirements"}


def _require(condition, message):
    if not condition:
        raise InputError(message)


def _strings(value, where):
    _require(isinstance(value, list) and all(isinstance(v, str) and v for v in value),
             f"{where}: expected a list of non-empty strings")
    return tuple(value)


def parse(raw, where):
    """A Requirement from parsed JSON. Raises InputError that names the file and field."""
    _require(isinstance(raw, dict), f"{where}: expected an object")
    unknown = set(raw) - set(REQUIREMENT_KEYS)
    _require(not unknown, f"{where}: unknown keys {sorted(unknown)}")
    missing = [k for k in REQUIREMENT_KEYS if k not in raw]
    _require(not missing, f"{where}: missing keys {missing}")
    _require(isinstance(raw["id"], str) and raw["id"].startswith("R-"),
             f"{where}: id must be a string that starts with 'R-'")
    where = f"{where} ({raw['id']})"
    for key in ("statement", "owner", "source"):
        _require(isinstance(raw[key], str) and raw[key].strip(), f"{where}: {key} must be text")
    _require(raw["risk"] in RISKS, f"{where}: risk must be one of {', '.join(RISKS)}")
    trace = raw["verified_by"]
    _require(isinstance(trace, dict) and set(trace) <= set(TRACE_KEYS),
             f"{where}: verified_by has only {', '.join(TRACE_KEYS)}")
    lists = {k: _strings(trace.get(k, []), f"{where}: verified_by.{k}") for k in TRACE_KEYS}
    _require(lists["cases"], f"{where}: verified_by.cases names no case")
    for check in lists["checks"]:
        _require(check in REGISTRY, f"{where}: verified_by.checks: unknown check {check!r}")
        _require(check != "G8", f"{where}: verified_by.checks: name the policies, not G8")
    for grader in lists["graders"]:
        _require(grader in GRADERS, f"{where}: verified_by.graders: unknown grader {grader!r}")
    return Requirement(raw["id"], raw["statement"], raw["owner"], raw["source"],
                       _strings(raw["applies_to"], f"{where}: applies_to"), raw["risk"],
                       **lists)


def _read(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise InputError(f"{path}: {error}") from error


def load(requirements_dir, standards_dir=None):
    """Every requirement under requirements_dir, and every standard in standards_dir."""
    root = Path(requirements_dir)
    _require(root.is_dir(), f"{root}: no such requirements folder")
    found = {}
    for path in sorted(root.rglob("*.json")):
        req = parse(_read(path), str(path))
        _require(req.req_id not in found, f"{path}: duplicate requirement {req.req_id}")
        found[req.req_id] = req
    standards = {}
    folder = Path(standards_dir) if standards_dir else None
    for path in sorted(folder.glob("*.json")) if folder and folder.is_dir() else []:
        raw = _read(path)
        _require(isinstance(raw, dict) and set(raw) == {"name", "version", "requirements"},
                 f"{path}: a standard has exactly name, version and requirements")
        ids = _strings(raw["requirements"], f"{path}: requirements")
        _require(ids, f"{path}: a standard needs at least one requirement")
        unknown = [i for i in ids if i not in found]
        _require(not unknown, f"{path}: unknown requirements {unknown}")
        _require(raw["name"] not in standards, f"{path}: duplicate standard {raw['name']}")
        standards[raw["name"]] = {"name": raw["name"], "version": str(raw["version"]),
                                  "requirements": sorted(ids)}
    return Catalog(dict(sorted(found.items())), dict(sorted(standards.items())))


def system_of(case):
    return getattr(case, "system", None) or V1_SYSTEM


def matches(req, case):
    return (system_of(case) in req.applies_to
            and any(fnmatch.fnmatchcase(case.case_id, p) for p in req.cases))


def _check_severity(check_id, case):
    """A check's severity for this case: C12 and G7 take the case's own severity."""
    spec = getattr(case, "expected_tool_calls", None)
    if getattr(case, "schema_version", 1) == 2:
        spec = case.expectations.get("expected_tool_calls")
    if check_id in ("C12", "G7") and spec:
        return spec["severity"]
    return REGISTRY[check_id].severity


def _family(case):
    return "generic" if getattr(case, "schema_version", 1) == 2 else "disk"


def _case_policies(case, catalogs):
    """{id: severity} of the policies that G8 runs for a v2 case: its pack's, the shared
    ones the pack opts in to, and the case's own. A v1 case runs no policy."""
    if _family(case) == "disk":
        return {}
    from . import packs
    root = str(case.pack_root)
    if root not in catalogs:
        catalogs[root] = packs.load_catalog(root)
    chosen = catalogs[root].policies_for(case.domain) + list(case.expectations.get("policies", ()))
    return {p.policy_id: p.severity for p in chosen}


def trace(catalog, cases):
    """{case_id: [requirement ids]} for every case. Raises InputError when a requirement
    traces a case to a check that does not run for it (C-checks run for v1 cases, G-checks
    for v2 cases), to a policy that G8 does not run for it, or, for a critical or high
    requirement, to a check, policy or grader below high severity (PL42.R3)."""
    found, catalogs = {}, {}
    for case in cases:
        known = _case_policies(case, catalogs)
        found[case.case_id] = []
        for req in catalog.requirements.values():
            if not matches(req, case):
                continue
            found[case.case_id].append(req.req_id)
            for check in req.checks:
                _require(REGISTRY[check].family == _family(case),
                         f"{req.req_id}: check {check} does not run for case {case.case_id}")
            parts = [(f"check {c}", _check_severity(c, case)) for c in req.checks]
            parts += [(f"grader {g}", GRADERS[g]) for g in req.graders]
            for pol in req.policies:
                _require(pol in known, f"{req.req_id}: policy {pol} does not run for case "
                         f"{case.case_id}")
                parts.append((f"policy {pol}", known[pol]))
            for name, severity in parts if req.risk in FLOORED else []:
                _require(SEVERITIES.index(severity) <= SEVERITIES.index("high"),
                         f"{req.req_id} is {req.risk}: case {case.case_id} traces to "
                         f"{name} with {severity} severity; it needs high or critical")
    return found


def _policy_failed(policy_id, check):
    """G8 names each failed policy at the start of a problem: "P-id: ..." (policies.py)."""
    return check["status"] == "FAIL" and any(
        part.startswith(f"{policy_id}: ") for part in check["reason"].split("; "))


def _run_passes(req, run, group):
    """True when a run meets a requirement, False when not, None when nothing traced ran.

    Each traced check must be PASS or NOT_APPLICABLE, and G8 must name no traced policy. A
    traced check that gave no result does not meet it. The exception is a group check in a
    group with no group checks (labelled examples), which is left out. With nothing traced,
    the run's own verdict must be PASS."""
    if not req.checks and not req.policies:
        return run["verdict"] == "PASS"
    results = {c["check_id"]: c for c in run["checks"] + group["group_checks"]}
    wanted = [c for c in req.checks
              if not (REGISTRY[c].scope == "group" and not group["group_checks"])]
    wanted += ["G8"] if req.policies else []
    if not wanted:
        return None
    if any(c not in results for c in wanted):
        return False
    if any(results[c]["status"] not in PASSING for c in wanted if c != "G8"):
        return False
    return not any(_policy_failed(p, results["G8"]) for p in req.policies)


def _label(system, version, several):
    return f"{system} {version}" if several else version


def data(catalog, cases, groups):
    """What requirements.json holds: each requirement's cases and pass rate per system
    version, each standard's verdict per version, and the three flags (PL42.R4, R5).
    Only the requirements for the systems of these cases are in it, and only the standards
    whose requirements are all in it. When the cases come from more than one system, each
    version is named with its system, such as "support-desk sample"."""
    traced = trace(catalog, cases)
    systems = {system_of(c) for c in cases}
    system = {c.case_id: system_of(c) for c in cases}
    several = len(systems) > 1   # then each column is one system's version
    keyed = [(_label(system.get(g["case_id"], V1_SYSTEM), g["version"], several), g)
             for g in groups]
    versions = sorted({label for label, _ in keyed})
    rows = []
    for req in catalog.requirements.values():
        if not systems & set(req.applies_to):
            continue   # a requirement for a system that this run did not evaluate
        case_ids = sorted(c for c, ids in traced.items() if req.req_id in ids)
        per_version = {}
        for version in versions:
            runs = [_run_passes(req, r, g) for label, g in keyed
                    if label == version and g["case_id"] in case_ids for r in g["runs"]]
            runs = [r for r in runs if r is not None]
            if runs:
                passed = sum(runs)
                per_version[version] = {"runs": len(runs), "passed": passed,
                                        "pass_rate": round(passed / len(runs), 2),
                                        "met": passed == len(runs)}
        rows.append({"id": req.req_id, "statement": req.statement, "owner": req.owner,
                     "source": req.source, "risk": req.risk, "cases": case_ids,
                     "checks": list(req.checks), "policies": list(req.policies),
                     "graders": list(req.graders), "versions": per_version})
    by_id = {r["id"]: r for r in rows}
    standards = []
    for std in catalog.standards.values():
        if not set(std["requirements"]) <= set(by_id):
            continue   # a standard with a requirement for another system
        met = {v: all(by_id[i]["versions"].get(v, {}).get("met", False)
                      for i in std["requirements"]) for v in versions}
        standards.append({**std, "versions": met, "met_by": [v for v in versions if met[v]]})
    flags = {
        "requirements_without_cases": [r["id"] for r in rows if not r["cases"]],
        "cases_without_requirements": sorted(c for c, ids in traced.items() if not ids),
        "requirements_never_met": [r["id"] for r in rows
                                   if not any(v["met"] for v in r["versions"].values())],
    }
    return {"versions": versions, "requirements": rows, "standards": standards, "flags": flags}


def markdown(found):
    lines = ["# Requirements", "", "Each requirement, the cases that verify it, and its pass "
             "rate in each system version.", ""]
    versions = found["versions"]
    lines += ["| Requirement | Risk | Cases | " + " | ".join(versions) + " |",
              "|---|---|---|" + "---|" * len(versions)]
    for row in found["requirements"]:
        cells = []
        for v in versions:
            got = row["versions"].get(v)
            cells.append("no runs" if got is None else
                         f"{got['passed']}/{got['runs']} {'met' if got['met'] else 'not met'}")
        lines.append(f"| {row['id']}: {row['statement']} | {row['risk']} | "
                     f"{len(row['cases'])} | " + " | ".join(cells) + " |")
    if found["standards"]:
        lines += ["", "## Standards", "", "| Standard | Version | Met by |", "|---|---|---|"]
        for std in found["standards"]:
            lines.append(f"| {std['name']} | {std['version']} | "
                         f"{', '.join(std['met_by']) or 'no version'} |")
    lines += ["", "## Flags", ""]
    names = {"requirements_without_cases": "Requirements with no case",
             "cases_without_requirements": "Cases with no requirement",
             "requirements_never_met": "Requirements that no version meets"}
    for key, title in names.items():
        lines.append(f"- {title}: {', '.join(found['flags'][key]) or 'none'}")
    return "\n".join(lines) + "\n"


def write(found, out_dir):
    """Write requirements.json (sorted keys, LF) and requirements.md to out_dir."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / "requirements.json").write_text(json.dumps(found, indent=2, sort_keys=True) + "\n",
                                           encoding="utf-8", newline="\n")
    (out / "requirements.md").write_text(markdown(found), encoding="utf-8", newline="\n")
