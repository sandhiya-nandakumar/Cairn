import { api, connect, isRecording, setToken } from "./api.js";
import { graphScene } from "./graph3d.js";
import { heroScene } from "./scene.js";
import { $, $$, APPROVAL, DOMAINS, badge, clock, fmt, html, masked, pct, raw, secs, spark, toast } from "./ui.js";

const PAGES = [["overview", "Overview"], ["telemetry", "Telemetry"], ["lab", "Investigation"], ["graph", "Blast graph"], ["gate", "Approval"]];
const AGENTS = { LogAgent: "Error signatures", MetricsAgent: "Metrics and data checks", SchemaAgent: "Tables and contracts", ChangeAgent: "Commits and past incidents" };
const S = { page: "overview", filters: { severity: "", domain: "", approval: "" }, list: [], id: null, detail: null, over: {}, health: {}, edges: [], scenarios: [], telemetry: null, events: [], explore: false, paused: false, busy: "" };
let scene = null, stopStream = () => { }, queue = [], pump = null, inspecting = null, lastFocus = null;

// --- derived state -----------------------------------------------------------------------------------------------------
const pkg = () => S.detail?.package, ev = id => S.detail?.evidence?.[id];
const running = () => S.events.length > 0 && !S.events.some(e => e.type === "run.end");
const unsettled = p => p && p.status !== "FALSE_ALARM" && ["PENDING", "MORE_EVIDENCE_REQUESTED"].includes(p.approval.state);
function tones() {
  const p = pkg(), out = {}; if (!unsettled(p)) return out;
  p.blast_radius.forEach(s => out[s] = "warn"); p.causal_chain.forEach(c => out[c.service] = "bad"); p.concurrent_faults.forEach(f => out[f.root_service] = "warn"); return out;
}
const tone = () => running() ? "warn" : unsettled(pkg()) ? (["critical", "high"].includes(pkg().severity) ? "bad" : "warn") : "ok";
const sevDot = i => i.status === "FALSE_ALARM" || i.approval === "APPROVED" ? "ok" : ["critical", "high"].includes(i.severity) ? "bad" : "warn";

// --- data ----------------------------------------------------------------------------------------------------------------
async function loadAudit() { const id = S.id; S.audit = id ? await api.audit(id).catch(() => null) : null; if (S.page === "gate" && S.id === id && $("#audit")) $("#audit").innerHTML = auditLog(); }
async function refresh() { if (!isRecording()) api.health().then(h => { S.health = h; foot(); }).catch(() => { }); [S.over, S.list] = await Promise.all([api.overview().catch(() => S.over), api.incidents(S.filters)]); }
async function open(id, play = false) {
  S.id = id; stopStream(); queue = []; clearTimeout(pump); pump = null; S.events = [];
  S.detail = id ? await api.incident(id) : null;
  if (play && isRecording()) S.detail = { ...S.detail, package: null };
  if (id) stopStream = api.stream(id, (e, live) => live ? enqueue(e) : apply(e), play);
}
// Offline investigations finish in well under a second, so live events are shown one at a time. Every time shown is the measured one.
function enqueue(e) { queue.push(e); if (!pump) step(); }
function step() {
  const e = queue.shift(); if (!e) { pump = null; return; }
  apply(e, true); pump = setTimeout(step, matchMedia("(prefers-reduced-motion: reduce)").matches ? 0 : { stage: 330, "agent.end": 190, verification: 420 }[e.type] ?? 85);
}
async function apply(e, live) {
  if (e.type === "run.start") S.events = [];
  S.events.push(e);
  if (!live) return;
  if (e.type === "run.end") { const id = S.id, d = await api.incident(id); if (S.id !== id) return; const shown = S.page === "gate" && pkg()?.revision === d.package?.revision; S.detail = d; await refresh(); if (!e.payload.ok) toast("The investigation failed. See the server log."); if (shown) chrome(); else render(); }  // never redraw a form someone may be typing in
  else if (S.page === "lab") drawLab(); 
}

