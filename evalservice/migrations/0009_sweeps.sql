-- M2.7, security review SR-5: sweep sign-in attempts and sessions nobody will use again.
--
-- oidc_logins rows are written by an unauthenticated route and pruned only when the next
-- sign-in starts; sessions are deleted only when presented after they expired. The
-- retention command (evals_retention) now deletes both, and as with D6, the policies
-- below match only rows that can no longer be used, so Postgres refuses an early delete.
-- The limits match evalservice/auth: sign-in attempts 10 minutes (oidc.LOGIN_TTL),
-- sessions 8 hours idle or 7 days old (config.Settings).

ALTER TABLE oidc_logins ENABLE ROW LEVEL SECURITY;
CREATE POLICY sign_in ON oidc_logins TO evals_app USING (true) WITH CHECK (true);

GRANT SELECT, DELETE ON oidc_logins, sessions TO evals_retention;
CREATE POLICY retention ON oidc_logins FOR ALL TO evals_retention
    USING (created_at < now() - interval '10 minutes');
CREATE POLICY retention ON sessions FOR ALL TO evals_retention
    USING (last_seen < now() - interval '8 hours' OR created_at < now() - interval '7 days');
