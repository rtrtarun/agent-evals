-- M2.1 Tenant scoping (PL1.R1). Users and memberships, and row-level security on every
-- tenant table as the second guard under the scoped data layer (evalservice/scoped.py).
--
-- Each service transaction sets app.tenant_id (and app.user_id) with set_config(..., true).
-- With neither set, the policies match no row: a query that forgets the context sees nothing.
--
-- Two roles work under the policies:
--   evals_app       every request: sees and writes only the rows of app.tenant_id
--   evals_platform  tenant create, export and delete (evalservice/tenants.py only): every row

ALTER TABLE tenants ADD COLUMN created_at timestamptz NOT NULL DEFAULT now();
ALTER TABLE evaluations ADD COLUMN started_by text;   -- actor; NULL for M1 ingests

CREATE TABLE users (
    user_id       text PRIMARY KEY,
    idp_subject   text NOT NULL UNIQUE,     -- issuer + ' ' + sub, from the identity provider
    email         text NOT NULL,
    name          text NOT NULL,
    service_admin boolean NOT NULL DEFAULT false,   -- may create and delete tenants
    created_at    timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE memberships (
    tenant_id  text NOT NULL REFERENCES tenants,
    user_id    text NOT NULL REFERENCES users,
    role       text NOT NULL CHECK (role IN ('viewer', 'author', 'maintainer', 'admin')),
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, user_id)
);

DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'evals_platform') THEN
        CREATE ROLE evals_platform NOLOGIN;
    END IF;
END
$$;
GRANT USAGE ON SCHEMA public TO evals_platform;
GRANT evals_platform TO CURRENT_USER;

-- Tenant isolation on every table with a tenant_id.
DO $$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['tenants', 'datasets', 'dataset_versions', 'evaluations',
                             'manifests', 'run_results', 'check_results', 'judge_results',
                             'comparisons', 'memberships'] LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format('CREATE POLICY tenant_isolation ON %I TO evals_app '
                       'USING (tenant_id = current_setting(''app.tenant_id'', true)) '
                       'WITH CHECK (tenant_id = current_setting(''app.tenant_id'', true))', t);
        EXECUTE format('CREATE POLICY platform ON %I TO evals_platform '
                       'USING (true) WITH CHECK (true)', t);
    END LOOP;
END
$$;

-- A signed-in user sees their own memberships in every tenant (the tenant picker), and the
-- tenants they belong to.
CREATE POLICY own_memberships ON memberships FOR SELECT TO evals_app
    USING (user_id = current_setting('app.user_id', true));
CREATE POLICY member_tenants ON tenants FOR SELECT TO evals_app
    USING (tenant_id IN (SELECT m.tenant_id FROM memberships m
                         WHERE m.user_id = current_setting('app.user_id', true)));

-- Users: yourself, and the members of the current tenant.
ALTER TABLE users ENABLE ROW LEVEL SECURITY;
CREATE POLICY self_or_tenant ON users FOR SELECT TO evals_app
    USING (user_id = current_setting('app.user_id', true)
           OR EXISTS (SELECT 1 FROM memberships m WHERE m.user_id = users.user_id
                      AND m.tenant_id = current_setting('app.tenant_id', true)));
CREATE POLICY platform ON users TO evals_platform USING (true) WITH CHECK (true);

GRANT SELECT ON users TO evals_app;
GRANT SELECT, INSERT, DELETE ON memberships TO evals_app;
GRANT UPDATE (role) ON memberships TO evals_app;

GRANT SELECT, INSERT, DELETE ON tenants, datasets, dataset_versions, evaluations, manifests,
    run_results, check_results, judge_results, comparisons, memberships TO evals_platform;
GRANT SELECT, INSERT ON users TO evals_platform;
