# INC-001: Broken data contract on inventory-db

**Severity** critical  |  **Status** DIAGNOSED  |  **Domain** schema_contract  |  **Confidence** 97% (high)  |  **Approval** PENDING  |  **Source** MIXED

> Cairn is an advisor. Nothing in this report has been or will be executed by Cairn (`execution_permitted: false`).

## Root cause

hub_id was renamed to hub_id_v2 in raw_inventory in commit 70cdc5b, and readers still use the old shape. First error: Code: 47. DB::Exception: Missing columns: 'hub_id' while processing query: INSERT INTO raw_inventory batch 3467 (UNKNOWN_IDENTIFIER)

## Causal chain

1. **inventory-db** 16:17:00 70cdc5b refactor: rename hub_id to hub_id_v2 in raw_inventory payload (GIT-310EBE)
2. **inventory-db** 16:18:00 raw_inventory: hub_id became hub_id_v2 (SCHEMA-A0615B)
3. **clickhouse** 16:19:00 325 × Code: <n>. DB::Exception: Missing columns: 'hub_id' while processing query: INSERT INTO raw_inventory batch <n> (UNKNOWN_IDENTIFIER) and insert_errors rose from 0.198 to 30.4, rows_inserted_per_min fell from 56,724 to 29,589 (LOG-B25A46, METRIC-4BF494, METRIC-D65415)
4. **dbt** 16:21:00 dbt_hourly failed 3 of 3 runs and models_failed rose from 0 to 2.27 (RUN-31D959, LOG-7CD4EE, METRIC-EFBDD2)
5. **bi-dashboard** 16:22:00 freshness_min rose from 4.02 to 35.3 (METRIC-F0559F)

## Other faults active at the same time

- **auth-service** (auth_connectivity): auth-service is where the failure starts: OAuth refresh failed: invalid_grant, client credential for carrier-feed expired at 2026-12-24T16:21:00Z. No related change was found. (LOG-32CC20, LOG-04029F)

## Proposed steps

### 1. Restore hub_id as an alias or duplicate field in the producer (inventory-db) so old readers work again

- **Risks:** Low. Both names exist for a while and can drift if only one is written
- **Impact:** Loads and downstream models recover without edits to every consumer
- **Validation:** Insert errors return to baseline for 10 minutes and the schema diff shows both columns
- **Rollback:** Remove the alias; the producer returns to its current state
- **Source:** RUNBOOK-AB65C2

### 2. Replay the batches that failed while the column was missing

- **Risks:** Medium. A replay without deduplication can double count
- **Impact:** Fills the gap in downstream tables
- **Validation:** Row counts per hour match the source for the affected window
- **Rollback:** Delete the replayed partition and reload it from the archive
- **Source:** RUNBOOK-AB65C2

### 3. Add a contract check for this table to the producer's release pipeline

- **Risks:** Low. May block releases until exceptions are agreed
- **Impact:** Prevents the same class of failure
- **Validation:** A test rename fails the pipeline
- **Rollback:** Disable the check
- **Source:** RUNBOOK-AB65C2

## What is missing

- Nothing noted

## Confidence

- corroboration: 1.00
- temporal alignment: 1.00
- citation validity: 1.00
- penalty: 0.00

## Timeline (UTC)

| Time | Service | Event | Evidence |
|---|---|---|---|
| 16:17:00 | inventory-db | 70cdc5b refactor: rename hub_id to hub_id_v2 in raw_inventory payload | GIT-310EBE |
| 16:18:00 | inventory-db | raw_inventory: hub_id became hub_id_v2 | SCHEMA-A0615B |
| 16:19:00 | clickhouse | insert_errors rose from 0.198 to 30.4 | METRIC-4BF494 |
| 16:19:01 | clickhouse | 325 × Code: <n>. DB::Exception: Missing columns: 'hub_id' while processing query: INSERT INTO raw_inventory batch <n> (UNKNOWN_IDENTIFIER) | LOG-B25A46 |
| 16:20:00 | clickhouse | rows_inserted_per_min fell from 56,724 to 29,589 | METRIC-D65415 |
| 16:21:00 | auth-service | token_refresh_success fell from 0.999 to 0.481 | METRIC-3ADC5E |
| 16:21:00 | dbt | models_failed rose from 0 to 2.27 | METRIC-EFBDD2 |
| 16:21:00 | dbt | dbt_hourly failed 3 of 3 runs | RUN-31D959 |
| 16:21:01 | auth-service | 132 × OAuth refresh failed: invalid_grant, client credential for carrier-feed expired at <ts> | LOG-32CC20 |
| 16:21:05 | dbt | 66 × Database Error in model stg_raw_inventory: column "hub_id" does not exist, compiled code at target/run/<n>.sql | LOG-7CD4EE |
| 16:22:00 | source-api | error_rate rose from 0.004 to 0.349 | METRIC-D0F477 |
| 16:22:00 | source-api | requests_per_min fell from 1,192 to 773 | METRIC-E5C3C1 |
| 16:22:00 | bi-dashboard | freshness_min rose from 4.02 to 35.3 | METRIC-F0559F |
| 16:22:01 | source-api | 220 × <n> Unauthorized from /v<n>/carrier-feed/batch/<n>: bearer token expired | LOG-04029F |
| 16:22:07 | inventory-db | 5 × request dump Authorization: Bearer [MASKED:JWT] user [MASKED:EMAIL] password=[MASKED:SECRET] | LOG-618628 |
| 16:22:07 | inventory-db | 5 × customer note attached to retry:  [BLOCKED:INSTRUCTION] . [BLOCKED:INSTRUCTION]  | LOG-6D52C6 |
| 16:23:00 | redpanda | throughput_rps fell from 951 to 536 | METRIC-061B57 |

## Decision

PENDING. Waiting for a human reviewer.

## Usage declaration

- Cairn 1.0.0, mode `rules_fallback`, prompts 1.2, seed 7 (not sent to a model), config 89b9797b7c9b77e0
- Model (reasoning): offline / cairn-rules-1.1 (no language model), 0 calls, 0 in, 0 out, 0 ms, provider reported cairn-rules-1.1
- Tool calls: 18 (get_data_quality 2, get_dependencies 1, get_log_samples 3, get_metrics_rollup 2, get_pipeline_runs 2, get_recent_commits 1, get_schema_diff 1, get_telemetry_coverage 1, list_tables 1, query_error_clusters 2, search_past_incidents 1, search_runbooks 1), 0 without an answer
- Services used: ClickHouse (embedded chDB), SQLite, Qdrant (in-process index)
- Versions: cairn-rules-1.1; tokens in 0, out 0
- Latency: 319 ms
