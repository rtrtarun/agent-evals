-- M3.2 Trace import (PL21): draft cases, each tenant's own.
--
-- A draft is never graded (PL21.R5): no code path passes this table to evalsuite. It
-- becomes a case only by a pull request to the cases repository (M3.3).
--
-- body is the redacted draft case (PL19); the raw trace and the map from original values
-- to placeholders are never stored. While redaction is pending (the model pass could not
-- run, PL19.R8) body is NULL, and a later import fills it. redactions holds counts by pass
-- and type only. to_confirm lists the fields a reviewer must fill in (PL21.R4).
--
-- trace_ref is the source's trace id when it has a plain id shape, else its sha256.
-- (source_kind, trace_ref) is unique, so importing a trace twice adds nothing (PL21.R6).

CREATE TABLE draft_cases (
    tenant_id   text NOT NULL REFERENCES tenants,
    draft_id    text NOT NULL,
    source      text NOT NULL CHECK (source IN ('trace', 'synthetic', 'adversarial')),
    source_kind text NOT NULL CHECK (source_kind ~ '^[a-z][a-z_]{0,31}$'),
    trace_ref   text NOT NULL,
    status      text NOT NULL CHECK (status IN ('draft', 'redaction_pending', 'proposed',
                                                'merged', 'rejected')),
    body        jsonb,
    redactions  jsonb NOT NULL DEFAULT '{}',
    to_confirm  jsonb NOT NULL DEFAULT '[]',
    job_id      text,
    created_by  text NOT NULL,
    created_at  timestamptz NOT NULL DEFAULT now(),
    updated_at  timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, draft_id),
    UNIQUE (tenant_id, source_kind, trace_ref),
    CHECK ((status = 'redaction_pending') = (body IS NULL))
);
CREATE INDEX draft_cases_inbox ON draft_cases (tenant_id, status, created_at);

ALTER TABLE draft_cases ENABLE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON draft_cases TO evals_app
    USING (tenant_id = current_setting('app.tenant_id', true))
    WITH CHECK (tenant_id = current_setting('app.tenant_id', true));
CREATE POLICY platform ON draft_cases TO evals_platform USING (true) WITH CHECK (true);
GRANT SELECT, INSERT ON draft_cases TO evals_app;
GRANT UPDATE (status, body, redactions, to_confirm, job_id, updated_at)
    ON draft_cases TO evals_app;
GRANT SELECT, DELETE ON draft_cases TO evals_platform;

-- Drafts go after 90 days without a change (D6).
GRANT SELECT, DELETE ON draft_cases TO evals_retention;
CREATE POLICY retention ON draft_cases FOR ALL TO evals_retention
    USING (updated_at < now() - interval '90 days');
