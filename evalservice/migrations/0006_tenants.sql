-- M2.2 Tenants (PL1.R3, R5, R6): encrypted integration secrets and per-tenant limits.
--
-- Secrets are Fernet tokens (evalservice/secrets.py) under EVALS_SECRET_KEY, which lives
-- outside the database. summary holds only what is safe to show, such as a host or a
-- public key id, so the settings screen never decrypts anything.

CREATE TABLE tenant_secrets (
    tenant_id  text NOT NULL REFERENCES tenants,
    name       text NOT NULL CHECK (name IN ('langfuse', 'github')),
    summary    jsonb NOT NULL,
    ciphertext text NOT NULL,
    updated_by text NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, name)
);

CREATE TABLE tenant_limits (
    tenant_id            text PRIMARY KEY REFERENCES tenants,
    evaluations_per_hour integer CHECK (evaluations_per_hour > 0),   -- NULL: no limit
    updated_by           text NOT NULL,
    updated_at           timestamptz NOT NULL DEFAULT now()
);

DO $$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['tenant_secrets', 'tenant_limits'] LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format('CREATE POLICY tenant_isolation ON %I TO evals_app '
                       'USING (tenant_id = current_setting(''app.tenant_id'', true)) '
                       'WITH CHECK (tenant_id = current_setting(''app.tenant_id'', true))', t);
        EXECUTE format('CREATE POLICY platform ON %I TO evals_platform '
                       'USING (true) WITH CHECK (true)', t);
    END LOOP;
END
$$;

GRANT SELECT, INSERT, UPDATE, DELETE ON tenant_secrets TO evals_app;
GRANT SELECT ON tenant_limits TO evals_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON tenant_secrets, tenant_limits TO evals_platform;
