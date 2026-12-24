---
id: rb-data-quality
title: Data arrived incomplete or with too many nulls
domain: data_quality
signals: null ratio row count missing rows returned 0 rows partition missing incomplete feed duplicate stock inventory
steps:
- action: Flag {entity} as incomplete so dashboards show a warning instead of wrong totals
  risks: Low. Users see a banner
  impact: Stops decisions based on partial data
  validation: The banner appears on every dependent tile
  rollback: Remove the flag
- action: Ask the owner of {service} to re-export the missing partition
  risks: Low
  impact: Restores complete data
  validation: Null ratio and row count are back within their limits
  rollback: Keep the previous partition until the new one passes checks
- action: Re-run downstream models for the affected window
  risks: Medium. Heavy query load at peak hours
  impact: Corrects published figures
  validation: Totals reconcile with the source system
  rollback: Restore the previous table version
---
Use when jobs succeed but checks fail. The pipeline is healthy; the content is not.
