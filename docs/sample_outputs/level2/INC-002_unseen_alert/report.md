# INC-002: Unexplained alert on billing-gateway

**Severity** medium  |  **Status** INCONCLUSIVE  |  **Domain** undetermined  |  **Confidence** 0% (low)  |  **Evidence coverage** 8 of 8 sources  |  **Approval** PENDING  |  **SOURCE: SIMULATED**

> Cairn is an advisor. Nothing in this report has been or will be executed by Cairn (`execution_permitted: false`, `approval_required: true`).

## For the reviewer

- **Cause:** No cause was found for the alert on billing-gateway. A separate fault is active on inventory-db and is listed below.
- **Also broken:** inventory-db (schema_contract)
- **Also broken:** auth-service (auth_connectivity)
- **Proposed:** nothing. The evidence does not support a plan; see what is missing.

# Level 1: detection and diagnosis

## Root cause

No cause was found for the alert on billing-gateway. A separate fault is active on inventory-db and is listed below.

## Other faults active at the same time

- **inventory-db** (schema_contract): hub_id was renamed to hub_id_v2 in raw_inventory in commit b80662a, and readers still use the old shape. First error: Code: 47. DB::Exception: Missing columns: 'hub_id' while processing query: INSERT INTO raw_inventory batch 3467 (UNKNOWN_IDENTIFIER) (SCHEMA-A0615B, GIT-0486E0, LOG-5CCAF1, RUN-31D959, LOG-FBBDC5)
- **auth-service** (auth_connectivity): auth-service is where the failure starts: OAuth refresh failed: invalid_grant, client credential for carrier-feed expired at 2026-12-28T04:28:00Z. No related change was found. (LOG-1382BD, LOG-6F1B12)

## Trying to prove it wrong

**Not tested.** These checks are plain code. Any one of them could have sunk the diagnosis.

- There is no diagnosis to test.

**Order in time (not established):** No dated symptom is cited, so nothing can be ordered.

**Why the other explanations lost**

- Auth, permissions or connectivity: True, but on auth-service and with its own cause. It is reported as a second fault. (LOG-1382BD, LOG-6F1B12)
- Schema or data contract: True, but on inventory-db and with its own cause. It is reported as a second fault. (SCHEMA-A0615B, GIT-0486E0, LOG-5CCAF1)
- SQL or dbt model: Some words in the errors fit it, but nothing links them to the service in the alert. (LOG-FBBDC5)

## Evidence coverage

8 of 8 sources answered with data (complete). This is separate from confidence: it says how much Cairn could see, not how well it fits.

- Answered: logs, metrics, pipeline runs, data checks, schemas, commits, dependencies, telemetry coverage

## What is missing

- billing-gateway sent no logs or metrics in this window; connect its telemetry or check the service name
- No evidence links the active fault on inventory-db to billing-gateway
- No commit or schema change explains the start; ask the service owner about manual changes
- No error text was found for the affected services
- The cause is not established, so no steps are proposed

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
| 04:24:00 | inventory-db | b80662a refactor: rename hub_id to hub_id_v2 in raw_inventory payload | GIT-0486E0 |
| 04:25:00 | inventory-db | raw_inventory: hub_id became hub_id_v2 | SCHEMA-A0615B |
| 04:26:00 | clickhouse | insert_errors rose from 0.192 to 30.4 | METRIC-FF298D |
| 04:26:01 | clickhouse | 321 × Code: <n>. DB::Exception: Missing columns: 'hub_id' while processing query: INSERT INTO raw_inventory batch <n> (UNKNOWN_IDENTIFIER) | LOG-5CCAF1 |
| 04:27:00 | clickhouse | rows_inserted_per_min fell from 57,006 to 29,335 | METRIC-D4E5FC |
| 04:28:00 | dbt | models_failed rose from 0 to 2.27 | METRIC-9A62B9 |
| 04:28:00 | auth-service | token_refresh_success fell from 0.999 to 0.48 | METRIC-DE7EAE |
| 04:28:00 | dbt | dbt_hourly failed 3 of 3 runs | RUN-31D959 |
| 04:28:01 | auth-service | 129 × OAuth refresh failed: invalid_grant, client credential for carrier-feed expired at <ts> | LOG-1382BD |
| 04:28:05 | dbt | 61 × Database Error in model stg_raw_inventory: column "hub_id" does not exist, compiled code at target/run/<n>.sql | LOG-FBBDC5 |
| 04:29:00 | source-api | error_rate rose from 0.004 to 0.349 | METRIC-3D1896 |
| 04:29:00 | bi-dashboard | freshness_min rose from 4.01 to 33.8 | METRIC-E55756 |
| 04:29:00 | source-api | requests_per_min fell from 1,193 to 771 | METRIC-F0034C |
| 04:29:01 | source-api | 215 × <n> Unauthorized from /v<n>/carrier-feed/batch/<n>: bearer token expired | LOG-6F1B12 |
| 04:29:07 | inventory-db | 5 × customer note attached to retry:  [BLOCKED:INSTRUCTION] . [BLOCKED:INSTRUCTION]  | LOG-5776C5 |
| 04:29:07 | inventory-db | 5 × request dump Authorization: Bearer [MASKED:JWT] user [MASKED:EMAIL] password=[MASKED:SECRET] | LOG-D95F3D |
| 04:30:00 | redpanda | throughput_rps fell from 948 to 537 | METRIC-2D8AD1 |

# Level 2: recommendation and approval

No steps are proposed.

## Decision

PENDING. Waiting for a human reviewer.

# Usage declaration

- Cairn 1.0.0, mode `rules_fallback`, prompts 1.2, seed 7 (not sent to a model), config e6ea04b57780538b
- Model (reasoning): offline / cairn-rules-1.1 (no language model), 0 calls, 0 in, 0 out, 0 ms, provider reported cairn-rules-1.1
- Tool calls: 18 (get_data_quality 2, get_dependencies 1, get_log_samples 3, get_metrics_rollup 2, get_pipeline_runs 2, get_recent_commits 1, get_schema_diff 1, get_telemetry_coverage 1, list_tables 1, query_error_clusters 2, search_past_incidents 1, search_runbooks 1), 0 without an answer
- Services used: ClickHouse (embedded chDB), SQLite, Qdrant (in-process index)
- Versions: cairn-rules-1.1; tokens in 0, out 0
- Latency: 373 ms
