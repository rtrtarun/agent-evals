-- PL5.R7 fix: one claim takes exactly one job.
--
-- In 0010 and 0016 the ready job came from a LIMIT 1 ... FOR UPDATE SKIP LOCKED subquery
-- joined in UPDATE ... FROM. When the planner put that subquery on the inner side of a
-- nested loop (likely when the statistics say the queue is empty), it scanned it again for
-- each outer row. Each scan skipped the rows already locked and returned the next job, so
-- one call could claim several jobs. The worker took the first row; the others stayed
-- running until their leases ran out, and then counted a lost attempt.
--
-- A MATERIALIZED common table expression is evaluated once, whatever the plan.
CREATE OR REPLACE FUNCTION evals_claim_job(p_kinds text[], p_leases jsonb)
RETURNS TABLE (tenant_id text, job_id text, kind text, payload jsonb, created_by text,
               attempts integer, max_attempts integer, lease_token text)
LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, public AS $$
    WITH ready AS MATERIALIZED (
        SELECT q.tenant_id, q.job_id FROM jobs q
        WHERE q.status = 'queued' AND q.next_attempt_at <= now() AND q.kind = ANY(p_kinds)
        ORDER BY q.next_attempt_at, q.created_at, q.job_id
        LIMIT 1 FOR UPDATE SKIP LOCKED
    )
    UPDATE jobs j SET status = 'running', attempts = j.attempts + 1, started_at = now(),
        lease_until = now() + make_interval(secs => COALESCE((p_leases ->> j.kind)::int, 300)),
        lease_token = md5(random()::text || clock_timestamp()::text || j.job_id)
    FROM ready
    WHERE j.tenant_id = ready.tenant_id AND j.job_id = ready.job_id
    RETURNING j.tenant_id, j.job_id, j.kind, j.payload, j.created_by, j.attempts,
              j.max_attempts, j.lease_token
$$;
REVOKE ALL ON FUNCTION evals_claim_job(text[], jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION evals_claim_job(text[], jsonb) TO evals_app;
