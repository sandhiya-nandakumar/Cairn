# INC-001: Broken data contract on inventory-db

**Severity** critical  |  **Status** DIAGNOSED  |  **Domain** schema_contract  |  **Confidence** 97% (high)  |  **Evidence coverage** 8 of 8 sources  |  **Approval** APPROVED  |  **SOURCE: SIMULATED**

> Cairn is an advisor. Nothing in this report has been or will be executed by Cairn (`execution_permitted: false`, `approval_required: true`).

## For the reviewer

- **Cause:** hub_id was renamed to hub_id_v2 in raw_inventory in commit b80662a, and readers still use the old shape. First error: Code: 47. DB::Exception: Missing columns: 'hub_id' while processing query: INSERT INTO raw_inventory batch 3467 (UNKNOWN_IDENTIFIER)
- **Also broken:** auth-service (auth_connectivity)
- **Cost right now:** clickhouse rows loaded: 30,096 per minute, objective >= 45,000; clickhouse insert errors: 29.7 per minute, objective <= 1; dbt failed models: 2.23, objective <= 0; bi-dashboard data age: 29.1 min, objective <= 15; auth-service token refresh success: 0.486, objective >= 0.99; source-api error rate: 0.344, objective <= 0.01; redpanda throughput: 554 per second, objective >= 700
- **Proposed:** 6 steps for 2 faults; highest risk medium
- **Plan:** INC-001-r2, SHA-256 `6b991fba4445e90e7128a3940d1f70ed0326425da409ad5b808390f4d9618226`

# Level 1: detection and diagnosis

## Root cause

hub_id was renamed to hub_id_v2 in raw_inventory in commit b80662a, and readers still use the old shape. First error: Code: 47. DB::Exception: Missing columns: 'hub_id' while processing query: INSERT INTO raw_inventory batch 3467 (UNKNOWN_IDENTIFIER)

## Causal chain

1. **inventory-db** 04:24:00 b80662a refactor: rename hub_id to hub_id_v2 in raw_inventory payload (GIT-0486E0)
2. **inventory-db** 04:25:00 raw_inventory: hub_id became hub_id_v2 (SCHEMA-A0615B)
3. **clickhouse** 04:26:00 321 × Code: <n>. DB::Exception: Missing columns: 'hub_id' while processing query: INSERT INTO raw_inventory batch <n> (UNKNOWN_IDENTIFIER) and insert_errors rose from 0.193 to 30.4, rows_inserted_per_min fell from 56,973 to 29,335 (LOG-5CCAF1, METRIC-39BB92, METRIC-C7EFE2)
4. **dbt** 04:28:00 dbt_hourly failed 3 of 3 runs and models_failed rose from 0 to 2.27 (RUN-31D959, LOG-FBBDC5, METRIC-9A62B9)
5. **bi-dashboard** 04:29:00 freshness_min rose from 4.01 to 33.8 (METRIC-A5F606)

## Other faults active at the same time

- **auth-service** (auth_connectivity): auth-service is where the failure starts: OAuth refresh failed: invalid_grant, client credential for carrier-feed expired at 2026-12-28T04:28:00Z. No related change was found. (LOG-1382BD, LOG-6F1B12)

## Trying to prove it wrong

**Survived.** These checks are plain code. Any one of them could have sunk the diagnosis.

- **F1 survived:** Did the same errors already happen before the suspected change? 0 matching lines in the 6 h before, 382 in the 16 min after. It would be disproved by: an earlier burst of the same errors, at half today's rate or more. (PROBE-648C80)
- **F2 survived:** Do the errors name what the change touched? Both name hub_id, raw_inventory. It would be disproved by: errors that never mention it, which leaves timing as the only link. (GIT-0486E0, SCHEMA-A0615B)

**Order in time (cause first):** The change came 2 min 2 s before the first symptom, more than the 60 s allowed for clock skew.

**Why the other explanations lost**

- Auth, permissions or connectivity: True, but on auth-service and with its own cause. It is reported as a second fault. (LOG-1382BD, LOG-6F1B12)
- Data quality: No error, failed run or data check in this window fits it.
- SQL or dbt model: It fits errors in dbt only, which inventory-db feeds, 2 min 3 s after the first symptom. That is an effect, not the start. (LOG-FBBDC5)

**What would change this diagnosis**

- The errors continue after hub_id is put back as it was
- A clock is found to be off by more than 2 min 2 s, which would put the change after the first symptom
- The same errors are found in older logs, from before the change

## Evidence coverage

