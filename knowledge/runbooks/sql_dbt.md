---
id: rb-sql-dbt
title: A model or query change is invalid
domain: sql_dbt
signals: database error in model syntax error ambiguous column compilation error dbt run failed relation does not exist
steps:
- action: Revert the last change to {entity}
  target: Model {entity}
  risk_level: low
  risks: The previous logic returns, including anything the change meant to fix
  side_effects:
  - Columns added by the change disappear
  reaches: downstream
  impact: Model builds again
  latency: None
  freshness: Recovers after the next hourly run
  canary: Build the reverted model in a development target
  verify:
  - errors
  - runs
  - metrics
  manual: []
  rollback_category: reversible
  rollback: Re-apply the change
  rollback_when: The reverted model also fails to build
  preconditions:
  - No later model depends on the changed columns
  rollback_steps:
  - Re-apply the reverted commit
- action: Rebuild {entity} and everything that reads from it
  target: '{entity} and its downstream models'
  risk_level: medium
  risks: Extra query load
  side_effects:
  - Other scheduled models may start late
  reaches: downstream
  impact: Refreshes stale tables
  latency: Dashboard queries can slow during the rebuild
  freshness: Stale tables become current when the run ends
  canary: Rebuild {entity} alone first and compare its row count with the last good run
  verify:
  - runs
  - metrics
  manual:
  - Row counts match the last good run
  rollback_category: reversible
  rollback: Restore the previous table version
  rollback_when: Row counts differ from the last good run without a known reason
  preconditions:
  - The previous table version is still available
  rollback_steps:
  - Swap back to the previous table version
- action: Compile changed models in CI before merge
  target: Model repository CI
  risk_level: low
  risks: Pull requests wait a little longer
  side_effects: []
  reaches: self
  impact: Catches this before release
  latency: None at run time
  freshness: None now; avoids the next outage
  canary: Run the step without blocking merges for one week
  verify: []
  manual:
  - A deliberately broken model fails CI
  - The main branch passes
  rollback_category: reversible
  rollback: Disable the CI step
  rollback_when: It fails on valid models
  preconditions: []
  rollback_steps:
  - Make the step optional again
---
Use when the warehouse is healthy but a model fails to compile or run after a change.
