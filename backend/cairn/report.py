"""Human-readable exports."""
from __future__ import annotations


def markdown(p: dict) -> str:
    c, u, a = p["confidence"], p["usage_declaration"], p["approval"]
    cell = lambda s: str(s).replace("|", "\\|").replace("\n", " ")
    L = [f"# {p['incident_id']}: {p['title']}", "",
         f"**Severity** {p['severity']}  |  **Status** {p['status']}  |  **Domain** {p['failure_domain']}  |  **Confidence** {c['score']:.0%} ({c['level']})  |  **Approval** {a['state']}  |  **Source** {p['data_origin']['label']}", "",
         "> Cairn is an advisor. Nothing in this report has been or will be executed by Cairn (`execution_permitted: false`).", "", "## Root cause", "", p["root_cause"], ""]
    if p["causal_chain"]:
        L += ["## Causal chain", ""] + [f"{s['order']}. **{s['service']}** {s['ts'][11:19] if s['ts'] else ''} {s['event']} ({', '.join(s['evidence_ids'])})" for s in p["causal_chain"]] + [""]
    if p["concurrent_faults"]:
        L += ["## Other faults active at the same time", ""] + [f"- **{f['root_service']}** ({f['failure_domain']}): {f['root_cause']} ({', '.join(f['evidence_ids'])})" for f in p["concurrent_faults"]] + [""]
    if p["remediation"]:
        L += ["## Proposed steps", ""]
        for s in p["remediation"]:
            L += [f"### {s['order']}. {s['action']}", "", f"- **Risks:** {s['risks']}", f"- **Impact:** {s['impact']}", f"- **Validation:** {s['validation']}", f"- **Rollback:** {s['rollback']}", f"- **Source:** {s['source_id']}", ""]
    L += ["## What is missing", ""] + ([f"- {m}" for m in p["missing_evidence"]] or ["- Nothing noted"]) + [""]
    L += ["## Confidence", ""] + [f"- {k.replace('_', ' ')}: {v:.2f}" for k, v in c["factors"].items()] + [f"- Capped: {x}" for x in c["caps"]] + [f"- Contradiction: {x}" for x in p["verification"]["contradictions"]] + [""]
    if p["timeline"]:
        L += ["## Timeline (UTC)", "", "| Time | Service | Event | Evidence |", "|---|---|---|---|"] + [f"| {t['ts'][11:19]} | {t['service']} | {cell(t['event'])} | {t['evidence_id']} |" for t in p["timeline"]] + [""]
    L += ["## Decision", "", f"{a['state']}" + (f" by {a['reviewer']} at {a['decided_at']}. {a['note'] or ''}" if a["reviewer"] else ". Waiting for a human reviewer."), "",
          "## Usage declaration", "", f"- Cairn {u['cairn_version']}, mode `{u['mode']}`, prompts {u['prompt_version']}, seed {u['seed']} ({'sent to the model' if u['seed_sent_to_model'] else 'not sent to a model'}), config {u['config_sha256']}"]
    L += [f"- Model ({m['role']}): {m['provider']} / {m['model']}, {m['calls']} calls, {m['input_tokens']} in, {m['output_tokens']} out, {m['latency_ms']} ms" + (f", provider reported {', '.join(m['reported_versions'])}" if m['reported_versions'] else "") for m in u["models"]]
    L += [f"  - Call {i}, {m['role']}: asked for {m['requested_model']}, got {m['reported_model'] or 'no version'}, {m['input_tokens']} in, {m['output_tokens']} out, {m['latency_ms']} ms" + ("" if m["ok"] else f", failed: {m['error']}") for i, m in enumerate(u["model_calls"], 1)]
    L += [f"- Tool calls: {u['tool_calls_total']} ({', '.join(f'{k} {v}' for k, v in sorted(u['tool_calls'].items()))}), {u['tool_timeouts']} without an answer",
          f"- Services used: {', '.join(u['external_services'])}", f"- Versions: {', '.join(u['versions'])}; tokens in {u['tokens_in']}, out {u['tokens_out']}", f"- Latency: {u['latency_ms']} ms", ""]
    return "\n".join(L)
