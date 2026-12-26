-- M4.5 Cost and latency (PL15.R3, PL1.R5): judge spend per tenant against a daily limit.
--
-- Every judge call that reports usage adds one judge_spend row: tokens, and the cost from
-- the configured price table (NULL when the model has no price). The judge job sums the
-- tenant's rows since the start of its day, in its time zone, before each call. At the
-- limit it waits until the next local midnight instead of failing.
ALTER TABLE tenant_limits
    ADD COLUMN judge_usd_per_day numeric(12, 4) CHECK (judge_usd_per_day > 0),   -- NULL: none
    ADD COLUMN time_zone text NOT NULL DEFAULT 'UTC';   -- an IANA name; checked by the service

CREATE TABLE judge_spend (
    tenant_id     text NOT NULL,
    spend_id      bigint GENERATED ALWAYS AS IDENTITY,
    job_id        text NOT NULL,
    evaluation_id text NOT NULL,
    model         text NOT NULL,
    input_tokens  integer CHECK (input_tokens >= 0),
    output_tokens integer CHECK (output_tokens >= 0),
    cost_usd      numeric(12, 6) CHECK (cost_usd >= 0),   -- NULL: the model has no price
    at            timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, spend_id),
    FOREIGN KEY (tenant_id, job_id) REFERENCES jobs
);
CREATE INDEX judge_spend_day ON judge_spend (tenant_id, at);

ALTER TABLE judge_spend ENABLE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON judge_spend TO evals_app
    USING (tenant_id = current_setting('app.tenant_id', true))
    WITH CHECK (tenant_id = current_setting('app.tenant_id', true));
CREATE POLICY platform ON judge_spend TO evals_platform USING (true) WITH CHECK (true);
CREATE POLICY retention ON judge_spend FOR ALL TO evals_retention
    USING (at < now() - interval '1 year');
GRANT SELECT, INSERT ON judge_spend TO evals_app;
GRANT SELECT, INSERT, DELETE ON judge_spend TO evals_platform;
GRANT SELECT, DELETE ON judge_spend TO evals_retention;
