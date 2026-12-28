---
id: rb-gcp
title: Google Cloud endpoint unavailable or timing out
domain: gcp
signals: googleapis.com service unavailable 503 deadline exceeded timed out gcs bigquery pubsub storage bucket
steps:
- action: Check the Google Cloud status page and compare with the last egress or firewall change on {service}
  target: Provider status and {service} change history
  risk_level: low
  risks: None to the system; it only reads
  side_effects: []
  reaches: self
  impact: Decides whether the fix is local or with the provider
  latency: None
  freshness: None
  canary: Not needed for a read-only check
  verify:
  - errors
  manual:
  - Status page and change history agree on a start time
  rollback_category: reversible
  rollback: Nothing to undo
  rollback_when: Not applicable
  preconditions: []
  rollback_steps:
  - None; nothing was changed
- action: If a local rule changed, restore the previous egress rule for {entity}
  target: Egress rule used by {service}
  risk_level: medium
  risks: Reopens a path that was closed on purpose; confirm with security
  side_effects:
  - Every workload under the rule regains the path
  reaches: downstream
  impact: Restores uploads and loads
  latency: Upload time returns to normal instead of waiting for time-outs
  freshness: Recovers once missed objects arrive
  canary: Allow one host first and send a single test object
  verify:
  - errors
  - metrics
  manual:
  - Security has confirmed the path may be open
  rollback_category: reversible
  rollback: Re-apply the current rule
  rollback_when: Errors continue after 5 minutes, or security objects
  preconditions:
  - The current rule is saved
  - Security approves the change
  rollback_steps:
  - Re-apply the saved rule
- action: Backfill the objects missed during the outage
  target: Missed objects from {service}
  risk_level: low
  risks: Double loading if loads are not idempotent
  side_effects:
  - Extra load on the warehouse
  reaches: downstream
  impact: Closes the data gap
  latency: Loads can queue during the backfill
  freshness: Closes the hole in the affected window
  canary: Backfill one hour and compare the object count with the source manifest
  verify:
  - metrics
  manual:
  - Object listing matches the source manifest
  rollback_category: lossy
  rollback: Delete the backfilled objects by prefix
  rollback_when: Object count exceeds the manifest
  preconditions:
  - Backfilled objects use their own prefix
  rollback_steps:
  - Delete the prefix
  - Reload the affected partition
---
Use when a Google Cloud dependency times out. Rule out a local egress change before treating it as a provider outage.
