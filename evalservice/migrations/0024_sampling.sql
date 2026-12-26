-- Backlog B6: draft sampling from failure clusters (PL28.R4, PL21.R7).
--
-- online_scores.clusters: the cluster keys of a scored trace's failing and partial checks,
-- each 16 hex characters of sha256(check id, normalised reason) (evalsuite/clusters.py). A
-- key is a hash, not text, so the table still holds no trace text and no check reason. An
-- import can then read the live traces that failed the way a cluster did. Rows stay
-- insert-only: the column is set when a row is written. Rows from before this migration have
-- no keys and are never picked by a cluster.
ALTER TABLE online_scores ADD COLUMN clusters text[] NOT NULL DEFAULT '{}'
    CHECK (array_position(clusters, NULL) IS NULL AND cardinality(clusters) <= 64);
CREATE INDEX online_scores_clusters ON online_scores USING gin (clusters);
