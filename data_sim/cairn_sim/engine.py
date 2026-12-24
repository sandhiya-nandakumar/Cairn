"""Seeds the healthy history, keeps traffic flowing, and layers injected faults on top."""
from __future__ import annotations

import asyncio
import logging
import random
import secrets
from datetime import datetime, timedelta

from . import scenarios as sc
from . import world as w
from .live import LiveSources
from .sinks import ROLLUPS, TABLES, DirectSink, ddl

log = logging.getLogger("cairn.sim")
FAST_FORWARD_MIN = 12  # an injected fault is written as if it began this many minutes ago


class Engine:
    def __init__(self, store, sink, rows: int = 100_000, hours: int = 6):
        self.store, self.sink, self.rows, self.hours = store, sink, rows, hours
        self.faults: list[sc.Fault] = []
        self.done: dict[int, int] = {}
        self.rng = random.Random()
        self.lock = asyncio.Lock()
        self.audit: list[dict] = []
        self.live = LiveSources.from_env()

    async def seed(self):
        def bulk():
            for s in ddl(): self.store.command(s)
            for t in TABLES + ROLLUPS: self.store.command(f"TRUNCATE TABLE cairn.{t}")
            for s in w.baseline_sql(self.rows, self.hours, datetime.now(w.UTC)): self.store.command(s)
        await asyncio.to_thread(bulk)
        # history is a backfill, so it skips the stream
        await DirectSink(self.store).write(w.baseline_rows(self.hours, datetime.now(w.UTC), random.Random(7)))

    async def reset(self):
        async with self.lock:
            self.faults, self.done = [], {}
            await self.seed()
            if self.live and (kept := self.live.replay()): await DirectSink(self.store).write(kept)  # real rows survive a reset

    async def inject(self, key: str, seed: int | None = None, now: datetime | None = None, fault: type[sc.Fault] | None = None) -> dict:
        seed = secrets.randbelow(10_000) if seed is None else seed
        now = now or datetime.now(w.UTC)
        async with self.lock:
            t0 = (now - timedelta(minutes=FAST_FORWARD_MIN)).replace(second=0, microsecond=0)
            f = (fault or sc.REGISTRY[key])(seed, t0)
            batch = sc.merge(f.start(), *[f.minute(k, t0 + timedelta(minutes=k)) for k in range(FAST_FORWARD_MIN + 1)])
            batch = sc.with_hostile_text(batch, f, t0 + timedelta(minutes=3))
            # the current minute is still running, so drop anything dated in the future
            batch = {t: [r for r in rows if r.get("ts", now) <= now] for t, rows in batch.items()}
            await self.sink.write(batch)
            if hasattr(self.sink, "settle"): await self.sink.settle(batch, self.store)
            self.faults.append(f)
            self.done[id(f)] = FAST_FORWARD_MIN + 1
        entry = {"scenario": key, "seed": seed, "started_at": t0.isoformat(), "rows": sum(map(len, batch.values()))}
        self.audit.append(entry)
        return entry

    async def tick(self):
        real = await self.live.collect(datetime.now(w.UTC)) if self.live else {}  # outside the lock: slow sources never delay a fault
        async with self.lock:
            now = datetime.now(w.UTC)
            muted = set().union(*[f.muted() for f in self.faults]) if self.faults else set()
            batch = w.live_tick(now, self.rng, muted)
            for f in self.faults:
                k = int((now - f.t0).total_seconds() // 60)
                while self.done[id(f)] < k:  # emit each completed minute once
                    j = self.done[id(f)]
                    batch = sc.merge(batch, f.minute(j, f.t0 + timedelta(minutes=j)))
                    self.done[id(f)] = j + 1
            await self.sink.write(sc.merge(batch, real))

    async def run(self, every: float = 5.0):
        while True:
            try: await self.tick()
            except asyncio.CancelledError: raise
            except Exception: log.exception("tick failed; retrying")
            await asyncio.sleep(every)
