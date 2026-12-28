"""When does Cairn answer, when does it abstain, and how often is it right at each confidence level?

    python benchmarks/calibration.py [--seeds 4]     writes docs/calibration_receipt.md and .json

SYNTHETIC. The faults are ours and use textbook error text. This shows that confidence falls when evidence is removed and
that Cairn says INCONCLUSIVE instead of guessing. It does not show how often Cairn is right on real incidents.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import tempfile
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path += [str(ROOT / "backend"), str(ROOT / "data_sim")]
os.environ |= {"CAIRN_DATA_DIR": tempfile.mkdtemp(), "CAIRN_LLM_PROVIDER": "offline", "CAIRN_LIVE_HOST": "0"}

from cairn.config import Settings  # noqa: E402
from cairn.service import Service  # noqa: E402
from cairn.state import State  # noqa: E402
from cairn_sim.engine import Engine  # noqa: E402
from cairn_sim.scenarios import REGISTRY  # noqa: E402
from cairn_sim.sinks import ChdbStore, DirectSink  # noqa: E402

FAULTS = [k for k in REGISTRY if k != "false_alarm"]
CUTS = {"All sources": "", "No commits or schemas": "get_recent_commits,get_schema_diff", "No logs": "query_error_clusters,get_log_samples",
        "No logs, runs or data checks": "query_error_clusters,get_log_samples,get_pipeline_runs,get_data_quality"}
BINS = ((.8, 1.01, "80 to 100%"), (.65, .8, "65 to 79%"), (.5, .65, "50 to 64%"), (0, .5, "below 50%"))


async def main(seeds: int, first: int):
    store = ChdbStore(); eng = Engine(store, DirectSink(store), rows=8000); rows = []

    async def look(cut="", service=None):
        svc = Service(Settings(fault_tools=cut), state=State())
        if service:
            iid = svc.open_incident([{"service": service, "metric": "Alert", "onset": (datetime.now(timezone.utc) - timedelta(minutes=8)).isoformat(), "baseline": 0.0, "observed": 0.0, "score": 10.0, "minutes": 0, "source": "alertmanager"}], "alertmanager")
            svc.investigate(iid)
        else: iid = (await svc.scan(True))[0]
        await svc.running[iid]
        return svc.state.package(iid)[0]

    def note(group, name, p, right):
        rows.append({"group": group, "case": name, "status": p["status"], "confidence": p["confidence"]["score"], "coverage": p["evidence_coverage"]["score"], "right": right, "steps": len(p["remediation_plan"]),
                     "named": f"{p['failure_domain']} on {p['root_service']}"})

    for k in FAULTS:
        for s in range(first, first + seeds):
            await eng.reset(); await eng.inject(k, s); want = eng.faults[0].facts()
            for g, cut in CUTS.items():
                p = await look(cut)
                note(g, f"{k}/{s}", p, (p["root_service"], p["failure_domain"]) in {(want["service"], want["domain"])} | ({(want["also"]["service"], want["also"]["domain"])} if "also" in want else set()))
    for s in range(first, first + seeds):  # an alert that nothing in the data can explain, with a real fault active elsewhere
        for k in FAULTS[:5]:
            await eng.reset(); await eng.inject(k, s)
            p = await look(service="billing-gateway"); note("Alert on a service nobody connected", f"{k}/{s}", p, p["status"] == "INCONCLUSIVE")

    out, answered = {"synthetic": True, "mode": "rules_fallback", "cases": len(rows), "seeds": [first, first + seeds - 1], "groups": [], "bins": []}, [r for r in rows if r["status"] == "DIAGNOSED"]
    for g in dict.fromkeys(r["group"] for r in rows):
        rs = [r for r in rows if r["group"] == g]; a = [r for r in rs if r["status"] == "DIAGNOSED"]
        out["groups"].append({"evidence": g, "cases": len(rs), "answered": len(a), "answered_right": sum(r["right"] for r in a) if not g.startswith("Alert") else 0, "inconclusive": len(rs) - len(a),
                              "mean_confidence": round(sum(r["confidence"] for r in rs) / len(rs), 2), "mean_coverage": round(sum(r["coverage"] for r in rs) / len(rs), 2), "plans_without_a_diagnosis": sum(r["steps"] > 0 for r in rs if r["status"] != "DIAGNOSED")})
    known = [r for r in rows if not r["group"].startswith("Alert")]
    for lo, hi, name in BINS:
        rs = [r for r in known if lo <= r["confidence"] < hi]
        if rs: out["bins"].append({"stated_confidence": name, "cases": len(rs), "mean_confidence": round(sum(r["confidence"] for r in rs) / len(rs), 2), "named_the_right_cause": sum(r["right"] for r in rs), "status": dict(Counter(r["status"] for r in rs))})
    wrong = [r for r in answered if not r["right"]]
    out["wrong_answers"] = wrong
    (ROOT / "docs" / "calibration_receipt.json").write_text(json.dumps(out | {"rows": rows}, indent=1))
    L = ["# Calibration receipt (synthetic)", "", f"{len(rows)} investigations of faults we wrote ourselves, in rules mode, on {datetime.now(timezone.utc):%d %B %Y}. **This is not accuracy on real incidents.** Run it again with `python benchmarks/calibration.py`.", "",
         "## Taking evidence away", "", "| Evidence Cairn could read | Cases | Coverage | Mean confidence | Answered | Of those, right | INCONCLUSIVE |", "|---|---|---|---|---|---|---|"]
    L += [f"| {g['evidence']} | {g['cases']} | {g['mean_coverage']:.0%} | {g['mean_confidence']:.0%} | {g['answered']} | {g['answered_right'] if g['answered'] else '-'} | {g['inconclusive']} |" for g in out["groups"]]
    L += ["", "## Stated confidence against the truth", "", "Known faults only. An INCONCLUSIVE package still shows its best guess, so it can name the right cause without claiming it.", "", "| Stated confidence | Cases | Named the right cause | Status given |", "|---|---|---|---|"]
    L += [f"| {b['stated_confidence']} | {b['cases']} | {b['named_the_right_cause']} ({b['named_the_right_cause'] / b['cases']:.0%}) | {', '.join(f'{v} {k}' for k, v in b['status'].items())} |" for b in out["bins"]]
    L += ["", "## Wrong answers", ""] + ([f"- {r['case']}, {r['group'].lower()}: said {r['named']} at {r['confidence']:.0%}" for r in wrong] or ["None in this set."])
    L += ["", "## What the first runs found", "", "- With every text source down, the investigation crashed. It now returns INCONCLUSIVE. Test: `test_15`.",
          "- Without schemas and commits, 4 of 4 schema faults (seeds 900 to 903) were blamed on the service that showed the error, at 65%. Cairn now abstains there. Test: `test_16`. The table above uses other seeds."]
    (ROOT / "docs" / "calibration_receipt.md").write_text("\n".join(L) + "\n"); print("\n".join(L))


if __name__ == "__main__":
    a = argparse.ArgumentParser(); a.add_argument("--seeds", type=int, default=4); a.add_argument("--first", type=int, default=950)
    a = a.parse_args(); asyncio.run(main(a.seeds, a.first))
