---
id: rb-code-defect
title: New release raises an unhandled error
domain: code_defect
signals: traceback typeerror valueerror nullpointerexception exception release deploy unhandled stack
steps:
- action: Roll {service} back to the release before the change to {entity}
  target: '{service} release'
  risk_level: medium
  risks: Other changes in that release are lost too
  side_effects:
  - Requests in flight fail during the switch
  reaches: downstream
  impact: Stops the errors quickly
  latency: Short rise while instances restart
  freshness: Recovers with the next successful run
  canary: Roll back one instance and compare its error rate with the others
  verify:
  - errors
  - metrics
  manual: []
  rollback_category: reversible
  rollback: Redeploy the current release
  rollback_when: The error rate does not fall within 5 minutes
  preconditions:
  - The previous release is still deployable
  - No data migration came with the current release
  rollback_steps:
  - Redeploy the current release
- action: Add a test for the failing input, then ship a fix
  target: '{entity} in {service}'
  risk_level: low
  risks: A narrow fix can miss related inputs
  side_effects: []
  reaches: downstream
  impact: Permanent repair
  latency: None expected
  freshness: None
  canary: Release the fix to one instance first
  verify:
  - errors
  - metrics
  manual:
  - The new test fails on the old code and passes on the fix
  rollback_category: reversible
  rollback: Revert the fix
  rollback_when: New errors appear in {service}
  preconditions:
  - The rollback in step 1 of this fault is in place
  rollback_steps:
  - Redeploy the release from before the fix
---
Use when errors start right after a release and the trace points at changed code.
