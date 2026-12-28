# Cairn: design document

Read-only incident intelligence for data pipelines. Cairn watches telemetry, investigates what breaks, proves the cause with evidence, and hands a plan to a person. It has no ability to change the systems it watches.

**Proof in short.** 225 automated tests, 53 of them a red-team suite that attacks Cairn's own promises. An incident outside the presets, with a prompt injection in its commit message and one source cut off: both faults found, instruction blocked, confidence capped at 65%, nothing executed. Reproduce it with `cairn run-unseen`.

## 1. Problem and scope

When a pipeline fails, the first alert is usually a symptom. The cause sits several services upstream, in a different tool, often a few minutes earlier. Engineers lose time joining logs, metrics, schema history and commits by hand, and a language model given the same raw logs will often guess.

| Hackathon level | What Cairn does |
|---|---|
| 01 Observe, investigate, diagnose | Detects anomalies, closes false alarms, tests hypotheses in parallel, returns root cause, causal chain, confidence and evidence ids |
| 02 Recommend, approval package | One plan for every fault found. Each step has risks, impact, validation queries and rollback. A person approves, rejects or sends it back |

Out of scope by design: running any remediation.

## 2. Architecture

```
simulator ──> Redpanda ──> loader ──> ClickHouse (hot, rollups, clusters)
 (writer)    1 topic/table    │              │ SELECT only
                              └─> MinIO      v
                                 Parquet   read-only tool gateway ──> LangGraph ──> verifier ──> approval package
                                              │ allow-list, 5 s limit,      │                        │
                              Qdrant ─────────┘ masking, audit              └── SSE trace            v
                              runbooks                                                        person decides
                              PostgreSQL: incidents, traces, evidence, packages, audit, load checkpoints
```

| Store | Holds | Why this one |
|---|---|---|
| Redpanda | One topic per table, keyed by service | Durable offsets; the producer waits for acknowledgement, so a slow broker slows the producer |
| ClickHouse | Logs, metrics, 1-minute rollups, error clusters, schema snapshots, commits, checks | Zstandard, daily partitions, ordered by `(service, severity, ts)` |
| MinIO | Raw Parquet by table and day | Cheap retention: lifecycle expiry after 90 days, small files merged per day |
| PostgreSQL | Cairn's own state | Transactions and a hash-chained audit log |
| Qdrant | Runbooks and resolved incidents | Never raw logs |

**Data processing is separate from reasoning.** The model never sees a log stream. A million lines become a few dozen clusters in ClickHouse, then at most 24 evidence items reach a prompt.

**Crash recovery.** The loader records the offset range it is about to load, inserts with a deduplication token derived from that range, writes a Parquet file named after it, then advances the checkpoint. A crash at any point replays the same range with the same token, so raw rows and rollups are counted once. The test suite crashes it at three points and checks both.

## 3. Investigation

1. **Observe.** Robust z-scores (median and MAD over the previous 105 minutes) on every metric. A signal must hold for 3 minutes. A false alarm needs proof: the spike must be on record, over, and unaccompanied by errors or failed checks. An alert with no visible cause, or from a service that sends no data, is reported as inconclusive.
2. **Hypothesize.** Nine failure domains get a prior from metric names and error text.
3. **Four agents in parallel.** LogAgent, MetricsAgent, SchemaAgent and ChangeAgent run concurrently. In model mode each may ask for two more lookups from the allow-list.
4. **Blast sweep.** Checks one hop up and everything downstream of each affected service, so one loud alert cannot hide a second fault.
5. **Diagnose.** Causes precede symptoms, symptoms move downstream, and a change that names the same identifier as the error is strong evidence. Independent faults are reported separately.
6. **Verify.** Plain code, no model: tries to disprove the diagnosis, then checks it. See section 5.
7. **Recommend.** Builds the Level 2 plan described below. Runbooks and past incidents are context: a test proves they cannot raise confidence. If Qdrant is down, a local index answers.

**Two reasoning modes, one contract.** Cairn goes live when it finds an API key, and the UI shows `live_llm:<provider>/<model>` or `rules_fallback`. With a model configured, a small model judges each branch and a stronger one writes the diagnosis. Without one, the rule-based reasoner answers. Both return the same Pydantic type and pass the same verifier. If the model fails, or the verifier rejects it twice, the rule-based answer is used and the label says so. One call may take 25 s and one investigation 60 s of model time. Each package lists every model call: model asked for, version reported, tokens, time and result.

## 4. Level 2: plan and approval

