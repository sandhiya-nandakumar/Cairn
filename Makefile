.PHONY: live up up-core down clean lite test judge calibration ui-test smoke eval bench logs sample record
PY := .venv/bin/python
URL ?= http://localhost:8080

up:            ## full stack with the event generator: http://localhost:8080
	docker compose --profile sim up -d --build --wait
	@echo "Cairn is ready at http://localhost:8080. Check it with: make smoke"
up-core:       ## the same stack without the generator and fault injector
	docker compose up -d --build --wait
down:          ## stop, keep data
	docker compose --profile sim down
clean:         ## stop and delete all stored data and local caches
	-docker compose --profile sim down -v
	rm -rf .cairn .venv backend/.pytest_cache
logs:
	docker compose --profile sim logs -f api ui ingest data-sim

.venv: backend/pyproject.toml
	python3 -m venv .venv && .venv/bin/pip install -q -e "backend[lite,sim,dev]" && touch .venv
lite: .venv    ## one process, no Docker: http://localhost:8000
	$(PY) -m uvicorn cairn.lite:app --port 8000 --log-level warning
live: .venv    ## one real run with the model in .env (asks for a key if there is none); saves docs/sample_outputs/level2/live_llm
	$(PY) benchmarks/live.py
smoke: .venv   ## checks a running server: make smoke, or make smoke URL=http://localhost:8000 for lite
	$(PY) benchmarks/smoke.py $(URL)
test: .venv    ## Python tests, then the UI tests when Node.js 20+ is installed
	cd backend && ../$(PY) -m pytest -q
	@command -v node >/dev/null && $(MAKE) --no-print-directory ui-test || echo "Node.js not found: UI tests skipped"
ui-test:
	node --test frontend/tests/*.test.mjs
judge: .venv   ## red-team suite only
	cd backend && ../$(PY) -m pytest tests/test_judge_proofing.py -v
eval: .venv    ## accuracy on injected faults
	$(PY) benchmarks/evaluate.py --seeds 10
calibration: .venv ## synthetic: when Cairn answers, when it abstains, and how often it is right
	$(PY) benchmarks/calibration.py
bench: .venv   ## throughput, query latency and investigation time on 1M rows
	$(PY) benchmarks/bench.py --rows 1000000
sample: .venv  ## save the Level 1 + Level 2 samples to docs/sample_outputs/level2
	$(PY) benchmarks/sample.py
record: .venv  ## refresh the recorded runs the UI plays without a server
	$(PY) benchmarks/record.py
