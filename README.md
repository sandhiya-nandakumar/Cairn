# CAIRN // 01

Read-only incident intelligence that traces every anomaly to its verified root cause.
Built for the IITM FedEx SMART Center Hackathon: Self-Healing Platform.

Cairn watches a data pipeline, investigates what breaks, checks its own evidence, and hands a plan to a person. It cannot run that plan.

## Proof first

| Claim | Evidence |
|---|---|
| Handles an incident outside its presets | [`cairn run-unseen`](docs/sample_outputs/unseen_incident/report.md): both faults found with one source cut off, confidence capped at 65% |
| Resists prompt injection and leaks | [`test_judge_proofing.py`](backend/tests/test_judge_proofing.py): 26 checks on tokens, instructions and invented evidence |
| Checks its own answers | A verifier with no model in it rejects any evidence id the run did not produce |
| Says when it does not know | Unreachable sources are listed in `missing_evidence` and cap confidence |
| Fast on 1M log lines | 202 ms median investigation, 33.9 ms slowest query at P95 (rules mode, 2 cores) |

These use synthetic faults and rules mode, with no language model. They do not predict accuracy on real incidents.

## Start

Needs Python 3.11 or newer on Linux or macOS (on Windows, use WSL2). Docker Compose v2 is only for `make up`. Node.js 20 or newer is only for the UI tests.

```bash
make lite                                   # one process, no Docker: http://localhost:8000
make smoke URL=http://localhost:8000        # in a second terminal: seven checks on the running server
make test                                   # test suite
```

**One Docker container,** the same program as `make lite`. It suits Windows PowerShell because it needs no `make`. Built and checked on Windows with Docker Desktop on 24 December 2026.

```bash
docker compose -f docker-compose.lite.yml up -d --build --wait    # http://localhost:8000
docker compose -f docker-compose.lite.yml down                    # stop
```

**Full stack:** Redpanda, ClickHouse, MinIO, PostgreSQL, Qdrant, API and UI, each with a health check. Needs about 6 GB of memory.

```bash
cp .env.example .env
make up            # http://localhost:8080, with the event generator and fault injector (--profile sim)
make smoke         # the same seven checks
make up-core       # without the generator, for your own data
make logs          # follow the services
make down          # stop and keep data; make clean also deletes data and .venv
```

**Live model.** Without Docker, one command checks the model and saves three real investigations to `docs/sample_outputs/live_ai/`:

```bash
make live          # uses .env; if it holds no key, asks for a Claude key without showing or saving it
```

To run the whole app live, set the model in `.env`, then start `make lite` or `make up`. The server, the CLI and the scripts all read that file.

```bash
CAIRN_LLM_API_KEY=sk-ant-...                 # Claude, nothing else needed

CAIRN_LLM_PROVIDER=openai                    # or any OpenAI-compatible server
CAIRN_LLM_BASE_URL=http://localhost:11434/v1 # a local server such as Ollama; no key needed
CAIRN_LLM_MODEL=<model name>
```

Put only one of these in `.env`, without the comments. A small local model may need a higher `CAIRN_LLM_TIMEOUT_S`.

| What happens | Label in the footer, the package and the exports |
|---|---|
| The model answered every call | `live_llm:<provider>/<model>` |
| It failed part of the way, or the verifier rejected it twice | `live_llm:<provider>/<model>+rules_fallback` |
| No key, or the provider never answered | `rules_fallback`, with the reason |

One call may take 25 seconds and one investigation 60 seconds of model time. If the provider is down, Cairn does not wait for it twice. `.venv/bin/cairn check-llm` tests the model of a running server. Tests and benchmarks never use your key.

## How it works

```
simulator / live sources ─> Redpanda ─> loader ─> ClickHouse ─> read-only tools ─> 4 agents ─> verifier ─> approval package ─> person
                                          └─> MinIO (raw archive)      └─ masking, allow-list, 5 s limit
```

Observe, investigate, diagnose, verify, recommend, then stop and wait for a person. Details, safety boundaries and results are in the [design document](docs/design_doc.md).

## Sample output

| Case | Files |
|---|---|
| Unseen incident, one source cut off | [package](docs/sample_outputs/unseen_incident/approval_package.json), [report](docs/sample_outputs/unseen_incident/report.md), [trace](docs/sample_outputs/unseen_incident/reasoning_trace.json) |
| INC-001: two faults at once | [package](docs/sample_outputs/INC-001_dual_fault/approval_package.json), [report](docs/sample_outputs/INC-001_dual_fault/report.md), [trace](docs/sample_outputs/INC-001_dual_fault/reasoning_trace.json) |
| INC-002: `PaymentLatencyHigh` on a service that sends no data. Inconclusive, 0% confidence | [package](docs/sample_outputs/INC-002_unseen_alert/approval_package.json), [report](docs/sample_outputs/INC-002_unseen_alert/report.md), [trace](docs/sample_outputs/INC-002_unseen_alert/reasoning_trace.json) |