// --- chrome --------------------------------------------------------------------------------------------------------------
function chrome() {
  $("#dock").innerHTML = html`${PAGES.map(([k, n], i) => html`<a href="#${k}" ${raw(k === S.page ? 'aria-current="page"' : "")} aria-label="${n}" title="${n} (key ${i + 1})">${n}</a>`)}`;
  const nav = $("#dock"), on = $("[aria-current]", nav); if (on) nav.scrollLeft = on.offsetLeft - nav.offsetLeft - 20;
  $("#picker").innerHTML = S.list.length ? html`<select aria-label="Incident" id="pick">${S.list.map(i => html`<option value="${i.id}" ${raw(i.id === S.id ? "selected" : "")}>${i.id}  ${i.title}</option>`)}</select>` : "";
  const sel = (k, label, opts) => html`<label><select data-filter="${k}" aria-label="${label}"><option value="">${label}</option>${Object.entries(opts).map(([v, t]) => html`<option value="${v}" ${raw(S.filters[k] === v ? "selected" : "")}>${t}</option>`)}</select></label>`;
  if ($("#pickers")) $("#pickers").innerHTML = html`${sel("severity", "Any severity", { critical: "Critical", high: "High", medium: "Medium", low: "Low" })}${sel("domain", "All domains", DOMAINS)}${sel("approval", "Any approval", { PENDING: "Pending", APPROVED: "Approved", REJECTED: "Rejected", MORE_EVIDENCE_REQUESTED: "More evidence" })}`;
  $("#filters").innerHTML = html`<div class="menu"><button class="btn small" id="exp" aria-expanded="false" ${raw(pkg() ? "" : "disabled")}>Export</button><div hidden><a href="#" data-dl="package">Approval package (JSON)</a><a href="#" data-dl="report">Report (Markdown)</a><a href="#" data-dl="trace">Reasoning trace (JSON)</a></div></div>`;
  $("#notice").innerHTML = S.lost ? html`The server stopped answering. <a href="?recorded${location.hash}">Continue with the recording</a>` : isRecording() ? "This is a recording of real Cairn runs on synthetic data. Injecting a fault plays its recorded run, and decisions stay in this tab. Start the server to work live." : "";
}
function render() {
  scene?.destroy(); scene = null; const el = $("#page");
  el.innerHTML = { overview, telemetry, lab, graph, gate }[S.page](); chrome();
  ({ overview: mountHero, telemetry: () => { }, lab: drawLab, graph: mountGraph, gate: () => { gateRules(); loadAudit(); } })[S.page]();
  foot();
}
function foot() {
  const h = S.health, live = h.llm_status?.startsWith("live_llm");
  $("#foot").innerHTML = html`<span class="tag ${live ? "live" : ""}">${h.llm_status || "rules_fallback"}</span><span class="dim">${live ? (h.llm_last_mode && h.llm_last_mode !== h.llm_status ? `Last investigation: ${h.llm_last_mode}` : "") : isRecording() ? "Recorded without a language model" : `Rules mode: ${h.llm_note}`}</span><span class="dim">Read-only. Cairn cannot change your systems.</span><a class="dim" href="${isRecording() ? "./" : "?recorded"}">${isRecording() ? "Go live" : "Play the recording"}</a>`;
}
const cut = (t, n) => t.length > n + 2 ? t.slice(0, n).replace(/\[[A-Z]*:?\w*$/, "") + "…" : t;
const src = l => html`<span class="tag ${l === "LIVE" ? "live" : ""}">SOURCE: ${l === "MIXED" ? "LIVE AND SIMULATED" : l}</span>`;
const RESULT = { survived: ["ok", "Held up"], falsified: ["bad", "Disproved"], inconclusive: ["warn", "Not settled"], not_tested: ["", "Not tested"] };
/** What Cairn could see, one block per source. Deliberately apart from the confidence ring. */
const meter = p => { const c = p.evidence_coverage, n = c.sources_queried.length; return html`<div class="cov ${c.level}"><p><span>Evidence coverage</span> <b>${c.sources_succeeded.length} of ${n} sources</b></p><div class="blocks" role="img" aria-label="${c.sources_succeeded.length} of ${n} sources answered with data">${c.sources_queried.map(s => html`<i class="${c.sources_failed.includes(s) ? "off" : c.sources_silent.includes(s) ? "mute" : ""}" title="${s}"></i>`)}</div>${[["Did not answer", c.sources_failed], ["Empty for 24 hours", c.sources_silent], ["Went quiet", c.feeds_stopped]].filter(x => x[1].length).map(([t, v]) => html`<p class="lost">${t}: ${v.join(", ")}</p>`)}</div>`; };
const outcome = f => { const n = f.checks.length, k = f.checks.filter(c => c.result === "survived").length; return f.verdict === "falsified" ? "A check disproved this diagnosis" : !n ? "Nothing to test: no cause was named" : `${k} of ${n} attempts to disprove it failed`; };
function proof(p) {
  const f = p.falsification, t = p.causal_order;
  return html`<section class="sec split" id="proof"><div><div class="head"><h2>${f.checks.length ? "Trying to prove it wrong" : "No cause to test"}</h2><span class="tag">plain code, no model</span></div>
      ${f.checks.length ? html`<ol class="tests">${f.checks.map(c => html`<li><span class="r ${RESULT[c.result][0]}">${RESULT[c.result][1]}</span><div><h3>${c.question}</h3><p>${masked(c.observed)}. ${c.evidence_ids.map(badge)}</p></div></li>`)}
        <li><span class="r ${{ cause_first: "ok", cause_after_symptom: "bad", within_clock_skew: "warn" }[t.verdict] || ""}">${{ cause_first: "In order", cause_after_symptom: "Out of order", within_clock_skew: "Too close" }[t.verdict] || "No change"}</span><div><h3>Did the change come before the first symptom?</h3><p>${t.note}.</p></div></li></ol>` : html`<p class="dim">Cairn names a cause only when the evidence supports one. ${p.status === "INCONCLUSIVE" ? "Here it does not, so it says so." : ""}</p>`}</div>
    <div>${meter(p)}${f.competing.length ? html`<h3 class="mt">Why the other explanations lost</h3><div class="rows">${f.competing.slice(0, 4).map(c => html`<div class="rival"><span>${masked(cut(c.hypothesis, 80))}</span><p class="dim">${masked(c.why)}. ${c.evidence_ids.slice(0, 1).map(badge)}</p></div>`)}</div>` : ""}
      ${f.would_change_the_diagnosis.length ? html`<details class="mt"><summary>What would change this diagnosis</summary><ul class="notes">${f.would_change_the_diagnosis.map(x => html`<li>${x}</li>`)}</ul></details>` : ""}</div></section>`;
}
const strip = p => html`<div class="strip">${meter(p)}<div><p><span>Falsification</span> <b class="${RESULT[p.falsification.verdict][0]}t">${RESULT[p.falsification.verdict][1]}</b></p><p class="dim">${outcome(p.falsification)}. <a href="#lab">See the checks</a></p></div></div>`;
const none = what => html`<section class="sec"><div class="empty"><h2>No incident is selected</h2><p>${what} appears here once Cairn has investigated something. Inject a fault from the overview to see it work.</p><a class="btn" href="#overview" style="text-decoration:none">Go to overview</a></div></section>`;

// --- 01 overview ---------------------------------------------------------------------------------------------------------
function headline() {
  const p = pkg();
  if (running()) return ["Tracing the cause.", "Four investigators are reading logs, metrics, schemas and changes."];
  if (!p) return ["All stones in place.", "Cairn watches the pipeline and traces every anomaly to a cause it can prove. It reads. It never acts."];
  if (p.status === "FALSE_ALARM") return ["False alarm.", p.root_cause];
  if (p.approval.state === "APPROVED") return ["Cause found, plan approved.", `${p.approval.reviewer} approved the plan for ${p.title}. Cairn hands it over and stops there.`];
  return [`${p.title}.`, p.root_cause.split(" First error:")[0]];
}
function overview() {
  const o = S.over, [a, b] = headline(), p = pkg();
  return html`<section class="hero ${S.explore ? "explore" : ""}"><canvas id="hero" role="img" aria-label="A moving field of points standing for the data stream. It rises where a service has failed."></canvas>
    <div class="copy"><h1 ${raw(a.length > 34 ? 'style="font-size:clamp(34px,4.3vw,66px)"' : "")}>${a}</h1><p>${b}</p>${p && p.status !== "FALSE_ALARM" ? html`<a class="btn solid" href="#${unsettled(p) ? "gate" : "lab"}" style="display:inline-block;text-decoration:none">${unsettled(p) ? "Review the plan" : "See the investigation"}</a>` : ""}</div>
    <div class="ctl"><button class="btn small" id="explore" aria-pressed="${S.explore}">${S.explore ? "Close" : "Explore"}</button><button class="btn small" id="pause" aria-pressed="${S.paused}">${S.paused ? "Play" : "Pause"}</button></div>
    <dl class="kpis"><div><dt>Awaiting review</dt><dd>${o.awaiting ?? "–"}</dd></div><div><dt>Median investigation</dt><dd>${secs(o.median_ms)}</dd></div><div><dt>Mean confidence</dt><dd>${pct(o.mean_confidence)}</dd></div></dl></section>
  <section class="sec split"><div><div class="head"><h2>Incidents</h2></div><div class="pick" id="pickers"></div>
      ${S.list.length ? html`<div class="rows">${(S.allInc ? S.list : S.list.slice(0, 6)).map(i => html`<button class="row inc" data-open="${i.id}" aria-current="${i.id === S.id}"><span class="dot ${sevDot(i)}"></span><span class="mono">${i.id}</span><span class="t">${i.title}</span><span class="st ${i.status === "FALSE_ALARM" || i.approval === "APPROVED" ? "ok" : i.approval === "REJECTED" ? "bad" : i.approval === "MORE_EVIDENCE_REQUESTED" || i.approval === "PENDING" ? "warn" : ""}">${i.status === "INVESTIGATING" ? "Investigating" : i.status === "FALSE_ALARM" ? "False alarm" : APPROVAL[i.approval]}</span></button>`)}</div>${!S.allInc && S.list.length > 6 ? html`<button class="btn quiet small" id="allinc" style="margin-top:22px">Show all ${S.list.length}</button>` : ""}` : html`<p class="dim">${Object.values(S.filters).some(Boolean) ? "No incident matches these filters." : "Nothing has gone wrong yet."}</p>`}</div>
    <div><div class="head"><h2>Break something</h2><span class="tag">demo only</span></div><p class="dim" style="margin-bottom:18px">Pick a fault. Cairn is never told which one.</p>
      <div class="rows">${S.scenarios.map(s => html`<div class="row chaos"><span>${s.title}</span><button class="btn small quiet" data-inject="${s.key}" ${raw(S.busy ? "disabled" : "")}>${S.busy === s.key ? "Injecting" : "Inject"}</button></div>`)}<div class="row chaos"><span>Put the pipeline back to healthy<br><span class="dim">Stands in for an engineer applying the fix</span></span><button class="btn small quiet" id="heal" ${raw(S.busy ? "disabled" : "")}>Restore</button></div></div></div></section>`;
}
function mountHero() {
  const names = [...new Set(S.edges.flatMap(e => [e[0], e[1]]))];
  scene = heroScene($("#hero"), () => { const t = tones(); return { tone: tone(), nodes: names.map(n => ({ name: n, tone: t[n] || "ok" })) }; });
  if (S.paused) scene.pause(true); else if (scene.paused) { S.paused = true; $("#pause").textContent = "Play"; } scene.explore(S.explore);
}

const grouped = ev => Object.values(ev.reduce((a, e) => { (a[e.incident_id + e.evidence_id] ||= { ...e, kinds: [] }).kinds.push(e.kind); return a; }, {}));

// --- 02 telemetry --------------------------------------------------------------------------------------------------------
function telemetry() {
  const t = S.telemetry; if (!t) return html`<section class="sec"><p class="dim">Loading the last hour.</p></section>`;
  const hot = {}; Object.values(S.detail?.evidence || {}).filter(e => e.kind === "METRIC" && e.data.persistent).forEach(e => hot[`${e.service}/${e.data.metric}`] = e);
  const o = t.origins || {}, keys = Object.keys(t.series).sort((a, b) => !!hot[b] - !!hot[a] || (o[b.split("/")[0]] === "LIVE") - (o[a.split("/")[0]] === "LIVE") || a.localeCompare(b)), sum = t.clusters.reduce((a, c) => a + +c.hits, 0);
  const cell = k => { const [s, m] = k.split("/"), pts = t.series[k], h = hot[k], from = h ? Math.max(0, pts.findIndex(p => new Date(p[0].replace(" ", "T") + "Z") >= new Date(h.ts))) : null;
      return html`<figure class="${h ? "hot" : ""}"><figcaption><span title="${m}">${m.replaceAll("_", " ")}</span><span class="mono">${fmt(pts.at(-1)?.[1])}</span></figcaption><span class="dim" style="font-size:12px">${s}${(t.origins || {})[s] === "LIVE" ? html` <span class="tag live">Live</span>` : ""}</span>${spark(pts, from)}${h ? badge(h.id) : ""}</figure>`; };
  const lead = keys.filter(k => hot[k] || o[k.split("/")[0]] === "LIVE").length, first = keys.slice(0, Math.max(lead, 8)), rest = keys.slice(first.length);
  return html`<section class="sec"><div class="head"><h2>The last hour</h2><span>${Object.values(t.origins || {}).includes("LIVE") ? src("LIVE") : ""} ${src("SIMULATED")} <span class="tag">${keys.length} metrics, ${Object.keys(hot).length} abnormal</span></span></div>
    <div class="mini">${first.map(cell)}</div>${rest.length ? html`<details class="more"><summary>Show ${rest.length} more metrics in their normal range</summary><div class="mini">${rest.map(cell)}</div></details>` : ""}</section>
  <section class="sec split"><div><div class="head"><h2>${fmt(t.raw_lines)} error lines, grouped into ${t.signatures}</h2></div>
      <div class="rows">${t.clusters.slice(0, 8).map(c => html`<div class="row cl"><span class="dot ${c.severity === "WARN" ? "warn" : "bad"}"></span><span class="mono">${fmt(+c.hits)}</span><span><code>${masked(c.template)}</code><span class="dim" style="font-size:12px">${c.service}</span></span></div>`)}</div></div>
    <div><div class="head"><h2>Masked before anyone reads it</h2><span class="tag">sanitizer</span></div><p style="margin-bottom:18px">${t.sanitizer.totals.map(x => html`<span class="badge">${x.kind.replaceAll("_", " ").toLowerCase()} ${x.n}</span>`)}</p>
      <div class="rows">${t.sanitizer.events.length ? grouped(t.sanitizer.events).slice(0, 6).map(e => html`<div class="row san"><time>${clock(e.ts)}</time><div>${e.kinds.includes("PROMPT_INJECTION") ? "Instruction blocked" : `Masked ${e.kinds.map(k => k.replaceAll("_", " ").toLowerCase()).join(", ")}`} <span class="dim">in ${e.tool}</span><code>${masked(e.excerpt)}</code></div></div>`) : html`<p class="row dim">Nothing has needed masking yet.</p>`}</div></div></section>`;
}

// --- 03 investigation lab ------------------------------------------------------------------------------------------------
function lab() {
  if (!S.id) return none("The investigation");
  return html`<section class="sec"><div class="head"><h2 id="labtitle"></h2><button class="btn small" id="again"></button></div><div class="agents" id="agents"></div></section>
  <section class="sec split"><div><div class="head"><h2>Reasoning trace</h2><span class="tag" id="tcount"></span></div><ol class="trace" id="trace" tabindex="0" aria-label="Reasoning trace"></ol></div><div id="core"></div></section><div id="proofs"></div>`;
}
function drawLab() {
  if (S.page !== "lab" || !S.id || !$("#agents")) return;
  const E = S.events, last = E.at(-1)?.payload.at_ms || 0, live = running(), of = (t, a) => E.find(e => e.type === t && e.payload.agent === a)?.payload;
  $("#labtitle").textContent = live ? `Investigating ${S.id}` : pkg()?.title || S.id; $("#again").textContent = live ? "Running" : isRecording() ? "Play again" : "Investigate again"; $("#again").disabled = live;
  $("#agents").innerHTML = html`${Object.entries(AGENTS).map(([a, what]) => {
    const s = of("agent.start", a), d = of("agent.end", a), calls = E.filter(e => e.type === "tool.end" && e.payload.agent === a), bad = calls.some(c => !c.payload.ok);
    return html`<article class="agent ${s || d ? "" : "idle"}"><div class="top2"><header><h3>${a}</h3><span class="dot ${bad ? "warn" : d ? "ok" : s ? "warn" : ""}"></span></header><span class="clock">${d ? secs(d.duration_ms) : s ? secs(last - s.at_ms) : "0.00s"}</span><span style="font-size:13px">${d ? `${calls.length} lookups, ${d.findings.length} findings` : what}</span></div>
      <ul>${(d?.findings || []).slice(0, 2).map(f => html`<li>${masked(cut(f.claim, 90))} ${f.evidence_ids.slice(0, 1).map(badge)}</li>`)}${d && !d.findings.length ? html`<li class="dim">${d.gaps[0]}</li>` : ""}</ul></article>`; })}`;
  const say = e => { const p = e.payload; switch (e.type) {
    case "stage": return ["stage", p.stage, p.text];
    case "tool.start": return null;
    case "tool.end": return [p.ok ? "" : "fail", p.agent.replace("Agent", "").toLowerCase(), `${p.tool} ${p.ok ? `returned ${p.evidence.length || "nothing"}${p.evidence[0] ? ": " + p.evidence[0].title : ""}` : p.note} (${p.ms} ms)`];
    case "hypotheses": return ["", "ideas", p.items.map(h => `${DOMAINS[h.domain]} ${pct(h.prior)}`).join(", ")];
    case "blast": return ["", "sweep", `${p.affected.length} services affected, ${p.independent_faults} independent fault${p.independent_faults === 1 ? "" : "s"}`];
    case "verification": return ["stage", "verify", `${p.verified} of ${p.cited} citations match raw output. Confidence ${pct(p.confidence.score)}`];
    case "falsification": return ["stage", "disprove", `${p.checks.filter(c => c.result === "survived").length} of ${p.checks.length} attempts to disprove it failed. ${p.order.note}`];
    case "package": return ["stage", "package", `Revision ${p.revision}, sha256 ${p.sha256.slice(0, 12)}, ${p.ms} ms in total`]; } return null; };
  const lines = E.map(e => [e, say(e)]).filter(x => x[1]);
  $("#tcount").textContent = `${lines.length} events`;
  $("#trace").innerHTML = html`${lines.map(([e, [c, who, text]]) => html`<li class="${c}"><span>${(e.payload.at_ms / 1000).toFixed(3)}s</span><span data-w="${who}">${who}</span><span>${masked(cut(text, 300))}</span></li>`)}`;
  if (live) $("#trace").scrollTop = 1e6;
  const v = pkg()?.verification || E.findLast(e => e.type === "verification")?.payload, p = pkg();
  $("#core").innerHTML = !v ? html`<div class="head"><h2>Evidence verifier</h2></div><p class="dim">${p ? "" : "Waiting for a diagnosis to check. The verifier is plain code: it compares every citation with what the tools really returned."}</p>` : core(v, p);
  $("#proofs").innerHTML = p && !live ? proof(p) : "";
}
function core(v, p) {
  const c = v.confidence, L = 2 * Math.PI * 62;
  return html`<div class="head"><h2>Evidence verifier</h2><span>${p ? src(p.data_origin.label) : ""} <span class="tag">${v.passed ? "passed" : "objections"}</span></span></div>
    <div class="core"><svg viewBox="0 0 148 148" role="img" aria-label="Confidence ${pct(c.score)}"><circle cx="74" cy="74" r="62" fill="none" stroke="#22252C" stroke-width="4"/><circle cx="74" cy="74" r="62" fill="none" stroke="${{ high: "#4CD6A5", medium: "#F5B84B", low: "#FF6B5E" }[c.level]}" stroke-width="4" stroke-linecap="${c.score ? "round" : "butt"}" stroke-dasharray="${c.score * L} ${L}" transform="rotate(-90 74 74)"/><text x="74" y="84" text-anchor="middle" class="big" fill="#F2F3F5">${pct(c.score)}</text></svg>
      <div>${Object.entries(c.factors).map(([k, x]) => html`<div class="bar ${k === "penalty" ? "neg" : ""}"><span>${k.replaceAll("_", " ")}</span><i><b style="width:${x * 100}%"></b></i><span class="mono">${x.toFixed(2)}</span></div>`)}</div></div>
    ${p ? html`<p style="font-size:17px;line-height:1.45;overflow-wrap:anywhere">${p.root_cause}</p><p style="margin:14px 0 18px">${p.evidence_ids.map(badge)}</p>${next()}` : ""}
    <ul class="notes"><li>${v.verified} of ${v.cited} citations match the raw tool output of this run</li>${c.caps.map(x => html`<li>Confidence is capped. ${x}</li>`)}${v.contradictions.map(x => html`<li>Contradiction. ${x}</li>`)}${(p?.missing_evidence || []).map(x => html`<li class="dim">Missing. ${x}</li>`)}</ul>`;
}

// --- 04 blast graph ------------------------------------------------------------------------------------------------------
function graph() {
  const p = pkg(), ch = p?.causal_chain || [], n = new Set(ch.map(c => c.service).filter(s => s !== p.root_service)).size;
  return html`<section class="graph"><canvas id="g3" role="img" aria-label="Dependency map. The same services are listed as buttons below."></canvas><div class="over"><h2>${ch.length ? `It started in ${p.root_service} and reached ${n} other service${n === 1 ? "" : "s"}.` : "Every service and what it feeds"}</h2><p class="dim" style="margin-top:12px">Drag to turn. Select a service to read its evidence.</p></div>
    <div class="ctl"><button class="btn small quiet" id="zin" aria-label="Zoom in">+</button><button class="btn small quiet" id="zout" aria-label="Zoom out">−</button><button class="btn small quiet" id="zre">Reset view</button></div></section>
  <section class="sec"><div class="split"><div><div class="head"><h2>Causal chain</h2>${p ? src(p.data_origin.label) : ""}</div>${p ? strip(p) : ""}${ch.length ? html`<ol class="chain">${ch.map(c => html`<li><time>${clock(c.ts)}</time><strong style="font-weight:500">${c.service}</strong><div>${masked(c.event)}<div style="margin-top:7px">${c.evidence_ids.map(badge)}</div></div></li>`)}</ol>` : html`<p class="dim">No chain to show. ${p ? "Nothing was found to be broken." : "Select an investigated incident."}</p>`}</div>
    <div>${p?.concurrent_faults.length ? html`<div class="head"><h2>Also broken</h2><span class="tag">separate cause</span></div>${p.concurrent_faults.map(f => html`<div style="border-top:1px solid var(--line);padding:18px 0"><h3>${f.root_service}, ${DOMAINS[f.failure_domain].toLowerCase()}</h3><p style="margin:8px 0;overflow-wrap:anywhere">${masked(f.root_cause)}</p>${f.evidence_ids.map(badge)}</div>`)}` : ""}
      ${next()}<div class="head" style="margin-top:34px"><h2>Services</h2></div><div>${[...new Set(S.edges.flatMap(e => [e[0], e[1]]))].map(n => html`<button class="badge" data-node="${n}" style="padding:7px 13px;margin:3px">${n}</button>`)}</div></div></div></section>`;
}
/** Links on the shortest path from the root to each service in the chain. */
function hotEdges(p) {
  const from = { [p.root_service]: null }, todo = [p.root_service], out = new Set();
  while (todo.length) { const n = todo.shift(); for (const [a, b] of S.edges) if (a === n && !(b in from)) { from[b] = a; todo.push(b); } }
  for (const { service } of p.causal_chain) for (let n = service; from[n]; n = from[n]) out.add(`${from[n]}>${n}`);
  return out;
}
function mountGraph() {
  if (!S.edges.length) return;
  scene = graphScene($("#g3"), S.edges, () => { const t = tones(), p = pkg(); return { tones: t, hot: unsettled(p) ? hotEdges(p) : new Set(), root: unsettled(p) && p.causal_chain.length ? p.root_service : null }; }, inspectNode);
}

// --- 05 approval ---------------------------------------------------------------------------------------------------------
const files = () => html`<div class="files"><h3>Download</h3>${[["package", "approval_package.json"], ["report", "Report (Markdown)"], ["trace", "Reasoning trace"]].map(([k, n]) => html`<button class="btn small" data-dl="${k}">${n}</button>`)}</div>`;
const VERB = { "incident.opened": "Incident opened", "package.created": "Package created", "approval.expired": "Approval expired", "approval.superseded": "Approval superseded", "decision.approve": "Approved", "decision.reject": "Rejected", "decision.request_more_evidence": "More evidence requested", "checks.run": "Recovery checks run", "tool.error": "Tool did not answer", "tool.denied": "Tool refused" };
const auditLog = () => { const a = S.audit; return !a ? html`<p class="dim">Loading the log.</p>` : html`<div class="head"><h2>Audit log</h2><span class="tag ${a.intact ? "" : "live"}">${a.recorded ? "recording" : a.intact ? "chain intact" : "chain broken"}</span></div>
  <p class="dim" style="margin-bottom:18px">Each entry carries the hash of the one before it, so an edit to an earlier entry breaks the chain.</p>
  <div class="rows">${a.entries.map(e => html`<div class="row aud ${e.decision.startsWith("decision.") ? "dec" : ""}"><time>${clock(e.timestamp)}</time><span><span class="v-${e.decision.split(".")[1]}">${VERB[e.decision] || e.decision}</span> <span class="dim">by ${e.reviewer}</span>${e.detail?.note ? html`<br><span class="dim">${e.detail.note}</span>` : ""}${e.decision === "checks.run" ? html`<br><span class="dim">${e.detail.passed} of ${e.detail.total} met</span>` : ""}${e.detail?.plan_version ? html`<br><span class="dim">Plan ${e.detail.plan_version}, ${e.detail.plan_sha256.slice(0, 12)}</span>` : ""}</span><span class="mono dim">${e.incident_id}</span><span class="mono dim">execution_permitted: ${String(e.execution_permitted)}</span><span class="mono dim" title="${e.hash}">${e.hash ? e.hash.slice(0, 12) : "not hashed"}</span></div>`)}</div>`; };
const num = v => v === null || v === undefined ? "no data" : Math.abs(v) >= 100 ? Math.round(v).toLocaleString("en") : +(+v).toPrecision(3);
const list = (t, v) => v.length ? html`<h4>${t}</h4><ul>${v.map(x => html`<li>${x}</li>`)}</ul>` : "";
const hm = t => t ? new Date(t).toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" }) : "";
const lock = p => p.remediation_plan.length ? html`<button class="lock" data-copy="${p.plan_sha256}" title="Copy the full SHA-256"><svg viewBox="0 0 16 16" width="14" height="14" aria-hidden="true"><path d="M4.500 7V5a3.500 3.500 0 0 1 7 0v2M3 7h10v7H3z" fill="none" stroke="currentColor" stroke-width="1.400"/></svg><span>Plan locked: <b>${p.plan_version}</b></span><span class="mono">${p.plan_sha256.slice(0, 12)}</span></button><p class="dim" style="margin:10px 0 30px">Your decision applies to this exact plan. It expires at ${hm(p.plan_lock.expires_at)}, or as soon as a new commit lands on ${p.plan_lock.superseded_by_commits_on.join(" or ")}.</p>` : "";
function plan(p) {
  const groups = [...new Set(p.remediation_plan.map(s => `${s.fault}|${s.fault_service}`))];
  return groups.map(g => {
    const [kind, svc] = g.split("|"), steps = p.remediation_plan.filter(s => s.fault === kind && s.fault_service === svc), cost = steps[0].impact.service_objectives;
    return html`<div class="fault"><h3>${kind === "primary" ? "Main fault" : "Second fault"}: ${svc}</h3>${cost.length ? html`<p class="dim">Missing its objectives now: ${cost.slice(0, 2).join("; ")}${cost.length > 2 ? `; and ${cost.length - 2} more` : ""}.</p>` : ""}</div>
    <ol class="steps">${steps.map(s => html`<li><h3><span class="mono">${s.order}</span><span>${s.action}</span></h3>
      <div class="four"><div><h4>Risks <span class="lv ${s.risks.level}">${s.risks.level}${{ contained: ", contained", downstream: ", reaches downstream", wide: ", wide reach" }[s.tags.blast_radius]}</span></h4><p>${s.risks.summary}</p></div><div><h4>Impact <span class="lv ${s.tags.sla === "breaching" ? "high" : ""}">${{ breaching: "SLA breached now", within_objective: "within SLA", not_measured: "" }[s.tags.sla]}</span></h4><p>${s.impact.summary}</p></div><div><h4>Validation</h4><p>${s.validation.summary}</p>${s.validation.checks.map(c => html`<a class="ck" href="#gate" data-check="${c.id}">${c.id}</a>`)}</div><div><h4>Rollback <span class="lv ${{ reversible: "low", lossy: "high", manual_only: "medium" }[s.rollback.category]}">${s.rollback.category.replace("_", " ")}</span></h4><p>${s.rollback.summary}</p></div></div>
      <details><summary>Details</summary><div class="four"><div>${list("Side effects", s.risks.side_effects)}${list("Could disturb", [s.risks.blast_radius.join(", ")])}</div><div>${list("Latency", [s.impact.latency])}${list("Freshness", [s.impact.freshness])}${list("Downstream", s.impact.downstream_consumers.length ? [s.impact.downstream_consumers.join(", ")] : [])}</div><div>${list("Before you apply", s.validation.preflight.map(c => `${c.id}. ${c.name}`))}${list("Try first", [s.validation.canary])}${list("Confirm by hand", s.validation.manual_checks)}</div><div>${list("Roll back when", [s.rollback.when])}${list("Have ready first", s.rollback.preconditions)}${list("Steps", s.rollback.steps)}</div></div><p class="dim">Target: ${s.target}. Source: ${badge(s.source_id)}</p></details></li>`)}</ol>`;
  });
}
const checkTable = () => {
  const p = pkg(), all = [...new Map(p.remediation_plan.flatMap(s => s.validation.checks).map(c => [c.id, c])).values()], now = S.checks?.id === S.id ? S.checks : null, by = Object.fromEntries((now?.checks || []).map(c => [c.id, c])), met = now?.checks.filter(c => c.passed).length;
  return html`${now?.preflight?.some(c => !c.passed) && !now.recovered ? html`<p class="ended" style="margin-bottom:18px">Do not apply this plan yet. Not met: ${now.preflight.filter(c => !c.passed).map(c => c.name).join("; ")}.</p>` : ""}<div class="head"><h2>${now ? now.recovered ? "Recovered" : `${met} of ${all.length} checks met` : "Has the fix worked?"}</h2><button class="btn small" id="runchecks">${now ? "Check again" : "Run the checks"}</button></div>
    <p class="dim" style="margin-bottom:22px;max-width:70ch">After an engineer applies the plan, these queries show whether it worked. They only read. Select a row to see its query.</p>
    ${all.length ? html`<div class="rows checks"><div class="row ckr dim"><span></span><span>Check</span><span>Target</span><span>At diagnosis</span><span>Now</span></div>${all.map(c => { const n = by[c.id]; return html`<details id="ck-${c.id}"><summary class="row ckr"><span class="mono">${c.id}</span><span>${c.name}</span><span class="num" data-l="Target">${c.op} ${num(c.target)} ${c.unit}</span><span class="num ${c.passed_at_diagnosis ? "good" : "badv"}" data-l="At diagnosis">${num(c.observed_at_diagnosis)}</span><span class="num ${n ? n.passed ? "good" : "badv" : "dim"}" data-l="Now">${n ? `${num(n.value)} ${n.passed ? "met" : "not met"}` : "not run"}</span></summary><pre>${c.sql}</pre></details>`; })}</div>` : html`<p class="dim">This plan is confirmed by hand only.</p>`}`;
};
const next = () => { const n = pkg()?.remediation_plan.length; return n ? html`<p style="margin-top:26px"><a class="btn small" style="text-decoration:none" href="#gate">Review the ${n}-step plan</a></p>` : ""; };
function gate() {
  const p = pkg(); if (!p) return none("The approval package");
  const a = p.approval, u = p.usage_declaration;
  return html`<section class="sec split"><div><div class="head"><h2>${p.remediation_plan.length ? "Proposed plan" : p.status === "FALSE_ALARM" ? "No action needed" : "No plan proposed"}</h2><span>${src(p.data_origin.label)} <span class="tag">revision ${p.revision}</span></span></div><p style="font-size:17px;margin-bottom:26px;overflow-wrap:anywhere">${p.root_cause}</p>
      ${lock(p)}${p.status === "FALSE_ALARM" ? "" : strip(p)}${plan(p)}
      ${p.similar_incidents.length ? html`<div class="head" style="margin:26px 0 8px"><h2>Similar past incidents</h2><span class="tag">context only</span></div><p class="dim" style="margin-bottom:10px">Not counted as evidence and not part of the confidence score.</p>${p.similar_incidents.map(badge)}` : ""}
      ${p.missing_evidence.length ? html`<div class="head" style="margin:26px 0 12px"><h2>What is missing</h2></div><ul class="notes">${p.missing_evidence.map(m => html`<li>${m}</li>`)}</ul>` : ""}</div>
    <div style="position:sticky;top:90px"><form class="gate" id="gate"><h2>${a.state === "PENDING" ? "Your decision" : APPROVAL[a.state]}</h2>
      ${p.status === "FALSE_ALARM" ? html`<p class="dim" style="margin-top:12px">Cairn closed this one by itself. There is nothing to decide.</p>` : a.state !== "PENDING" ? html`<p style="margin-top:12px">${a.reviewer}, ${clock(a.decided_at)}${a.note ? html`. ${a.note}` : ""}</p>${a.plan_sha256 ? html`<p class="dim" style="margin-top:8px">Decided on plan ${a.plan_version}, ${a.plan_sha256.slice(0, 12)}</p>` : ""}${a.ended_reason ? html`<p class="ended">${a.ended_reason}.</p>` : a.expires_at ? html`<p class="dim" style="margin-top:8px">The approval ends at ${hm(a.expires_at)}</p>` : ""}<p class="dim" style="margin-top:12px">Cairn recorded this decision and did nothing else. Carry out the plan with your own tools.</p>` : html`
      <p class="dim" style="margin-top:12px">Approving records your decision. It does not run anything: Cairn has no way to change your systems.</p>
      <label>Your name<input type="text" name="reviewer" autocomplete="name" maxlength="80"></label><label>Note<textarea name="note" rows="2" maxlength="2000" placeholder="Needed to reject or ask for more evidence"></textarea></label>
      ${S.health.reviewer_token_required && !isRecording() ? html`<label>Reviewer token<input type="password" name="token" autocomplete="off"></label>` : ""}
      ${p.remediation_plan.length ? html`<label class="check"><input type="checkbox" name="risk"><span>I have read the risks and the rollback for each step</span></label>` : ""}${p.confidence.score < .8 ? html`<label class="check"><input type="checkbox" name="conf"><span>I accept that confidence is only ${pct(p.confidence.score)}</span></label>` : ""}
      <div class="acts"><button class="btn solid" name="APPROVE" value="APPROVE">Approve</button><button class="btn" name="REJECT" value="REJECT">Reject</button><button class="btn" name="REQUEST_MORE_EVIDENCE" value="REQUEST_MORE_EVIDENCE">Request more evidence</button></div>`}
      <p class="mono dim" style="margin-top:20px">approval_required: true<br>execution_permitted: false</p></form>${files()}</div></section>
  ${p.remediation_plan.length ? html`<section class="sec" id="checks">${checkTable()}</section>` : ""}
  <section class="sec" id="audit">${auditLog()}</section>
  <section class="sec split"><div><div class="head"><h2>Approval package</h2><button class="btn small" data-dl="package">Download JSON</button></div><pre tabindex="0">${JSON.stringify(p, null, 2)}</pre></div>
    <div><div class="head"><h2>Usage declaration</h2><span class="tag">automatic</span></div><dl class="kv"><dt>Mode</dt><dd>${u.mode || u.reasoning_mode}</dd><dt>Model</dt><dd>${u.models.map(m => html`<div>${m.model}${m.calls ? html`<span class="dim"> ${m.role}, ${m.calls} call${m.calls === 1 ? "" : "s"}, ${secs(m.latency_ms)}${m.reported_versions.length ? `, reported as ${m.reported_versions.join(", ")}` : ""}</span>` : ""}</div>`)}</dd><dt>Tokens</dt><dd class="num">${u.total_tokens.toLocaleString("en")} <span class="dim">(${u.models.reduce((a, m) => a + m.input_tokens, 0).toLocaleString("en")} in, ${u.models.reduce((a, m) => a + m.output_tokens, 0).toLocaleString("en")} out)</span></dd><dt>Tool calls</dt><dd class="num">${u.tool_calls_total}, ${u.tool_timeouts} without an answer</dd><dt>Latency</dt><dd class="num">${secs(u.latency_ms)}</dd><dt>Services</dt><dd>${u.external_services.join(", ")}</dd><dt>Versions</dt><dd class="mono">${u.versions.join(", ")}</dd>${u.model_calls?.length ? html`<dt>Model calls</dt><dd>${u.model_calls.map(m => html`<div>${m.role} <span class="dim">${m.requested_model}, ${m.input_tokens} in, ${m.output_tokens} out, ${secs(m.latency_ms)}${m.ok ? "" : `, ${m.error}`}</span></div>`)}</dd>` : ""}<dt>Seed</dt><dd class="num">${u.seed}${u.seed_sent_to_model ? "" : html` <span class="dim">not sent to a model</span>`}</dd><dt>Config</dt><dd class="mono">${u.config_sha256}</dd><dt>Prompts</dt><dd class="mono">version ${u.prompt_version}${Object.entries(u.prompts_sha256).map(([k, v]) => html`<div>${k} ${v}</div>`)}</dd><dt>Version</dt><dd>Cairn ${u.cairn_version}</dd></dl>
      <div class="rows" style="margin-top:24px">${Object.entries(u.tool_calls).sort().map(([k, n]) => html`<div class="row chaos mono" style="padding:9px 0"><span>${k}</span><span>${n} × ${Math.round((u.tool_latency_ms[k] || 0) / n)} ms</span></div>`)}</div></div></section>`;
}
function gateRules() {
  const f = $("#gate"); if (!f?.reviewer) return;
  const set = () => { const name = f.reviewer.value.trim().length > 1, note = !!f.note.value.trim(), boxes = $$("input[type=checkbox]", f).every(b => b.checked); f.APPROVE.disabled = !(name && boxes && pkg().remediation_plan.length); f.REJECT.disabled = f.REQUEST_MORE_EVIDENCE.disabled = !(name && note); };
  f.addEventListener("input", set); set();
  f.addEventListener("submit", async e => {
    e.preventDefault(); const d = e.submitter?.value; if (!d || e.submitter.disabled) return;
    if (f.token) setToken("cairn-reviewer", f.token.value);
    $$("button", f).forEach(b => b.disabled = true);
    try { await api.decide(S.id, { decision: d, reviewer: f.reviewer.value.trim(), note: f.note.value, sha256: S.detail.sha256, plan_sha256: pkg().plan_sha256 }); toast({ APPROVE: "Approved", REJECT: "Rejected", REQUEST_MORE_EVIDENCE: "More evidence requested" }[d]);
      if (d === "REQUEST_MORE_EVIDENCE" && !isRecording()) location.hash = "#lab"; const id = S.id, old = pkg().revision; await refresh(); S.detail = await api.incident(id); render();
      if (d === "REQUEST_MORE_EVIDENCE" && !isRecording()) for (let i = 0; i < 240 && S.id === id; i++) {  // show the new plan the moment it exists
        const n = await api.incident(id).catch(() => null); if (n?.package?.revision > old) { S.detail = n; S.checks = null; await refresh(); render(); break; }
        await new Promise(r => setTimeout(r, 250)); } }
    catch (x) { toast(x.message); set(); }
  });
}

// --- evidence drawer -----------------------------------------------------------------------------------------------------
function drawer(body) { const d = $("#drawer"); if (d.hidden) lastFocus = document.activeElement; d.innerHTML = body; d.hidden = false; $("#shut").focus({ preventScroll: true }); }
function shut() { $("#drawer").hidden = true; lastFocus?.isConnected && lastFocus.focus(); }
const top_ = (tag, title) => html`<div class="head"><span class="tag">${tag}</span><button class="btn small quiet" id="shut">Close</button></div><h2>${masked(title)}</h2>`;
function evBody(e) {
  const d = e.data, diff = t => html`<pre>${t.split("\n").map(l => html`<span class="${l.trimStart().startsWith("+") ? "add" : l.trimStart().startsWith("-") ? "del" : ""}">${masked(l)}\n</span>`)}</pre>`;
  if (e.kind === "METRIC") { const f = d.series.findIndex(p => new Date(p[0]) >= new Date(e.ts)); return html`<div class="mini" style="display:block"><figure class="hot"><figcaption><span>${d.metric}</span><span class="mono">${fmt(d.observed)}</span></figcaption><div style="transform-origin:top">${spark(d.series, f < 0 ? null : f)}</div></figure></div><dl class="kv" style="margin-top:18px"><dt>Normal</dt><dd class="num">${fmt(d.baseline)}</dd><dt>Observed</dt><dd class="num">${fmt(d.observed)}</dd><dt>Distance</dt><dd class="num">${d.score} robust deviations</dd><dt>Lasted</dt><dd class="num">${d.minutes} min</dd></dl>`; }
  if (e.kind === "GIT") return html`<dl class="kv"><dt>Commit</dt><dd class="mono">${d.sha}</dd><dt>Author</dt><dd>${masked(d.author)}</dd><dt>Files</dt><dd class="mono">${d.files.join(", ")}</dd></dl>${diff(d.diff)}`;
  if (e.kind === "SCHEMA" && d.table) return html`<dl class="kv"><dt>Table</dt><dd class="mono">${d.table}</dd></dl>${diff([...d.removed.map(x => "- " + x), ...d.added.map(x => "+ " + x), ...Object.entries(d.retyped).flatMap(([c, [a, b]]) => [`- ${c} ${a}`, `+ ${c} ${b}`])].join("\n"))}`;
  if (e.kind === "LOG" && d.lines) return html`<pre>${d.lines.map(l => html`${masked(l)}\n\n`)}</pre>`;
  if (e.kind === "LOG") { const s = Object.values(S.detail.evidence).find(x => x.tool === "get_log_samples" && x.data.signature === d.signature); return html`<dl class="kv"><dt>Seen</dt><dd class="num">${d.count} times, about ${d.expected} expected</dd><dt>First</dt><dd class="num">${clock(e.ts)}</dd></dl><pre>${s ? s.data.lines.map(l => html`${masked(l)}\n\n`) : masked(d.sample)}</pre>`; }
  if (e.kind === "RUNBOOK") return html`<p>${d.summary}</p><ol class="steps" style="margin-top:18px">${d.steps.map((s, i) => html`<li><h3><span class="mono">${i + 1}</span>${s.action}</h3></li>`)}</ol>`;
  return html`<pre>${masked(JSON.stringify(d, null, 2))}</pre>`;
}
function inspect(id) { const e = ev(id); if (!e) return toast(`${id} is not part of this revision.`); inspecting = id;
  drawer(html`${top_(id, e.title)}${evBody(e)}<dl class="kv" style="margin-top:22px"><dt>Service</dt><dd>${e.service || "–"}</dd>${e.source ? html`<dt>Source</dt><dd>${src(e.source)}</dd>` : ""}<dt>Tool</dt><dd class="mono">${e.tool}</dd><dt>Digest</dt><dd class="mono">${e.digest}</dd></dl>`); }
function inspectNode(n) {
  const rows = Object.values(S.detail?.evidence || {}).filter(e => e.service === n && e.tool !== "get_log_samples").sort((a, b) => (a.ts || "").localeCompare(b.ts || "")), t = tones()[n];
  drawer(html`${top_("service", n)}<p class="dim">${t === "bad" ? "Part of the causal chain." : t === "warn" ? "Affected." : "Healthy in this incident."} Receives from ${S.edges.filter(e => e[1] === n).map(e => e[0]).join(", ") || "nothing"}. Feeds ${S.edges.filter(e => e[0] === n).map(e => e[1]).join(", ") || "nothing"}.</p>
    <div class="rows" style="margin-top:20px">${rows.length ? rows.map(e => html`<div class="row" style="grid-template-columns:auto minmax(0,1fr)">${badge(e.id)}<span style="overflow-wrap:anywhere;font-size:14px">${masked(e.title)}</span></div>`) : html`<p class="row dim">No evidence was collected from this service.</p>`}</div>`);
}

// --- events --------------------------------------------------------------------------------------------------------------
async function route() {
  const p = location.hash.slice(1); S.page = PAGES.some(x => x[0] === p) ? p : "overview"; $("#drawer").hidden = true;
  document.title = `Cairn, ${PAGES.find(x => x[0] === S.page)[1].toLowerCase()}`;
  render(); scrollTo(0, 0);
  if (S.page === "telemetry") { S.telemetry = await api.telemetry(S.id).catch(() => S.telemetry); if (S.page === "telemetry") render(); }
}
document.addEventListener("click", async e => {
  const t = e.target.closest("button,a"); const menu = $(".menu>div");
  if (menu && !menu.hidden && !e.target.closest(".menu")) { menu.hidden = true; $("#exp").setAttribute("aria-expanded", "false"); }
  if (!t) return; const d = t.dataset;
  if (t.id === "exp") { menu.hidden = !menu.hidden; t.setAttribute("aria-expanded", !menu.hidden); }
  else if (d.dl) { e.preventDefault(); if (menu) menu.hidden = true; api.download(S.id, d.dl).then(how => toast(how), x => toast(x.message)); }
  else if (d.ev) inspect(d.ev); else if (d.node) inspectNode(d.node); else if (t.id === "shut") shut();
  else if (d.open) { await open(d.open); render(); }
  else if (d.inject) { S.busy = d.inject; t.textContent = "Injecting"; $$("[data-inject]").forEach(b => b.disabled = true);
    try { const id = await api.inject(d.inject); await refresh(); if (!id) toast("Cairn saw nothing abnormal."); else { await open(id, true); location.hash = "#lab"; } } catch (x) { if (x.status === 401) { const v = prompt("Admin token"); if (v) setToken("cairn-admin", v); } toast(x.message); }
    S.busy = ""; if (S.page === "overview") render(); }
  else if (t.id === "explore") { S.explore = !S.explore; $(".hero").classList.toggle("explore", S.explore); t.textContent = S.explore ? "Close" : "Explore"; t.setAttribute("aria-pressed", S.explore); scene.explore(S.explore); }
  else if (t.id === "heal") { t.disabled = true; try { await api.heal(); toast("The simulator is healthy again. Run the checks on the Approval page."); } catch (x) { if (x.status === 401) { const v = prompt("Simulator token"); if (v) setToken("cairn-admin", v); } toast(x.message); } t.disabled = false; }
  else if (t.id === "runchecks") { t.disabled = true; t.textContent = "Checking"; const id = S.id; try { S.checks = { id, ...await api.checks(id) }; toast(S.checks.recovered ? "All checks are met" : "Not recovered yet"); } catch (x) { toast(x.message); } if ($("#checks") && S.id === id) { $("#checks").innerHTML = checkTable(); loadAudit(); } }
  else if (d.check) { e.preventDefault(); const row = $(`#ck-${d.check}`); if (row) { row.open = true; row.scrollIntoView({ block: "center" }); } }
  else if (d.copy) { await navigator.clipboard.writeText(d.copy).then(() => toast("Copied the plan hash")).catch(() => toast(d.copy)); }
  else if (t.id === "allinc") { S.allInc = true; render(); }
  else if (t.id === "pause") { S.paused = !S.paused; scene.pause(S.paused); t.textContent = S.paused ? "Play" : "Pause"; t.setAttribute("aria-pressed", S.paused); }
  else if (t.id === "zin") scene.zoom(1.2); else if (t.id === "zout") scene.zoom(1 / 1.2); else if (t.id === "zre") scene.reset();
  else if (t.id === "again") { try { if (isRecording()) { await open(S.id, true); drawLab(); } else { S.detail.package = null; await api.investigate(S.id); } } catch (x) { toast(x.message); } }
});
document.addEventListener("change", async e => {
  if (e.target.id === "pick") { await open(e.target.value); if (S.page === "telemetry") S.telemetry = await api.telemetry(S.id); render(); }
  if (e.target.dataset.filter) { S.filters[e.target.dataset.filter] = e.target.value; await refresh(); if (!S.list.some(i => i.id === S.id)) await open(S.list[0]?.id || null); render(); }
});
addEventListener("keydown", e => {
  if (e.key === "Escape" && !$("#drawer").hidden) return shut();
  if (e.metaKey || e.ctrlKey || e.altKey || /INPUT|TEXTAREA|SELECT/.test(e.target.tagName)) return;
  const p = PAGES[+e.key - 1]; if (p) location.hash = `#${p[0]}`;
});
addEventListener("hashchange", route);

S.health = await connect();
[S.edges, S.scenarios] = await Promise.all([api.graph().then(g => g.edges).catch(() => []), api.scenarios()]);
await refresh(); if (S.list[0]) await open(S.list[0].id);
await route();
if (!isRecording()) setInterval(async () => {
  if (S.busy || document.hidden) return; const before = JSON.stringify([S.list.map(i => [i.id, i.status, i.approval]), S.id]);
  const up = await api.health().then(() => true, () => false); if (up !== !S.lost) { S.miss = up ? 0 : (S.miss || 0) + 1; if (up || S.miss > 1) { S.lost = !up; chrome(); } } if (!up) return;
  await refresh().catch(() => { }); const typing = $("#page").contains(document.activeElement) && /INPUT|TEXTAREA/.test(document.activeElement.tagName);
  if (!S.id && S.list[0]) await open(S.list[0].id);
  if (S.page === "telemetry" && $("#drawer").hidden) { S.telemetry = await api.telemetry().catch(() => S.telemetry); const y = scrollY; render(); scrollTo(0, y); }
  else if (JSON.stringify([S.list.map(i => [i.id, i.status, i.approval]), S.id]) !== before && !typing) { if (S.page === "overview" && !S.explore) { const y = scrollY; render(); scrollTo(0, y); } else chrome(); }
}, 5000);
