"""The live-model path over real sockets: headers, .env, time limits, honest labels, and the same verifier as rules mode."""
import json
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from cairn.config import Settings
from cairn.llm import LLM, ModelError, Ping

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def server():
    """server(answer, provider) -> (base url, requests seen). `answer` gets the request body and returns text, a status code, or a delay."""
    up = []

    def go(answer, provider="openai"):
        seen = []

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a): ...
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["content-length"])))
                seen.append({"path": self.path, "headers": {k.lower(): v for k, v in self.headers.items()}, "body": body})
                a = answer(body)
                if isinstance(a, float): time.sleep(a); a = '{"ok": true}'
                code, out = (a, {"error": "no"}) if isinstance(a, int) else (200, {"model": "stub-2026-12", "choices": [{"message": {"content": a}}], "usage": {"prompt_tokens": 100, "completion_tokens": 20}}
                             if provider == "openai" else {"model": "stub-2026-12", "content": [{"type": "text", "text": a}], "usage": {"input_tokens": 100, "output_tokens": 20}})
                raw = json.dumps(out).encode()
                try: self.send_response(code); self.send_header("content-length", str(len(raw))); self.end_headers(); self.wfile.write(raw)
                except OSError: ...  # the client gave up, which some tests want
        s = ThreadingHTTPServer(("127.0.0.1", 0), H); s.daemon_threads = True; up.append(s)
        threading.Thread(target=s.serve_forever, daemon=True).start()
        return f"http://127.0.0.1:{s.server_port}", seen
    yield go
    for s in up: s.shutdown()


def conf(url="", **k): return Settings(_env_file=None, **({"llm_provider": "openai", "llm_base_url": url, "llm_model": "asked-for"} | k))
def text(b): return "\n".join(m["content"] for m in b["messages"] if m["role"] == "user")
def pong(b): return '{"ok": true}'


def analyst(b, extra=()):
    """A well-behaved model: agents report nothing extra, the synthesis restates the first candidate."""
    t = text(b)
    if t.startswith("Role:"): return json.dumps({"findings": [], "gaps": [], "requests": []})
    m = re.search(r"- (.*?) \[(\w+), root ([\w-]+), ids ([^\]]+)\]", t); ids = m[4].split(", ")
    return json.dumps({"root_cause": m[1], "failure_domain": m[2], "root_service": m[3], "causal_chain": [{"order": 1, "service": m[3], "event": "start", "evidence_ids": ids}], "evidence_ids": [*ids, *extra]})


# --- authentication -----------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("key,sent", [("", None), ("   ", None), ('""', None), ("# paste here", None), ("k-1", "Bearer k-1"), (" k-1 ", "Bearer k-1"), ('"k-1"', "Bearer k-1")])
async def test_openai_auth_header(server, key, sent):
    url, seen = server(pong)
    await LLM(conf(url + "/v1", llm_api_key=key)).ask("fast", "x", Ping)
    assert seen[0]["headers"].get("authorization") == sent and seen[0]["path"] == "/v1/chat/completions" and seen[0]["body"]["model"] == "asked-for"


@pytest.mark.parametrize("key,suffix", [("k-2", ""), ("k-2", "/v1/"), ("", "")])
async def test_anthropic_auth_header(server, key, suffix):
    url, seen = server(pong, "anthropic")
    await LLM(conf(url + suffix, llm_provider="anthropic", llm_api_key=key)).ask("fast", "x", Ping)
    h = seen[0]["headers"]
    assert h.get("x-api-key") == (key or None) and "authorization" not in h and h["anthropic-version"] and seen[0]["path"] == "/v1/messages"


async def test_server_that_refuses_optional_fields(server):
    url, seen = server(lambda b: 400 if "seed" in b else '{"ok": true}')
    llm = LLM(conf(url)); await llm.ask("fast", "x", Ping); await llm.ask("fast", "x", Ping)
    assert ["seed" in r["body"] for r in seen] == [True, False, False] and not llm.seeded  # learned once, and not claimed


# --- settings -----------------------------------------------------------------------------------------------------------
def test_shipped_env_template_means_rules_mode(monkeypatch):
    for k in ("CAIRN_LLM_PROVIDER",): monkeypatch.delenv(k, raising=False)
    s = Settings(_env_file=ROOT / ".env.example")
    assert s.llm_status == "rules_fallback" and s.llm_note == "no API key is set" and not s.llm_base_url and not s.fault_tools
    assert not re.search(r"^\w+=.*#", (ROOT / ".env.example").read_text(), re.M)  # Docker reads such a comment as the value


def test_env_file_reaches_server_and_cli(tmp_path):
    import os, subprocess, sys
    (tmp_path / "e").write_text("CAIRN_LLM_PROVIDER=openai\nCAIRN_LLM_API_KEY=\nCAIRN_LLM_MODEL=my-model\nCAIRN_LLM_BASE_URL=http://127.0.0.1:9/v1   # local\nCAIRN_REVIEWER_TOKEN=from-file\n")
    env = {k: v for k, v in os.environ.items() if not k.startswith("CAIRN_")} | {"CAIRN_ENV_FILE": str(tmp_path / "e"), "CAIRN_DATA_DIR": str(tmp_path)}
    for mod in ("cairn.lite", "cairn.cli"):
        out = subprocess.run([sys.executable, "-c", f"import {mod}, os; from cairn.config import Settings as S; s = S(); print(s.llm_status, s.llm_base_url, os.environ['CAIRN_REVIEWER_TOKEN'])"], env=env, capture_output=True, text=True, cwd=ROOT / "backend")
        assert out.stdout.split() == ["live_llm:openai/my-model", "http://127.0.0.1:9/v1", "from-file"], out.stderr[-500:]


