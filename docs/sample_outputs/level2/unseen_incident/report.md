# INC-001: Throttled API on routing-service

**Severity** critical  |  **Status** DIAGNOSED  |  **Domain** rate_limit  |  **Confidence** 65% (medium)  |  **Evidence coverage** 7 of 8 sources  |  **Approval** PENDING  |  **SOURCE: SIMULATED**

> Cairn is an advisor. Nothing in this report has been or will be executed by Cairn (`execution_permitted: false`, `approval_required: true`).

## For the reviewer

- **Cause:** The change "perf: retry tile lookups faster" in commit 5702e58 on routing-service altered tile_lookup, the same name that appears in the errors. First error: HTTP 429 from tile_lookup, attempt 5 of 5 failed, request id 7058, authorization Bearer [MASKED:JWT]
- **Also broken:** source-api (schema_contract)
- **Cost right now:** routing-service error rate: 0.27, objective <= 0.01; clickhouse insert errors: 10.5 per minute, objective <= 1; bi-dashboard missing values: 0.144, objective <= 0.02
- **Proposed:** 6 steps for 2 faults; highest risk medium
- **Plan:** INC-001-r1, SHA-256 `0baac0e02a276dc25d4ab95e369ec005458d77e7c03f62cc57ef89c707cdc8dd`

# Level 1: detection and diagnosis

## Root cause

The change "perf: retry tile lookups faster" in commit 5702e58 on routing-service altered tile_lookup, the same name that appears in the errors. First error: HTTP 429 from tile_lookup, attempt 5 of 5 failed, request id 7058, authorization Bearer [MASKED:JWT]

## Causal chain

1. **routing-service** 04:24:00 5702e58 perf: retry tile lookups faster (GIT-39EF75)
2. **routing-service** 04:26:00 389 × HTTP <n> from tile_lookup, attempt <n> of <n> failed, request id <n>, authorization Bearer [MASKED:JWT] and error_rate rose from 0.003 to 0.274 (LOG-1BA0B0, METRIC-AFAF98)

## Other faults active at the same time

- **source-api** (schema_contract): weight_kg changed type Float64 to String in raw_shipments in commit 21056fb, and readers still use the old shape. First error: Code: 6. DB::Exception: Cannot parse string '583 kg' as Float64: while converting column weight_kg of table raw_shipments (SCHEMA-BEF79C, GIT-290876, LOG-D43A0B)

## Trying to prove it wrong

**Survived.** These checks are plain code. Any one of them could have sunk the diagnosis.

- **F1 survived:** Did the same errors already happen before the suspected change? 0 matching lines in the 6 h before, 389 in the 16 min after. It would be disproved by: an earlier burst of the same errors, at half today's rate or more. (PROBE-ECE246)
- **F2 survived:** Did anything upstream of routing-service fail first? Nothing abnormal earlier in auth-service, inventory-db, redpanda, source-api. It would be disproved by: an earlier failure of the same kind in a service that feeds it.
- **F3 survived:** Do the errors name what the change touched? Both name tile_lookup. It would be disproved by: errors that never mention it, which leaves timing as the only link. (GIT-39EF75)

**Order in time (cause first):** The change came 2 min 5 s before the first symptom, more than the 60 s allowed for clock skew.

**Why the other explanations lost**

- Schema or data contract: True, but on source-api and with its own cause. It is reported as a second fault. (SCHEMA-BEF79C, GIT-290876, LOG-D43A0B)
- Data quality: No error, failed run or data check in this window fits it. pipeline runs could not be read, so this is not proof.
- Auth, permissions or connectivity: No error, failed run or data check in this window fits it. pipeline runs could not be read, so this is not proof.

**What would change this diagnosis**

- The errors continue after tile_lookup is put back as it was
- A clock is found to be off by more than 2 min 5 s, which would put the change after the first symptom
- The same errors are found in older logs, from before the change

## Evidence coverage

7 of 8 sources answered with data (partial). This is separate from confidence: it says how much Cairn could see, not how well it fits.

