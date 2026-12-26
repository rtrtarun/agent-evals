-- M4.1 Job queue, retry and dead letters (PL5), on M3.0's job table (0010).
--
-- A job now runs under a lease. On an error it goes back to the queue with a backoff until
-- its attempts run out, then it is dead: a dead letter a maintainer can retry or discard.
-- Every error is kept in job_errors. A lease that runs out (the worker died) counts as a
-- failed attempt. judge_inputs holds what the advisory judge reads for each stored run, so
-- a judge job needs only ids in its payload.

ALTER TABLE jobs DROP CONSTRAINT jobs_status_check;
ALTER TABLE jobs ADD CONSTRAINT jobs_status_check
    CHECK (status IN ('queued', 'running', 'done', 'failed', 'dead', 'discarded'));
ALTER TABLE jobs
    ADD COLUMN max_attempts integer NOT NULL DEFAULT 6 CHECK (max_attempts BETWEEN 1 AND 20),
    ADD COLUMN lease_until  timestamptz,
    ADD COLUMN lease_token  text;          -- the claim's id: only its holder may finish the job
CREATE INDEX jobs_leased ON jobs (lease_until) WHERE status = 'running';

GRANT UPDATE (attempts, next_attempt_at, lease_until, lease_token) ON jobs TO evals_app;

DROP POLICY retention ON jobs;
CREATE POLICY retention ON jobs FOR ALL TO evals_retention
    USING (status IN ('done', 'failed', 'dead', 'discarded')
           AND finished_at < now() - interval '1 year');

-- Every error of every attempt (PL5.R4). The message is the handler's own safe text or an
-- exception's type name, never input text (jobs.safe_error).
CREATE TABLE job_errors (
    tenant_id  text NOT NULL,
    job_id     text NOT NULL,
    error_id   bigint GENERATED ALWAYS AS IDENTITY,
    attempt    integer NOT NULL,
    error      text NOT NULL,
    at         timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, job_id, error_id),
    FOREIGN KEY (tenant_id, job_id) REFERENCES jobs
);

-- What the judge reads for one stored run: the request, the inventory as lines, the
-- response and the tool calls (evalsuite.api.judge_items). Written with the evaluation.
CREATE TABLE judge_inputs (
    tenant_id     text NOT NULL,
    evaluation_id text NOT NULL,
    case_id       text NOT NULL,
    version       text NOT NULL,
    run_id        text NOT NULL,
    item          jsonb NOT NULL,
    PRIMARY KEY (tenant_id, evaluation_id, case_id, version, run_id),
    FOREIGN KEY (tenant_id, evaluation_id, case_id, version, run_id) REFERENCES run_results
);

DO $$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['job_errors', 'judge_inputs'] LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format('CREATE POLICY tenant_isolation ON %I TO evals_app '
                       'USING (tenant_id = current_setting(''app.tenant_id'', true)) '
                       'WITH CHECK (tenant_id = current_setting(''app.tenant_id'', true))', t);
        EXECUTE format('CREATE POLICY platform ON %I TO evals_platform '
                       'USING (true) WITH CHECK (true)', t);
        EXECUTE format('GRANT SELECT, INSERT ON %I TO evals_app', t);
        EXECUTE format('GRANT SELECT, INSERT, DELETE ON %I TO evals_platform', t);
        EXECUTE format('GRANT SELECT, DELETE ON %I TO evals_retention', t);
    END LOOP;
END
$$;

CREATE POLICY retention ON job_errors FOR ALL TO evals_retention USING (
    EXISTS (SELECT 1 FROM jobs j WHERE j.tenant_id = job_errors.tenant_id
            AND j.job_id = job_errors.job_id
            AND j.status IN ('done', 'failed', 'dead', 'discarded')
            AND j.finished_at < now() - interval '1 year'));
CREATE POLICY retention ON judge_inputs FOR ALL TO evals_retention USING (
    EXISTS (SELECT 1 FROM evaluations e WHERE e.tenant_id = judge_inputs.tenant_id
            AND e.evaluation_id = judge_inputs.evaluation_id
            AND e.ingested_at < now() - interval '1 year'));

-- The claim now sets a lease per kind (p_leases: {"kind": seconds}) and a fresh token.
DROP FUNCTION evals_claim_job(text[]);
CREATE FUNCTION evals_claim_job(p_kinds text[], p_leases jsonb)
RETURNS TABLE (tenant_id text, job_id text, kind text, payload jsonb, created_by text,
               attempts integer, max_attempts integer, lease_token text)
LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, public AS $$
    UPDATE jobs j SET status = 'running', attempts = j.attempts + 1, started_at = now(),
        lease_until = now() + make_interval(secs => COALESCE((p_leases ->> j.kind)::int, 300)),
        lease_token = md5(random()::text || clock_timestamp()::text || j.job_id)
    FROM (SELECT q.tenant_id, q.job_id FROM jobs q
          WHERE q.status = 'queued' AND q.next_attempt_at <= now() AND q.kind = ANY(p_kinds)
          ORDER BY q.next_attempt_at, q.created_at, q.job_id
          LIMIT 1 FOR UPDATE SKIP LOCKED) ready
    WHERE j.tenant_id = ready.tenant_id AND j.job_id = ready.job_id
    RETURNING j.tenant_id, j.job_id, j.kind, j.payload, j.created_by, j.attempts,
              j.max_attempts, j.lease_token
$$;
REVOKE ALL ON FUNCTION evals_claim_job(text[], jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION evals_claim_job(text[], jsonb) TO evals_app;

-- PL5.R7: a running job whose lease has run out goes back to the queue, or is dead when
-- that was its last attempt. The lost attempt is recorded as an error. Returns how many
-- jobs moved. Like the claim, it is the worker's way across tenants.
CREATE FUNCTION evals_expire_leases()
RETURNS integer
LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, public AS $$
    WITH expired AS (
        SELECT q.tenant_id, q.job_id, q.attempts, q.max_attempts FROM jobs q
        WHERE q.status = 'running' AND q.lease_until < now()
        FOR UPDATE SKIP LOCKED
    ), logged AS (
        INSERT INTO job_errors (tenant_id, job_id, attempt, error)
        SELECT e.tenant_id, e.job_id, e.attempts,
               'the worker stopped before the job ended (its lease ran out)' FROM expired e
    ), moved AS (
        UPDATE jobs j SET
            status = CASE WHEN e.attempts >= e.max_attempts THEN 'dead' ELSE 'queued' END,
            finished_at = CASE WHEN e.attempts >= e.max_attempts THEN now() END,
            next_attempt_at = now(), lease_until = NULL, lease_token = NULL,
            last_error = 'the worker stopped before the job ended (its lease ran out)'
        FROM expired e WHERE j.tenant_id = e.tenant_id AND j.job_id = e.job_id
        RETURNING 1
    )
    SELECT count(*)::integer FROM moved
$$;
REVOKE ALL ON FUNCTION evals_expire_leases() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION evals_expire_leases() TO evals_app;
