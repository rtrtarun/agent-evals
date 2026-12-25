-- M2.5 Human review (PL11): reviews of queue items, and the draft changes they propose.
--
-- A review never touches a result: these tables only reference evaluations. A queue item is
-- a run (run_id set) or a trial group (run_id '' for NON_DETERMINISTIC_TRIALS).

CREATE TABLE reviews (
    tenant_id      text NOT NULL,
    review_id      text NOT NULL,
    evaluation_id  text NOT NULL,
    case_id        text NOT NULL,
    version        text NOT NULL,
    run_id         text NOT NULL,             -- '' for a whole trial group
    reviewer       text NOT NULL,             -- the actor: user:<id> or key:<id>
    decision       text NOT NULL CHECK (decision IN ('agree', 'disagree', 'needs_case_change')),
    note           text NOT NULL,
    proposed_label text CHECK (proposed_label IN ('good', 'borderline', 'bad')),
    created_at     timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, review_id),
    FOREIGN KEY (tenant_id, evaluation_id) REFERENCES evaluations
);
CREATE INDEX reviews_item ON reviews (tenant_id, evaluation_id, case_id, version, run_id);

-- The change a disagree or needs_case_change proposes, and what became of its pull request.
CREATE TABLE draft_changes (
    tenant_id     text NOT NULL,
    draft_id      text NOT NULL,
    review_id     text NOT NULL,
    evaluation_id text NOT NULL,
    case_id       text NOT NULL,
    proposal      jsonb NOT NULL,             -- {"expected_label": ..., "run_id": ...} or a note
    status        text NOT NULL CHECK (status IN ('not_configured', 'pending', 'opened', 'failed')),
    pr_url        text,
    error         text,
    created_at    timestamptz NOT NULL DEFAULT now(),
    updated_at    timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, draft_id),
    FOREIGN KEY (tenant_id, review_id) REFERENCES reviews
);

DO $$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['reviews', 'draft_changes'] LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format('CREATE POLICY tenant_isolation ON %I TO evals_app '
                       'USING (tenant_id = current_setting(''app.tenant_id'', true)) '
                       'WITH CHECK (tenant_id = current_setting(''app.tenant_id'', true))', t);
        EXECUTE format('CREATE POLICY platform ON %I TO evals_platform '
                       'USING (true) WITH CHECK (true)', t);
        EXECUTE format('GRANT SELECT, DELETE ON %I TO evals_retention', t);
        EXECUTE format('CREATE POLICY retention ON %I FOR ALL TO evals_retention USING ('
                       'EXISTS (SELECT 1 FROM evaluations e WHERE e.tenant_id = %I.tenant_id '
                       'AND e.evaluation_id = %I.evaluation_id '
                       'AND e.ingested_at < now() - interval ''1 year''))', t, t, t);
    END LOOP;
END
$$;

GRANT SELECT, INSERT ON reviews, draft_changes TO evals_app;
GRANT UPDATE (status, pr_url, error, updated_at) ON draft_changes TO evals_app;
GRANT SELECT, INSERT, DELETE ON reviews, draft_changes TO evals_platform;
