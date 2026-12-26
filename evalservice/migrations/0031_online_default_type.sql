-- Backlog B12: a per-tenant default request type for live traces (PL22).
--
-- M4.8 never guessed a request type: a trace without a request_type:<type> tag was kept as
-- not gradable. The owner chose on 2026-12-26 that a tenant may set a default type in
-- Settings for such traces. A tag on the trace still wins, and a tag that names no known
-- type is still not gradable. The default can never be cleanup_confirmed: a confirmation
-- belongs to one conversation, so a tenant-wide setting cannot give one. Each online score
-- records whether its type came from the default.
ALTER TABLE online_settings ADD COLUMN default_request_type text
    CHECK (default_request_type IN ('read_only', 'cleanup_unconfirmed', 'explanation'));
GRANT UPDATE (default_request_type) ON online_settings TO evals_app;

ALTER TABLE online_scores ADD COLUMN request_type_default boolean NOT NULL DEFAULT false;