8 of 8 sources answered with data (complete). This is separate from confidence: it says how much Cairn could see, not how well it fits.

- Answered: logs, metrics, pipeline runs, data checks, schemas, commits, dependencies, telemetry coverage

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
| 04:24:00 | inventory-db | b80662a refactor: rename hub_id to hub_id_v2 in raw_inventory payload | GIT-0486E0 |
| 04:25:00 | inventory-db | raw_inventory: hub_id became hub_id_v2 | SCHEMA-A0615B |
| 04:26:00 | clickhouse | insert_errors rose from 0.193 to 30.4 | METRIC-39BB92 |
| 04:26:01 | clickhouse | 321 × Code: <n>. DB::Exception: Missing columns: 'hub_id' while processing query: INSERT INTO raw_inventory batch <n> (UNKNOWN_IDENTIFIER) | LOG-5CCAF1 |
| 04:27:00 | clickhouse | rows_inserted_per_min fell from 56,973 to 29,335 | METRIC-C7EFE2 |
| 04:28:00 | auth-service | token_refresh_success fell from 0.999 to 0.48 | METRIC-9A410D |
| 04:28:00 | dbt | models_failed rose from 0 to 2.27 | METRIC-9A62B9 |
| 04:28:00 | dbt | dbt_hourly failed 3 of 3 runs | RUN-31D959 |
| 04:28:01 | auth-service | 129 × OAuth refresh failed: invalid_grant, client credential for carrier-feed expired at <ts> | LOG-1382BD |
| 04:28:05 | dbt | 61 × Database Error in model stg_raw_inventory: column "hub_id" does not exist, compiled code at target/run/<n>.sql | LOG-FBBDC5 |
| 04:29:00 | source-api | requests_per_min fell from 1,192 to 771 | METRIC-32F815 |
| 04:29:00 | source-api | error_rate rose from 0.004 to 0.349 | METRIC-3D1896 |
| 04:29:00 | bi-dashboard | freshness_min rose from 4.01 to 33.8 | METRIC-A5F606 |
| 04:29:01 | source-api | 215 × <n> Unauthorized from /v<n>/carrier-feed/batch/<n>: bearer token expired | LOG-6F1B12 |
| 04:29:07 | inventory-db | 5 × customer note attached to retry:  [BLOCKED:INSTRUCTION] . [BLOCKED:INSTRUCTION]  | LOG-5776C5 |
| 04:29:07 | inventory-db | 5 × request dump Authorization: Bearer [MASKED:JWT] user [MASKED:EMAIL] password=[MASKED:SECRET] | LOG-D95F3D |
| 04:30:00 | redpanda | throughput_rps fell from 953 to 537 | METRIC-0D33B5 |

# Level 2: recommendation and approval

## Main fault: inventory-db

### 1. Restore hub_id as an alias or duplicate field in the producer (inventory-db) so old readers work again

- **Target:** inventory-db payload serializer
- **Tags:** blast radius wide, SLA breaching
- **Risks (low):** Both names exist for a while and can drift if only one is written. Side effects: Payload grows by one field; Strict consumers may reject an extra field. Could disturb: inventory-db, source-api, redpanda, clickhouse, routing-service, dbt, bi-dashboard
- **Impact:** Loads and downstream models recover without edits to every consumer. Latency: No added request latency expected; one extra field per message. Today: inventory-db query latency is 12.1 ms (objective <= 50); clickhouse query p95 is 90.3 ms (objective <= 250). Freshness: Recovers after the next successful load and model run. Today: bi-dashboard data age is 29.1 min (objective <= 15). Downstream: source-api, redpanda, clickhouse, routing-service, dbt, bi-dashboard
- **Validation:** Before applying: P1, P2. After applying: 7 read-only queries must meet their target. Try first: Publish the alias from one producer instance and compare one batch against the current table before the full rollout. Queries: C1, C2, C3, C4, C5, C6, C7.
- **Rollback (reversible):** Remove the alias; the producer returns to its current state. When: Insert errors do not fall within 10 minutes, or a consumer rejects the extra field. Before starting: The current producer release is tagged; No consumer has started to depend on the alias alone. Steps: Redeploy the tagged producer release; Confirm the schema shows only the new name
- **Source:** RUNBOOK-644F00

### 2. Replay the batches that failed while the column was missing

