-- M3.0 Minimal job runner (D18, PL5): the job table, and the one way a worker takes a job.
--
-- The columns are PL5's in full, so M4 can add leases, retries and dead letters without
-- changing what a row means. Until then a job runs once: queued -> running -> done | failed.
-- A job that a dead worker held stays 'running'; M4's lease brings it back.

CREATE TABLE jobs (
    tenant_id       text NOT NULL REFERENCES tenants,
    job_id          text NOT NULL,
    kind            text NOT NULL CHECK (kind IN ('judge', 'langfuse_export', 'trace_import',
                                                   'online_score', 'synthetic_drafts')),
    status          text NOT NULL DEFAULT 'queued'
                    CHECK (status IN ('queued', 'running', 'done', 'failed')),
    idempotency_key text NOT NULL,
    payload         jsonb NOT NULL,           -- what to do (filters, ids), never trace text
    result          jsonb,                    -- a short summary written by the handler
    attempts        integer NOT NULL DEFAULT 0,
    last_error      text,
    next_attempt_at timestamptz NOT NULL DEFAULT now(),
    created_by      text NOT NULL,            -- the actor who queued it
    created_at      timestamptz NOT NULL DEFAULT now(),
    started_at      timestamptz,
    finished_at     timestamptz,
    PRIMARY KEY (tenant_id, job_id),
    UNIQUE (tenant_id, kind, idempotency_key) -- queueing the same work twice gives one job
);
CREATE INDEX jobs_ready ON jobs (next_attempt_at, created_at) WHERE status = 'queued';

ALTER TABLE jobs ENABLE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON jobs TO evals_app
    USING (tenant_id = current_setting('app.tenant_id', true))
    WITH CHECK (tenant_id = current_setting('app.tenant_id', true));
CREATE POLICY platform ON jobs TO evals_platform USING (true) WITH CHECK (true);
GRANT SELECT, INSERT ON jobs TO evals_app;
GRANT UPDATE (status, result, last_error, finished_at) ON jobs TO evals_app;
GRANT SELECT, DELETE ON jobs TO evals_platform;

-- Finished jobs go after a year, like the runs they belong to (D6). Queued and running
-- jobs are never swept.
GRANT SELECT, DELETE ON jobs TO evals_retention;
CREATE POLICY retention ON jobs FOR ALL TO evals_retention
    USING (status IN ('done', 'failed') AND finished_at < now() - interval '1 year');

-- A worker serves every tenant, but evals_app sees one tenant at a time. This function is
-- its only way across: it takes the oldest ready job of the given kinds, marks it running
-- and returns it, skipping rows another worker holds (FOR UPDATE SKIP LOCKED). Everything
-- after that runs scoped to the job's tenant.
CREATE FUNCTION evals_claim_job(p_kinds text[])
RETURNS TABLE (tenant_id text, job_id text, kind text, payload jsonb, created_by text,
               attempts integer)
LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, public AS $$
    UPDATE jobs j SET status = 'running', attempts = j.attempts + 1, started_at = now()
    FROM (SELECT q.tenant_id, q.job_id FROM jobs q
          WHERE q.status = 'queued' AND q.next_attempt_at <= now() AND q.kind = ANY(p_kinds)
          ORDER BY q.next_attempt_at, q.created_at, q.job_id
          LIMIT 1 FOR UPDATE SKIP LOCKED) ready
    WHERE j.tenant_id = ready.tenant_id AND j.job_id = ready.job_id
    RETURNING j.tenant_id, j.job_id, j.kind, j.payload, j.created_by, j.attempts
$$;
REVOKE ALL ON FUNCTION evals_claim_job(text[]) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION evals_claim_job(text[]) TO evals_app;
