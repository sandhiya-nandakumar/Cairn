---
id: rb-auth-connectivity
title: Credential expired, permission lost or network path blocked
domain: auth_connectivity
signals: unauthorized 401 403 invalid_grant token expired credential expired permission denied connection refused network unreachable firewall
steps:
- action: Have the credential or rule owner renew access for {entity} on {service}
  target: Access used by {entity} on {service}
  risk_level: medium
  risks: A wrong scope can grant too much access
  side_effects:
  - Clients that cached the old credential fail until they refresh
  reaches: downstream
  impact: Restores authenticated traffic
  latency: Requests stop waiting on retries
  freshness: Recovers once blocked traffic flows again
  canary: Use the new access for a single read-only call before switching all clients
  verify:
  - errors
  - metrics
  manual:
  - The new access has the same scope as the old one
  rollback_category: manual_only
  rollback: Revoke the new credential or restore the previous rule version
  rollback_when: The scope is wider than before, or errors continue after 5 minutes
  preconditions:
  - The owner of the credential or rule is known
  - The previous scope is recorded
  rollback_steps:
  - Revoke the new credential or restore the saved rule
  - Confirm that the old scope is in force
- action: Replay requests that were rejected during the outage
  target: Requests rejected while {entity} was failing
  risk_level: medium
  risks: Duplicate writes if the receiver is not idempotent
  side_effects:
  - A burst of traffic after recovery
  reaches: downstream
  impact: Recovers missed records
  latency: Slightly higher while the replay runs
  freshness: Closes the hole in the affected window
  canary: Replay one minute of requests and check for duplicates
  verify:
  - metrics
  - errors
  manual:
  - Counts match between sender and receiver for the window
  rollback_category: lossy
  rollback: Remove replayed records by batch id
  rollback_when: Duplicates appear
  preconditions:
  - Replayed requests carry a batch id
  - Access is validated first
  rollback_steps:
  - Stop the replay
  - Delete records with that batch id
- action: Add an expiry alert at 14 and 3 days for this credential
  target: Monitoring for {entity}
  risk_level: low
  risks: One more alert to keep accurate
  side_effects: []
  reaches: self
  impact: Prevents a silent expiry
  latency: None
  freshness: None now; avoids the next outage
  canary: Send a test alert first
  verify: []
  manual:
  - The test alert reaches the owning team
  rollback_category: reversible
  rollback: Remove the alert
  rollback_when: It fires for credentials that renew by themselves
  preconditions:
  - An owning team is named
  rollback_steps:
  - Delete the alert rule
---
Use when calls fail before doing any work. Separate identity failures (401, 403) from path failures (refused, unreachable).
