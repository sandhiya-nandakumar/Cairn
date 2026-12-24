import asyncio
import os
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "data_sim"))
os.environ["CAIRN_DATA_DIR"] = tempfile.mkdtemp()
os.environ["CAIRN_DETECT_EVERY_S"] = "3600"
# Your own .env and keys must not change a test, or be billed by one.
os.environ |= {"CAIRN_ENV_FILE": "", "CAIRN_LLM_PROVIDER": "offline"}
for k in ("CAIRN_LLM_API_KEY", "CAIRN_LLM_BASE_URL", "CAIRN_LLM_MODEL", "ANTHROPIC_API_KEY", "OPENAI_API_KEY"): os.environ.pop(k, None)

from cairn.config import Settings  # noqa: E402
from cairn.service import Service  # noqa: E402
from cairn.state import State  # noqa: E402


@pytest.fixture
def world():
    """world(scenario, seed, **settings) -> (service, incident id) after a finished investigation."""
    from cairn_sim.engine import Engine
    from cairn_sim.sinks import ChdbStore, DirectSink

    async def go(key, seed=1, llm=None, state=None, **cfg):
        store = ChdbStore()
        eng = Engine(store, DirectSink(store), rows=8000)
        await eng.reset(); await eng.inject(key, seed)
        svc = Service(Settings(**cfg), state=state or State())
        if llm:
            import cairn.workflow as wf
            old = wf.LLM; wf.LLM = lambda s: llm
        try:
            iid = (await svc.scan(force=True))[0]
            await svc.running[iid]
        finally:
            if llm: wf.LLM = old
        svc.engine = eng
        return svc, iid
    return go
