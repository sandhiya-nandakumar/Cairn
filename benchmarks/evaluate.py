"""Accuracy on injected faults. Each case runs on a freshly seeded world with unseen names.

    python benchmarks/evaluate.py --seeds 5 [--rows 20000] [--held-out-only]

Read the numbers as "does the pipeline do what it was built to do on synthetic faults", not as production accuracy.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path += [str(ROOT / "backend"), str(ROOT / "data_sim")]
os.environ["CAIRN_DATA_DIR"] = tempfile.mkdtemp()
if "--live" not in sys.argv: os.environ["CAIRN_LLM_PROVIDER"] = "offline"  # hundreds of runs should not bill a key by surprise

from cairn.config import Settings  # noqa: E402
from cairn.service import Service  # noqa: E402
from cairn.state import State  # noqa: E402
from cairn_sim.engine import Engine  # noqa: E402
from cairn_sim.scenarios import REGISTRY  # noqa: E402
from cairn_sim.sinks import ChdbStore, DirectSink  # noqa: E402


async def case(engine, svc, key, seed):
    await engine.reset(); await engine.inject(key, seed)
    facts = engine.faults[0].facts()
    t = time.perf_counter()
    ids = await svc.scan(force=True)
    if not ids: return {"scenario": key, "seed": seed, "detected": False, "domain": False, "service": False, "verified": False, "confidence": 0, "ms": 0}
    await svc.running[ids[0]]
    ms = (time.perf_counter() - t) * 1000
    p, _ = svc.state.package(ids[0])
    r = {"scenario": key, "held_out": REGISTRY[key].held_out, "seed": seed, "detected": True, "got": [p["status"], p["failure_domain"], p["root_service"]], "want": facts,
         "confidence": p["confidence"]["score"], "verified": p["verification"]["passed"], "ms": round(ms), "root_cause": p["root_cause"],
         "steps": len(p["remediation_plan"]), "missing": p["missing_evidence"], "contradictions": p["verification"]["contradictions"]}
    if facts["domain"] is None: r["domain"] = r["service"] = p["status"] == "FALSE_ALARM"
    else: r["domain"], r["service"] = p["failure_domain"] == facts["domain"], p["root_service"] == facts["service"]
    if "also" in facts:
        got = {(p["root_service"], p["failure_domain"])} | {(f["root_service"], f["failure_domain"]) for f in p["concurrent_faults"]}
        both = {(facts["service"], facts["domain"]), (facts["also"]["service"], facts["also"]["domain"])}
        r["domain"] = r["service"] = both <= got
        r["got"] = sorted(got)
    return r


async def main(a):
    store = ChdbStore()
    engine = Engine(store, DirectSink(store), rows=a.rows)
    svc = Service(Settings(auto_investigate=True), state=State())
    keys = a.only.split(",") if a.only else [k for k, c in REGISTRY.items() if c.held_out or not a.held_out_only]
    if a.tuned_only: keys = [k for k in keys if not REGISTRY[k].held_out]
    out = []
    for k in keys:
        for s in range(a.offset, a.offset + a.seeds):
            r = await case(engine, svc, k, s); out.append(r)
            if a.verbose or not (r["domain"] and r["service"] and r["verified"]): print("  ", "ok  " if r["domain"] and r["service"] else "MISS", k, s, json.dumps({x: r.get(x) for x in ("got", "want", "confidence", "root_cause", "contradictions", "missing")}, ensure_ascii=False))
    print(f"\n{'scenario':20}{'set':10}{'cases':>6}{'detected':>10}{'domain':>8}{'root svc':>10}{'verified':>10}{'conf':>7}{'p95 ms':>8}")
    for k in keys:
        rs = [r for r in out if r["scenario"] == k]; m = lambda f: sum(bool(r[f]) for r in rs) / len(rs)
        print(f"{k:20}{'held-out' if REGISTRY[k].held_out else 'tuned':10}{len(rs):>6}{m('detected'):>10.0%}{m('domain'):>8.0%}{m('service'):>10.0%}{m('verified'):>10.0%}{sum(r['confidence'] for r in rs) / len(rs):>7.2f}{sorted(r['ms'] for r in rs)[int(.95 * (len(rs) - 1))]:>8}")
    if a.out: Path(a.out).write_text(json.dumps(out, indent=1, default=str))


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--seeds", type=int, default=3); p.add_argument("--offset", type=int, default=0); p.add_argument("--rows", type=int, default=20000)
    p.add_argument("--held-out-only", action="store_true"); p.add_argument("--tuned-only", action="store_true"); p.add_argument("--only", default=""); p.add_argument("--out", default="")
    p.add_argument("--live", action="store_true", help="use the model in .env; every case makes several paid calls")
    p.add_argument("-v", "--verbose", action="store_true")
    asyncio.run(main(p.parse_args()))
