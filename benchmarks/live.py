"""Checks the model, then saves real live-model investigations to docs/sample_outputs/level2/live_llm/.  Run with: make live

Uses the key and model in .env or the shell. Without one it asks for a Claude key, uses it for this run only, and stores it nowhere.
"""
import asyncio
import getpass
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from cairn.config import Settings  # noqa: E402
from cairn.llm import LLM, Ping  # noqa: E402

if Settings().llm_provider == "offline" and sys.stdin.isatty():
    print(f"Not live yet: {Settings().llm_note}.")
    os.environ |= {"CAIRN_LLM_API_KEY": getpass.getpass("Claude API key (hidden, used once, not saved): ").strip(), "CAIRN_LLM_PROVIDER": "anthropic"}
s = Settings()
if s.llm_provider == "offline": sys.exit(f"Not live: {s.llm_note}. Put CAIRN_LLM_API_KEY in .env and run this again.")


async def check():
    llm = LLM(s)
    for tier in ("fast", "reasoning"): await llm.ask(tier, "This is a connection check. Set ok to true.", Ping)
    return llm.calls

try: calls = asyncio.run(check())
except Exception as e: sys.exit(f"{s.llm_status} did not answer: {e}")
print(s.llm_status, "is answering.", *(f"\n  {c.requested_model}: reported as {c.reported_model or 'unknown'}, {c.latency_ms} ms" for c in calls))

env = os.environ | {"CAIRN_API": "http://127.0.0.1:9", "PYTHONPATH": str(ROOT / "backend")}  # a closed port, so each step starts its own server
for step in (["-m", "cairn.cli", "run-unseen"], [str(ROOT / "benchmarks" / "sample.py")]):
    print(); subprocess.run([sys.executable, *step], env=env, check=True)
modes = {p.parent.name: json.loads(p.read_text())["usage_declaration"]["mode"] for p in sorted((ROOT / "docs" / "sample_outputs" / "level2" / "live_llm").glob("*/approval_package.json"))}
print("\nSaved in docs/sample_outputs/level2/live_llm:", *(f"\n  {k}: {v}" for k, v in modes.items()))
