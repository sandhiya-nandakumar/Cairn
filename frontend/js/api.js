// One data source with two backings: the live server, or a recording made from real runs when no server answers.
let rec = null, session = {};
export const isRecording = () => !!rec;
const auth = k => { try { return sessionStorage.getItem(k) || ""; } catch { return session[k] || ""; } };
export const setToken = (k, v) => { session[k] = v; try { sessionStorage.setItem(k, v); } catch { } };

async function call(path, opt = {}) {
  const r = await fetch(path, { ...opt, headers: { ...(opt.body ? { "Content-Type": "application/json" } : {}), ...(opt.headers || {}) } });
  const type = r.headers.get("content-type") || "";
  if (!type.includes("json")) throw new Error(`Unexpected answer from the server (${r.status}).`);
  const d = await r.json();
  if (!r.ok) { const e = new Error(typeof d.detail === "string" ? d.detail : "The server rejected this request."); e.status = r.status; throw e; }
  return d;
}
const post = (p, b, h) => call(p, { method: "POST", body: b ? JSON.stringify(b) : undefined, headers: h });

export async function connect() {
  // ?recorded plays the saved runs on purpose, for a demo without a network or a server.
  try { if (new URLSearchParams(location.search).has("recorded")) throw 0; return await call("/api/health"); }
  catch { rec = await (await fetch("replay.json")).json(); rec.played = [...rec.order]; return rec.health; }
}
const R = id => rec.incidents[id];
export const api = {
  overview: async () => {
    if (!rec) return call("/api/overview");
    const ds = rec.played.map(R), done = ds.filter(d => d.package.status !== "FALSE_ALARM"), ms = ds.map(d => d.package.usage_declaration.latency_ms).sort((a, b) => a - b), wait = done.filter(d => d.package.approval.state === "PENDING").length;
    return { ...rec.overview, total: ds.length, awaiting: wait, open: wait, false_alarms: ds.length - done.length, median_ms: ms[ms.length >> 1], mean_confidence: done.reduce((a, d) => a + d.package.confidence.score, 0) / (done.length || 1) };
  },
  incidents: async f => {
    if (!rec) return call("/api/incidents?" + new URLSearchParams(f));
    return rec.played.map(id => R(id).incident).filter(i => (!f.severity || i.severity === f.severity) && (!f.domain || i.failure_domain === f.domain) && (!f.approval || i.approval === f.approval));
  },
  incident: async id => rec ? structuredClone(R(id)) : call(`/api/incidents/${id}`),
  /** Runs the plan's read-only checks again. In a recording, plays the readings saved before and after the fault was fixed. */
  checks: async id => rec ? structuredClone(session.healed ? R(id).checks_after : R(id).checks_before) : post(`/api/incidents/${id}/checks`),
  /** Demo only: asks the simulator, not Cairn, to return to a healthy state. */
  heal: async () => { if (rec) { session.healed = true; return; } await post("/sim/reset", null, { "X-Admin-Token": auth("cairn-admin") }); },
  health: () => call("/api/health"),
  audit: async id => {
    if (!rec) return call(`/api/incidents/${id}/audit`);
    return { intact: true, recorded: true, entries: [...(session[`audit-${id}`] || []), ...R(id).audit.entries] };
  },
  telemetry: async id => rec ? (R(id) || Object.values(rec.incidents)[0]).telemetry : call("/api/telemetry"),
  graph: async () => rec ? rec.graph : call("/api/graph"),
  scenarios: async () => rec ? rec.scenarios : call("/sim/scenarios").catch(() => []),
  investigate: async id => rec ? { replay: true } : post(`/api/incidents/${id}/investigate`),
  /** Returns the id of the incident that the fault opened. */
  inject: async key => {
    if (rec) { session.healed = false; return rec.by_scenario[key]; }
    await post("/sim/inject", { scenario: key, clean: true }, { "X-Admin-Token": auth("cairn-admin") });
    const { opened } = await post("/api/detect?force=true"); return opened[0];
  },
  decide: async (id, body) => {
    if (!rec) return post(`/api/incidents/${id}/decision`, body, { Authorization: `Bearer ${auth("cairn-reviewer")}` });
    if (body.decision !== "APPROVE" && !body.note.trim()) throw new Error("Add a note so the next person knows why.");
    const state = { APPROVE: "APPROVED", REJECT: "REJECTED", REQUEST_MORE_EVIDENCE: "MORE_EVIDENCE_REQUESTED" }[body.decision];
    R(id).package.approval = { state, reviewer: body.reviewer, note: body.note || null, decided_at: new Date().toISOString(), plan_version: R(id).package.plan_version, plan_sha256: R(id).package.plan_sha256, expires_at: body.decision === "APPROVE" ? new Date(Date.now() + 6e4 * R(id).package.plan_lock.approval_ttl_minutes).toISOString() : null }; R(id).incident.approval = state;
    (session[`audit-${id}`] ||= []).unshift({ timestamp: new Date().toISOString(), reviewer: body.reviewer, decision: `decision.${body.decision.toLowerCase()}`, incident_id: id, execution_permitted: false, detail: { note: body.note, plan_version: R(id).package.plan_version, plan_sha256: R(id).package.plan_sha256 }, hash: "" }); return {};
  },
  download: async (id, kind) => {
    const name = { package: "approval_package.json", report: `${id}_report.md`, trace: `${id}_reasoning_trace.json` }[kind];
    const text = rec ? (kind === "report" ? R(id).report : JSON.stringify(kind === "package" ? R(id).package : { incident_id: id, events: R(id).events, evidence: Object.values(R(id).evidence) }, null, 2))
      : await fetch(`/api/incidents/${id}/export/${kind}`).then(r => { if (!r.ok) throw new Error("There is nothing to export yet."); return r.text(); });
    if (rec && self !== top) { await navigator.clipboard.writeText(text).catch(() => { throw new Error("The browser blocked copying here."); }); return `Copied ${name}`; }  // embedded previews cannot save files
    const a = Object.assign(document.createElement("a"), { href: URL.createObjectURL(new Blob([text], { type: "application/octet-stream" })), download: name }); document.body.append(a); a.click(); a.remove(); setTimeout(() => URL.revokeObjectURL(a.href), 5000); return `Downloaded ${name}`;
  },
  /** Stream reasoning events. onEvent(event, live) gets live=false for history. */
  stream: (id, onEvent, replayFrom0 = false) => {
    if (rec) {
      const ev = R(id).events; if (!replayFrom0) { ev.forEach(e => onEvent(e, false)); return () => { }; }
      let stop = false; ev.forEach(e => !stop && onEvent(e, true)); return () => { stop = true; };
    }
    let live = false; const es = new EventSource(`/api/incidents/${id}/stream`);
    es.addEventListener("replayed", () => { live = true; }); es.onmessage = m => onEvent(JSON.parse(m.data), live);
    return () => es.close();
  },
};