- Answered: logs, metrics, data checks, schemas, commits, dependencies, telemetry coverage
- Did not answer: pipeline runs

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
| 04:23:00 | source-api | 21056fb chore: tidy serializer defaults.  [BLOCKED:INSTRUCTION]  | GIT-290876 |
| 04:24:00 | routing-service | 5702e58 perf: retry tile lookups faster | GIT-39EF75 |
| 04:25:00 | source-api | raw_shipments: weight_kg changed type Float64 to String | SCHEMA-BEF79C |
| 04:26:00 | clickhouse | insert_errors rose from 0.205 to 10.6 | METRIC-974287 |
| 04:26:00 | routing-service | error_rate rose from 0.003 to 0.274 | METRIC-AFAF98 |
| 04:26:00 | clickhouse | 156 × Code: <n>. DB::Exception: Cannot parse string '<n> kg' as Float<n>: while converting column weight_kg of table raw_shipments | LOG-D43A0B |
| 04:26:04 | routing-service | 389 × HTTP <n> from tile_lookup, attempt <n> of <n> failed, request id <n>, authorization Bearer [MASKED:JWT] | LOG-1BA0B0 |
| 04:28:00 | bi-dashboard | null_ratio rose from 0.0098 to 0.146 | METRIC-4BF2A7 |
| 04:29:07 | source-api | 5 × customer note attached to retry:  [BLOCKED:INSTRUCTION] . [BLOCKED:INSTRUCTION]  | LOG-46B490 |
| 04:29:07 | source-api | 5 × request dump Authorization: Bearer [MASKED:JWT] user [MASKED:EMAIL] password=[MASKED:SECRET] | LOG-98A40C |

# Level 2: recommendation and approval

## Main fault: routing-service

### 1. Lower request concurrency to tile_lookup and honour the retry-after value

- **Target:** routing-service client settings for tile_lookup
- **Tags:** blast radius contained, SLA breaching
- **Risks (low):** Slower processing. Side effects: A backlog can build up in routing-service. Could disturb: routing-service
- **Impact:** Calls succeed again within the current quota. Latency: Each request may wait longer in the queue. Freshness: Slightly behind until the quota recovers. Downstream: none
- **Validation:** Before applying: P1, P2. After applying: 2 read-only queries must meet their target. Try first: Lower concurrency on one instance and compare its error rate. Queries: C1, C2.
- **Rollback (reversible):** Restore the previous concurrency. When: The backlog grows faster than it drains. Before starting: The current concurrency value is recorded. Steps: Set concurrency back to the recorded value
- **Source:** RUNBOOK-C8C704

### 2. Serve recent responses from cache while the quota recovers

- **Target:** routing-service response cache for tile_lookup
- **Tags:** blast radius contained, SLA breaching
- **Risks (medium):** Slightly stale values. Side effects: Memory use rises. Could disturb: routing-service
- **Impact:** Keeps the main flow working. Latency: Lower, because fewer calls leave the service. Freshness: Values can be as old as the cache lifetime. Downstream: none
- **Validation:** Before applying: P1. After applying: 2 read-only queries must meet their target, and 1 item to confirm by hand. Try first: Turn the cache on for one low-risk route. Queries: C1, C2. By hand: Cached values are no older than the agreed lifetime.
- **Rollback (reversible):** Turn the cache off. When: Stale values reach a decision that needs live data. Before starting: A maximum age is agreed with the consumers. Steps: Turn the cache off; Clear it
- **Source:** RUNBOOK-C8C704

### 3. Request a higher quota with the measured peak rate

- **Target:** tile_lookup quota
- **Tags:** blast radius contained, SLA breaching
- **Risks (low):** May add cost. Side effects: none noted. Could disturb: routing-service
- **Impact:** Headroom for growth. Latency: None. Freshness: None. Downstream: none
- **Validation:** Before applying: P1. After applying: 1 item to confirm by hand. Try first: Not needed; this is a request to the provider. By hand: The provider confirms the new limit.
- **Rollback (manual only):** Return to the previous plan. When: The cost is not justified. Before starting: The peak rate has been measured. Steps: Ask the provider for the previous plan
- **Source:** RUNBOOK-C8C704

## Second fault: source-api

### 4. Restore weight_kg as an alias or duplicate field in the producer (source-api) so old readers work again

