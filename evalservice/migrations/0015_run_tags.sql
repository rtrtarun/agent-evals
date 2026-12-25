-- M3.5 Adversarial cases (PL29): S2 filters runs by a case's tags.
--
-- Tags label a case, such as ["adversarial", "escalation"]. They never change a verdict
-- or a hash (D3, extended). A run of an untagged case has an empty list. Stored results
-- stay insert-only: the column has a default, and old rows keep it.

ALTER TABLE run_results ADD COLUMN tags text[] NOT NULL DEFAULT '{}';
CREATE INDEX run_results_tags ON run_results USING gin (tags);