Steps come from runbooks and are filled with names from the evidence. The diagnosed cause comes first, then each separate fault. An inconclusive case gets no plan.

| Field | How it is produced |
|---|---|
| Risks | Level and side effects from the runbook; services it could disturb from the dependency map |
| Impact | Expected effect from the runbook; today's latency, freshness and missed objectives measured against `service_objectives.yaml` |
| Validation | `SELECT` queries built from what the fault changed. Before applying: still broken, and no newer commit. After: errors, metrics, columns, runs and quality checks back on target. Also a canary and manual checks |
| Rollback | `reversible`, `lossy` or `manual_only`; when to do it, what must be ready first, and the steps |
| Tags | Blast radius (contained, downstream, wide) and SLA (breaching, within objective, not measured) |

**Checks are tested before they are offered.** Each query passes the SQL guard and runs once at diagnosis, so its reading while broken is on record. The person can run them again after the fix. No data counts as not recovered. For all ten fault types a test confirms that the checks are not all met while broken and are all met once healthy.

**The gate.** `plan_sha256` covers the diagnosis, every step and the expiry. Approve, reject and request more evidence each record reviewer, time, plan version and hash in the audit chain. A decision on an older version, or on a stored plan that was edited, is refused. A plan expires after 4 hours and an approval after 60 minutes. A new commit on a faulty service ends either at once, including the commit that applies step 1: Cairn then asks for a fresh look before step 2. If commits cannot be read, approval is refused. Sending a plan back produces a new version. The contract has no value for "may execute".

## 5. Evidence verifier and confidence

The verifier recomputes the digest of every cited item, drops ids that this run did not produce, checks that names in the root cause appear in the cited evidence, and looks for contradictions: a cause dated after its effect, a service that cannot be reached, a domain no cited text supports.

**Falsification.** Each check could sink the diagnosis: did the same burst of errors happen in the 6 hours before the change, did anything upstream fail first, do the errors name what changed? A failed check counts as a contradiction. The package also says why each rival explanation lost and what would change the answer. **Order in time** is read from evidence, never from the model. A change within 60 s of the first symptom is flagged as clock-skew uncertainty and capped; a later one is rejected.

**Coverage is not confidence.** Coverage counts the sources that answered with data. A source that says "OK" but has held nothing for 24 hours, or a feed that stopped half-way, counts as missing and rules out a false alarm.

`confidence = 0.42 corroboration + 0.33 temporal alignment + 0.25 citation validity − penalties`, then capped:

| Situation | Cap |
|---|---|
| A tool did not answer, or a source went silent | 65% |
| Change and symptom too close in time | 70% |
| Schema fault, but schemas unreadable | 45% |
| No change explains the start | 75% |
| Only one kind of evidence | 45% |
| Metrics moved but no text says why | 30% |
| No failure domain fits | 25% |

These weights were set by judgement and have not been calibrated against real, reviewed incidents.

## 6. Safety

| Risk | Control | Independent of the model |
|---|---|---|
| Agent changes something | No write tool exists. SQL parser allows one `SELECT` over listed tables, the engine runs in `readonly` mode, and the ClickHouse user holds only `SELECT` | Yes |
| Prompt injection in logs or commits | Known patterns are blocked, also in base64, hex, escapes, look-alike letters or spaced out, and all evidence is escaped inside `<untrusted_data>` | Yes |
| Secrets or personal data leak | Deterministic masking before the model, the trace, the exports or the UI | Yes |
| Invented evidence | Verifier rejects any id or name not in this run | Yes |
| Approval of a changed or stale plan | A decision quotes the hash of the plan reviewed, and ends by time or by a newer commit | Yes |
| Quiet edits to history | Audit rows form a hash chain, checked by `/api/health` | Yes |

Pattern-based detection can be evaded by new wording, or by an instruction split over two records. The protection that matters is structural: a fooled model can still only produce a JSON diagnosis that the verifier checks and a person reads. The cold archive stores raw, unmasked rows, so access to that bucket must be restricted.

## 7. Results

Measured on 25 December 2026 with `make bench`, `make eval` and `make test` on 2 CPU cores, embedded ClickHouse engine, rules mode.

