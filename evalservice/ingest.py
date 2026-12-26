"""Load a report folder into Postgres: python -m evalservice ingest reports/ --cases cases

Reads report.json and manifest.json (written by python -m evalsuite run), and
comparison.json if present. The evaluation id comes from the manifest, so loading the
same files again stores nothing new. A judged folder committed without its manifest, such
as reports/judge-ollama, is graded again from its judge_cache.json with no model call, and
stored only if that gives the same report (PL14.R1). store() is shared with POST /api/v1/evaluations
(M2.1): it writes under the caller's tenant context, so row-level security checks each row.
"""
import hashlib
import json
from pathlib import Path

from evalsuite import api
from evalsuite.judge import JudgeError

from . import scoped


class IngestError(Exception):
    """The files cannot be stored: missing, inconsistent, or in conflict with the store."""


def _canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def _sha(value):
    return hashlib.sha256(_canonical(value).encode("utf-8")).hexdigest()


def evaluation_id(manifest):
    """First 12 hex characters of the sha256 of the manifest (it includes the version filter)."""
    return _sha(manifest)[:12]


def _read(folder, name, required=True):
    path = Path(folder) / name
    if not path.exists():
        if required:
            raise IngestError(f"{path} is missing; run python -m evalsuite run first")
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except ValueError as error:
        raise IngestError(f"{path}: not JSON: {error}") from error


def load(reports_dir, cases_dir):
    """Read and cross-check the files. Returns what store() needs."""
    report = _read(reports_dir, "report.json")
    manifest = _read(reports_dir, "manifest.json", required=False)
    comparison = _read(reports_dir, "comparison.json", required=False)
    cases = api.load(cases_dir)
    if manifest is None:
        manifest = _replayed(reports_dir, cases_dir, cases, report)
    dataset = api.dataset_members(cases)
    if dataset["version"] != manifest.get("case_set_hash"):
        raise IngestError(f"the cases in {cases_dir} are not the ones that produced this report "
                          "(case_set_hash differs); ingest with the matching --cases folder")
    report = dict(report, label_mismatches=api.label_mismatches(report))
    notes = []
    if comparison is not None:
        base, new = comparison["base"], comparison["new"]
        again = api.compare_results(report, report, base, new)
        pair = api.version_pair(manifest.get("versions"), base, new)   # PL16
        if pair is not None:
            again["versions"] = pair
        if _canonical(again) != _canonical(comparison):
            notes.append("comparison.json does not match report.json and was not stored")
            comparison = None
    return {"report": report, "manifest": manifest, "comparison": comparison,
            "dataset": dataset, "notes": notes, "judge_items": api.judge_items(cases),
            "export_items": api.export_case_data(cases)}


def _replayed(folder, cases_dir, cases, report):
    """The manifest of a judged report kept without one: grade the cases again with the
    folder's judge cache (no model call); the result must equal report.json."""
    cache = _read(folder, "judge_cache.json", required=False)
    if cache is None:
        _read(folder, "manifest.json")   # raises: the manifest is missing
    try:
        return api.replay_judged(cases, report, cache, api.load_versions(cases_dir))
    except (ValueError, JudgeError) as error:
        raise IngestError(f"{folder} has no manifest.json, and replaying its judge cache "
                          f"failed: {error}") from error


def _judge_inputs(tenant, eid, report, items):
    """Rows of judge_inputs for the runs in the report (M4.1): what a judge job reads."""
    stored = {(g["case_id"], g["version"], r["run_id"]) for g in report["groups"]
              for r in g["runs"]}
    return [(tenant, eid, i["case_id"], i["version"], i["run_id"], _canonical(i["item"]))
            for i in items if (i["case_id"], i["version"], i["run_id"]) in stored]


def _rows(tenant, eid, report):
    runs, checks, judges = [], [], []
    mismatched = {(m["case_id"], m["version"], m["run_id"]) for m in report["label_mismatches"]}
    for group in report["groups"]:
        key = (tenant, eid, group["case_id"], group["version"])
        split = group.get("split", "dev")
        for run in group["runs"]:
            runs.append((*key, run["run_id"], group["request"], group["request_type"], split,
                         group["trials"], run["verdict"], run["expected_label"],
                         (group["case_id"], group["version"], run["run_id"]) in mismatched,
                         _canonical(run), list(group.get("tags", []))))
            checks += [(*key, run["run_id"], c["check_id"], c["dimension"], c["severity"],
                        c["status"], c["score"], c["reason"]) for c in run["checks"]]
            if run.get("judge"):
                judges.append((*key, run["run_id"], _canonical(run["judge"])))
        checks += [(*key, "", c["check_id"], c["dimension"], c["severity"], c["status"],
                    c["score"], c["reason"]) for c in group["group_checks"]]
    return runs, checks, judges


def store(conn, loaded, dataset_id="cases", ctx=None, on_stored=None):
    """Insert one evaluation in one transaction, in ctx's tenant (default: the CLI, 'local').

    Returns (evaluation id, outcome): "stored"; "exists" when the same report is already
    there; "comparison added" when it is there but this folder brings a new, verified
    comparison (an insert, so stored results stay insert-only).

    on_stored(conn, eid, outcome) runs inside the same transaction. The audit log uses it,
    so a failed audit insert rolls the evaluation back (M2.4).
    """
    ctx = ctx or scoped.cli("local")
    eid = evaluation_id(loaded["manifest"])
    with scoped.tx(conn, ctx):
        outcome = _store(conn, ctx, eid, loaded, dataset_id)
        if on_stored:
            on_stored(conn, eid, outcome)
    return eid, outcome


