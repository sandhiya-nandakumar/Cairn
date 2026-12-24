---
id: rb-auth-connectivity
title: Credential expired, permission lost or network path blocked
domain: auth_connectivity
signals: unauthorized 401 403 invalid_grant token expired credential expired permission denied connection refused network
  unreachable firewall
steps:
- action: Have the credential or rule owner renew access for {entity} on {service}
  risks: Medium. A wrong scope can grant too much access
  impact: Restores authenticated traffic
  validation: A single read-only call succeeds, then the error rate returns to baseline
  rollback: Revoke the new credential or restore the previous rule version
- action: Replay requests that were rejected during the outage
  risks: Medium. Duplicate writes if the receiver is not idempotent
  impact: Recovers missed records
  validation: Counts match between sender and receiver for the window
  rollback: Remove replayed records by batch id
- action: Add an expiry alert at 14 and 3 days for this credential
  risks: Low
  impact: Prevents a silent expiry
  validation: Test alert reaches the owning team
  rollback: Remove the alert
---
Use when calls fail before doing any work. Separate identity failures (401, 403) from path failures (refused, unreachable).