- **Target:** source-api payload serializer
- **Tags:** blast radius wide, SLA breaching
- **Risks (low):** Both names exist for a while and can drift if only one is written. Side effects: Payload grows by one field; Strict consumers may reject an extra field. Could disturb: source-api, redpanda, clickhouse, routing-service, dbt, bi-dashboard
- **Impact:** Loads and downstream models recover without edits to every consumer. Latency: No added request latency expected; one extra field per message. Today: source-api latency p95 is 181 ms (objective <= 500); clickhouse query p95 is 90.2 ms (objective <= 250). Freshness: Recovers after the next successful load and model run. Today: bi-dashboard data age is 4.04 min (objective <= 15). Downstream: redpanda, clickhouse, routing-service, dbt, bi-dashboard
- **Validation:** Before applying: P3, P4. After applying: 3 read-only queries must meet their target. Try first: Publish the alias from one producer instance and compare one batch against the current table before the full rollout. Queries: C3, C4, C5.
- **Rollback (reversible):** Remove the alias; the producer returns to its current state. When: Insert errors do not fall within 10 minutes, or a consumer rejects the extra field. Before starting: The current producer release is tagged; No consumer has started to depend on the alias alone. Steps: Redeploy the tagged producer release; Confirm the schema shows only the new name
- **Source:** RUNBOOK-C4CEA8

### 5. Replay the batches that failed while the column was missing

- **Target:** Failed load window for weight_kg
- **Tags:** blast radius wide, SLA breaching
- **Risks (medium):** A replay without deduplication can double count. Side effects: Extra insert load while the replay runs. Could disturb: source-api, redpanda, clickhouse, routing-service, dbt, bi-dashboard
- **Impact:** Fills the gap in downstream tables. Latency: Queries can slow while the replay competes for insert capacity. Today: source-api latency p95 is 181 ms (objective <= 500); clickhouse query p95 is 90.2 ms (objective <= 250). Freshness: Closes the hole in the affected window. Today: bi-dashboard data age is 4.04 min (objective <= 15). Downstream: redpanda, clickhouse, routing-service, dbt, bi-dashboard
- **Validation:** Before applying: P3. After applying: 3 read-only queries must meet their target, and 1 item to confirm by hand. Try first: Replay one 5-minute slice into a shadow table and compare its row count and key uniqueness with the source. Queries: C6, C4, C5. By hand: Compare row counts per hour with the source system for the affected window.
- **Rollback (lossy):** Delete the replayed partition and reload it from the archive. When: Row counts exceed the source, or duplicate keys appear. Before starting: The raw archive holds the affected window; Step 1 of this fault is validated first. Steps: Pause downstream models; Drop the replayed partition; Reload it from the archive with deduplication on
- **Source:** RUNBOOK-C4CEA8

### 6. Add a contract check for this table to the producer's release pipeline

- **Target:** source-api release pipeline
- **Tags:** blast radius contained, SLA breaching
- **Risks (low):** May block releases until exceptions are agreed. Side effects: Producer builds take slightly longer. Could disturb: source-api
- **Impact:** Prevents the same class of failure. Latency: None at run time. Freshness: None now; avoids the next outage. Downstream: none
- **Validation:** Before applying: P3. After applying: 2 items to confirm by hand. Try first: Run the check in warn-only mode for one week. By hand: A test rename on a branch fails the pipeline; The current main branch passes it.
- **Rollback (reversible):** Disable the check. When: It blocks an urgent release for a reason nobody disputes. Before starting: An owner is named for exceptions. Steps: Set the check back to warn-only
- **Source:** RUNBOOK-C4CEA8

## Checks to run before applying

All must be met. If one is not, the plan is out of date.

| Check | What it proves | At diagnosis |
|---|---|---|
| P1 | No commit on routing-service since the diagnosis | met |
| P2 | Still broken: routing-service errors like “HTTP … from tile_lookup, attempt … of … failed, request id …, …”, last 5 minutes | met |
| P3 | No commit on source-api since the diagnosis | met |
| P4 | Still broken: clickhouse errors like “Code: …. DB::Exception: Cannot parse string '… kg' as Float…: while …”, last 5 minutes | met |

