"""Read queries over the store. Every query is scoped to one tenant.

Each function takes a TenantContext and runs in scoped.tx, under row-level security; the
SQL filters on tenant_id as well (PL1.R1). Functions return plain dicts, or None when the
row does not exist for this tenant, so a row of another tenant looks exactly like a
missing one (no probing of ids; PL1.T1).
"""
from evalsuite import api

from . import judging
from .scoped import row as _row, rows as _rows, tx

FAILING = ("FAIL", "PARTIAL")


def evaluations(conn, ctx):
    rows = _rows(conn, ctx, 
        "SELECT e.evaluation_id, e.dataset_id, e.dataset_version, e.version_filter, "
        "e.ingested_at, m.code_sha, m.dirty, e.report->'summary' AS summary, "
        "jsonb_array_length(e.report->'label_mismatches') AS label_mismatches, "
        "(SELECT array_agg(DISTINCT r.version ORDER BY r.version) FROM run_results r "
        " WHERE r.tenant_id = e.tenant_id AND r.evaluation_id = e.evaluation_id) AS versions "
        "FROM evaluations e JOIN manifests m USING (tenant_id, evaluation_id) "
        "WHERE e.tenant_id = %s ORDER BY e.ingested_at DESC, e.evaluation_id",
        (ctx.tenant_id,))
    return [_summary_row(r) for r in rows]


def _summary_row(row):
    summary = row.pop("summary")
    return {**row, "runs": summary["runs"], "cases": summary["cases"],
            "verdicts": summary["verdicts"]}


def evaluation(conn, ctx, eid):
    with tx(conn, ctx):
        return _evaluation(conn, ctx.tenant_id, eid)


def _evaluation(conn, tenant, eid):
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


def runs(conn, ctx, eid, version=None, verdict=None, check=None, split=None,
         label_mismatch=None, case_id=None, tag=None):
    where, params = ["r.tenant_id = %s", "r.evaluation_id = %s"], [ctx.tenant_id, eid]
    for column, value in (("version", version), ("verdict", verdict), ("split", split),
                          ("label_mismatch", label_mismatch), ("case_id", case_id)):
        if value is not None:
            where.append(f"r.{column} = %s")
            params.append(value)
    if tag is not None:
        where.append("%s = ANY(r.tags)")
        params.append(tag)
    if check is not None:
        where.append("EXISTS (SELECT 1 FROM check_results c WHERE c.tenant_id = r.tenant_id "
                     "AND c.evaluation_id = r.evaluation_id AND c.case_id = r.case_id "
                     "AND c.version = r.version AND c.run_id = r.run_id "
                     "AND c.check_id = %s AND c.status IN ('FAIL', 'PARTIAL'))")
        params.append(check)
    return _rows(
        conn, ctx, "SELECT r.case_id, r.version, r.run_id, r.split, r.trials, r.verdict, "
        "r.expected_label, r.label_mismatch, r.tags, "
        "(r.detail->>'cost_usd')::float8 AS cost_usd, "
        "(r.detail->>'latency_ms')::float8 AS latency_ms, "
        "COALESCE((SELECT array_agg(c.check_id "
        "  ORDER BY length(c.check_id), c.check_id) FROM check_results c "
        "  WHERE c.tenant_id = r.tenant_id AND c.evaluation_id = r.evaluation_id "
        "  AND c.case_id = r.case_id AND c.version = r.version AND c.run_id = r.run_id "
        "  AND c.status IN ('FAIL', 'PARTIAL')), '{}') AS failing_checks "
        f"FROM run_results r WHERE {' AND '.join(where)} "
        "ORDER BY r.case_id, r.version, r.run_id", params)


def run(conn, ctx, eid, case_id, version, run_id):
    row = _row(conn, ctx, 
        "SELECT r.request, r.request_type, r.split, r.trials, r.label_mismatch, r.detail, "
        "j.judge, m.manifest FROM run_results r "
        "JOIN manifests m ON m.tenant_id = r.tenant_id AND m.evaluation_id = r.evaluation_id "
        "LEFT JOIN judge_results j ON j.tenant_id = r.tenant_id "
        "AND j.evaluation_id = r.evaluation_id AND j.case_id = r.case_id "
        "AND j.version = r.version AND j.run_id = r.run_id "
        "WHERE r.tenant_id = %s AND r.evaluation_id = %s AND r.case_id = %s "
        "AND r.version = %s AND r.run_id = %s",
        (ctx.tenant_id, eid, case_id, version, run_id))
    if row is None:
        return None
    detail = row.pop("detail")
    found = {"case_id": case_id, **detail, **row}
    found["version_map"] = (row["manifest"].get("versions") or {}).get(version)
    found["judge_status"] = "done" if row["judge"] is not None else \
        judging.status_of(conn, ctx, eid, case_id, version, run_id)
    return found


