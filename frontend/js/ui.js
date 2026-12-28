export const esc = v => String(v ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
class Raw { constructor(s) { this.s = s; } toString() { return this.s; } }
export const raw = s => new Raw(s);
const put = v => v instanceof Raw ? v.s : Array.isArray(v) ? v.map(put).join("") : v === false || v == null ? "" : esc(v);
/** Template tag that escapes every value unless it is already html``. Evidence text is hostile by assumption. */
export const html = (s, ...v) => new Raw(s.reduce((a, x, i) => a + x + (i < v.length ? put(v[i]) : ""), ""));
export const $ = (q, el = document) => el.querySelector(q);
export const $$ = (q, el = document) => [...el.querySelectorAll(q)];
export const clock = t => t ? new Date(t).toLocaleTimeString("en-GB", { hour12: false }) : "";
export const pct = v => v == null ? "–" : Math.round(v * 100) + "%";
export const fmt = v => v == null ? "–" : Math.abs(v) >= 1e6 ? (v / 1e6).toFixed(2) + "M" : Math.abs(v) >= 1e4 ? Math.round(v / 1e3) + "k" : Math.abs(v) >= 100 ? Math.round(v).toLocaleString("en") : +Number(v).toPrecision(3) + "";
export const secs = ms => ms == null ? "–" : (ms / 1000).toFixed(2) + "s";
export const DOMAINS = { pipeline: "Pipeline or streaming", schema_contract: "Schema or contract", sql_dbt: "SQL or dbt", gcp: "Google Cloud", auth_connectivity: "Auth or connectivity", infra_config: "Infrastructure or config", rate_limit: "API or rate limit", data_quality: "Data quality", code_defect: "Code defect", undetermined: "Undetermined" };
export const APPROVAL = { PENDING: "Pending", APPROVED: "Approved", REJECTED: "Rejected", EXPIRED: "Approval expired", SUPERSEDED: "Approval superseded", MORE_EVIDENCE_REQUESTED: "More evidence requested", NONE: "Nothing to approve" };
const KIND = { LOG: "log", COVER: "metric", METRIC: "metric", PROBE: "log", DQ: "metric", SCHEMA: "schema", TABLE: "schema", DEP: "schema", RUN: "log", GIT: "change", PAST: "change", RUNBOOK: "book" };
export const kindOf = id => KIND[String(id).split("-")[0]] || "book";
export const badge = id => html`<button class="badge k-${kindOf(id)}" data-ev="${id}">${id}</button>`;
/** Make masked spans visible. Input is escaped first. */
export const masked = t => raw(esc(t).replace(/\[MASKED:(\w+)\]/g, "<mark>$1</mark>").replace(/\[BLOCKED:(\w+)\]/g, '<mark class="block">$1 blocked</mark>'));
let timer; export function toast(m) { const t = $("#toast"); t.textContent = m; t.classList.add("on"); clearTimeout(timer); timer = setTimeout(() => t.classList.remove("on"), 3600); }
export function spark(pts, hotFrom) {
  if (pts.length < 3) return raw(`<span class="wait">Reading ${pts.length} of the hour so far</span>`);
  const v = pts.map(p => p[1]), lo = Math.min(...v), hi = Math.max(...v), span = hi - lo || 1, x = i => (i / (pts.length - 1) * 200).toFixed(1), y = a => (42 - (a - lo) / span * 38).toFixed(1);
  const line = (a, b) => pts.slice(a, b).map((p, i) => `${x(i + a)},${y(p[1])}`).join(" "), k = hotFrom ?? pts.length;
  return raw(`<svg viewBox="0 0 200 46" preserveAspectRatio="none" aria-hidden="true"><polyline points="${line(0, Math.min(k + 1, pts.length))}" fill="none" stroke="#7D828E" stroke-width="1.4" vector-effect="non-scaling-stroke"/>${hotFrom != null ? `<polyline points="${line(k, pts.length)}" fill="none" stroke="#FF6B5E" stroke-width="2" vector-effect="non-scaling-stroke"/>` : ""}</svg>`);
}
