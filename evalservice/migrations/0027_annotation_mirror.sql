-- Backlog B8.2: mirror the review queue into a Langfuse annotation queue (PL11.R6). The
-- mirror runs as a job, langfuse_annotation, so a Langfuse outage is retried (PL5).
ALTER TABLE jobs DROP CONSTRAINT jobs_kind_check;
ALTER TABLE jobs ADD CONSTRAINT jobs_kind_check
    CHECK (kind IN ('judge', 'langfuse_export', 'trace_import', 'online_score',
                    'synthetic_drafts', 'alert', 'langfuse_annotation'));
