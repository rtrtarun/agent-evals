-- M4.4 Alerts (PL18, D9 A: email and one generic webhook).
--
-- alert_rules: what a tenant watches and where alerts go. The target (an email address or a
-- webhook URL, which often carries a token) is stored encrypted like tenant secrets, with a
-- summary in clear (the address, or the URL's host). A rule is never edited: deleting one
-- sets deleted_at, so its alerts keep their history.
--
-- An event is one thing a rule saw: an evaluation with regressions, a job that went dead, a
-- tool name not seen before. alert_events holds each once per rule, so an event never fires
-- twice. Events of one rule and subject (a dataset, a job kind, a judge model) within the
-- rule's window join one alert, which is sent once (PL18.R3).
--
-- alert_mutes: a rule is muted while its newest mute's `until` is in the future. Mutes are
-- insert-only; ending one early inserts a mute that ends now. Events seen while muted are
-- recorded on a muted alert and never sent, so nothing fires late when the mute ends.
CREATE TABLE alert_rules (
    tenant_id         text NOT NULL REFERENCES tenants,
    rule_id           text NOT NULL CHECK (rule_id ~ '^ar_[0-9a-f]{12}$'),
    name              text NOT NULL CHECK (length(name) BETWEEN 1 AND 80),
    metric            text NOT NULL CHECK (metric IN ('regression', 'pass_rate', 'label_mismatch',
                                                      'unknown_tool', 'dead_letter',
                                                      'judge_agreement', 'new_cluster')),
    threshold         double precision CHECK (threshold BETWEEN 0 AND 1),
    channel           text NOT NULL CHECK (channel IN ('email', 'webhook')),
    target_summary    text NOT NULL,
    target_ciphertext text NOT NULL,
    window_minutes    integer NOT NULL DEFAULT 60 CHECK (window_minutes BETWEEN 1 AND 1440),
    created_by        text NOT NULL,
    created_at        timestamptz NOT NULL DEFAULT now(),
    deleted_at        timestamptz,
    PRIMARY KEY (tenant_id, rule_id)
);

CREATE TABLE alert_mutes (
    tenant_id  text NOT NULL,
    mute_id    bigint GENERATED ALWAYS AS IDENTITY,
    rule_id    text NOT NULL,
    until      timestamptz NOT NULL,
    reason     text NOT NULL DEFAULT '' CHECK (length(reason) <= 200),
    created_by text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, mute_id),
    FOREIGN KEY (tenant_id, rule_id) REFERENCES alert_rules
);

CREATE TABLE alerts (
    tenant_id text NOT NULL,
    alert_id  text NOT NULL CHECK (alert_id ~ '^alert_[0-9a-f]{12}$'),
    rule_id   text NOT NULL,
    subject   text NOT NULL,
    muted     boolean NOT NULL,
    title     text NOT NULL,
    link      text NOT NULL,             -- a path of the UI: the screen that explains it
    detail    jsonb NOT NULL DEFAULT '{}',
    events    integer NOT NULL DEFAULT 1,
    opened_at timestamptz NOT NULL,
    last_at   timestamptz NOT NULL,
    PRIMARY KEY (tenant_id, alert_id),
    FOREIGN KEY (tenant_id, rule_id) REFERENCES alert_rules
);
CREATE INDEX alerts_open ON alerts (tenant_id, rule_id, subject, opened_at);

CREATE TABLE alert_events (
    tenant_id text NOT NULL,
    rule_id   text NOT NULL,
    event_key text NOT NULL,
    alert_id  text NOT NULL,
    at        timestamptz NOT NULL,
    PRIMARY KEY (tenant_id, rule_id, event_key),
    FOREIGN KEY (tenant_id, alert_id) REFERENCES alerts
);

DO $$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['alert_rules', 'alert_mutes', 'alerts', 'alert_events'] LOOP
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
GRANT UPDATE (deleted_at) ON alert_rules TO evals_app;
GRANT UPDATE (events, last_at) ON alerts TO evals_app;

-- Alerts and their events go after a year (D6). Rules and mutes are settings, kept until
-- the tenant is deleted.
CREATE POLICY retention ON alerts FOR ALL TO evals_retention
    USING (last_at < now() - interval '1 year');
CREATE POLICY retention ON alert_events FOR ALL TO evals_retention USING (
    EXISTS (SELECT 1 FROM alerts a WHERE a.tenant_id = alert_events.tenant_id
            AND a.alert_id = alert_events.alert_id AND a.last_at < now() - interval '1 year'));
GRANT SELECT, DELETE ON alerts, alert_events TO evals_retention;

-- Delivery is a job, so a failed send is retried and ends as a dead letter (PL5).
ALTER TABLE jobs DROP CONSTRAINT jobs_kind_check;
ALTER TABLE jobs ADD CONSTRAINT jobs_kind_check
    CHECK (kind IN ('judge', 'langfuse_export', 'trace_import', 'online_score',
                    'synthetic_drafts', 'alert'));

-- The evaluator's way across tenants, like the job claim: the tenants with a live rule.
-- It returns tenant ids only; every rule is then read under the tenant's own scope.
CREATE FUNCTION evals_alert_tenants()
RETURNS SETOF text
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public AS $$
    SELECT DISTINCT tenant_id FROM alert_rules WHERE deleted_at IS NULL ORDER BY 1
$$;
REVOKE ALL ON FUNCTION evals_alert_tenants() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION evals_alert_tenants() TO evals_app;
