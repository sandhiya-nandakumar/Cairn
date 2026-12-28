# Sample outputs

All runs use synthetic data and rules mode (`rules_fallback`, zero model tokens).

| Folder | Contents | Contract |
|---|---|---|
| `level2/INC-001_dual_fault` | Two faults at once, six steps, waiting for a decision | 2.1 |
| `level2/INC-001_dual_fault/after_review` | The same incident, sent back, investigated again, then approved. Includes the audit log and the recovery checks before and after the fix | 2.1 |
| `level2/INC-002_unseen_alert` | An alert about an unknown service. Inconclusive, 0%, no plan | 2.1 |
| `level2/unseen_incident` | An incident outside the presets, with one source cut off. 65% cap | 2.1 |
| `level2/live_llm` | Created by `make live` when a real model answers. **Not there yet: no key has been set up** | 2.1 |
| `INC-001_dual_fault`, `INC-002_unseen_alert`, `unseen_incident` | The Level 1 submission of 24 December 2026, unchanged | 1.0 ([schema](../../schemas/approval_package.v1.schema.json)) |

Check any package without a server: `cairn verify-package <file>`. It validates the contract, recomputes the plan hash and shows the expiry. Sample plans expired four hours after they were made, as they should.
