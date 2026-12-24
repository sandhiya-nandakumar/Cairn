---
id: rb-code-defect
title: New release raises an unhandled error
domain: code_defect
signals: traceback typeerror valueerror nullpointerexception exception release deploy unhandled stack
steps:
- action: Roll {service} back to the release before the change to {entity}
  risks: Medium. Other changes in that release are lost too
  impact: Stops the errors quickly
  validation: Error rate returns to baseline within 5 minutes of the rollback
  rollback: Redeploy the current release
- action: Add a test for the failing input, then ship a fix
  risks: Low
  impact: Permanent repair
  validation: The new test fails on the old code and passes on the fix
  rollback: Revert the fix
---
Use when errors start right after a release and the trace points at changed code.
