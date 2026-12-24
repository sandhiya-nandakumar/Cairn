-- Cairn hot store. Every table the agent can read lives in this one database.
CREATE DATABASE IF NOT EXISTS cairn;

CREATE TABLE IF NOT EXISTS cairn.logs (
  ts DateTime64(3, 'UTC') CODEC(Delta, ZSTD(3)),
  service LowCardinality(String),
  severity LowCardinality(String),
  event_id String CODEC(ZSTD(3)),
  template String CODEC(ZSTD(3)),
  message String CODEC(ZSTD(3)),
  host LowCardinality(String),
  signature UInt64 MATERIALIZED cityHash64(service, template),
  INDEX idx_message message TYPE tokenbf_v1(8192, 3, 0) GRANULARITY 4
) ENGINE = MergeTree
PARTITION BY toDate(ts) ORDER BY (service, severity, ts)
TTL toDateTime(ts) + INTERVAL 14 DAY
SETTINGS non_replicated_deduplication_window = 1000;

CREATE TABLE IF NOT EXISTS cairn.metrics (
  ts DateTime64(3, 'UTC') CODEC(Delta, ZSTD(3)),
  service LowCardinality(String),
  metric LowCardinality(String),
  value Float64 CODEC(Gorilla, ZSTD(3))
) ENGINE = MergeTree
PARTITION BY toDate(ts) ORDER BY (service, metric, ts)
TTL toDateTime(ts) + INTERVAL 14 DAY
SETTINGS non_replicated_deduplication_window = 1000;

-- 1-minute rollup: the agent reads this, not the raw points.
CREATE TABLE IF NOT EXISTS cairn.metrics_1m (
  minute DateTime('UTC'),
  service LowCardinality(String),
  metric LowCardinality(String),
  total SimpleAggregateFunction(sum, Float64),
  points SimpleAggregateFunction(sum, UInt64),
  peak SimpleAggregateFunction(max, Float64)
) ENGINE = AggregatingMergeTree
PARTITION BY toDate(minute) ORDER BY (service, metric, minute)
TTL minute + INTERVAL 90 DAY
SETTINGS non_replicated_deduplication_window = 1000;

CREATE MATERIALIZED VIEW IF NOT EXISTS cairn.metrics_1m_mv TO cairn.metrics_1m AS
SELECT toStartOfMinute(toDateTime(ts, 'UTC')) AS minute, service, metric,
       sum(value) AS total, toUInt64(count()) AS points, max(value) AS peak
FROM cairn.metrics GROUP BY minute, service, metric;

-- Error-signature deduplication: thousands of lines collapse to one row per minute.
CREATE TABLE IF NOT EXISTS cairn.error_clusters_1m (
  minute DateTime('UTC'),
  service LowCardinality(String),
  severity LowCardinality(String),
  signature UInt64,
  template SimpleAggregateFunction(any, String),
  example SimpleAggregateFunction(any, String),
  hits SimpleAggregateFunction(sum, UInt64),
  first_seen SimpleAggregateFunction(min, DateTime64(3, 'UTC')),
  last_seen SimpleAggregateFunction(max, DateTime64(3, 'UTC'))
) ENGINE = AggregatingMergeTree
PARTITION BY toDate(minute) ORDER BY (service, severity, signature, minute)
TTL minute + INTERVAL 90 DAY
SETTINGS non_replicated_deduplication_window = 1000;

CREATE MATERIALIZED VIEW IF NOT EXISTS cairn.error_clusters_1m_mv TO cairn.error_clusters_1m AS
SELECT toStartOfMinute(toDateTime(at, 'UTC')) AS minute, service, severity, signature, any(tpl) AS template, any(msg) AS example,
       toUInt64(count()) AS hits, min(at) AS first_seen, max(at) AS last_seen
FROM (SELECT ts AS at, service, severity, template AS tpl, message AS msg, cityHash64(service, template) AS signature
      FROM cairn.logs WHERE severity IN ('WARN', 'ERROR', 'FATAL'))
GROUP BY minute, service, severity, signature;

CREATE TABLE IF NOT EXISTS cairn.schema_snapshots (
  captured_at DateTime64(3, 'UTC'),
  table_name LowCardinality(String),
  column_name String,
  data_type LowCardinality(String),
  owner_service LowCardinality(String)
) ENGINE = MergeTree ORDER BY (table_name, captured_at, column_name)
SETTINGS non_replicated_deduplication_window = 1000;

CREATE TABLE IF NOT EXISTS cairn.commits (
  ts DateTime64(3, 'UTC'),
  sha String,
  author String,
  service LowCardinality(String),
  message String,
  files Array(String),
  diff String CODEC(ZSTD(3)),
  origin LowCardinality(String)
) ENGINE = MergeTree ORDER BY (ts, sha)
SETTINGS non_replicated_deduplication_window = 1000;

CREATE TABLE IF NOT EXISTS cairn.dependencies (
  upstream LowCardinality(String),
  downstream LowCardinality(String),
  kind LowCardinality(String)
) ENGINE = ReplacingMergeTree ORDER BY (upstream, downstream)
SETTINGS non_replicated_deduplication_window = 1000;

-- Where each service's data comes from: SIMULATED or LIVE. Shown in the UI and in every approval package.
CREATE TABLE IF NOT EXISTS cairn.sources (
  service LowCardinality(String),
  origin LowCardinality(String),
  detail String
) ENGINE = ReplacingMergeTree ORDER BY service
SETTINGS non_replicated_deduplication_window = 1000;

CREATE TABLE IF NOT EXISTS cairn.dq_checks (
  ts DateTime64(3, 'UTC'),
  service LowCardinality(String),
  table_name LowCardinality(String),
  check_name LowCardinality(String),
  status LowCardinality(String),
  observed Float64,
  expected Float64,
  detail String
) ENGINE = MergeTree ORDER BY (table_name, check_name, ts)
SETTINGS non_replicated_deduplication_window = 1000;

CREATE TABLE IF NOT EXISTS cairn.pipeline_runs (
  ts DateTime64(3, 'UTC'),
  service LowCardinality(String),
  job String,
  status LowCardinality(String),
  duration_s Float64,
  rows_out UInt64,
  error String
) ENGINE = MergeTree ORDER BY (service, ts)
SETTINGS non_replicated_deduplication_window = 1000;
