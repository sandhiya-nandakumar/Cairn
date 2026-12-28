"""Human-readable export: one page a reviewer can decide from, then the detail."""
from __future__ import annotations


def markdown(p: dict) -> str:
    c, u, a, plan = p["confidence"], p["usage_declaration"], p["approval"], p["remediation_plan"]
    cov, fal, order = p["evidence_coverage"], p["falsification"], p["causal_order"]
    cell = lambda s: str(s).replace("|", "\\|").replace("\n", " ")
    num = lambda v: "no data" if v is None else f"{v:g}"
    lst = lambda v: "; ".join(v) if v else "none noted"
    faults = list(dict.fromkeys((s["fault"], s["fault_service"]) for s in plan))
    checks = {k["id"]: k for s in plan for k in s["validation"]["checks"]}
    L = [f"# {p['incident_id']}: {p['title']}", "",
         f"**Severity** {p['severity']}  |  **Status** {p['status']}  |  **Domain** {p['failure_domain']}  |  **Confidence** {c['score']:.0%} ({c['level']})  |  **Evidence coverage** {len(cov['sources_succeeded'])} of {len(cov['sources_queried'])} sources  |  **Approval** {a['state']}  |  **SOURCE: {p['data_origin']['label']}**", "",
         "> Cairn is an advisor. Nothing in this report has been or will be executed by Cairn (`execution_permitted: false`, `approval_required: true`).", "", "## For the reviewer", ""]
    worst = max((s["risks"]["level"] for s in plan), key=["low", "medium", "high"].index, default="")
    L += [f"- **Cause:** {p['root_cause']}"] + ([f"- **Also broken:** {f['root_service']} ({f['failure_domain']})" for f in p["concurrent_faults"]])
    if plan:
        missed = list(dict.fromkeys(m for s in plan for m in s["impact"]["service_objectives"]))
        L += [f"- **Cost right now:** {'; '.join(missed)}" if missed else "- **Cost right now:** no service objective is being missed",
              f"- **Proposed:** {len(plan)} steps for {len(faults)} fault{'s' * (len(faults) > 1)}; highest risk {worst}",
              f"- **Plan:** {p['plan_version']}, SHA-256 `{p['plan_sha256']}`"]
    else: L += ["- **Proposed:** nothing. " + ("There is no fault to fix." if p["status"] == "FALSE_ALARM" else "The evidence does not support a plan; see what is missing.")]
    L += ["", "# Level 1: detection and diagnosis", "", "## Root cause", "", p["root_cause"], ""]
    if p["causal_chain"]:
        L += ["## Causal chain", ""] + [f"{s['order']}. **{s['service']}** {s['ts'][11:19] if s['ts'] else ''} {s['event']} ({', '.join(s['evidence_ids'])})" for s in p["causal_chain"]] + [""]
    if p["concurrent_faults"]:
        L += ["## Other faults active at the same time", ""] + [f"- **{f['root_service']}** ({f['failure_domain']}): {f['root_cause']} ({', '.join(f['evidence_ids'])})" for f in p["concurrent_faults"]] + [""]
    L += ["## Trying to prove it wrong", "", f"**{fal['verdict'].replace('_', ' ').capitalize()}.** These checks are plain code. Any one of them could have sunk the diagnosis.", ""]
    L += [f"- **{k['id']} {k['result']}:** {k['question']} {k['observed']}. It would be disproved by: {k['would_disprove'].lower()}." + (f" ({', '.join(k['evidence_ids'])})" if k["evidence_ids"] else "") for k in fal["checks"]] or ["- There is no diagnosis to test."]
    L += ["", f"**Order in time ({order['verdict'].replace('_', ' ')}):** {order['note']}.", ""]
    if fal["competing"]: L += ["**Why the other explanations lost**", ""] + [f"- {k['hypothesis']}: {k['why']}." + (f" ({', '.join(k['evidence_ids'])})" if k["evidence_ids"] else "") for k in fal["competing"]] + [""]
    if fal["would_change_the_diagnosis"]: L += ["**What would change this diagnosis**", ""] + [f"- {x}" for x in fal["would_change_the_diagnosis"]] + [""]
    L += ["## Evidence coverage", "", f"{len(cov['sources_succeeded'])} of {len(cov['sources_queried'])} sources answered with data ({cov['level']}). This is separate from confidence: it says how much Cairn could see, not how well it fits.", ""]
    for t, k in (("Answered", "sources_succeeded"), ("Did not answer", "sources_failed"), ("Answered, but empty for 24 hours", "sources_silent"), ("Went quiet", "feeds_stopped")):
        if cov[k]: L += [f"- {t}: {', '.join(cov[k])}"]
    L += [""]
    L += ["## What is missing", ""] + ([f"- {m}" for m in p["missing_evidence"]] or ["- Nothing noted"]) + [""]
    L += ["## Confidence", ""] + [f"- {k.replace('_', ' ')}: {v:.2f}" for k, v in c["factors"].items()] + [f"- Capped: {x}" for x in c["caps"]] + [f"- Contradiction: {x}" for x in p["verification"]["contradictions"]] + [""]
    if p["timeline"]:
        L += ["## Timeline (UTC)", "", "| Time | Service | Event | Evidence |", "|---|---|---|---|"] + [f"| {t['ts'][11:19]} | {t['service']} | {cell(t['event'])} | {t['evidence_id']} |" for t in p["timeline"]] + [""]
    L += ["# Level 2: recommendation and approval", ""]
    if not plan: L += ["No steps are proposed.", ""]
    for kind, svc in faults:
        L += [f"## {'Main fault' if kind == 'primary' else 'Second fault'}: {svc}", ""]
        for s in (s for s in plan if (s["fault"], s["fault_service"]) == (kind, svc)):
            r, i, v, b = s["risks"], s["impact"], s["validation"], s["rollback"]
            L += [f"### {s['order']}. {s['action']}", "", f"- **Target:** {s['target']}", f"- **Tags:** blast radius {s['tags']['blast_radius']}, SLA {s['tags']['sla'].replace('_', ' ')}",
                  f"- **Risks ({r['level']}):** {r['summary']}. Side effects: {lst(r['side_effects'])}. Could disturb: {', '.join(r['blast_radius'])}",
                  f"- **Impact:** {i['summary']}. Latency: {i['latency']}. Freshness: {i['freshness']}. Downstream: {', '.join(i['downstream_consumers']) or 'none'}",
                  f"- **Validation:** Before applying: {', '.join(k['id'] for k in v['preflight']) or 'no query'}. After applying: {v['summary']}. Try first: {v['canary']}." + (f" Queries: {', '.join(k['id'] for k in v['checks'])}." if v["checks"] else "") + (f" By hand: {lst(v['manual_checks'])}." if v["manual_checks"] else ""),
                  f"- **Rollback ({b['category'].replace('_', ' ')}):** {b['summary']}. When: {b['when']}. Before starting: {lst(b['preconditions'])}. Steps: {lst(b['steps'])}", f"- **Source:** {s['source_id']}", ""]
    ahead = {k["id"]: k for s in plan for k in s["validation"]["preflight"]}
    if ahead:
        L += ["## Checks to run before applying", "", "All must be met. If one is not, the plan is out of date.", "", "| Check | What it proves | At diagnosis |", "|---|---|---|"]
        L += [f"| {k['id']} | {cell(k['name'])} | {'met' if k['passed_at_diagnosis'] else 'not met'} |" for k in ahead.values()] + ["", "```sql"] + [f"-- {k['id']}\n{k['sql']};" for k in ahead.values()] + ["```", ""]
    if checks:
        L += ["## Checks to run after the fix", "", "Read-only queries. The reading at diagnosis shows what each one said while the fault was active.", "", "| Check | What it proves | Target | At diagnosis |", "|---|---|---|---|"]
        L += [f"| {k['id']} | {cell(k['name'])} | {k['op']} {k['target']:g} {k['unit']} | {num(k['observed_at_diagnosis'])}, {'met' if k['passed_at_diagnosis'] else 'not met'} |" for k in checks.values()]
        L += ["", "```sql"] + [f"-- {k['id']}\n{k['sql']};" for k in checks.values()] + ["```", ""]
    L += ["## Decision", "", f"{a['state']}" + (f" by {a['reviewer']} at {a['decided_at']} on plan {a['plan_version']} (`{(a['plan_sha256'] or '')[:12]}`). {a['note'] or ''}" if a["reviewer"] else ". Waiting for a human reviewer.") + (f" {a['ended_reason']}." if a["ended_reason"] else ""), "",
          *([f"Plan lock: SHA-256 `{p['plan_sha256']}`, valid until {p['plan_lock']['expires_at'][:16].replace('T', ' ')} UTC" + (f"; the approval itself ends at {a['expires_at'][:16].replace('T', ' ')} UTC" if a["expires_at"] else "") + f". Any new commit on {', '.join(p['plan_lock']['superseded_by_commits_on'])} ends it early.", ""] if plan else []),
          "# Usage declaration", "", f"- Cairn {u['cairn_version']}, mode `{u['mode']}`, prompts {u['prompt_version']}, seed {u['seed']} ({'sent to the model' if u['seed_sent_to_model'] else 'not sent to a model'}), config {u['config_sha256']}"]
    L += [f"- Model ({m['role']}): {m['provider']} / {m['model']}, {m['calls']} calls, {m['input_tokens']} in, {m['output_tokens']} out, {m['latency_ms']} ms" + (f", provider reported {', '.join(m['reported_versions'])}" if m['reported_versions'] else "") for m in u["models"]]
    L += [f"  - Call {i}, {m['role']}: asked for {m['requested_model']}, got {m['reported_model'] or 'no version'}, {m['input_tokens']} in, {m['output_tokens']} out, {m['latency_ms']} ms" + ("" if m["ok"] else f", failed: {m['error']}") for i, m in enumerate(u["model_calls"], 1)]
    L += [f"- Tool calls: {u['tool_calls_total']} ({', '.join(f'{k} {v}' for k, v in sorted(u['tool_calls'].items()))}), {u['tool_timeouts']} without an answer",
          f"- Services used: {', '.join(u['external_services'])}", f"- Versions: {', '.join(u['versions'])}; tokens in {u['tokens_in']}, out {u['tokens_out']}", f"- Latency: {u['latency_ms']} ms", ""]
    return "\n".join(L)