| Measure | Result |
|---|---|
| Seed one million log lines plus six hours of metrics | 1.49 s |
| Loader, in-memory source to ClickHouse with rollups | 92,596 rows/s |
| Producer to consumer to ClickHouse over the Kafka protocol, mock broker | 5,612 events/s, 0 lost of 20,000 |
| Slowest tool query, P95 over 1M rows | 38.0 ms (`get_metrics_rollup`) |
| Investigation with plan over 1M rows, median and P95 of 30 | 451 ms and 513 ms |
| Right domain and root service, 7 tuned scenarios | 210 of 210 |
| Right domain and root service, 4 held-out scenarios | 120 of 120 |
| All sources, sources removed, and unexplained alerts (225 cases, [receipt](calibration_receipt.md)) | 115 answered, all right; 110 INCONCLUSIVE, no plan |
| Automated tests | 225 pass, including PostgreSQL and MinIO, plus 6 UI tests |

**Usage declaration for these runs.** Mode `rules_fallback`; version `cairn-rules-1.1`; prompt version 1.2, not sent; seed 7; tokens in 0, out 0; 20 tool calls per investigation; external services none. Every package carries its own declaration.

**How to read the accuracy.** The faults are synthetic, clean and written by the same author as the reasoner. The held-out scenarios were not used for tuning and passed the first time they were run, but they use textbook error messages. A perfect score shows the pipeline works end to end. It does not predict accuracy on real incidents. The unseen incident is now a regression test, not a blind one: name matching was improved after its first run missed one commit.

## 8. Bugs found and fixed during testing

| Bug | Why it mattered | Fix |
|---|---|---|
| Evidence lost to an id collision | Short ids are 24 bits. Two findings shared one after about 5,500 items, and the second was silently dropped | The second gets a longer id |
| Wrong service at 65% | With schemas and commits unreadable, 4 of 4 schema faults were blamed on the service that showed the error | Cairn abstains there |
| Crash instead of a shrug | With metrics as the only source, the investigation failed with no package | It returns INCONCLUSIVE |
| Disguised instructions | 7 of 11 disguises of a known injection reached the evidence untouched | Text is decoded and folded before matching |
| Partial token leak | Error templates collapse digits, which split a login token into pieces no pattern matched | Templates are rebuilt from the masked line; fragments have their own patterns |
| Silence read as health | An alert from a service with no telemetry was closed as a false alarm at 85% | A false alarm now needs the spike itself, and sources that are still sending |
| Unrelated fault blamed | An alert on an unknown service was pinned on another active fault at 97% | An outside alert is only answered by a fault that can reach that service |

Each has a regression test. The calibration script found the second and third.

## 9. What is real and what is simulated

Every package has a `data_origin` label, `LIVE`, `SIMULATED` or `MIXED`, based on the evidence it cites. The UI shows the same label.

| Part | State |
|---|---|
| Pipeline, services, incidents, runbooks, service objectives, past incidents | Simulated. No FedEx or company data |
| Host metrics, GitHub commits | Real and read-only, 3 s timeout. Host metrics are on by default and were run live. The GitHub reader was tested against a stand-in |
| PostgreSQL, MinIO | Tested against real servers |
| ClickHouse | SQL tested on the embedded engine; the server client through a stand-in |
| Redpanda producer and consumer | Tested over the Kafka protocol against a mock broker, not yet Redpanda itself |
| One-container Docker | Level 1 version: built and run on Windows, 24 December 2026. Level 2 version: built and passed all live checks on Linux on 28 December, with a local stand-in for the `python:3.12-slim` image |
| `make up` as a whole | Not yet run. `docker pull` failed where this was built: registry-1.docker.io returned 403. The compose file validates |
| Language model mode | Pending key setup. Tested over HTTP against stand-ins for both APIs, not yet with a live model. `make live` runs it |

## 10. Differentiation

| Tool | What it does well | What Cairn does differently |
|---|---|---|
| [HolmesGPT](https://github.com/HolmesGPT/holmesgpt) | Dozens of integrations, read-only access by design, optional fix pull requests | Fixed four-way fan-out, and a verifier without a model that can reject the answer |
| [Aurora](https://github.com/Arvo-AI/aurora) | LangGraph agent, dependency graph for blast radius, suggested code fixes | Uses the sweep to separate a second, unrelated fault, with its own evidence |
| [Gemini Cloud Assist](https://docs.cloud.google.com/cloud-assist/investigations) | Ranked observations and hypotheses inside Google Cloud | Self-hosted, and approval is tied to the digest of the exact package read |

All three cover far more integrations. Based on public documentation in December 2026; no head-to-head benchmark has been run.

## 11. Limits and next steps

- Replay real, reviewed incidents to calibrate confidence.
- A commit that arrives late with an old timestamp does not end an approval.
- Runbook search uses word-based vectors by default. `CAIRN_EMBEDDER=fastembed` is available but untested.
- dbt artifacts and GCP Logging need live adapters. Any source that fills the same tables works unchanged.

