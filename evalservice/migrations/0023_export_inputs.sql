-- Backlog B3: the Langfuse export as a job (PL5.R1).
--
-- export_inputs: what the export needs of each case that is not in report.json: the
-- request's inventory and the acceptable answers (evalsuite.api.export_case_data). Stored
-- with an evaluation at ingest, like judge_inputs, so a langfuse_export job needs only the
-- evaluation id. Insert-only; an evaluation stored before B3 gets its rows when the same
-- report is ingested again.
CREATE TABLE export_inputs (
    tenant_id     text NOT NULL,
    evaluation_id text NOT NULL,
    case_id       text NOT NULL,
    item          jsonb NOT NULL,
    PRIMARY KEY (tenant_id, evaluation_id, case_id),
    FOREIGN KEY (tenant_id, evaluation_id) REFERENCES evaluations
);

ALTER TABLE export_inputs ENABLE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON export_inputs TO evals_app
    USING (tenant_id = current_setting('app.tenant_id', true))
    WITH CHECK (tenant_id = current_setting('app.tenant_id', true));
CREATE POLICY platform ON export_inputs TO evals_platform USING (true) WITH CHECK (true);
GRANT SELECT, INSERT ON export_inputs TO evals_app;
GRANT SELECT, INSERT, DELETE ON export_inputs TO evals_platform;
GRANT SELECT, DELETE ON export_inputs TO evals_retention;
CREATE POLICY retention ON export_inputs FOR ALL TO evals_retention USING (
    EXISTS (SELECT 1 FROM evaluations e WHERE e.tenant_id = export_inputs.tenant_id
            AND e.evaluation_id = export_inputs.evaluation_id
            AND e.ingested_at < now() - interval '1 year'));
