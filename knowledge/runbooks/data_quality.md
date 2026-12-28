---
id: rb-data-quality
title: Data arrived incomplete or with too many nulls
domain: data_quality
signals: null ratio row count missing rows returned 0 rows partition missing incomplete feed duplicate stock inventory
steps:
- action: Flag {entity} as incomplete so dashboards show a warning instead of wrong totals
  target: '{entity} dataset status'
  risk_level: low
  risks: Users see a banner and may stop trusting unaffected tiles
  side_effects:
  - Support questions may rise
  reaches: downstream
  impact: Stops decisions based on partial data
  latency: None
  freshness: Data stays as it is, but is labelled
  canary: Show the banner to one internal group first
  verify: []
  manual:
  - The banner appears on every tile that reads this dataset
  - Unrelated tiles show no banner
  rollback_category: reversible
  rollback: Remove the flag
  rollback_when: The banner appears on unrelated tiles
  preconditions:
  - The list of dependent tiles is known
  rollback_steps:
  - Clear the incomplete flag
- action: Ask the owner of {service} to re-export the missing partition
  target: '{service} export job'
  risk_level: low
  risks: A re-export can repeat the same gap if its cause is still there
  side_effects:
  - Extra read load on the source
  reaches: downstream
  impact: Restores complete data
  latency: Source queries can slow during the export
  freshness: Returns to normal after the partition lands
  canary: Load the new partition into a shadow table and run the same checks there
  verify:
  - quality
  - errors
  manual: []
  rollback_category: reversible
  rollback: Keep the previous partition until the new one passes checks
  rollback_when: The new partition fails any check
  preconditions:
  - The previous partition is kept
  rollback_steps:
  - Point readers back to the previous partition
  - Delete the new one
- action: Re-run downstream models for the affected window
  target: Models that read {entity}
  risk_level: medium
  risks: Heavy query load at peak hours
  side_effects:
  - Other scheduled models may start late
  reaches: downstream
  impact: Corrects published figures
  latency: Dashboard queries can slow while models rebuild
  freshness: Published figures refresh when the run ends
  canary: Build the models in a development target and compare totals first
  verify:
  - metrics
  - quality
  manual:
  - Totals reconcile with the source system
  rollback_category: reversible
  rollback: Restore the previous table version
  rollback_when: Totals do not reconcile
  preconditions:
  - The previous table version is still available
  - The re-export is validated first
  rollback_steps:
  - Swap back to the previous table version
---
Use when jobs succeed but checks fail. The pipeline is healthy; the content is not.
