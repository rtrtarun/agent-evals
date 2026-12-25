-- M2.6 security review, finding SR-1: the service should not log in as the database owner.
--
-- Until now the service connected as the owner and ran SET ROLE evals_app. Injected SQL
-- could RESET ROLE and act as the owner: every table, row-level security bypassed, DDL.
-- evals_service is a login for the service that holds no privilege of its own (NOINHERIT,
-- no grants). It may only SET ROLE to evals_app, for requests, and evals_platform, for
-- tenant administration (scoped.platform_tx). RESET ROLE leaves it with nothing.
--
-- The role is created without a password, so it cannot log in yet. The operator gives it
-- one with: EVALS_SERVICE_PASSWORD=... python -m evalservice service-login
-- Operator commands (migrate, ingest, retention, grant-service-admin) keep using the owner.

DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'evals_service') THEN
        CREATE ROLE evals_service NOLOGIN NOINHERIT;
    END IF;
END
$$;

GRANT evals_app, evals_platform TO evals_service;

-- So a service started as evals_service can check that the schema is current (and refuse
-- to start if it is not) without being able to migrate it.
GRANT SELECT ON schema_migrations TO evals_app;
