---
id: rb-infra-config
title: Resource limit or configuration no longer fits
domain: infra_config
signals: oomkilled exit code 137 memory limit disk full no space left evicted crash loop configuration resources
steps:
- action: Restore the previous resource limit for {entity} on {service}
  risks: Low. Uses more cluster capacity
  impact: Stops the restarts
  validation: No restarts for 15 minutes and memory stays under 80% of the limit
  rollback: Re-apply the current limit
- action: Profile memory under normal load before setting a new limit
  risks: Low
  impact: Gives a limit based on measurement
  validation: Peak usage recorded over one full business day
  rollback: Nothing to undo
---
Use when containers are killed or evicted. Compare the limit with real usage before and after the last change.
