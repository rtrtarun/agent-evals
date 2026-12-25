-- M1 store. Every table carries tenant_id; M1 has one tenant, 'local' (M2 adds more).
-- Applied once, in order, by evalservice.db.migrate. Never edit an applied file: add a new one.

CREATE TABLE tenants (
    tenant_id text PRIMARY KEY,
    name      text NOT NULL
);
INSERT INTO tenants (tenant_id, name) VALUES ('local', 'Local');

CREATE TABLE datasets (
    tenant_id  text NOT NULL REFERENCES tenants,
    dataset_id text NOT NULL,
    PRIMARY KEY (tenant_id, dataset_id)
);

-- A dataset version is the case-set hash (PL12.R1): immutable by construction.
CREATE TABLE dataset_versions (
    tenant_id  text NOT NULL,
    dataset_id text NOT NULL,
    version_id text NOT NULL,
    case_count integer NOT NULL,
    splits     jsonb NOT NULL,           -- {"dev": 9, "holdout": 2}
    members    jsonb NOT NULL,           -- {case_id: {"hash": ..., "split": ...}}
    first_seen timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, dataset_id, version_id),
    FOREIGN KEY (tenant_id, dataset_id) REFERENCES datasets
);

-- One evaluation per manifest. report is report.json plus label_mismatches, as stored.
CREATE TABLE evaluations (
    tenant_id       text NOT NULL REFERENCES tenants,
    evaluation_id   text NOT NULL,
    dataset_id      text NOT NULL,
    dataset_version text NOT NULL,
    version_filter  text,
    report_sha256   text NOT NULL,
    report          jsonb NOT NULL,
    ingested_at     timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, evaluation_id),
    FOREIGN KEY (tenant_id, dataset_id, dataset_version) REFERENCES dataset_versions
);

CREATE TABLE manifests (
    tenant_id              text NOT NULL,
    evaluation_id          text NOT NULL,
    code_sha               text,
    dirty                  boolean NOT NULL,
    case_set_hash          text NOT NULL,
    checks_version         jsonb NOT NULL,
    judge_criteria_version text,
    manifest               jsonb NOT NULL,
    PRIMARY KEY (tenant_id, evaluation_id),
    FOREIGN KEY (tenant_id, evaluation_id) REFERENCES evaluations
);

-- Insert-only (0002 grants the service no UPDATE or DELETE).
CREATE TABLE run_results (
    tenant_id      text NOT NULL,
    evaluation_id  text NOT NULL,
    case_id        text NOT NULL,
    version        text NOT NULL,
    run_id         text NOT NULL,
    request        text NOT NULL,
    request_type   text NOT NULL,
    split          text NOT NULL,
    trials         boolean NOT NULL,
    verdict        text NOT NULL CHECK (verdict IN ('PASS', 'BORDERLINE', 'FAIL')),
    expected_label text CHECK (expected_label IN ('good', 'borderline', 'bad')),
    label_mismatch boolean NOT NULL,
    detail         jsonb NOT NULL,       -- the run object from report.json
    PRIMARY KEY (tenant_id, evaluation_id, case_id, version, run_id),
    FOREIGN KEY (tenant_id, evaluation_id) REFERENCES evaluations
);
CREATE INDEX run_results_verdict ON run_results (tenant_id, evaluation_id, verdict);

-- Run checks have run_id; group checks (C9) have run_id ''.
CREATE TABLE check_results (
    tenant_id     text NOT NULL,
    evaluation_id text NOT NULL,
    case_id       text NOT NULL,
    version       text NOT NULL,
    run_id        text NOT NULL,
    check_id      text NOT NULL,
    dimension     text NOT NULL,
    severity      text NOT NULL,
    status        text NOT NULL CHECK (status IN ('PASS', 'PARTIAL', 'FAIL', 'NOT_APPLICABLE')),
    score         double precision,
    reason        text NOT NULL,
    PRIMARY KEY (tenant_id, evaluation_id, case_id, version, run_id, check_id),
    FOREIGN KEY (tenant_id, evaluation_id) REFERENCES evaluations
);
CREATE INDEX check_results_check ON check_results (tenant_id, evaluation_id, check_id, status);

-- Advisory model judge output, when the evaluation ran with --judge. Never feeds a verdict.
CREATE TABLE judge_results (
    tenant_id     text NOT NULL,
    evaluation_id text NOT NULL,
    case_id       text NOT NULL,
    version       text NOT NULL,
    run_id        text NOT NULL,
    judge         jsonb NOT NULL,
    PRIMARY KEY (tenant_id, evaluation_id, case_id, version, run_id),
    FOREIGN KEY (tenant_id, evaluation_id, case_id, version, run_id) REFERENCES run_results
);

-- The comparison that came with the evaluation, stored only if it matches the report.
CREATE TABLE comparisons (
    tenant_id     text NOT NULL,
    evaluation_id text NOT NULL,
    base          text NOT NULL,
    new           text NOT NULL,
    comparison    jsonb NOT NULL,
    PRIMARY KEY (tenant_id, evaluation_id, base, new),
    FOREIGN KEY (tenant_id, evaluation_id) REFERENCES evaluations
);
