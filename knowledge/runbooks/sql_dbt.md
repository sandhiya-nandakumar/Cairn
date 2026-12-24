---
id: rb-sql-dbt
title: A model or query change is invalid
domain: sql_dbt
signals: database error in model syntax error ambiguous column compilation error dbt run failed relation does not exist
steps:
- action: Revert the last change to {entity}
  risks: Low. The previous logic returns
  impact: Model builds again
  validation: The model builds in a development target, then in the hourly run
  rollback: Re-apply the change
- action: Rebuild {entity} and everything that reads from it
  risks: Medium. Extra query load
  impact: Refreshes stale tables
  validation: Freshness returns to normal and row counts match the last good run
  rollback: Restore the previous table version
- action: Compile changed models in CI before merge
  risks: Low
  impact: Catches this before release
  validation: A deliberately broken model fails CI
  rollback: Disable the CI step
---
Use when the warehouse is healthy but a model fails to compile or run after a change.
