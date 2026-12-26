-- Backlog B9: judge spend in /metrics (PL6, PL15.R3).
--
-- evals_metrics() gains three rows: judge_spend (USD of every stored judge call, by tenant
-- and model), judge_spend_today (since the tenant's local midnight, as the daily limit
-- counts it) and judge_limit (the daily limit, where set). Labels stay bounded (PL6.R2):
-- tenant and model only. The rest of the function is as in 0017.

CREATE OR REPLACE FUNCTION evals_metrics()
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
    UNION ALL
    -- Backlog B9: judge spend in USD, all stored calls, by tenant and model. Calls with no
    -- price add nothing.
    SELECT 'judge_spend', s.tenant_id, s.model, NULL, COALESCE(sum(s.cost_usd), 0)::float8
    FROM judge_spend s GROUP BY s.tenant_id, s.model
    UNION ALL
    -- Judge spend since the tenant's local midnight, as the daily limit counts it (spend.py).
    SELECT 'judge_spend_today', t.tenant_id, NULL, NULL,
           COALESCE((SELECT sum(s.cost_usd) FROM judge_spend s WHERE s.tenant_id = t.tenant_id
                     AND s.at >= date_trunc('day', now() AT TIME ZONE COALESCE(l.time_zone, 'UTC'))
                                 AT TIME ZONE COALESCE(l.time_zone, 'UTC')), 0)::float8
    FROM tenants t LEFT JOIN tenant_limits l USING (tenant_id)
    UNION ALL
    -- The daily judge limit, where one is set.
    SELECT 'judge_limit', l.tenant_id, NULL, NULL, l.judge_usd_per_day::float8
    FROM tenant_limits l WHERE l.judge_usd_per_day IS NOT NULL
$$;
