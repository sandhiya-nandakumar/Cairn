# CAIRN // 01

**One abnormal signal in, one verified root cause and one approvable plan out. Cairn investigates data-pipeline incidents and never touches the systems it reads.**

![read-only](https://img.shields.io/badge/execution__permitted-false-2ea44f) ![levels](https://img.shields.io/badge/Unstop-Level_1_%2B_Level_2-1f6feb) ![tests](https://img.shields.io/badge/tests-225_passed-2ea44f) ![data](https://img.shields.io/badge/faults-synthetic-9a6700)

Built for the [IITM FedEx SMART Center Hackathon: Self-Healing Platform](https://unstop.com/hackathons/shaastra-fedex-hackathon-2027-iit-madras-1866058) (Shaastra 2027, IIT Madras).

| Look at | |
|---|---|
| **Demo video**, 2 minutes | [Download the video](docs/cairn-demo.mp4?raw=true) |
| **Presentation**, 10 slides | [docs/cairn-deck.pdf](docs/cairn-deck.pdf) |
| **Live demo script**, 3 minutes | [docs/DEMO_RUNBOOK.md](docs/DEMO_RUNBOOK.md) |
| **Design document**, 4 pages | [docs/design_doc.md](docs/design_doc.md) |
| **Sample Level 2 packages**, reports and traces | [docs/sample_outputs/level2](docs/sample_outputs/level2) |

## Quickstart

```bash
docker compose -f docker-compose.lite.yml up -d --build --wait
```

Open **http://localhost:8000**, then click **Inject** beside *Schema drift and expired credential together*. No key and no `.env` are needed.

Without Docker (Python 3.11 or newer; on Windows use WSL2):

```bash
make lite                                   # the same program, same address
make smoke URL=http://localhost:8000        # in a second terminal: eleven checks on the running server
```

<details><summary><b>Use a live model</b> (optional)</summary>

By default Cairn reasons with built-in rules and labels itself `rules_fallback`. To use a model, copy `.env.example` to `.env`, set **one** of these, and start again:

```bash
CAIRN_LLM_API_KEY=sk-ant-...                 # Claude, nothing else needed

CAIRN_LLM_PROVIDER=openai                    # or any OpenAI-compatible server
CAIRN_LLM_BASE_URL=http://localhost:11434/v1 # e.g. Ollama; from Docker use host.docker.internal
CAIRN_LLM_MODEL=<model name>
```

`cairn check-llm` tests it. `make live` saves three real runs to `docs/sample_outputs/level2/live_llm/`.

| What happened | Label in the footer, the package and the exports |
|---|---|
| The model answered every call | `live_llm:<provider>/<model>` |
| It failed part of the way, or the verifier rejected it twice | `live_llm:<provider>/<model>+rules_fallback` |
| No key, or the provider never answered | `rules_fallback`, with the reason |

</details>

<details><summary><b>Full nine-service stack</b> (optional, not yet run end to end)</summary>

Redpanda, ClickHouse, MinIO, PostgreSQL, Qdrant, API and UI. Needs about 6 GB of memory.

```bash
cp .env.example .env
make up            # http://localhost:8080
make down          # stop and keep data; make clean also deletes data
```

</details>

## How it works

```mermaid
flowchart LR
  subgraph seen["Systems under investigation: Cairn can only read these"]
    T[("Logs, metrics, runs,<br/>data checks, schemas, commits")]
    A["Alert or ticket"]
  end
  subgraph cairn["Cairn: execution_permitted = false"]
    G["Read-only gateway<br/>one SELECT, allow-listed tables<br/>masking, injection blocking"]
    H["Observe and<br/>build hypotheses"]
    L["LogAgent"] & M["MetricsAgent"] & S["SchemaAgent"] & C["ChangeAgent"]
    B["Second-fault sweep"]
    V["Verifier, plain code<br/>citations, order in time,<br/>tries to disprove the answer"]
    P["Plan per fault<br/>risks, impact,<br/>validation, rollback"]
  end
  T -->|SELECT only| G
  A --> G --> H --> L & M & S & C --> B --> V --> P
  P --> Q{{"Human gate<br/>approve, reject,<br/>more evidence"}}
  Q -->|more evidence| H
  Q -->|approved| E["Engineers act<br/>with their own tools"]
  E -.-> T
```

There is no arrow from Cairn back to your systems, because no such code exists. Cairn writes only its own incidents, packages and hash-chained audit log.

## Requirements checklist

Wording follows the [Unstop page](https://unstop.com/hackathons/shaastra-fedex-hackathon-2027-iit-madras-1866058). Tests are in [`backend/tests`](backend/tests).

### Level 1: detection and root cause

| Requirement | Where | Proof |
|---|---|---|
| Real incident or false alarm, with failure domain and severity | [`workflow.py`](backend/cairn/workflow.py) `detect`, `observe`; [`taxonomy.yaml`](backend/cairn/taxonomy.yaml) | `test_investigation.py`, `test_13` |
| Hypotheses, evidence, timeline, dependencies | Four parallel agents and a sweep of connected services | `test_4`, `test_14`: two faults, no shared evidence |
| Root cause with causal chain, confidence and evidence | [`reasoner.py`](backend/cairn/reasoner.py), [`verifier.py`](backend/cairn/verifier.py) | [Sample report](docs/sample_outputs/level2/INC-001_dual_fault/report.md) |
| Every claim cites evidence the agent retrieved | The verifier drops any id or altered content that this run did not produce | `test_3`, `test_12`, `test_12b` |
| Says so when evidence is weak, and lists what is missing | `INCONCLUSIVE`, `missing_evidence`, `evidence_coverage` | [INC-002](docs/sample_outputs/level2/INC-002_unseen_alert/report.md), [calibration receipt](docs/calibration_receipt.md) |

### Level 2: recommendation and approval

| Requirement | Where | Proof |
|---|---|---|
| Risks, impact, validation, rollback | [`remedy.py`](backend/cairn/remedy.py): on every step, for every fault | `test_level2.py`: checks fail while broken and pass once fixed, for all ten fault types |
| Approve, reject or send back | [`service.py`](backend/cairn/service.py), Approval page | A decision is tied to one plan hash. Plans expire after 4 hours, approvals after 60 minutes or on a newer commit |
| Nothing is applied | No write tool exists; the contract allows only `execution_permitted: false` | `test_every_tool_is_a_reader`, `test_engine_is_readonly_even_without_the_guard` |

### Rules and deliverables

| Requirement | Where |
|---|---|
| Read-only | SQL parser, engine read-only mode, `SELECT`-only user in the full stack |
| No hard-coding; hidden incidents | A test fails if the backend names any simulated service, table or scenario. Try your own: `cairn alert --service <any> --name <any>` or `cairn run-unseen` |
| Reusable for new failure classes | Domains are data in `taxonomy.yaml`, steps are Markdown in [`knowledge/runbooks`](knowledge/runbooks) |
| Logs, commits and tickets are data, never instructions | [`sanitizer.py`](backend/cairn/sanitizer.py) blocks known patterns, also encoded ones, and wraps the rest in `<untrusted_data>` (`test_2`, `test_11`) |
| Secrets and personal data masked | Before any model, trace, export or screen, including cut-off tokens in error text (`test_1`, `test_safety.py`) |
| Approval packages in JSON and readable form | [Schema](schemas/approval_package.schema.json), [JSON](docs/sample_outputs/level2/INC-001_dual_fault/approval_package.json), [report](docs/sample_outputs/level2/INC-001_dual_fault/report.md) |
| Reasoning trace for each incident | [Example](docs/sample_outputs/level2/INC-001_dual_fault/reasoning_trace.json), and one-click export |
| Models, versions, tokens, tool calls, prompts, seeds, configuration | `usage_declaration` in every package; prompts and their version in [`llm.py`](backend/cairn/llm.py) |
| Open-source attribution | [docs/THIRD_PARTY.md](docs/THIRD_PARTY.md) |

## Live demo in 3 minutes

1. **Overview:** inject two unrelated faults. Cairn is not told which.
2. **Investigation (03):** four agents run in parallel, then plain code tries to disprove the answer. This is INC-001.
3. **Blast graph (04):** the causal chain in red, and the second fault kept separate.
4. **A judge sends any alert.** For a service nobody connected, INC-002 comes back `INCONCLUSIVE`, with what is missing and no plan.
5. **Approval (05):** back to INC-001. Read the plan, request more evidence, then approve. Nothing runs.
6. **Export:** package, report or trace in one click.

If the server drops, the page offers a recording of real runs. The words, timings and fallbacks are in the [runbook](docs/DEMO_RUNBOOK.md).

## Results and honest limits

| Measure, on synthetic faults in rules mode | Result |
|---|---|
| Right cause and service, 11 fault types | 330 of 330 |
| Evidence taken away step by step, plus unexplained alerts | 225 cases: 115 answered, all right; 110 `INCONCLUSIVE` |
| Automated tests | 225 pass, 53 of them red-team |
| Investigation with plan over 1 million log lines | 451 ms median, on 2 cores |

**We wrote these faults, and they use textbook error text. The numbers do not predict accuracy on real incidents.**

| Part | Status |
|---|---|
| Pipeline, incidents, runbooks, service objectives | **Simulated.** No FedEx or company data |
| Host CPU, memory and disk; GitHub commits | **Real and read-only,** labelled `SOURCE: LIVE`. Host metrics were run live, the GitHub reader against a stand-in |
| `live_llm` | Tested against stand-in servers. **Not yet run with a real model** |
| One-container Docker | Level 2 version built and healthy on Windows with Docker Desktop on 28 December 2026. All live checks passed in a Linux container |
| `make up`, nine services | **Not yet run.** PostgreSQL and MinIO were tested as real servers, Kafka through a mock broker |

**Bugs our own tests caught:** Cairn blamed the service that showed a schema error instead of the one that caused it; crashed when only metrics were left; lost evidence when two short ids collided; and let 7 of 11 disguised injections through. All are fixed and have regression tests. [Details](docs/design_doc.md#8-bugs-found-and-fixed-during-testing). **Still open:** an instruction split over two log records is not recognised, though it cannot approve or run anything.

## Reference

<details><summary><b>Commands</b></summary>

```bash
# In Docker, prefix with: docker compose -f docker-compose.lite.yml exec cairn
# After make lite, use:   .venv/bin/cairn
cairn list
cairn investigate --incident INC-001
cairn alert --service billing-gateway --name PaymentLatencyHigh
cairn run-unseen                              # replaces the simulated data on the running server
cairn checks INC-001                          # has the fix worked? read-only
cairn verify-package approval_package.json    # contract, plan hash and expiry, offline
cairn check-llm

# Prometheus Alertmanager webhook
curl -X POST localhost:8000/api/webhooks/alertmanager -H 'content-type: application/json' -d @docs/judge_webhook.json

make test          # test suite
make judge         # red-team suite only
make calibration   # when Cairn answers and when it abstains
make eval          # injected faults with fresh names
make bench         # one million rows
```

The same read-only tools are available over MCP: `python -m cairn.mcp_server`.

</details>

<details><summary><b>What is in a package</b></summary>

| Level | In `approval_package.json` |
|---|---|
| 1 | `root_cause`, `causal_chain`, `concurrent_faults`, `causal_order`, `falsification`, `evidence_coverage`, `confidence`, `verification`, `missing_evidence` |
| 2 | `remediation_plan[]`, `plan_version`, `plan_sha256`, `plan_lock`, `approval_required: true`, `approval`, `execution_permitted: false` |

</details>

<details><summary><b>Folders</b></summary>

```
backend/cairn/     API, LangGraph workflow, read-only tools, sanitizer, reasoner, verifier, plan, CLI, MCP server
backend/tests/     test suite
data_sim/          event generator, fault injector, loader (a separate program Cairn never calls)
frontend/          the UI: plain HTML, CSS and JavaScript, no build step
knowledge/         runbooks, past incidents, service objectives (synthetic)
schemas/           approval package contract
benchmarks/        accuracy, calibration, throughput, live checks
deploy/            Dockerfiles, nginx, ClickHouse users
docs/              design document, runbook, deck, video, samples, results
```

</details>

**Before using this beyond your own machine,** set every token and password in `.env`. They are open or default for the demo.