- **Target:** Failed load window for hub_id
- **Tags:** blast radius wide, SLA breaching
- **Risks (medium):** A replay without deduplication can double count. Side effects: Extra insert load while the replay runs. Could disturb: inventory-db, source-api, redpanda, clickhouse, routing-service, dbt, bi-dashboard
- **Impact:** Fills the gap in downstream tables. Latency: Queries can slow while the replay competes for insert capacity. Today: inventory-db query latency is 12.1 ms (objective <= 50); clickhouse query p95 is 90.3 ms (objective <= 250). Freshness: Closes the hole in the affected window. Today: bi-dashboard data age is 29.1 min (objective <= 15). Downstream: source-api, redpanda, clickhouse, routing-service, dbt, bi-dashboard
- **Validation:** Before applying: P1. After applying: 6 read-only queries must meet their target, and 1 item to confirm by hand. Try first: Replay one 5-minute slice into a shadow table and compare its row count and key uniqueness with the source. Queries: C8, C9, C4, C5, C6, C7. By hand: Compare row counts per hour with the source system for the affected window.
- **Rollback (lossy):** Delete the replayed partition and reload it from the archive. When: Row counts exceed the source, or duplicate keys appear. Before starting: The raw archive holds the affected window; Step 1 of this fault is validated first. Steps: Pause downstream models; Drop the replayed partition; Reload it from the archive with deduplication on
- **Source:** RUNBOOK-644F00

### 3. Add a contract check for this table to the producer's release pipeline

- **Target:** inventory-db release pipeline
- **Tags:** blast radius contained, SLA breaching
- **Risks (low):** May block releases until exceptions are agreed. Side effects: Producer builds take slightly longer. Could disturb: inventory-db
- **Impact:** Prevents the same class of failure. Latency: None at run time. Freshness: None now; avoids the next outage. Downstream: none
- **Validation:** Before applying: P1. After applying: 2 items to confirm by hand. Try first: Run the check in warn-only mode for one week. By hand: A test rename on a branch fails the pipeline; The current main branch passes it.
- **Rollback (reversible):** Disable the check. When: It blocks an urgent release for a reason nobody disputes. Before starting: An owner is named for exceptions. Steps: Set the check back to warn-only
- **Source:** RUNBOOK-644F00

## Second fault: auth-service

### 4. Have the credential or rule owner renew access for carrier-feed on auth-service

- **Target:** Access used by carrier-feed on auth-service
- **Tags:** blast radius wide, SLA breaching
- **Risks (medium):** A wrong scope can grant too much access. Side effects: Clients that cached the old credential fail until they refresh. Could disturb: auth-service, source-api, redpanda, clickhouse, routing-service, dbt, bi-dashboard
- **Impact:** Restores authenticated traffic. Latency: Requests stop waiting on retries. Today: source-api latency p95 is 180 ms (objective <= 500). Freshness: Recovers once blocked traffic flows again. Today: redpanda consumer lag is 147 messages (objective <= 5,000). Downstream: source-api, redpanda, clickhouse, routing-service, dbt, bi-dashboard
- **Validation:** Before applying: P3, P4. After applying: 6 read-only queries must meet their target, and 1 item to confirm by hand. Try first: Use the new access for a single read-only call before switching all clients. Queries: C10, C11, C12, C13, C14, C15. By hand: The new access has the same scope as the old one.
- **Rollback (manual only):** Revoke the new credential or restore the previous rule version. When: The scope is wider than before, or errors continue after 5 minutes. Before starting: The owner of the credential or rule is known; The previous scope is recorded. Steps: Revoke the new credential or restore the saved rule; Confirm that the old scope is in force
- **Source:** RUNBOOK-8F1429

### 5. Replay requests that were rejected during the outage

- **Target:** Requests rejected while carrier-feed was failing
- **Tags:** blast radius wide, SLA breaching
- **Risks (medium):** Duplicate writes if the receiver is not idempotent. Side effects: A burst of traffic after recovery. Could disturb: auth-service, source-api, redpanda, clickhouse, routing-service, dbt, bi-dashboard
- **Impact:** Recovers missed records. Latency: Slightly higher while the replay runs. Today: source-api latency p95 is 180 ms (objective <= 500). Freshness: Closes the hole in the affected window. Today: redpanda consumer lag is 147 messages (objective <= 5,000). Downstream: source-api, redpanda, clickhouse, routing-service, dbt, bi-dashboard
- **Validation:** Before applying: P3. After applying: 6 read-only queries must meet their target, and 1 item to confirm by hand. Try first: Replay one minute of requests and check for duplicates. Queries: C12, C13, C14, C15, C10, C11. By hand: Counts match between sender and receiver for the window.
- **Rollback (lossy):** Remove replayed records by batch id. When: Duplicates appear. Before starting: Replayed requests carry a batch id; Access is validated first. Steps: Stop the replay; Delete records with that batch id
- **Source:** RUNBOOK-8F1429

