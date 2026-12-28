---
id: rb-schema-contract
title: Producer changed a column that consumers still read
domain: schema_contract
signals: missing columns unknown identifier column does not exist renamed column removed column type mismatch schema registry incompatible
steps:
- action: Restore {entity} as an alias or duplicate field in the producer ({service}) so old readers work again
  target: '{service} payload serializer'
  risk_level: low
  risks: Both names exist for a while and can drift if only one is written
  side_effects:
  - Payload grows by one field
  - Strict consumers may reject an extra field
  reaches: downstream
  impact: Loads and downstream models recover without edits to every consumer
  latency: No added request latency expected; one extra field per message
  freshness: Recovers after the next successful load and model run
  canary: Publish the alias from one producer instance and compare one batch against the current table before the full rollout
  verify:
  - schema
  - errors
  - metrics
  manual: []
  rollback_category: reversible
  rollback: Remove the alias; the producer returns to its current state
  rollback_when: Insert errors do not fall within 10 minutes, or a consumer rejects the extra field
  preconditions:
  - The current producer release is tagged
  - No consumer has started to depend on the alias alone
  rollback_steps:
  - Redeploy the tagged producer release
  - Confirm the schema shows only the new name
- action: Replay the batches that failed while the column was missing
  target: Failed load window for {entity}
  risk_level: medium
  risks: A replay without deduplication can double count
  side_effects:
  - Extra insert load while the replay runs
  reaches: downstream
  impact: Fills the gap in downstream tables
  latency: Queries can slow while the replay competes for insert capacity
  freshness: Closes the hole in the affected window
  canary: Replay one 5-minute slice into a shadow table and compare its row count and key uniqueness with the source
  verify:
  - quality
  - runs
  - metrics
  manual:
  - Compare row counts per hour with the source system for the affected window
  rollback_category: lossy
  rollback: Delete the replayed partition and reload it from the archive
  rollback_when: Row counts exceed the source, or duplicate keys appear
  preconditions:
  - The raw archive holds the affected window
  - Step 1 of this fault is validated first
  rollback_steps:
  - Pause downstream models
  - Drop the replayed partition
  - Reload it from the archive with deduplication on
- action: Add a contract check for this table to the producer's release pipeline
  target: '{service} release pipeline'
  risk_level: low
  risks: May block releases until exceptions are agreed
  side_effects:
  - Producer builds take slightly longer
  reaches: self
  impact: Prevents the same class of failure
  latency: None at run time
  freshness: None now; avoids the next outage
  canary: Run the check in warn-only mode for one week
  verify: []
  manual:
  - A test rename on a branch fails the pipeline
  - The current main branch passes it
  rollback_category: reversible
  rollback: Disable the check
  rollback_when: It blocks an urgent release for a reason nobody disputes
  preconditions:
  - An owner is named for exceptions
  rollback_steps:
  - Set the check back to warn-only
---
Use when a table or payload changed shape and loaders or models fail on the old name. Restore the contract first, then migrate readers.
