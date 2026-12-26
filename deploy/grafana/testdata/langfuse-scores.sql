-- Backlog B9: a stand-in for Langfuse's ClickHouse, for deploy/grafana/check.py --queries.
-- The table is Langfuse v4.105.0's own scores table (packages/shared/clickhouse/migrations/
-- canonical/0003_scores.up.sql, unclustered); later migrations add columns the dashboard
-- does not read. The rows are what `python -m evalsuite run --langfuse` and a reviewer in
-- an annotation queue write, over the last three days, in project ci-project.
CREATE TABLE IF NOT EXISTS scores (
    `id` String,
    `timestamp` DateTime64(3),
    `project_id` String,
    `trace_id` String,
    `observation_id` Nullable(String),
    `name` String,
    `value` Float64,
    `source` String,
    `comment` Nullable(String) CODEC(ZSTD(1)),
    `author_user_id` Nullable(String),
    `config_id` Nullable(String),
    `data_type` String,
    `string_value` Nullable(String),
    `queue_id` Nullable(String),
    `created_at` DateTime64(3) DEFAULT now(),
    `updated_at` DateTime64(3) DEFAULT now(),
    event_ts DateTime64(3),
    `is_deleted` UInt8,
    INDEX idx_id id TYPE bloom_filter(0.001) GRANULARITY 1,
    INDEX idx_project_trace_observation (project_id, trace_id, observation_id) TYPE bloom_filter(0.001) GRANULARITY 1
) ENGINE = ReplacingMergeTree(event_ts, is_deleted) PARTITION BY toYYYYMM(timestamp)
PRIMARY KEY (project_id, toDate(timestamp), name)
ORDER BY (project_id, toDate(timestamp), name, id);

INSERT INTO scores (id, timestamp, project_id, trace_id, name, value, source, data_type,
                    string_value, queue_id, event_ts, is_deleted)
SELECT concat('s', toString(number)),
       now64(3) - toIntervalHour(number * 7),
       if(number % 10 = 9, 'other-project', 'ci-project'),
       concat('t', toString(intDiv(number, 6))),
       ['verdict', 'label_match', 'C3', 'C7', 'J1 judge', 'reviewer-agrees'][number % 6 + 1],
       [0, number % 3 != 0, 1, 0.5, 0.8, number % 2][number % 6 + 1],
       if(number % 6 = 5, 'ANNOTATION', 'API'),
       ['CATEGORICAL', 'BOOLEAN', 'NUMERIC', 'NUMERIC', 'NUMERIC', 'BOOLEAN'][number % 6 + 1],
       if(number % 6 = 0, ['PASS', 'FAIL', 'BORDERLINE'][intDiv(number, 6) % 3 + 1], NULL),
       if(number % 6 = 5, 'q1', NULL),
       now64(3), 0
FROM numbers(60);
