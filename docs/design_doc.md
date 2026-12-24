# Cairn: design document

Read-only incident intelligence for data pipelines. Cairn watches telemetry, investigates what breaks, proves the cause with evidence, and hands a plan to a person. It has no ability to change the systems it watches.

**Proof in short.** 149 automated tests, 26 of them a red-team suite that attacks Cairn's own promises. An incident outside the presets, with a prompt injection in its commit message and one source cut off: both faults found, instruction blocked, confidence capped at 65%, nothing executed. Reproduce it with `cairn run-unseen`.

## 1. Problem and scope

When a pipeline fails, the first alert is usually a symptom. The cause sits several services upstream, in a different tool, often a few minutes earlier. Engineers lose time joining logs, metrics, schema history and commits by hand, and a language model given the same raw logs will often guess.

| Hackathon level | What Cairn does |
|---|---|
| 01 Observe, investigate, diagnose | Detects anomalies, closes false alarms, tests hypotheses in parallel, returns root cause, causal chain, confidence and evidence ids |
| 02 Recommend, approval package | Proposes steps with risk, impact, validation and rollback, as JSON and Markdown, for a person to approve, reject or send back |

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

**Retrieval in three stages.** Time and service filter (±15 min), then error clustering, then runbook lookup using the clustered text.

## 3. Investigation

1. **Observe.** Robust z-scores (median and MAD over the previous 105 minutes) on every metric. A signal must hold for 3 minutes. A false alarm needs proof: the spike must be on record, over, and unaccompanied by errors or failed checks. An alert with no visible cause, or from a service that sends no data, is reported as inconclusive.
2. **Hypothesize.** Nine failure domains get a prior from metric names and error text.
3. **Four agents in parallel.** LogAgent, MetricsAgent, SchemaAgent and ChangeAgent run concurrently. In model mode each may ask for two more lookups from the allow-list.
4. **Blast sweep.** Checks one hop up and everything downstream of each affected service, so one loud alert cannot hide a second fault.
5. **Diagnose.** Causes precede symptoms, symptoms move downstream, and a change that names the same identifier as the error is strong evidence. Independent faults are reported separately.
6. **Verify.** Plain code, no model. See section 4.
7. **Recommend.** Steps come from the retrieved runbook, filled with entities from the evidence. Runbooks and past incidents are context: a test proves they cannot raise confidence. If Qdrant is down, a local index answers.

**Two reasoning modes, one contract.** Cairn goes live when it finds an API key, and the UI shows `live_llm:<provider>/<model>` or `rules_fallback`. With a model configured, a small model judges each branch and a stronger one writes the diagnosis. Without one, the rule-based reasoner answers. Both return the same Pydantic type and pass the same verifier. If the model fails, or the verifier rejects it twice, the rule-based answer is used and the label says so. One call may take 25 s and one investigation 60 s of model time. Each package lists every model call: model asked for, version reported, tokens, time and result.

## 4. Evidence verifier and confidence

The verifier recomputes the digest of every cited item, drops ids that this run did not produce, checks that names in the root cause appear in the cited evidence, and looks for contradictions: a cause dated after its effect, a service that cannot be reached, a domain no cited text supports.

`confidence = 0.42 corroboration + 0.33 temporal alignment + 0.25 citation validity − penalties`, then capped:

| Situation | Cap |
|---|---|
| A tool did not answer | 65% |
| No change explains the start | 75% |
| Only one kind of evidence | 45% |
| Metrics moved but no text says why | 30% |
| No failure domain fits | 25% |

These weights were set by judgement. They order cases sensibly, but have not been calibrated against real incident outcomes. That needs a history of reviewed incidents.

## 5. Safety

| Risk | Control | Independent of the model |
|---|---|---|
| Agent changes something | No write tool exists. SQL parser allows one `SELECT` over listed tables, the engine runs in `readonly` mode, and the ClickHouse user holds only `SELECT` | Yes |
| Prompt injection in logs or commits | Known instruction patterns are blocked, and all evidence is escaped inside `<untrusted_data>` | Yes |
| Secrets or personal data leak | Deterministic masking before the model, the trace, the exports or the UI | Yes |
| Invented evidence | Verifier rejects any id or name not in this run | Yes |
| Approval of a changed plan | A decision must quote the SHA-256 of the package that was reviewed | Yes |
| Quiet edits to history | Audit rows form a hash chain, checked by `/api/health` | Yes |

Pattern-based injection detection can be evaded by new wording. The protection that matters is structural: a fooled model can still only produce a JSON diagnosis that the verifier checks and a person reads. The cold archive stores raw, unmasked rows, so access to that bucket must be restricted.

## 6. Results

Measured on 24 December 2026 with `make bench`, `make eval` and `make test` on 2 CPU cores, embedded ClickHouse engine, rules mode.

