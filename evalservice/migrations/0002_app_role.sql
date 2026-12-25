-- The role the service works as. It can read and insert, never update or delete:
-- stored results are insert-only. Migrations run as the connecting (owner) user.

DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'evals_app') THEN
        CREATE ROLE evals_app NOLOGIN;
    END IF;
END
$$;

GRANT USAGE ON SCHEMA public TO evals_app;
GRANT SELECT, INSERT ON tenants, datasets, dataset_versions, evaluations, manifests,
    run_results, check_results, judge_results, comparisons TO evals_app;
REVOKE UPDATE, DELETE, TRUNCATE ON tenants, datasets, dataset_versions, evaluations,
    manifests, run_results, check_results, judge_results, comparisons FROM evals_app;

-- So the owner can SET ROLE evals_app for each service connection.
GRANT evals_app TO CURRENT_USER;
