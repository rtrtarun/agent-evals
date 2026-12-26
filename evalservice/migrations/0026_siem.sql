-- Backlog B8.1: the audit log streamed to an external log store (PL3.R5).
--
-- siem_cursors: the last audit row of each tenant's chain that the operator's SIEM accepted.
-- The worker moves it after a 2xx only, so delivery is at least once. Like the chain it
-- follows, it is kept when the tenant is deleted, so the tenant.delete row is still sent.
CREATE TABLE siem_cursors (
    tenant_id  text PRIMARY KEY,
    seq        bigint NOT NULL CHECK (seq >= 0),
    updated_at timestamptz NOT NULL DEFAULT now()
);

ALTER TABLE siem_cursors ENABLE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON siem_cursors TO evals_app
    USING (tenant_id = current_setting('app.tenant_id', true))
    WITH CHECK (tenant_id = current_setting('app.tenant_id', true));
CREATE POLICY platform ON siem_cursors TO evals_platform USING (true) WITH CHECK (true);
GRANT SELECT, INSERT, UPDATE ON siem_cursors TO evals_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON siem_cursors TO evals_platform;

-- The forwarder's way across tenants: every tenant with an audit chain. Ids only.
CREATE FUNCTION evals_audit_tenants()
RETURNS SETOF text
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public AS $$
    SELECT tenant_id FROM audit_heads ORDER BY 1
$$;
REVOKE ALL ON FUNCTION evals_audit_tenants() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION evals_audit_tenants() TO evals_app;