These come from rules mode (`rules_fallback`). **Live-model samples are pending a key:** run `make live`. Its output goes to `docs/sample_outputs/live_ai/`, and only runs a model really answered are filed there.

## What has been tested

| Part | Status |
|---|---|
| Investigation, safety, API, CLI, UI in lite mode | Automated tests plus browser checks |
| PostgreSQL, MinIO | Tested against real servers |
| ClickHouse | SQL tested on the embedded engine; server client through a stand-in |
| Redpanda producer and consumer | Tested over the Kafka protocol against a mock broker |
| Language model mode (`live_llm`) | Tested over HTTP against stand-in servers for both APIs. **Pending key setup: not yet run with a live model.** Run `make live` |
| `make up` | **Not yet run.** The compose file validates, but the images could not be downloaded where this was built |

## Two-minute live demo

Before you start: `make lite`, open http://localhost:8000, and keep a second terminal in the same folder.

| Time | Do | Say |
|---|---|---|
| 0:00 | **Overview** (key `1`). Click **Inject** beside *Schema drift and expired credential together* | "Two things break at once. Cairn is not told what." |
| 0:15 | **Investigation** opens by itself | "Four agents work in parallel. Plain code then checks every citation." |
| 0:35 | Key `4`. Drag the graph, then click a red service | "Red is the causal chain. *Also broken* is the second fault, with its own evidence." |
| 0:55 | Key `2`. Point at `SOURCE: LIVE`, then the masking log | "This machine's metrics are real, the pipeline is simulated, and both are labelled. That instruction in the logs was blocked." |
| 1:15 | Key `5`. Type a name, tick the box, click **Approve** | "A person decides. `execution_permitted` is always false." |
| 1:35 | Second terminal: `.venv/bin/cairn run-unseen` | "An incident that is not in the list, a hostile commit message, and one source cut off. It finds both faults, blocks the instruction and lowers its confidence." |

If the network fails, run `cd frontend && python3 -m http.server`. The UI plays recorded runs and says so on screen.

## Other ways in

```bash
# CLI (after make lite; set CAIRN_API for another address)
.venv/bin/cairn list
.venv/bin/cairn investigate --incident INC-001
.venv/bin/cairn alert --service billing-gateway --name PaymentLatencyHigh   # any alert, no preset needed
.venv/bin/cairn alert --file alertmanager_payload.json
.venv/bin/cairn run-unseen            # replaces the simulated data on the running server

# Prometheus Alertmanager webhook
curl -X POST localhost:8000/api/webhooks/alertmanager -H 'content-type: application/json' -d '{
  "alerts":[{"status":"firing","labels":{"alertname":"InsertErrors","service":"clickhouse"},"startsAt":"2026-01-01T10:00:00Z"}]}'

# The same read-only tools over MCP (full mode settings, stdio)
.venv/bin/python -m cairn.mcp_server
```

### Real data, read-only

`make lite` streams this machine's CPU, memory and disk next to the simulated pipeline, and reads recent commits from this checkout's own public GitHub remote if it has one. Both are labelled `LIVE`, time out after 3 seconds, and are skipped when offline. They do not open incidents by themselves unless `CAIRN_LIVE_DETECT=1`.

```bash
CAIRN_LIVE_HOST=0 CAIRN_GITHUB_REPO= make lite     # switch both off
CAIRN_GITHUB_REPO=owner/name make lite             # read another repository
```

## Safety guarantees

- **No write path.** All 12 tools read. Queries pass a SQL parser, the engine's read-only mode, and in full mode a `SELECT`-only user.
- **Chaos is a separate service** with its own credentials. The agent image does not contain it, and a test fails if the backend mentions any simulated service, table or scenario.
- **Masking and injection blocking** happen in code before a model, trace, export or screen sees any text.
- **Decisions are bound to a digest.** You approve exactly the package you read. Every decision joins a hash-chained audit log, shown on the Approval page.
- **Runbooks are context.** They supply the proposed steps but never count as evidence or raise confidence.
- **Gaps are stated.** Tools that time out appear in `missing_evidence` and cap confidence.

Before using this beyond your own machine, set every token and password in `.env`. They are open or default for the demo.

## Layout

```
backend/cairn/     API, LangGraph workflow, tools and gateway, sanitizer, reasoner, verifier, CLI, MCP server
backend/tests/     test suite
data_sim/          event generator, chaos injector, Redpanda to ClickHouse and MinIO loader
frontend/          the UI: plain HTML, CSS and JavaScript, no build step
knowledge/         runbooks and past incidents (synthetic)
schemas/           approval_package.schema.json
benchmarks/        accuracy, throughput and latency, demo recorder
deploy/            Dockerfile, nginx, ClickHouse users
docs/              design document, sample outputs, benchmark results
```

## Measure it yourself

```bash
make test     # test suite
make judge    # only the red-team suite
make eval     # 110 injected faults with fresh names
make bench    # one million rows; writes docs/benchmark_results.json
```

Results and how to read them are in [docs/design_doc.md](docs/design_doc.md).
