-- Backlog B8.3: SCIM 2.0 provisioning of members (PL2.R5).
--
-- scim_users: the users an identity provider has pushed to one tenant. A row grants a
-- membership with its role while it is active. user_id is the account it is bound to: set
-- when the provider pushes a user who has signed in before (matched by email), else at
-- that user's first sign-in (evals_scim_claim). Until then the row waits, with no user.
CREATE TABLE scim_users (
    tenant_id    text NOT NULL REFERENCES tenants,
    scim_id      text NOT NULL,
    user_name    text NOT NULL CHECK (length(user_name) BETWEEN 1 AND 320),
    email        text NOT NULL CHECK (length(email) BETWEEN 3 AND 320),
    external_id  text CHECK (length(external_id) <= 200),
    display_name text CHECK (length(display_name) <= 200),
    role         text NOT NULL CHECK (role IN ('viewer', 'author', 'maintainer', 'admin')),
    active       boolean NOT NULL DEFAULT true,
    user_id      text REFERENCES users,
    created_at   timestamptz NOT NULL DEFAULT now(),
    updated_at   timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, scim_id)
);
CREATE UNIQUE INDEX scim_users_user_name ON scim_users (tenant_id, lower(user_name));
CREATE INDEX scim_users_waiting ON scim_users (lower(email)) WHERE user_id IS NULL AND active;

ALTER TABLE scim_users ENABLE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON scim_users TO evals_app
    USING (tenant_id = current_setting('app.tenant_id', true))
    WITH CHECK (tenant_id = current_setting('app.tenant_id', true));
CREATE POLICY platform ON scim_users TO evals_platform USING (true) WITH CHECK (true);
GRANT SELECT, INSERT, UPDATE, DELETE ON scim_users TO evals_app;
GRANT SELECT, DELETE ON scim_users TO evals_platform;

-- At sign-in: bind every active, waiting row with this email to the user, in every tenant,
-- and grant its membership. Returns what was granted, one row per tenant, for the audit
-- log. Two rows of one tenant with this email give the higher role.
CREATE FUNCTION evals_scim_claim(p_user_id text, p_email text)
RETURNS TABLE (tenant_id text, role text)
LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, public AS $$
    WITH claimed AS (
        UPDATE scim_users s SET user_id = p_user_id, updated_at = now()
        WHERE s.user_id IS NULL AND s.active AND lower(s.email) = lower(p_email)
        RETURNING s.tenant_id, s.role
    ), granted AS (
        INSERT INTO memberships (tenant_id, user_id, role)
        SELECT DISTINCT ON (c.tenant_id) c.tenant_id, p_user_id, c.role FROM claimed c
        ORDER BY c.tenant_id,
                 array_position(ARRAY['viewer', 'author', 'maintainer', 'admin'], c.role) DESC
        ON CONFLICT ON CONSTRAINT memberships_pkey DO UPDATE SET role = excluded.role
        RETURNING memberships.tenant_id, memberships.role
    )
    SELECT g.tenant_id, g.role FROM granted g ORDER BY 1
$$;
REVOKE ALL ON FUNCTION evals_scim_claim(text, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION evals_scim_claim(text, text) TO evals_app;
