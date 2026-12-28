---
id: rb-consumer-lag
title: Consumer group falls behind or keeps rebalancing
domain: pipeline
signals: consumer group rebalancing heartbeat expired lag offset behind log end backlog backpressure freshness delay
steps:
- action: Revert the most recent consumer setting change for {entity}
  target: Consumer group {entity} configuration
  risk_level: low
  risks: The consumer restarts once and pauses for a rebalance
  side_effects:
  - Lag rises briefly during the restart
  reaches: downstream
  impact: Restores throughput without new capacity
  latency: End-to-end delay grows for the length of one rebalance, then falls
  freshness: Recovers as the backlog drains
  canary: Apply the old setting to one consumer in the group and watch its lag for 5 minutes
  verify:
  - metrics
  - errors
  manual: []
  rollback_category: reversible
  rollback: Re-apply the current setting
  rollback_when: Lag is not falling after 10 minutes
  preconditions:
  - The current configuration is saved
  - Topic retention is longer than the current lag
  rollback_steps:
  - Restore the saved configuration
  - Restart the consumers one at a time
- action: If lag does not fall, add consumers up to the partition count
  target: Consumer group {entity} size
  risk_level: medium
  risks: Raises load on the database it writes to
  side_effects:
  - Each added member triggers a rebalance
  reaches: downstream
  impact: Faster catch-up
  latency: Insert latency can rise while catching up
  freshness: Backlog drains faster
  canary: Add one consumer and confirm insert latency stays normal before adding more
  verify:
  - metrics
  manual:
  - Insert latency stays under its normal p95 while lag falls
  rollback_category: reversible
  rollback: Scale back to the original consumer count
  rollback_when: Insert latency or error rate leaves its normal range
  preconditions:
  - Partition count is higher than the current consumer count
  rollback_steps:
  - Remove the added consumers one at a time
---
Use when lag climbs while producers are healthy. Check recent consumer configuration before adding capacity.
