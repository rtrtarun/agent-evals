-- M3.3 Drafts inbox and approval (PL21.R5, PL17.R3, S10, S11).
--
-- A draft moves draft -> proposed (a pull request is open) -> merged, or to rejected,
-- with the reason. These columns record who decided and the pull request.

ALTER TABLE draft_cases
    ADD COLUMN pr_url     text,
    ADD COLUMN pr_number  integer,
    ADD COLUMN reason     text,
    ADD COLUMN decided_by text,
    ADD COLUMN decided_at timestamptz;

GRANT UPDATE (pr_url, pr_number, reason, decided_by, decided_at) ON draft_cases TO evals_app;

-- A draft still held for redaction has no body. It can be rejected while held, so a
-- rejected draft may have no body; every other status still pairs as before.
ALTER TABLE draft_cases DROP CONSTRAINT draft_cases_check;
ALTER TABLE draft_cases ADD CONSTRAINT draft_cases_body CHECK (
    status = 'rejected' OR (status = 'redaction_pending') = (body IS NULL));

-- GitHub's webhook names an App installation, not a tenant. This function is the webhook's
-- only way across tenants: the tenants whose GitHub integration uses that installation.
-- It reads the clear summary only; the webhook secret stays encrypted, and the route
-- checks the signature with it before it changes anything.
CREATE FUNCTION evals_github_tenants(p_installation text)
RETURNS TABLE (tenant_id text)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public AS $$
    SELECT s.tenant_id FROM tenant_secrets s
    WHERE s.name = 'github' AND s.summary->>'installation_id' = p_installation
    ORDER BY s.tenant_id
$$;
REVOKE ALL ON FUNCTION evals_github_tenants(text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION evals_github_tenants(text) TO evals_app;
