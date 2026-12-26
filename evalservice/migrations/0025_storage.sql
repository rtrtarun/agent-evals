-- Backlog B7: a storage limit per tenant (PL1.R5).
--
-- tenant_limits.storage_mb caps what one tenant may keep on a shared server: NULL is none.
-- tenant_storage holds the last measurement of each tenant: the bytes of its rows in every
-- tenant table, summed with pg_column_size. The worker measures every tenant once an hour
-- (tenants.measure_storage), so a check before a write reads one row instead of scanning.
-- A measurement is replaced, not appended: it is a gauge, not a result.
ALTER TABLE tenant_limits
    ADD COLUMN storage_mb integer CHECK (storage_mb > 0);   -- NULL: no limit

CREATE TABLE tenant_storage (
    tenant_id   text PRIMARY KEY REFERENCES tenants,
    bytes       bigint NOT NULL CHECK (bytes >= 0),
    measured_at timestamptz NOT NULL DEFAULT now()
);

ALTER TABLE tenant_storage ENABLE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON tenant_storage TO evals_app
    USING (tenant_id = current_setting('app.tenant_id', true));
CREATE POLICY platform ON tenant_storage TO evals_platform USING (true) WITH CHECK (true);
GRANT SELECT ON tenant_storage TO evals_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON tenant_storage TO evals_platform;
