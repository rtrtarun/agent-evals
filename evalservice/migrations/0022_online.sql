-- M4.8 Online evaluation (PL22; D11 A: 5% of traces, at most 10,000 a day per tenant).
--
-- online_scores: one row per sampled live trace, scored with the same checks as offline
-- runs. It holds ids, the verdict and each check's status, never trace text or a check's
-- reason (which can quote the trace): nothing here is redacted, so nothing here is text.
-- Rows are insert-only, and kept apart from run_results, so an online score never counts as
-- an offline verdict (PL22.R2). A trace that cannot be graded (no request_type tag, say) is
-- kept as not_gradable with a fixed reason, so it is not sampled again.
--
-- online_settings: a tenant turns online evaluation on, with the tag a trace must carry
-- (D7). cursor is where the Langfuse poll got to.
CREATE TABLE online_scores (
    tenant_id    text NOT NULL REFERENCES tenants,
    source_kind  text NOT NULL CHECK (source_kind IN ('langfuse', 'otlp')),
    trace_ref    text NOT NULL,
    status       text NOT NULL CHECK (status IN ('scored', 'not_gradable')),
    version      text,
    request_type text,
    verdict      text CHECK (verdict IN ('PASS', 'BORDERLINE', 'FAIL')),
    checks       jsonb NOT NULL DEFAULT '{}',   -- {"C1": "PASS", ...}
    reason       text,                          -- not_gradable: a fixed reason
    written_back boolean NOT NULL DEFAULT false,
    scored_at    timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, source_kind, trace_ref),
    CHECK ((status = 'scored') = (verdict IS NOT NULL))
);
CREATE INDEX online_scores_day ON online_scores (tenant_id, scored_at);

CREATE TABLE online_settings (
    tenant_id  text PRIMARY KEY REFERENCES tenants,
    enabled    boolean NOT NULL DEFAULT false,
    tag        text CHECK (tag IS NULL OR length(tag) BETWEEN 1 AND 100),
    cursor     timestamptz,
    updated_by text NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT now(),
    CHECK (NOT enabled OR tag IS NOT NULL)
);

DO $$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['online_scores', 'online_settings'] LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format('CREATE POLICY tenant_isolation ON %I TO evals_app '
                       'USING (tenant_id = current_setting(''app.tenant_id'', true)) '
                       'WITH CHECK (tenant_id = current_setting(''app.tenant_id'', true))', t);
        EXECUTE format('CREATE POLICY platform ON %I TO evals_platform '
                       'USING (true) WITH CHECK (true)', t);
        EXECUTE format('GRANT SELECT, INSERT ON %I TO evals_app', t);
        EXECUTE format('GRANT SELECT, INSERT, DELETE ON %I TO evals_platform', t);
    END LOOP;
END $$;
GRANT UPDATE (enabled, tag, cursor, updated_by, updated_at) ON online_settings TO evals_app;

-- Online scores go after a year, like runs (D6).
CREATE POLICY retention ON online_scores FOR ALL TO evals_retention
    USING (scored_at < now() - interval '1 year');
GRANT SELECT, DELETE ON online_scores TO evals_retention;

-- The poll's way across tenants: the tenants with online evaluation on. Ids only.
CREATE FUNCTION evals_online_tenants()
RETURNS SETOF text
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public AS $$
    SELECT tenant_id FROM online_settings WHERE enabled ORDER BY 1
$$;
REVOKE ALL ON FUNCTION evals_online_tenants() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION evals_online_tenants() TO evals_app;

-- PL22.R4: a falling online pass rate can raise an alert (PL18).
ALTER TABLE alert_rules DROP CONSTRAINT alert_rules_metric_check;
ALTER TABLE alert_rules ADD CONSTRAINT alert_rules_metric_check
    CHECK (metric IN ('regression', 'pass_rate', 'label_mismatch', 'unknown_tool',
                      'dead_letter', 'judge_agreement', 'new_cluster', 'online_pass_rate'));