def _store(conn, ctx, eid, loaded, dataset_id):
    report, manifest, dataset = loaded["report"], loaded["manifest"], loaded["dataset"]
    comparison, tenant, digest = loaded["comparison"], ctx.tenant_id, _sha(report)
    conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (f"{tenant}/{eid}",))
    found = conn.execute("SELECT report_sha256 FROM evaluations WHERE tenant_id = %s AND "
                         "evaluation_id = %s", (tenant, eid)).fetchone()
    if found:
        if found["report_sha256"] != digest:
            raise IngestError(f"evaluation {eid} is already stored with a different report; "
                              "the same manifest gave different results")
        _insert_judge_inputs(conn, tenant, eid, loaded)   # adds them to one stored before M4.1
        _insert_export_inputs(conn, tenant, eid, loaded)  # and before backlog B3
        if comparison and _insert_comparison(conn, tenant, eid, comparison):
            return "comparison added"
        return "exists"
    conn.execute("INSERT INTO datasets (tenant_id, dataset_id) VALUES (%s, %s) "
                 "ON CONFLICT DO NOTHING", (tenant, dataset_id))
    conn.execute("INSERT INTO dataset_versions (tenant_id, dataset_id, version_id, "
                 "case_count, splits, members) VALUES (%s, %s, %s, %s, %s, %s) "
                 "ON CONFLICT DO NOTHING",
                 (tenant, dataset_id, dataset["version"], dataset["cases"],
                  _canonical(dataset["splits"]), _canonical(dataset["members"])))
    conn.execute("INSERT INTO evaluations (tenant_id, evaluation_id, dataset_id, "
                 "dataset_version, version_filter, report_sha256, report, started_by) "
                 "VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
                 (tenant, eid, dataset_id, dataset["version"], manifest.get("version"),
                  digest, _canonical(report), ctx.actor))
    conn.execute("INSERT INTO manifests (tenant_id, evaluation_id, code_sha, dirty, "
                 "case_set_hash, checks_version, judge_criteria_version, manifest) "
                 "VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
                 (tenant, eid, manifest.get("code_sha"), bool(manifest.get("dirty")),
                  manifest["case_set_hash"], _canonical(manifest["checks_version"]),
                  manifest.get("judge_criteria_version"), _canonical(manifest)))
    runs, checks, judges = _rows(tenant, eid, report)
    with conn.cursor() as cur:
        cur.executemany("INSERT INTO run_results VALUES "
                        "(%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)", runs)
        cur.executemany("INSERT INTO check_results VALUES "
                        "(%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)", checks)
        cur.executemany("INSERT INTO judge_results (tenant_id, evaluation_id, case_id, "
                        "version, run_id, judge, criteria_version) VALUES "
                        "(%s, %s, %s, %s, %s, %s, %s)",
                        [(*j, manifest.get("judge_criteria_version") or "1") for j in judges])
    _insert_judge_inputs(conn, tenant, eid, loaded)
    _insert_export_inputs(conn, tenant, eid, loaded)
    if comparison:
        _insert_comparison(conn, tenant, eid, comparison)
    return "stored"


def _insert_export_inputs(conn, tenant, eid, loaded):
    """Rows of export_inputs (backlog B3) for the cases in the report."""
    cases = {g["case_id"] for g in loaded["report"]["groups"]}
    rows = [(tenant, eid, case_id, _canonical(item))
            for case_id, item in sorted((loaded.get("export_items") or {}).items())
            if case_id in cases]
    with conn.cursor() as cur:
        cur.executemany("INSERT INTO export_inputs VALUES (%s, %s, %s, %s) "
                        "ON CONFLICT DO NOTHING", rows)


def _insert_judge_inputs(conn, tenant, eid, loaded):
    rows = _judge_inputs(tenant, eid, loaded["report"], loaded.get("judge_items") or [])
    with conn.cursor() as cur:
        cur.executemany("INSERT INTO judge_inputs VALUES (%s, %s, %s, %s, %s, %s) "
                        "ON CONFLICT DO NOTHING", rows)


def _insert_comparison(conn, tenant, eid, comparison):
    """Insert a comparison unless one for the same pair is stored. True if inserted."""
    cursor = conn.execute("INSERT INTO comparisons VALUES (%s, %s, %s, %s, %s) "
                          "ON CONFLICT DO NOTHING",
                          (tenant, eid, comparison["base"], comparison["new"],
                           _canonical(comparison)))
    return cursor.rowcount == 1


def from_cases(raw_cases, version=None, versions=None, on_event=None):
    """What store() needs, graded now from case objects (POST /api/v1/evaluations).

    Inventories must be inline (no inventory_ref: the service reads no files). The grading
    is evalsuite.api, as in the CLI, so the stored report equals the CLI's for these cases.
    """
    cases = api.parse_cases(raw_cases)
    versions = None if versions is None else api.parse_versions(versions)
    result, manifest = api.evaluate_cases(cases, version=version, with_manifest=True,
                                          versions=versions, on_event=on_event)
    return {"report": result, "manifest": manifest, "comparison": None,
            "dataset": api.dataset_members(cases), "notes": [],
            "judge_items": api.judge_items(cases), "export_items": api.export_case_data(cases)}
