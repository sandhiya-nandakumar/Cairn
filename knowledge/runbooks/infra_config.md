---
id: rb-infra-config
title: Resource limit or configuration no longer fits
domain: infra_config
signals: oomkilled exit code 137 memory limit disk full no space left evicted crash loop configuration resources
steps:
- action: Restore the previous resource limit for {entity} on {service}
  target: '{service} resource settings'
  risk_level: low
  risks: Uses more cluster capacity
  side_effects:
  - The service restarts once
  reaches: downstream
  impact: Stops the restarts
  latency: Returns to normal once restarts stop
  freshness: Work queued during restarts completes
  canary: Apply the old limit to one replica and watch it for 15 minutes
  verify:
  - errors
  - metrics
  manual:
  - No restarts for 15 minutes
  rollback_category: reversible
  rollback: Re-apply the current limit
  rollback_when: The cluster runs short of capacity
  preconditions:
  - The cluster has room for the higher limit
  rollback_steps:
  - Re-apply the current limit
  - Move the work to a larger node pool
- action: Profile memory under normal load before setting a new limit
  target: '{service} memory profile'
  risk_level: low
  risks: The profiler adds a small overhead
  side_effects: []
  reaches: self
  impact: Gives a limit based on measurement
  latency: Small overhead while profiling
  freshness: None
  canary: Profile one replica only
  verify:
  - metrics
  manual:
  - Peak usage is recorded over one full business day
  rollback_category: reversible
  rollback: Nothing to undo
  rollback_when: The profiled replica slows down
  preconditions: []
  rollback_steps:
  - Stop the profiler
---
Use when containers are killed or evicted. Compare the limit with real usage before and after the last change.
