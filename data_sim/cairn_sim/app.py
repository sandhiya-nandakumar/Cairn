"""Chaos switch. A separate service with its own credentials; the investigation agent cannot reach it."""
from __future__ import annotations

import asyncio
import hmac
import os
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Header, HTTPException
from pydantic import BaseModel

from .engine import Engine
from .scenarios import REGISTRY

engine: Engine | None = None


def build_engine() -> Engine:
    from . import sinks
    rows = int(os.getenv("CAIRN_SEED_ROWS", "100000"))
    if os.getenv("CAIRN_CLICKHOUSE_WRITER_DSN"):
        store = sinks.ClickHouseStore()
        brokers = os.getenv("CAIRN_BROKERS")
        return Engine(store, sinks.RedpandaSink(brokers) if brokers else sinks.DirectSink(store), rows)
    store = sinks.ChdbStore()
    return Engine(store, sinks.DirectSink(store), rows)


async def startup() -> asyncio.Task:
    global engine
    engine = build_engine()
    await engine.reset()
    return asyncio.create_task(engine.run())


@asynccontextmanager
async def lifespan(_: FastAPI):
    task = await startup()
    yield
    task.cancel()
    await engine.sink.close()


def admin(x_admin_token: str = Header(default="")):
    if os.getenv("CAIRN_DEMO_MODE", "1") != "1":
        raise HTTPException(403, "Chaos controls are off. Set CAIRN_DEMO_MODE=1 to enable them.")
    want = os.getenv("CAIRN_ADMIN_TOKEN", "")
    if want and not hmac.compare_digest(want, x_admin_token):
        raise HTTPException(401, "Admin token missing or wrong.")


class Inject(BaseModel):
    scenario: str
    seed: int | None = None
    clean: bool = True


app = FastAPI(title="Cairn chaos simulator", lifespan=lifespan)


@app.get("/scenarios")
def scenarios():
    return [{"key": k, "title": c.title, "held_out": c.held_out} for k, c in REGISTRY.items()]


@app.get("/status")
def status():
    ready = engine is not None
    return {"ready": ready, "seed_rows": engine.rows if ready else 0, "active": [f.key for f in engine.faults] if ready else [],
            "live_sources": engine.live.describe() if ready and engine.live else [], "history": engine.audit[-20:] if ready else []}


@app.post("/inject", dependencies=[Depends(admin)])
async def inject(body: Inject):
    if body.scenario not in REGISTRY: raise HTTPException(404, f"Unknown scenario '{body.scenario}'.")
    if body.clean: await engine.reset()
    return await engine.inject(body.scenario, body.seed)


@app.post("/unseen", dependencies=[Depends(admin)])
async def unseen(seed: int | None = None):
    """A composite incident that is not in the list of presets."""
    from .unseen import UnseenComposite
    await engine.reset()
    return {"rows": (await engine.inject("unseen", seed, fault=UnseenComposite))["rows"]}


@app.post("/reset", dependencies=[Depends(admin)])
async def reset():
    await engine.reset()
    return {"ok": True}