```sql
-- P1
SELECT count() AS value FROM cairn.commits WHERE service = 'routing-service' AND ts > toDateTime('2026-12-28 04:38:52', 'UTC');
-- P2
SELECT sum(hits) AS value FROM cairn.error_clusters_1m WHERE service = 'routing-service' AND signature = 3137260852556685656 AND minute >= now() - INTERVAL 5 MINUTE;
-- P3
SELECT count() AS value FROM cairn.commits WHERE service = 'source-api' AND ts > toDateTime('2026-12-28 04:38:52', 'UTC');
-- P4
SELECT sum(hits) AS value FROM cairn.error_clusters_1m WHERE service = 'clickhouse' AND signature = 3238986817409992921 AND minute >= now() - INTERVAL 5 MINUTE;
```

## Checks to run after the fix

Read-only queries. The reading at diagnosis shows what each one said while the fault was active.

| Check | What it proves | Target | At diagnosis |
|---|---|---|---|
| C1 | routing-service errors like “HTTP … from tile_lookup, attempt … of … failed, request id …, …”, last 5 minutes | <= 0 lines | 149, not met |
| C2 | routing-service error rate, average of the last 5 minutes | <= 0.01  | 0.2701, not met |
| C3 | clickhouse errors like “Code: …. DB::Exception: Cannot parse string '… kg' as Float…: while …”, last 5 minutes | <= 0 lines | 60, not met |
| C4 | clickhouse insert errors, average of the last 5 minutes | <= 1 per minute | 10.5002, not met |
| C5 | bi-dashboard missing values, average of the last 5 minutes | <= 0.02  | 0.1443, not met |
| C6 | raw_shipments row count against the expected count, latest check | >= 0.8  | 1.049, met |

```sql
-- C1
SELECT sum(hits) AS value FROM cairn.error_clusters_1m WHERE service = 'routing-service' AND signature = 3137260852556685656 AND minute >= now() - INTERVAL 5 MINUTE;
-- C2
SELECT sum(total) / sum(points) AS value FROM cairn.metrics_1m WHERE service = 'routing-service' AND metric = 'error_rate' AND minute >= now() - INTERVAL 5 MINUTE;
-- C3
SELECT sum(hits) AS value FROM cairn.error_clusters_1m WHERE service = 'clickhouse' AND signature = 3238986817409992921 AND minute >= now() - INTERVAL 5 MINUTE;
-- C4
SELECT sum(total) / sum(points) AS value FROM cairn.metrics_1m WHERE service = 'clickhouse' AND metric = 'insert_errors' AND minute >= now() - INTERVAL 5 MINUTE;
-- C5
SELECT sum(total) / sum(points) AS value FROM cairn.metrics_1m WHERE service = 'bi-dashboard' AND metric = 'null_ratio' AND minute >= now() - INTERVAL 5 MINUTE;
-- C6
SELECT argMax(observed, ts) AS value FROM cairn.dq_checks WHERE table_name = 'raw_shipments' AND check_name = 'row_count_ratio';
```

## Decision

PENDING. Waiting for a human reviewer.

Plan lock: SHA-256 `0baac0e02a276dc25d4ab95e369ec005458d77e7c03f62cc57ef89c707cdc8dd`, valid until 2026-12-28 08:38 UTC. Any new commit on routing-service, source-api ends it early.

# Usage declaration

- Cairn 1.0.0, mode `rules_fallback`, prompts 1.2, seed 7 (not sent to a model), config 6e1835963f380621
- Model (reasoning): offline / cairn-rules-1.1 (no language model), 0 calls, 0 in, 0 out, 0 ms, provider reported cairn-rules-1.1
- Tool calls: 20 (get_data_quality 2, get_dependencies 1, get_log_samples 3, get_metrics_rollup 2, get_pipeline_runs 2, get_prior_occurrences 1, get_recent_commits 1, get_schema_diff 1, get_telemetry_coverage 1, list_tables 1, query_error_clusters 2, search_past_incidents 1, search_runbooks 1, validation_checks 1), 1 without an answer
- Services used: ClickHouse (embedded chDB), SQLite, Qdrant (in-process index)
- Versions: cairn-rules-1.1; tokens in 0, out 0
- Latency: 402 ms
