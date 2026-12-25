-- M2.3 Accounts: sessions, OIDC sign-in attempts and API keys (PL2).
--
-- Session tokens and API keys are stored as sha256 only. Before the caller is known there is
-- no tenant or user to scope by, so the lookups go through SECURITY DEFINER functions that
-- return one row for one exact hash or key id, and nothing else.

CREATE TABLE sessions (
    token_sha256  text PRIMARY KEY,
    user_id       text NOT NULL REFERENCES users,
    active_tenant text REFERENCES tenants ON DELETE SET NULL,  -- the tenant switcher's choice
    csrf_token    text NOT NULL,
    created_at    timestamptz NOT NULL DEFAULT now(),
    last_seen     timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX sessions_user ON sessions (user_id);

-- One row per sign-in in flight: the state (hashed), the PKCE verifier and the nonce.
-- Used once, within 10 minutes.
CREATE TABLE oidc_logins (
    state_sha256  text PRIMARY KEY,
    code_verifier text NOT NULL,
    nonce         text NOT NULL,
    return_to     text NOT NULL,
    created_at    timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE api_keys (
    key_id     text PRIMARY KEY,              -- the public part: evk_<key_id>_<secret>
    tenant_id  text NOT NULL REFERENCES tenants,
    name       text NOT NULL,
    role       text NOT NULL CHECK (role IN ('viewer', 'author', 'maintainer', 'admin')),
    key_sha256 text NOT NULL,
    created_by text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    expires_at timestamptz,
    revoked_at timestamptz
);

ALTER TABLE sessions ENABLE ROW LEVEL SECURITY;
CREATE POLICY own_sessions ON sessions TO evals_app
    USING (user_id = current_setting('app.user_id', true))
    WITH CHECK (user_id = current_setting('app.user_id', true));

ALTER TABLE api_keys ENABLE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON api_keys TO evals_app
    USING (tenant_id = current_setting('app.tenant_id', true))
    WITH CHECK (tenant_id = current_setting('app.tenant_id', true));
CREATE POLICY platform ON api_keys TO evals_platform USING (true) WITH CHECK (true);

GRANT SELECT, INSERT, DELETE ON sessions TO evals_app;
GRANT UPDATE (active_tenant, last_seen) ON sessions TO evals_app;
GRANT SELECT, INSERT, DELETE ON oidc_logins TO evals_app;
GRANT SELECT, INSERT ON api_keys TO evals_app;
GRANT UPDATE (revoked_at) ON api_keys TO evals_app;
GRANT SELECT, INSERT, DELETE ON api_keys TO evals_platform;

-- The session for one token hash, with its user. Expiry is checked by the caller.
CREATE FUNCTION evals_session(p_token_sha256 text)
RETURNS TABLE (user_id text, active_tenant text, csrf_token text, created_at timestamptz,
               last_seen timestamptz, email text, name text, service_admin boolean)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public AS $$
    SELECT s.user_id, s.active_tenant, s.csrf_token, s.created_at, s.last_seen,
           u.email, u.name, u.service_admin
    FROM sessions s JOIN users u USING (user_id) WHERE s.token_sha256 = p_token_sha256
$$;

-- The API key with one key id. The caller compares the hash in constant time.
CREATE FUNCTION evals_api_key(p_key_id text)
RETURNS TABLE (key_id text, tenant_id text, role text, key_sha256 text,
               expires_at timestamptz, revoked_at timestamptz)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public AS $$
    SELECT key_id, tenant_id, role, key_sha256, expires_at, revoked_at
    FROM api_keys WHERE key_id = p_key_id
$$;

-- Create the user on first sign-in, or refresh their email and name. Returns user_id.
CREATE FUNCTION evals_sign_in(p_subject text, p_email text, p_name text)
RETURNS text
LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, public AS $$
    INSERT INTO users (user_id, idp_subject, email, name)
    VALUES ('u_' || substr(replace(gen_random_uuid()::text, '-', ''), 1, 16),
            p_subject, p_email, p_name)
    ON CONFLICT (idp_subject) DO UPDATE SET email = excluded.email, name = excluded.name
    RETURNING user_id
$$;

-- The users with this email who have signed in at least once, for adding a member. More
-- than one row (two identities with one email) is refused by the caller as ambiguous.
CREATE FUNCTION evals_user_by_email(p_email text)
RETURNS TABLE (user_id text, email text, name text)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public AS $$
    SELECT user_id, email, name FROM users WHERE lower(email) = lower(p_email)
    ORDER BY user_id LIMIT 2
$$;

DO $$
DECLARE f text;
BEGIN
    FOREACH f IN ARRAY ARRAY['evals_session(text)', 'evals_api_key(text)',
                             'evals_sign_in(text, text, text)',
                             'evals_user_by_email(text)'] LOOP
        EXECUTE format('REVOKE ALL ON FUNCTION %s FROM PUBLIC', f);
        EXECUTE format('GRANT EXECUTE ON FUNCTION %s TO evals_app', f);
    END LOOP;
END
$$;
