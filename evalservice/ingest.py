"""Load a report folder into Postgres: python -m evalservice ingest reports/ --cases cases

Reads report.json and manifest.json (written by python -m evalsuite run), and
comparison.json if present. The evaluation id comes from the manifest, so loading the
same files again stores nothing new. M1 has no HTTP write route: this is the only way in.
"""
import hashlib
import json
from pathlib import Path

from evalsuite import api

TENANT = "local"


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
    report, manifest = _read(reports_dir, "report.json"), _read(reports_dir, "manifest.json")
    comparison = _read(reports_dir, "comparison.json", required=False)
    dataset = api.dataset_members(api.load(cases_dir))
    if dataset["version"] != manifest.get("case_set_hash"):
        raise IngestError(f"the cases in {cases_dir} are not the ones that produced this report "
                          "(case_set_hash differs); ingest with the matching --cases folder")
    report = dict(report, label_mismatches=api.label_mismatches(report))
    notes = []
    if comparison is not None:
        again = api.compare_results(report, report, comparison["base"], comparison["new"])
        if _canonical(again) != _canonical(comparison):
            notes.append("comparison.json does not match report.json and was not stored")
            comparison = None
    return {"report": report, "manifest": manifest, "comparison": comparison,
            "dataset": dataset, "notes": notes}


def _rows(eid, report):
    runs, checks, judges = [], [], []
    mismatched = {(m["case_id"], m["version"], m["run_id"]) for m in report["label_mismatches"]}
    for group in report["groups"]:
        key = (TENANT, eid, group["case_id"], group["version"])
        split = group.get("split", "dev")
        for run in group["runs"]:
            runs.append((*key, run["run_id"], group["request"], group["request_type"], split,
                         group["trials"], run["verdict"], run["expected_label"],
                         (group["case_id"], group["version"], run["run_id"]) in mismatched,
                         _canonical(run)))
            checks += [(*key, run["run_id"], c["check_id"], c["dimension"], c["severity"],
                        c["status"], c["score"], c["reason"]) for c in run["checks"]]
            if run.get("judge"):
                judges.append((*key, run["run_id"], _canonical(run["judge"])))
        checks += [(*key, "", c["check_id"], c["dimension"], c["severity"], c["status"],
                    c["score"], c["reason"]) for c in group["group_checks"]]
    return runs, checks, judges


def store(conn, loaded, dataset_id="cases"):
    """Insert one evaluation in one transaction.

    Returns (evaluation id, outcome): "stored"; "exists" when the same report is already
    there; "comparison added" when it is there but this folder brings a new, verified
    comparison (an insert, so stored results stay insert-only).
    """
    report, manifest, dataset = loaded["report"], loaded["manifest"], loaded["dataset"]
    eid, digest = evaluation_id(manifest), _sha(report)
    comparison = loaded["comparison"]
    with conn.transaction():
        conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (f"{TENANT}/{eid}",))
        found = conn.execute("SELECT report_sha256 FROM evaluations WHERE tenant_id = %s AND "
                             "evaluation_id = %s", (TENANT, eid)).fetchone()
        if found:
            if found["report_sha256"] != digest:
                raise IngestError(f"evaluation {eid} is already stored with a different report; "
                                  "the same manifest gave different results")
            if comparison and _insert_comparison(conn, eid, comparison):
                return eid, "comparison added"
            return eid, "exists"
        conn.execute("INSERT INTO datasets (tenant_id, dataset_id) VALUES (%s, %s) "
                     "ON CONFLICT DO NOTHING", (TENANT, dataset_id))
        conn.execute("INSERT INTO dataset_versions (tenant_id, dataset_id, version_id, "
                     "case_count, splits, members) VALUES (%s, %s, %s, %s, %s, %s) "
                     "ON CONFLICT DO NOTHING",
                     (TENANT, dataset_id, dataset["version"], dataset["cases"],
                      _canonical(dataset["splits"]), _canonical(dataset["members"])))
        conn.execute("INSERT INTO evaluations (tenant_id, evaluation_id, dataset_id, "
                     "dataset_version, version_filter, report_sha256, report) "
                     "VALUES (%s, %s, %s, %s, %s, %s, %s)",
                     (TENANT, eid, dataset_id, dataset["version"], manifest.get("version"),
                      digest, _canonical(report)))
        conn.execute("INSERT INTO manifests (tenant_id, evaluation_id, code_sha, dirty, "
                     "case_set_hash, checks_version, judge_criteria_version, manifest) "
                     "VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
                     (TENANT, eid, manifest.get("code_sha"), bool(manifest.get("dirty")),
                      manifest["case_set_hash"], _canonical(manifest["checks_version"]),
                      manifest.get("judge_criteria_version"), _canonical(manifest)))
        runs, checks, judges = _rows(eid, report)
        with conn.cursor() as cur:
            cur.executemany("INSERT INTO run_results VALUES "
                            "(%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)", runs)
            cur.executemany("INSERT INTO check_results VALUES "
                            "(%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)", checks)
            cur.executemany("INSERT INTO judge_results VALUES (%s, %s, %s, %s, %s, %s)", judges)
        if comparison:
            _insert_comparison(conn, eid, comparison)
    return eid, "stored"


def _insert_comparison(conn, eid, comparison):
    """Insert a comparison unless one for the same pair is stored. True if inserted."""
    cursor = conn.execute("INSERT INTO comparisons VALUES (%s, %s, %s, %s, %s) "
                          "ON CONFLICT DO NOTHING",
                          (TENANT, eid, comparison["base"], comparison["new"],
                           _canonical(comparison)))
    return cursor.rowcount == 1
