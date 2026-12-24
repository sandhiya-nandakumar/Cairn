---
id: rb-consumer-lag
title: Consumer group falls behind or keeps rebalancing
domain: pipeline
signals: consumer group rebalancing heartbeat expired lag offset behind log end backlog backpressure freshness delay
steps:
- action: Revert the most recent consumer setting change for {entity}
  risks: Low. The consumer restarts once and pauses for a rebalance
  impact: Restores throughput without new capacity
  validation: Lag falls for 10 minutes in a row and rebalances stop
  rollback: Re-apply the current setting
- action: If lag does not fall, add consumers up to the partition count
  risks: Medium. Raises load on the database it writes to
  impact: Faster catch-up
  validation: Insert latency stays under its normal p95 while lag falls
  rollback: Scale back to the original consumer count
---
Use when lag climbs while producers are healthy. Check recent consumer configuration before adding capacity.
