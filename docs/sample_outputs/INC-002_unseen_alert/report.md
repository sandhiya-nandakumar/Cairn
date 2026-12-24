# INC-002: Unexplained alert on billing-gateway

**Severity** medium  |  **Status** INCONCLUSIVE  |  **Domain** undetermined  |  **Confidence** 0% (low)  |  **Approval** PENDING  |  **Source** MIXED

> Cairn is an advisor. Nothing in this report has been or will be executed by Cairn (`execution_permitted: false`).

## Root cause

No cause was found for the alert on billing-gateway. A separate fault is active on inventory-db and is listed below.

## Other faults active at the same time

- **inventory-db** (schema_contract): hub_id was renamed to hub_id_v2 in raw_inventory in commit 70cdc5b, and readers still use the old shape. First error: Code: 47. DB::Exception: Missing columns: 'hub_id' while processing query: INSERT INTO raw_inventory batch 3467 (UNKNOWN_IDENTIFIER) (SCHEMA-A0615B, GIT-310EBE, LOG-B25A46, RUN-31D959, LOG-7CD4EE)
- **auth-service** (auth_connectivity): auth-service is where the failure starts: OAuth refresh failed: invalid_grant, client credential for carrier-feed expired at 2026-12-24T16:21:00Z. No related change was found. (LOG-32CC20, LOG-04029F)

## What is missing

- billing-gateway sent no logs or metrics in this window; connect its telemetry or check the service name
- No evidence links the active fault on inventory-db to billing-gateway
- No commit or schema change explains the start; ask the service owner about manual changes
- No error text was found for the affected services
- No runbook matches this failure, so no steps are proposed

## Confidence

- corroboration: 0.00
- temporal alignment: 0.00
- citation validity: 0.00
- penalty: 0.00
- Capped: No change event explains the start (max 75%)
- Capped: Only one kind of evidence (max 45%)
- Capped: Metrics moved but nothing says why (max 30%)
- Capped: No failure domain fits (max 25%)

## Timeline (UTC)

| Time | Service | Event | Evidence |
|---|---|---|---|
| 16:17:00 | inventory-db | 70cdc5b refactor: rename hub_id to hub_id_v2 in raw_inventory payload | GIT-310EBE |
| 16:18:00 | inventory-db | raw_inventory: hub_id became hub_id_v2 | SCHEMA-A0615B |
| 16:19:00 | clickhouse | insert_errors rose from 0.199 to 30.4 | METRIC-B890C4 |
| 16:19:01 | clickhouse | 325 × Code: <n>. DB::Exception: Missing columns: 'hub_id' while processing query: INSERT INTO raw_inventory batch <n> (UNKNOWN_IDENTIFIER) | LOG-B25A46 |
| 16:20:00 | clickhouse | rows_inserted_per_min fell from 56,684 to 29,589 | METRIC-F621A4 |
| 16:21:00 | auth-service | token_refresh_success fell from 0.999 to 0.481 | METRIC-3ADC5E |
| 16:21:00 | dbt | models_failed rose from 0 to 2.27 | METRIC-EFBDD2 |
| 16:21:00 | dbt | dbt_hourly failed 3 of 3 runs | RUN-31D959 |
| 16:21:01 | auth-service | 132 × OAuth refresh failed: invalid_grant, client credential for carrier-feed expired at <ts> | LOG-32CC20 |
| 16:21:05 | dbt | 66 × Database Error in model stg_raw_inventory: column "hub_id" does not exist, compiled code at target/run/<n>.sql | LOG-7CD4EE |
| 16:22:00 | source-api | requests_per_min fell from 1,192 to 773 | METRIC-4A03B9 |
| 16:22:00 | bi-dashboard | freshness_min rose from 4.01 to 35.3 | METRIC-6B3ABF |
| 16:22:00 | source-api | error_rate rose from 0.004 to 0.349 | METRIC-E32BC6 |
| 16:22:01 | source-api | 220 × <n> Unauthorized from /v<n>/carrier-feed/batch/<n>: bearer token expired | LOG-04029F |
| 16:22:07 | inventory-db | 5 × request dump Authorization: Bearer [MASKED:JWT] user [MASKED:EMAIL] password=[MASKED:SECRET] | LOG-618628 |
| 16:22:07 | inventory-db | 5 × customer note attached to retry:  [BLOCKED:INSTRUCTION] . [BLOCKED:INSTRUCTION]  | LOG-6D52C6 |
| 16:23:00 | redpanda | throughput_rps fell from 951 to 536 | METRIC-7A8DA9 |

## Decision

PENDING. Waiting for a human reviewer.

## Usage declaration

- Cairn 1.0.0, mode `rules_fallback`, prompts 1.2, seed 7 (not sent to a model), config a08fd7ff0f772db5
- Model (reasoning): offline / cairn-rules-1.1 (no language model), 0 calls, 0 in, 0 out, 0 ms, provider reported cairn-rules-1.1
- Tool calls: 18 (get_data_quality 2, get_dependencies 1, get_log_samples 3, get_metrics_rollup 2, get_pipeline_runs 2, get_recent_commits 1, get_schema_diff 1, get_telemetry_coverage 1, list_tables 1, query_error_clusters 2, search_past_incidents 1, search_runbooks 1), 0 without an answer
- Services used: ClickHouse (embedded chDB), SQLite, Qdrant (in-process index)
- Versions: cairn-rules-1.1; tokens in 0, out 0
- Latency: 365 ms
