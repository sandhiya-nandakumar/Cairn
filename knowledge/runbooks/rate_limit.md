---
id: rb-rate-limit
title: Provider is throttling requests
domain: rate_limit
signals: 429 too many requests quota exceeded retry-after rate limit throttled resource exhausted
steps:
- action: Lower request concurrency to {entity} and honour the retry-after value
  target: '{service} client settings for {entity}'
  risk_level: low
  risks: Slower processing
  side_effects:
  - A backlog can build up in {service}
  reaches: downstream
  impact: Calls succeed again within the current quota
  latency: Each request may wait longer in the queue
  freshness: Slightly behind until the quota recovers
  canary: Lower concurrency on one instance and compare its error rate
  verify:
  - errors
  - metrics
  manual: []
  rollback_category: reversible
  rollback: Restore the previous concurrency
  rollback_when: The backlog grows faster than it drains
  preconditions:
  - The current concurrency value is recorded
  rollback_steps:
  - Set concurrency back to the recorded value
- action: Serve recent responses from cache while the quota recovers
  target: '{service} response cache for {entity}'
  risk_level: medium
  risks: Slightly stale values
  side_effects:
  - Memory use rises
  reaches: downstream
  impact: Keeps the main flow working
  latency: Lower, because fewer calls leave the service
  freshness: Values can be as old as the cache lifetime
  canary: Turn the cache on for one low-risk route
  verify:
  - errors
  - metrics
  manual:
  - Cached values are no older than the agreed lifetime
  rollback_category: reversible
  rollback: Turn the cache off
  rollback_when: Stale values reach a decision that needs live data
  preconditions:
  - A maximum age is agreed with the consumers
  rollback_steps:
  - Turn the cache off
  - Clear it
- action: Request a higher quota with the measured peak rate
  target: '{entity} quota'
  risk_level: low
  risks: May add cost
  side_effects: []
  reaches: self
  impact: Headroom for growth
  latency: None
  freshness: None
  canary: Not needed; this is a request to the provider
  verify: []
  manual:
  - The provider confirms the new limit
  rollback_category: manual_only
  rollback: Return to the previous plan
  rollback_when: The cost is not justified
  preconditions:
  - The peak rate has been measured
  rollback_steps:
  - Ask the provider for the previous plan
---
Use when a provider returns throttling responses. Reduce demand first; ask for quota second.
