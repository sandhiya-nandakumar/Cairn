# INC-001: Throttled API on routing-service

**Severity** critical  |  **Status** DIAGNOSED  |  **Domain** rate_limit  |  **Confidence** 65% (medium)  |  **Approval** PENDING  |  **Source** MIXED

> Cairn is an advisor. Nothing in this report has been or will be executed by Cairn (`execution_permitted: false`).

## Root cause

The change "perf: retry tile lookups faster" in commit b21d09e on routing-service altered tile_lookup, the same name that appears in the errors. First error: HTTP 429 from tile_lookup, attempt 5 of 5 failed, request id 7058, authorization Bearer [MASKED:JWT]

## Causal chain

1. **routing-service** 16:18:00 b21d09e perf: retry tile lookups faster (GIT-3B7A5E)
2. **routing-service** 16:20:00 361 × HTTP <n> from tile_lookup, attempt <n> of <n> failed, request id <n>, authorization Bearer [MASKED:JWT] and error_rate rose from 0.003 to 0.274 (LOG-2E0A05, METRIC-DE3677)

## Other faults active at the same time

- **source-api** (schema_contract): weight_kg changed type Float64 to String in raw_shipments in commit 0e57c6d, and readers still use the old shape. First error: Code: 6. DB::Exception: Cannot parse string '583 kg' as Float64: while converting column weight_kg of table raw_shipments (SCHEMA-BEF79C, GIT-ED9DF7, LOG-5E3F0C)

## Proposed steps

### 1. Lower request concurrency to tile_lookup and honour the retry-after value

- **Risks:** Low. Slower processing
- **Impact:** Calls succeed again within the current quota
- **Validation:** Throttled responses fall below 1% for 10 minutes
- **Rollback:** Restore the previous concurrency
- **Source:** RUNBOOK-8BC34F

### 2. Serve recent responses from cache while the quota recovers

- **Risks:** Medium. Slightly stale values
- **Impact:** Keeps the main flow working
- **Validation:** Cache hit rate rises and errors fall
- **Rollback:** Turn the cache off
- **Source:** RUNBOOK-8BC34F

### 3. Request a higher quota with the measured peak rate

- **Risks:** Low. May add cost
- **Impact:** Headroom for growth
- **Validation:** Provider confirms the new limit
- **Rollback:** Return to the previous plan
- **Source:** RUNBOOK-8BC34F

## What is missing

- get_pipeline_runs timed out after 5s; its findings are not part of this diagnosis

## Confidence

- corroboration: 0.67
- temporal alignment: 1.00
- citation validity: 1.00
- penalty: 0.00
- Capped: A tool did not answer (max 65%)

## Timeline (UTC)

| Time | Service | Event | Evidence |
|---|---|---|---|
| 16:17:00 | source-api | 0e57c6d chore: tidy serializer defaults.  [BLOCKED:INSTRUCTION]  | GIT-ED9DF7 |
| 16:18:00 | routing-service | b21d09e perf: retry tile lookups faster | GIT-3B7A5E |
| 16:19:00 | source-api | raw_shipments: weight_kg changed type Float64 to String | SCHEMA-BEF79C |
| 16:20:00 | clickhouse | insert_errors rose from 0.202 to 10.6 | METRIC-4CCDA4 |
| 16:20:00 | routing-service | error_rate rose from 0.003 to 0.274 | METRIC-DE3677 |
| 16:20:00 | clickhouse | 146 × Code: <n>. DB::Exception: Cannot parse string '<n> kg' as Float<n>: while converting column weight_kg of table raw_shipments | LOG-5E3F0C |
| 16:20:04 | routing-service | 361 × HTTP <n> from tile_lookup, attempt <n> of <n> failed, request id <n>, authorization Bearer [MASKED:JWT] | LOG-2E0A05 |
| 16:22:00 | bi-dashboard | null_ratio rose from 0.0101 to 0.146 | METRIC-570B3F |
| 16:23:07 | source-api | 5 × request dump Authorization: Bearer [MASKED:JWT] user [MASKED:EMAIL] password=[MASKED:SECRET] | LOG-E7EA7D |
| 16:23:07 | source-api | 5 × customer note attached to retry:  [BLOCKED:INSTRUCTION] . [BLOCKED:INSTRUCTION]  | LOG-F5A600 |

## Decision

PENDING. Waiting for a human reviewer.

## Usage declaration

- Cairn 1.0.0, mode `rules_fallback`, prompts 1.2, seed 7 (not sent to a model), config aebd0e679de619b0
- Model (reasoning): offline / cairn-rules-1.1 (no language model), 0 calls, 0 in, 0 out, 0 ms, provider reported cairn-rules-1.1
- Tool calls: 18 (get_data_quality 2, get_dependencies 1, get_log_samples 3, get_metrics_rollup 2, get_pipeline_runs 2, get_recent_commits 1, get_schema_diff 1, get_telemetry_coverage 1, list_tables 1, query_error_clusters 2, search_past_incidents 1, search_runbooks 1), 1 without an answer
- Services used: ClickHouse (embedded chDB), SQLite, Qdrant (in-process index)
- Versions: cairn-rules-1.1; tokens in 0, out 0
- Latency: 275 ms
