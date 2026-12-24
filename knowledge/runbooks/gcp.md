---
id: rb-gcp
title: Google Cloud endpoint unavailable or timing out
domain: gcp
signals: googleapis.com service unavailable 503 deadline exceeded timed out gcs bigquery pubsub storage bucket
steps:
- action: Check the Google Cloud status page and compare with the last egress or firewall change on {service}
  risks: Low. Read-only check
  impact: Decides whether the fix is local or with the provider
  validation: Status page and change history agree on a start time
  rollback: Nothing to undo
- action: If a local rule changed, restore the previous egress rule for {entity}
  risks: Medium. Reopens a path that was closed on purpose; confirm with security
  impact: Restores uploads and loads
  validation: Object count per minute returns to baseline
  rollback: Re-apply the current rule
- action: Backfill the objects missed during the outage
  risks: Low if loads are idempotent
  impact: Closes the data gap
  validation: Object listing matches the source manifest
  rollback: Delete the backfilled objects by prefix
---
Use when a Google Cloud dependency times out. Rule out a local egress change before treating it as a provider outage.