### 6. Add an expiry alert at 14 and 3 days for this credential

- **Target:** Monitoring for carrier-feed
- **Tags:** blast radius contained, SLA breaching
- **Risks (low):** One more alert to keep accurate. Side effects: none noted. Could disturb: auth-service
- **Impact:** Prevents a silent expiry. Latency: None. Freshness: None now; avoids the next outage. Downstream: none
- **Validation:** Before applying: P3. After applying: 1 item to confirm by hand. Try first: Send a test alert first. By hand: The test alert reaches the owning team.
- **Rollback (reversible):** Remove the alert. When: It fires for credentials that renew by themselves. Before starting: An owning team is named. Steps: Delete the alert rule
- **Source:** RUNBOOK-8F1429

## Checks to run before applying

All must be met. If one is not, the plan is out of date.

| Check | What it proves | At diagnosis |
|---|---|---|
| P1 | No commit on inventory-db since the diagnosis | met |
| P2 | Still broken: raw_inventory has the column hub_id in its latest schema | met |
| P3 | No commit on auth-service since the diagnosis | met |
| P4 | Still broken: auth-service errors like “OAuth refresh failed: invalid_grant, client credential for …”, last 5 minutes | met |

```sql
-- P1
SELECT count() AS value FROM cairn.commits WHERE service = 'inventory-db' AND ts > toDateTime('2026-12-28 04:38:47', 'UTC');
-- P2
SELECT countIf(column_name = 'hub_id') AS value FROM cairn.schema_snapshots WHERE table_name = 'raw_inventory' AND captured_at = (SELECT max(captured_at) FROM cairn.schema_snapshots WHERE table_name = 'raw_inventory');
-- P3
SELECT count() AS value FROM cairn.commits WHERE service = 'auth-service' AND ts > toDateTime('2026-12-28 04:38:47', 'UTC');
-- P4
SELECT sum(hits) AS value FROM cairn.error_clusters_1m WHERE service = 'auth-service' AND signature = 15806123451578269601 AND minute >= now() - INTERVAL 5 MINUTE;
```

## Checks to run after the fix

Read-only queries. The reading at diagnosis shows what each one said while the fault was active.

| Check | What it proves | Target | At diagnosis |
|---|---|---|---|
| C1 | raw_inventory has the column hub_id in its latest schema | = 1  | 0, not met |
| C2 | clickhouse errors like “Code: …. DB::Exception: Missing columns: 'hub_id' while processing …”, last 5 minutes | <= 0 lines | 121, not met |
| C3 | dbt errors like “Database Error in model stg_raw_inventory: column "hub_id" does not …”, last 5 minutes | <= 0 lines | 25, not met |
| C4 | clickhouse insert errors, average of the last 5 minutes | <= 1 per minute | 29.7063, not met |
| C5 | clickhouse rows loaded, average of the last 5 minutes | >= 45000 per minute | 30096.1, not met |
| C6 | dbt failed models, average of the last 5 minutes | <= 0  | 2.2264, not met |
| C7 | bi-dashboard data age, average of the last 5 minutes | <= 15 min | 29.0944, not met |
| C8 | raw_inventory row count against the expected count, latest check | >= 0.8  | 1.017, met |
| C9 | dbt_hourly succeeded on its latest run | = 1  | 0, not met |
| C10 | auth-service errors like “OAuth refresh failed: invalid_grant, client credential for …”, last 5 minutes | <= 0 lines | 57, not met |
| C11 | source-api errors like “… Unauthorized from /v…/carrier-feed/batch/…: bearer token expired”, last 5 minutes | <= 0 lines | 105, not met |
| C12 | auth-service token refresh success, average of the last 5 minutes | >= 0.99  | 0.4858, not met |
| C13 | source-api error rate, average of the last 5 minutes | <= 0.01  | 0.3441, not met |
| C14 | source-api requests_per_min, average of the last 5 minutes | >= 894.037  | 783.341, not met |
| C15 | redpanda throughput, average of the last 5 minutes | >= 700 per second | 553.697, not met |