| Measure | Result |
|---|---|
| Seed one million log lines plus six hours of metrics | 0.93 s |
| Loader, in-memory source to ClickHouse with rollups | 131,361 rows/s |
| Producer to consumer to ClickHouse over the Kafka protocol, mock broker | 6,970 events/s, 0 lost of 20,000 |
| Slowest tool query, P95 over 1M rows | 33.9 ms (`get_metrics_rollup`) |
| Investigation over 1M rows, median and P95 of 30 | 202 ms and 236 ms |
| Right domain and root service, 7 tuned scenarios | 210 of 210 |
| Right domain and root service, 4 held-out scenarios | 120 of 120 |
| Automated tests | 149 pass, including PostgreSQL and MinIO, plus 6 UI tests |

**Usage declaration for these runs.** Mode `rules_fallback`; version `cairn-rules-1.1`; prompt version 1.2, not sent; seed 7; tokens in 0, out 0; 18 tool calls per investigation; external services none. Every package carries its own declaration.

**How to read the accuracy.** The faults are synthetic, clean and written by the same author as the reasoner. The held-out scenarios were not used for tuning and passed the first time they were run, but they use textbook error messages. A perfect score shows the pipeline works end to end. It does not predict accuracy on real incidents. On its first run the unseen incident had both causes right, but the commit behind the second fault was missed. Name matching was improved after that, so it is now a regression test rather than a blind one.

## 7. Bugs found and fixed during testing

| Bug | Why it mattered | Fix |
|---|---|---|
| Partial token leak | Error templates collapse digits, which split a login token into pieces no pattern matched, so part of it stayed readable. Tokens already cut short in a log had the same problem | Templates are rebuilt from the masked line, and token fragments have their own patterns |
| Symptoms credited to the wrong fault | With two faults active, one causal chain included the other's metrics | A metric belongs to the fault whose errors are closest upstream |
| Silence read as health | An alert from a service with no telemetry was closed as a false alarm at 85% confidence | A telemetry coverage tool, and a false alarm now needs the spike itself as evidence |
| Error ID masked as a card number | Cairn’s own numeric error id sometimes passed the card check, which hid the raw log lines | Ids are now spelled in letters |
| Unrelated fault blamed | An alert on an unknown service was explained by a different active fault at 97% confidence | An outside alert is only answered by a fault that can reach the named service; others are listed separately |
| Chance taken as a symptom | In about 1 of 150 small runs, five routine log lines looked like a burst and cut confidence to 62% | A known message must rise well beyond chance |
| Current minute ignored | An investigation starting exactly on the minute could call a newly connected service silent | The coverage query includes that minute |
| Local models without a key | An empty login header stopped keyless OpenAI-compatible servers | The header is sent only with a key |
| Settings template | Docker and some readers took a comment after an empty setting as its value, so a copied `.env` pointed at a false server | Comments have their own lines, and such values are ignored |

Each has a regression test.

## 8. What is real and what is simulated

Every package has a `data_origin` label, `LIVE`, `SIMULATED` or `MIXED`, based on the evidence it cites. The UI shows the same label.

| Part | State |
|---|---|
| Pipeline, services, incidents, runbooks, past incidents | Simulated. No FedEx or company data |
| Host metrics, GitHub commits | Real and read-only, 3 s timeout. Host metrics are on by default and were run live. The GitHub reader was tested against a stand-in |
| PostgreSQL, MinIO | Tested against real servers |
| ClickHouse | SQL tested on the embedded engine; the server client through a stand-in |
| Redpanda producer and consumer | Tested over the Kafka protocol against a mock broker, not yet Redpanda itself |
| `make up` as a whole | Not yet run. `docker pull` failed where this was built: registry-1.docker.io returned 403. The compose file validates |
| Language model mode | Pending key setup. Tested over HTTP against stand-ins for both APIs, not yet with a live model. `make live` runs it |

## 9. Differentiation

| Tool | What it does well | What Cairn does differently |
|---|---|---|
| [HolmesGPT](https://github.com/HolmesGPT/holmesgpt) | Dozens of integrations, read-only access by design, optional fix pull requests | Fixed four-way fan-out, and a verifier without a model that can reject the answer |
| [Aurora](https://github.com/Arvo-AI/aurora) | LangGraph agent, dependency graph for blast radius, suggested code fixes | Uses the sweep to separate a second, unrelated fault, with its own evidence |
| [K8sGPT](https://github.com/k8sgpt-ai/k8sgpt) | Kubernetes analyzers, anonymized data, remediation through its operator | Covers data pipelines: schemas, dbt, streams and data quality |
| [Gemini Cloud Assist](https://docs.cloud.google.com/cloud-assist/investigations) | Ranked observations and hypotheses inside Google Cloud | Self-hosted, and approval is tied to the digest of the exact package read |

All four cover far more integrations. Read-only access and blast radius are not unique to Cairn. The combination it adds is `<untrusted_data>` wrapping, a non-model verifier with visible caps, and digest-bound approval. This is based on public documentation in December 2026; no head-to-head benchmark has been run.

## 10. Limits and next steps

- Replay real, reviewed incidents to calibrate confidence.
- Runbook search uses word-based vectors by default. `CAIRN_EMBEDDER=fastembed` is available but untested.
- The archive is Parquet; Iceberg would add schema evolution.
- dbt artifacts and GCP Logging need live adapters. Any source that fills the same tables works unchanged.
- One backend process owns the live event stream. Replicas would need shared notifications.
