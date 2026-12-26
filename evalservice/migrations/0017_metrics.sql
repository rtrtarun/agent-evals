-- M4.2 Metrics (PL6): what /metrics reports, as counts across every tenant.
--
-- A scrape serves the whole service, but evals_app sees one tenant at a time. Like the job
-- claim, this SECURITY DEFINER function is the way across, and it returns aggregates only:
-- a metric name, up to three bounded label values (tenant, version or check, verdict or
-- status, model) and a number. No case id, run id or recorded text leaves it (PL6.R2).

CREATE FUNCTION evals_metrics()
RETURNS TABLE (metric text, tenant_id text, a text, b text, value double precision)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public AS $$
    -- Stored runs by tenant, version and verdict.
    SELECT 'runs', r.tenant_id, r.version, r.verdict, count(*)::float8
    FROM run_results r GROUP BY r.tenant_id, r.version, r.verdict
    UNION ALL
    -- Stored check results by tenant, check and status (group checks included).
    SELECT 'checks', c.tenant_id, c.check_id, c.status, count(*)::float8
    FROM check_results c GROUP BY c.tenant_id, c.check_id, c.status
    UNION ALL
    -- Label mismatches in each tenant's newest evaluation.
    SELECT 'label_mismatches', e.tenant_id, NULL, NULL,
           jsonb_array_length(COALESCE(e.report->'label_mismatches', '[]'))::float8
    FROM (SELECT DISTINCT ON (tenant_id) tenant_id, report FROM evaluations
          ORDER BY tenant_id, ingested_at DESC, evaluation_id) e
    UNION ALL
    -- Regressions in the comparisons stored with each tenant's newest evaluation.
    SELECT 'regressions', k.tenant_id, k.base, k.new,
           jsonb_array_length(COALESCE(k.comparison->'regressions', '[]'))::float8
    FROM comparisons k
    JOIN (SELECT DISTINCT ON (tenant_id) tenant_id, evaluation_id FROM evaluations
          ORDER BY tenant_id, ingested_at DESC, evaluation_id) n
      ON n.tenant_id = k.tenant_id AND n.evaluation_id = k.evaluation_id
    UNION ALL
    -- The advisory judge against the labels, as evalsuite.judge.summary.calibration counts
    -- it: labelled examples only (no trials), borderline labels not compared.
    SELECT 'judge_agreement', r.tenant_id, j.judge->>'model', NULL,
           avg(CASE WHEN (j.judge->>'passed')::boolean = (r.expected_label = 'good')
                    THEN 1.0 ELSE 0.0 END)::float8
    FROM judge_results j
    JOIN run_results r USING (tenant_id, evaluation_id, case_id, version, run_id)
    WHERE NOT r.trials AND r.expected_label IN ('good', 'bad')
    GROUP BY r.tenant_id, j.judge->>'model'
    UNION ALL
    -- Judge flags: runs the rules passed and the judge failed (evalsuite's JUDGE_FLAGS_PASS).
    SELECT 'judge_flags', r.tenant_id, j.judge->>'model', NULL, count(*)::float8
    FROM judge_results j
    JOIN run_results r USING (tenant_id, evaluation_id, case_id, version, run_id)
    WHERE r.verdict = 'PASS' AND NOT (j.judge->>'passed')::boolean
    GROUP BY r.tenant_id, j.judge->>'model'
    UNION ALL
    -- Jobs by kind and status, every tenant together.
    SELECT 'jobs', NULL, q.kind, q.status, count(*)::float8
    FROM jobs q GROUP BY q.kind, q.status
$$;
REVOKE ALL ON FUNCTION evals_metrics() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION evals_metrics() TO evals_app;
