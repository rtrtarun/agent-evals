"""Read queries over the store. Every query is scoped to one tenant.

Functions return plain dicts, or None when the row does not exist for this tenant, so a
row of another tenant looks exactly like a missing one (no probing of ids).
"""
from evalsuite import api

FAILING = ("FAIL", "PARTIAL")


def evaluations(conn, tenant):
    rows = conn.execute(
        "SELECT e.evaluation_id, e.dataset_id, e.dataset_version, e.version_filter, "
        "e.ingested_at, m.code_sha, m.dirty, e.report->'summary' AS summary, "
        "jsonb_array_length(e.report->'label_mismatches') AS label_mismatches, "
        "(SELECT array_agg(DISTINCT r.version ORDER BY r.version) FROM run_results r "
        " WHERE r.tenant_id = e.tenant_id AND r.evaluation_id = e.evaluation_id) AS versions "
        "FROM evaluations e JOIN manifests m USING (tenant_id, evaluation_id) "
        "WHERE e.tenant_id = %s ORDER BY e.ingested_at DESC, e.evaluation_id",
        (tenant,)).fetchall()
    return [_summary_row(r) for r in rows]


def _summary_row(row):
    summary = row.pop("summary")
    return {**row, "runs": summary["runs"], "cases": summary["cases"],
            "verdicts": summary["verdicts"]}


def evaluation(conn, tenant, eid):
    row = conn.execute(
        "SELECT e.evaluation_id, e.dataset_id, e.dataset_version, e.version_filter, "
        "e.ingested_at, e.report, m.manifest FROM evaluations e "
        "JOIN manifests m USING (tenant_id, evaluation_id) "
        "WHERE e.tenant_id = %s AND e.evaluation_id = %s", (tenant, eid)).fetchone()
    if row is None:
        return None
    row["comparisons"] = conn.execute(
        "SELECT base, new FROM comparisons WHERE tenant_id = %s AND evaluation_id = %s "
        "ORDER BY base, new", (tenant, eid)).fetchall()
    return row


def runs(conn, tenant, eid, version=None, verdict=None, check=None, split=None,
         label_mismatch=None, case_id=None):
    where, params = ["r.tenant_id = %s", "r.evaluation_id = %s"], [tenant, eid]
    for column, value in (("version", version), ("verdict", verdict), ("split", split),
                          ("label_mismatch", label_mismatch), ("case_id", case_id)):
        if value is not None:
            where.append(f"r.{column} = %s")
            params.append(value)
    if check is not None:
        where.append("EXISTS (SELECT 1 FROM check_results c WHERE c.tenant_id = r.tenant_id "
                     "AND c.evaluation_id = r.evaluation_id AND c.case_id = r.case_id "
                     "AND c.version = r.version AND c.run_id = r.run_id "
                     "AND c.check_id = %s AND c.status IN ('FAIL', 'PARTIAL'))")
        params.append(check)
    return conn.execute(
        "SELECT r.case_id, r.version, r.run_id, r.split, r.trials, r.verdict, "
        "r.expected_label, r.label_mismatch, COALESCE((SELECT array_agg(c.check_id "
        "  ORDER BY length(c.check_id), c.check_id) FROM check_results c "
        "  WHERE c.tenant_id = r.tenant_id AND c.evaluation_id = r.evaluation_id "
        "  AND c.case_id = r.case_id AND c.version = r.version AND c.run_id = r.run_id "
        "  AND c.status IN ('FAIL', 'PARTIAL')), '{}') AS failing_checks "
        f"FROM run_results r WHERE {' AND '.join(where)} "
        "ORDER BY r.case_id, r.version, r.run_id", params).fetchall()


def run(conn, tenant, eid, case_id, version, run_id):
    row = conn.execute(
        "SELECT r.request, r.request_type, r.split, r.trials, r.label_mismatch, r.detail, "
        "j.judge, m.manifest FROM run_results r "
        "JOIN manifests m ON m.tenant_id = r.tenant_id AND m.evaluation_id = r.evaluation_id "
        "LEFT JOIN judge_results j ON j.tenant_id = r.tenant_id "
        "AND j.evaluation_id = r.evaluation_id AND j.case_id = r.case_id "
        "AND j.version = r.version AND j.run_id = r.run_id "
        "WHERE r.tenant_id = %s AND r.evaluation_id = %s AND r.case_id = %s "
        "AND r.version = %s AND r.run_id = %s",
        (tenant, eid, case_id, version, run_id)).fetchone()
    if row is None:
        return None
    detail = row.pop("detail")
    return {"case_id": case_id, **detail, **row}


def check_stats(conn, tenant, eid):
    rows = conn.execute(
        "SELECT check_id, dimension, count(*) AS total, "
        "count(*) FILTER (WHERE status = 'PASS') AS pass, "
        "count(*) FILTER (WHERE status = 'PARTIAL') AS partial, "
        "count(*) FILTER (WHERE status = 'FAIL') AS fail, "
        "count(*) FILTER (WHERE status = 'NOT_APPLICABLE') AS not_applicable "
        "FROM check_results WHERE tenant_id = %s AND evaluation_id = %s "
        "GROUP BY check_id, dimension", (tenant, eid)).fetchall()
    found = {r["check_id"]: r for r in rows}
    stats = []
    for info in api.list_checks():
        row = found.get(info["check_id"])
        if row is None:
            continue
        applicable = row["total"] - row["not_applicable"]
        rate = round((row["fail"] + row["partial"]) / applicable, 4) if applicable else None
        stats.append({**info, **row, "failure_rate": rate})
    return stats


def datasets(conn, tenant):
    return conn.execute(
        "SELECT dataset_id, count(*) AS versions, "
        "(array_agg(version_id ORDER BY first_seen DESC, version_id))[1] AS latest_version, "
        "max(first_seen) AS latest_seen FROM dataset_versions WHERE tenant_id = %s "
        "GROUP BY dataset_id ORDER BY dataset_id", (tenant,)).fetchall()


def dataset_versions(conn, tenant, dataset_id):
    rows = conn.execute(
        "SELECT version_id, case_count, splits, first_seen FROM dataset_versions "
        "WHERE tenant_id = %s AND dataset_id = %s ORDER BY first_seen DESC, version_id",
        (tenant, dataset_id)).fetchall()
    return rows or None


def members(conn, tenant, dataset_id, version_id):
    row = conn.execute(
        "SELECT members FROM dataset_versions WHERE tenant_id = %s AND dataset_id = %s "
        "AND version_id = %s", (tenant, dataset_id, version_id)).fetchone()
    return None if row is None else row["members"]
