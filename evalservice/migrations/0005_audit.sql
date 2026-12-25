-- M2.4 Audit log (PL3): one append-only hash chain per tenant, and D6 retention.
--
-- audit_events rows are never updated or deleted by the service (PL3.R3): evals_app and
-- evals_platform may only SELECT and INSERT them. audit_heads holds each chain's last
-- seq and hash; writers lock it (SELECT ... FOR UPDATE), so concurrent writes stay in order.
-- Neither table references tenants: a deleted tenant's audit events are kept (D6, PL1.T2).

CREATE TABLE audit_events (
    tenant_id  text NOT NULL,
    seq        bigint NOT NULL,          -- 1, 2, 3 ... per tenant, no gaps
    at         text NOT NULL,            -- UTC, ISO 8601 with microseconds, exactly as hashed
    actor      text NOT NULL,            -- user:<id>, key:<id>, local, cli
    action     text NOT NULL,            -- e.g. evaluation.start, member.add, api_key.revoke
    target     text NOT NULL,            -- e.g. evaluation:cd5f2b846c8d, user:u_..., key:...
    input_hash text NOT NULL,            -- sha256 of the canonical JSON input, secrets masked
    prev_hash  text NOT NULL,            -- hash of seq - 1; 64 zeros for seq 1
    hash       text NOT NULL,            -- sha256 of the canonical JSON of all fields above
    PRIMARY KEY (tenant_id, seq)
);
CREATE INDEX audit_events_actor ON audit_events (tenant_id, actor);
CREATE INDEX audit_events_action ON audit_events (tenant_id, action);

CREATE TABLE audit_heads (
    tenant_id text PRIMARY KEY,
    seq       bigint NOT NULL,
    hash      text NOT NULL
);

DO $$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['audit_events', 'audit_heads'] LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format('CREATE POLICY tenant_isolation ON %I TO evals_app '
                       'USING (tenant_id = current_setting(''app.tenant_id'', true)) '
                       'WITH CHECK (tenant_id = current_setting(''app.tenant_id'', true))', t);
        EXECUTE format('CREATE POLICY platform ON %I TO evals_platform '
                       'USING (true) WITH CHECK (true)', t);
    END LOOP;
END
$$;

GRANT SELECT, INSERT ON audit_events TO evals_app, evals_platform;
GRANT SELECT, INSERT, UPDATE ON audit_heads TO evals_app, evals_platform;

-- D6 retention: runs 1 year, audit 7 years. Only evals_retention may delete, and its
-- policies match only rows past the limit, so Postgres itself refuses an early delete.
-- python -m evalservice retention works as this role.
DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'evals_retention') THEN
        CREATE ROLE evals_retention NOLOGIN;
    END IF;
END
$$;
GRANT USAGE ON SCHEMA public TO evals_retention;
GRANT evals_retention TO CURRENT_USER;

GRANT SELECT, DELETE ON audit_events TO evals_retention;
CREATE POLICY retention ON audit_events FOR ALL TO evals_retention
    USING (at::timestamptz < now() - interval '7 years');

GRANT SELECT, DELETE ON evaluations TO evals_retention;
CREATE POLICY retention ON evaluations FOR ALL TO evals_retention
    USING (ingested_at < now() - interval '1 year');

DO $$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['manifests', 'run_results', 'check_results', 'judge_results',
                             'comparisons'] LOOP
        EXECUTE format('GRANT SELECT, DELETE ON %I TO evals_retention', t);
        EXECUTE format('CREATE POLICY retention ON %I FOR ALL TO evals_retention USING ('
                       'EXISTS (SELECT 1 FROM evaluations e WHERE e.tenant_id = %I.tenant_id '
                       'AND e.evaluation_id = %I.evaluation_id '
                       'AND e.ingested_at < now() - interval ''1 year''))', t, t, t);
    END LOOP;
END
$$;
