-- M4.6 Judge calibration and alignment (PL14).
--
-- judge_results gains the criteria version that produced each result. Every result stored
-- so far used the J1 rubric, version '1' (the CLI's and the judge job's).
--
-- judge_criteria holds a tenant's candidate criteria versions. It is insert-only: a
-- version is never edited in place (PL14.R5); changed text gets a new version id. The
-- built-in version '1' is in the code (evalsuite/judge/criteria.py), not here.
--
-- An alignment runs one or more criteria versions over picked labelled runs of one
-- evaluation (PL14.R4). Its results are stored apart from judge_results, so a run can have
-- one result per criteria version, and nothing here touches a verdict (PL14.R6).
ALTER TABLE judge_results ADD COLUMN criteria_version text NOT NULL DEFAULT '1';

CREATE TABLE judge_criteria (
    tenant_id       text NOT NULL REFERENCES tenants,
    version         text NOT NULL CHECK (version ~ '^c[0-9a-f]{12}$'),
    name            text NOT NULL,
    steps           jsonb NOT NULL,
    by_request_type jsonb NOT NULL DEFAULT '{}',
    created_by      text NOT NULL,
    created_at      timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, version)
);

CREATE TABLE judge_alignments (
    tenant_id         text NOT NULL,
    alignment_id      text NOT NULL,
    evaluation_id     text NOT NULL,
    provider          text NOT NULL,
    model             text NOT NULL,
    criteria_versions text[] NOT NULL,
    runs              jsonb NOT NULL,   -- [[case_id, version, run_id], ...]
    created_by        text NOT NULL,
    created_at        timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, alignment_id),
    FOREIGN KEY (tenant_id, evaluation_id) REFERENCES evaluations
);

CREATE TABLE alignment_results (
    tenant_id        text NOT NULL,
    alignment_id     text NOT NULL,
    criteria_version text NOT NULL,
    evaluation_id    text NOT NULL,
    case_id          text NOT NULL,
    version          text NOT NULL,
    run_id           text NOT NULL,
    judge            jsonb NOT NULL,
    at               timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, alignment_id, criteria_version, case_id, version, run_id),
    FOREIGN KEY (tenant_id, alignment_id) REFERENCES judge_alignments,
    FOREIGN KEY (tenant_id, evaluation_id, case_id, version, run_id) REFERENCES run_results
);

DO $$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['judge_criteria', 'judge_alignments', 'alignment_results'] LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format('CREATE POLICY tenant_isolation ON %I TO evals_app '
                       'USING (tenant_id = current_setting(''app.tenant_id'', true)) '
                       'WITH CHECK (tenant_id = current_setting(''app.tenant_id'', true))', t);
        EXECUTE format('CREATE POLICY platform ON %I TO evals_platform '
                       'USING (true) WITH CHECK (true)', t);
        EXECUTE format('GRANT SELECT, INSERT ON %I TO evals_app', t);
        EXECUTE format('GRANT SELECT, INSERT, DELETE ON %I TO evals_platform', t);
    END LOOP;
END $$;

-- Alignments and their results go with their evaluation after a year (D6). Criteria
-- versions are settings, kept until the tenant is deleted.
CREATE POLICY retention ON judge_alignments FOR ALL TO evals_retention USING (
    EXISTS (SELECT 1 FROM evaluations e WHERE e.tenant_id = judge_alignments.tenant_id
            AND e.evaluation_id = judge_alignments.evaluation_id
            AND e.ingested_at < now() - interval '1 year'));
CREATE POLICY retention ON alignment_results FOR ALL TO evals_retention USING (
    EXISTS (SELECT 1 FROM evaluations e WHERE e.tenant_id = alignment_results.tenant_id
            AND e.evaluation_id = alignment_results.evaluation_id
            AND e.ingested_at < now() - interval '1 year'));
GRANT SELECT, DELETE ON judge_alignments, alignment_results TO evals_retention;