def version_entries(conn, ctx, name):
    """PL16: every stored evaluation that maps version `name`, newest first, as
    [{evaluation_id, prompt_version, model}]."""
    rows = _rows(conn, ctx,
        "SELECT m.evaluation_id, m.manifest->'versions'->%s AS entry FROM manifests m "
        "JOIN evaluations e USING (tenant_id, evaluation_id) "
        "WHERE m.tenant_id = %s AND jsonb_typeof(m.manifest->'versions'->%s) = 'object' "
        "ORDER BY e.ingested_at DESC, m.evaluation_id LIMIT 500", (name, ctx.tenant_id, name))
    return [{"evaluation_id": r["evaluation_id"], "prompt_version": r["entry"]["prompt_version"],
             "model": r["entry"]["model"]} for r in rows]


def check_stats(conn, ctx, eid):
    rows = _rows(conn, ctx, 
        "SELECT check_id, dimension, count(*) AS total, "
        "count(*) FILTER (WHERE status = 'PASS') AS pass, "
        "count(*) FILTER (WHERE status = 'PARTIAL') AS partial, "
        "count(*) FILTER (WHERE status = 'FAIL') AS fail, "
        "count(*) FILTER (WHERE status = 'NOT_APPLICABLE') AS not_applicable "
        "FROM check_results WHERE tenant_id = %s AND evaluation_id = %s "
        "GROUP BY check_id, dimension", (ctx.tenant_id, eid))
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


def cost_summary(conn, ctx, eid):
    """PL15, backlog B9: recorded cost and latency per version of one evaluation. The
    percentiles are recorded values (percentile_disc), so no figure is invented."""
    return _rows(conn, ctx,
        "SELECT version, count(*) AS runs, count(cost) AS cost_runs, "
        "round(sum(cost)::numeric, 6)::float8 AS cost_usd_total, "
        "round(avg(cost)::numeric, 6)::float8 AS cost_usd_mean, "
        "count(latency) AS latency_runs, "
        "percentile_disc(0.5) WITHIN GROUP (ORDER BY latency) AS latency_ms_p50, "
        "percentile_disc(0.95) WITHIN GROUP (ORDER BY latency) AS latency_ms_p95, "
        "max(latency) AS latency_ms_max "
        "FROM (SELECT version, (detail->>'cost_usd')::float8 AS cost, "
        "      (detail->>'latency_ms')::float8 AS latency FROM run_results "
        "      WHERE tenant_id = %s AND evaluation_id = %s) r "
        "GROUP BY version ORDER BY version", (ctx.tenant_id, eid))


def datasets(conn, ctx):
    return _rows(conn, ctx, 
        "SELECT dataset_id, count(*) AS versions, "
        "(array_agg(version_id ORDER BY first_seen DESC, version_id))[1] AS latest_version, "
        "max(first_seen) AS latest_seen FROM dataset_versions WHERE tenant_id = %s "
        "GROUP BY dataset_id ORDER BY dataset_id", (ctx.tenant_id,))


def dataset_versions(conn, ctx, dataset_id):
    rows = _rows(conn, ctx, 
        "SELECT version_id, case_count, splits, first_seen FROM dataset_versions "
        "WHERE tenant_id = %s AND dataset_id = %s ORDER BY first_seen DESC, version_id",
        (ctx.tenant_id, dataset_id))
    return rows or None


def members(conn, ctx, dataset_id, version_id):
    row = _row(conn, ctx, 
        "SELECT members FROM dataset_versions WHERE tenant_id = %s AND dataset_id = %s "
        "AND version_id = %s", (ctx.tenant_id, dataset_id, version_id))
    return None if row is None else row["members"]