```sql
-- C1
SELECT countIf(column_name = 'hub_id') AS value FROM cairn.schema_snapshots WHERE table_name = 'raw_inventory' AND captured_at = (SELECT max(captured_at) FROM cairn.schema_snapshots WHERE table_name = 'raw_inventory');
-- C2
SELECT sum(hits) AS value FROM cairn.error_clusters_1m WHERE service = 'clickhouse' AND signature = 14903140180869506238 AND minute >= now() - INTERVAL 5 MINUTE;
-- C3
SELECT sum(hits) AS value FROM cairn.error_clusters_1m WHERE service = 'dbt' AND signature = 6657804112874136578 AND minute >= now() - INTERVAL 5 MINUTE;
-- C4
SELECT sum(total) / sum(points) AS value FROM cairn.metrics_1m WHERE service = 'clickhouse' AND metric = 'insert_errors' AND minute >= now() - INTERVAL 5 MINUTE;
-- C5
SELECT sum(total) / sum(points) AS value FROM cairn.metrics_1m WHERE service = 'clickhouse' AND metric = 'rows_inserted_per_min' AND minute >= now() - INTERVAL 5 MINUTE;
-- C6
SELECT sum(total) / sum(points) AS value FROM cairn.metrics_1m WHERE service = 'dbt' AND metric = 'models_failed' AND minute >= now() - INTERVAL 5 MINUTE;
-- C7
SELECT sum(total) / sum(points) AS value FROM cairn.metrics_1m WHERE service = 'bi-dashboard' AND metric = 'freshness_min' AND minute >= now() - INTERVAL 5 MINUTE;
-- C8
SELECT argMax(observed, ts) AS value FROM cairn.dq_checks WHERE table_name = 'raw_inventory' AND check_name = 'row_count_ratio';
-- C9
SELECT argMax(status = 'success', ts) AS value FROM cairn.pipeline_runs WHERE service = 'dbt' AND job = 'dbt_hourly';
-- C10
SELECT sum(hits) AS value FROM cairn.error_clusters_1m WHERE service = 'auth-service' AND signature = 15806123451578269601 AND minute >= now() - INTERVAL 5 MINUTE;
-- C11
SELECT sum(hits) AS value FROM cairn.error_clusters_1m WHERE service = 'source-api' AND signature = 16525305236041185287 AND minute >= now() - INTERVAL 5 MINUTE;
-- C12
SELECT sum(total) / sum(points) AS value FROM cairn.metrics_1m WHERE service = 'auth-service' AND metric = 'token_refresh_success' AND minute >= now() - INTERVAL 5 MINUTE;
-- C13
SELECT sum(total) / sum(points) AS value FROM cairn.metrics_1m WHERE service = 'source-api' AND metric = 'error_rate' AND minute >= now() - INTERVAL 5 MINUTE;
-- C14
SELECT sum(total) / sum(points) AS value FROM cairn.metrics_1m WHERE service = 'source-api' AND metric = 'requests_per_min' AND minute >= now() - INTERVAL 5 MINUTE;
-- C15
SELECT sum(total) / sum(points) AS value FROM cairn.metrics_1m WHERE service = 'redpanda' AND metric = 'throughput_rps' AND minute >= now() - INTERVAL 5 MINUTE;
```

## Decision

APPROVED by Demo reviewer at 2026-12-28T04:38:48.276544Z on plan INC-001-r2 (`6b991fba4445`). Two separate faults confirmed. Schema owner takes steps 1 to 3, identity team steps 4 to 6.

Plan lock: SHA-256 `6b991fba4445e90e7128a3940d1f70ed0326425da409ad5b808390f4d9618226`, valid until 2026-12-28 08:38 UTC; the approval itself ends at 2026-12-28 05:38 UTC. Any new commit on auth-service, inventory-db ends it early.

# Usage declaration

- Cairn 1.0.0, mode `rules_fallback`, prompts 1.2, seed 7 (not sent to a model), config 73c7638019e032d2
- Model (reasoning): offline / cairn-rules-1.1 (no language model), 0 calls, 0 in, 0 out, 0 ms, provider reported cairn-rules-1.1
- Tool calls: 21 (get_data_quality 2, get_dependencies 1, get_log_samples 3, get_metrics_rollup 2, get_pipeline_runs 2, get_prior_occurrences 1, get_recent_commits 1, get_schema_diff 1, get_telemetry_coverage 1, list_tables 1, query_error_clusters 2, search_past_incidents 1, search_runbooks 2, validation_checks 1), 0 without an answer
- Services used: ClickHouse (embedded chDB), SQLite, Qdrant (in-process index)
- Versions: cairn-rules-1.1; tokens in 0, out 0
- Latency: 550 ms
