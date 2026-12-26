-- Backlog B10: when each member was last seen in each tenant (S15, PL2).
--
-- Sessions record last_seen, but an expired session is deleted, so the members list could
-- not say "last seen 3 weeks ago". memberships.last_seen_at keeps it per tenant. The
-- service writes it through evals_member_seen only: the app role keeps no UPDATE on
-- memberships beyond role, so a person can never change their own membership row. It is
-- written when a session is touched (at most once a minute), at sign-in and on a tenant
-- switch, and never moves back in time.
ALTER TABLE memberships ADD COLUMN last_seen_at timestamptz;

CREATE FUNCTION evals_member_seen(p_user_id text, p_tenant_id text, p_at timestamptz)
RETURNS void
LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, public AS $$
    UPDATE memberships SET last_seen_at = p_at
    WHERE user_id = p_user_id AND tenant_id = p_tenant_id
      AND (last_seen_at IS NULL OR last_seen_at < p_at)
$$;
REVOKE ALL ON FUNCTION evals_member_seen(text, text, timestamptz) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION evals_member_seen(text, text, timestamptz) TO evals_app;