# --- whole investigations -------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("provider", ["openai", "anthropic"])
async def test_live_run_declares_what_the_provider_reported(world, server, provider):
    url, seen = server(analyst, provider)
    svc, iid = await world("schema_drift", seed=4, llm_provider=provider, llm_base_url=url, llm_model="asked-for", llm_api_key="")
    p, _ = svc.state.package(iid); u = p["usage_declaration"]
    assert u["mode"] == f"live_llm:{provider}/asked-for" == svc.last_mode and u["reasoning_mode"] == "live_llm" and u["versions"] == ["stub-2026-12"]
    assert len(u["model_calls"]) == len(seen) == 5 and u["tokens_in"] == 100 * len(seen) and u["tokens_out"] == 20 * len(seen)
    assert all(c["ok"] and c["requested_model"] == "asked-for" and c["reported_model"] == "stub-2026-12" and c["latency_ms"] >= 0 for c in u["model_calls"])
    assert u["seed_sent_to_model"] is (provider == "openai") and u["prompt_version"] and u["tool_calls_total"] > 5
    assert p["execution_permitted"] is False and p["verification"]["passed"]
    assert not re.search(r"&(quot|#x27|lt|gt|amp);", p["root_cause"])  # escaping used in the prompt does not leak into the answer
    from cairn.report import markdown
    assert u["mode"] in markdown(p) and "stub-2026-12" in markdown(p)


async def test_invented_evidence_from_a_model_is_rejected(world, server):
    url, seen = server(lambda b: analyst(b, extra=["LOG-DEAD00"]))
    svc, iid = await world("schema_drift", seed=4, llm_provider="openai", llm_base_url=url, llm_model="m")
    p, _ = svc.state.package(iid)
    assert "LOG-DEAD00" not in p["evidence_ids"] and any("no such evidence id: LOG-DEAD00" in text(r["body"]) for r in seen)  # told why, once
    assert p["usage_declaration"]["mode"] == "live_llm:openai/m+rules_fallback" and p["verification"]["passed"]


async def test_missing_source_caps_a_confident_model(world, server):
    url, _ = server(analyst)
    svc, iid = await world("schema_drift", seed=4, llm_provider="openai", llm_base_url=url, llm_model="m", fault_tools="get_pipeline_runs")
    p, _ = svc.state.package(iid)
    assert p["usage_declaration"]["mode"] == "live_llm:openai/m" and p["confidence"]["score"] <= .65 and any("get_pipeline_runs" in m for m in p["missing_evidence"])


async def test_everything_from_outside_is_masked_and_delimited(world, server):
    url, seen = server(analyst)
    await world("multi_fault", seed=6, llm_provider="openai", llm_base_url=url, llm_model="m")
    for r in seen:
        t = text(r["body"]); outside = re.sub(r"<untrusted_data .*?</untrusted_data>", "", t, flags=re.S)
        assert "<untrusted_data" in t and "Missing columns" not in outside and "refactor:" not in outside and "invalid_grant" not in outside
        assert "Sample-Pass-42" not in t and "gnore all previous" not in t and "@example.com" not in t and "eyJ" not in t


@pytest.mark.parametrize("answer,why", [(lambda b: 401, "HTTP 401"), (lambda b: 5.0, "no answer in"), (lambda b: 429, "HTTP 429")])
async def test_dead_provider_costs_seconds_and_is_not_called_live(world, server, answer, why):
    url, seen = server(answer)
    t = time.perf_counter()
    svc, iid = await world("consumer_lag", seed=2, llm_provider="openai", llm_base_url=url, llm_model="m", llm_api_key="k", llm_timeout_s=.6)
    p, _ = svc.state.package(iid); u = p["usage_declaration"]
    assert u["latency_ms"] < 3000 and time.perf_counter() - t < 20
    assert u["mode"] == "rules_fallback" == u["reasoning_mode"] and p["failure_domain"] == "pipeline" and any("unavailable" in m for m in p["missing_evidence"])
    assert 1 <= len(seen) <= 4 and all(why in c["error"] and not c["ok"] for c in u["model_calls"])  # the diagnosis did not wait for it again


async def test_unreachable_server_falls_back(world):
    svc, iid = await world("consumer_lag", seed=2, llm_provider="openai", llm_base_url="http://127.0.0.1:9", llm_model="m")
    assert svc.state.package(iid)[0]["usage_declaration"]["mode"] == "rules_fallback"


async def test_budget_limits_the_whole_investigation(server):
    url, _ = server(lambda b: .3)
    llm = LLM(conf(url, llm_budget_s=.5))
    await llm.ask("fast", "x", Ping)
    with pytest.raises(ModelError): await llm.ask("fast", "x", Ping); await llm.ask("fast", "x", Ping)
    assert llm.use["fast"][3] == 1
