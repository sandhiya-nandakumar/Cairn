---
id: rb-rate-limit
title: Provider is throttling requests
domain: rate_limit
signals: 429 too many requests quota exceeded retry-after rate limit throttled resource exhausted
steps:
- action: Lower request concurrency to {entity} and honour the retry-after value
  risks: Low. Slower processing
  impact: Calls succeed again within the current quota
  validation: Throttled responses fall below 1% for 10 minutes
  rollback: Restore the previous concurrency
- action: Serve recent responses from cache while the quota recovers
  risks: Medium. Slightly stale values
  impact: Keeps the main flow working
  validation: Cache hit rate rises and errors fall
  rollback: Turn the cache off
- action: Request a higher quota with the measured peak rate
  risks: Low. May add cost
  impact: Headroom for growth
  validation: Provider confirms the new limit
  rollback: Return to the previous plan
---
Use when a provider returns throttling responses. Reduce demand first; ask for quota second.
