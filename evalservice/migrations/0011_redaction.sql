-- M3.1 Personal data redaction (PL19): each tenant's own settings.
--
-- allow_terms are never redacted (PL19.R4); patterns are extra pattern-pass types
-- (PL19.R5); patterns_only turns the model pass off, chosen on purpose and audited (R8).
-- No row means the defaults: no extra terms or patterns, and the model pass on.

CREATE TABLE tenant_redaction (
    tenant_id     text PRIMARY KEY REFERENCES tenants,
    patterns_only boolean NOT NULL DEFAULT false,
    allow_terms   jsonb NOT NULL DEFAULT '[]',   -- ["acme-prod", ...]
    patterns      jsonb NOT NULL DEFAULT '[]',   -- [{"type": "TICKET", "pattern": "..."}]
    updated_by    text NOT NULL,
    updated_at    timestamptz NOT NULL DEFAULT now()
);

ALTER TABLE tenant_redaction ENABLE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON tenant_redaction TO evals_app
    USING (tenant_id = current_setting('app.tenant_id', true))
    WITH CHECK (tenant_id = current_setting('app.tenant_id', true));
CREATE POLICY platform ON tenant_redaction TO evals_platform USING (true) WITH CHECK (true);
GRANT SELECT, INSERT ON tenant_redaction TO evals_app;
GRANT UPDATE (patterns_only, allow_terms, patterns, updated_by, updated_at)
    ON tenant_redaction TO evals_app;
GRANT SELECT, DELETE ON tenant_redaction TO evals_platform;
