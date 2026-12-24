---
id: rb-schema-contract
title: Producer changed a column that consumers still read
domain: schema_contract
signals: missing columns unknown identifier column does not exist renamed column removed column type mismatch schema registry
  incompatible
steps:
- action: Restore {entity} as an alias or duplicate field in the producer ({service}) so old readers work again
  risks: Low. Both names exist for a while and can drift if only one is written
  impact: Loads and downstream models recover without edits to every consumer
  validation: Insert errors return to baseline for 10 minutes and the schema diff shows both columns
  rollback: Remove the alias; the producer returns to its current state
- action: Replay the batches that failed while the column was missing
  risks: Medium. A replay without deduplication can double count
  impact: Fills the gap in downstream tables
  validation: Row counts per hour match the source for the affected window
  rollback: Delete the replayed partition and reload it from the archive
- action: Add a contract check for this table to the producer's release pipeline
  risks: Low. May block releases until exceptions are agreed
  impact: Prevents the same class of failure
  validation: A test rename fails the pipeline
  rollback: Disable the check
---
Use when a table or payload changed shape and loaders or models fail on the old name. Restore the contract first, then migrate readers.
