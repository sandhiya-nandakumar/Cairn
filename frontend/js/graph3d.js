// Draggable dependency map. Depth comes from the longest path to each node; the causal chain is drawn in colour.
import { makeStage, mix, rot } from "./stage.js";

const C = { ok: "120,132,160", warn: "245,184,75", bad: "255,107,94" };

export function layout(edges) {
  const up = {}, nodes = [...new Set(edges.flatMap(e => [e[0], e[1]]))];
  edges.forEach(([a, b]) => (up[b] ||= []).push(a));
  const down = {}; edges.forEach(([a, b]) => (down[a] ||= []).push(b));
  const memo = {}, depth = (n, seen = new Set()) => memo[n] ??= seen.has(n) ? 0 : Math.max(-1, ...(up[n] || []).map(p => depth(p, new Set([...seen, n])))) + 1;
  nodes.forEach(n => depth(n));
  // a source that only feeds a late stage sits next to that stage, not at the far left
  nodes.forEach(n => { if (!up[n] && down[n]) memo[n] = Math.min(...down[n].map(d => memo[d])) - 1; });
  const max = Math.max(1, ...Object.values(memo)), cols = {};
  nodes.forEach(n => (cols[memo[n]] ||= []).push(n));
  const pos = {};
  for (const [d, list] of Object.entries(cols)) list.sort((a, b) => (down[b]?.length || 0) - (down[a]?.length || 0) || a.localeCompare(b)).forEach((n, i) => {
    const k = list.length === 1 ? 0 : i - (list.length - 1) / 2;
    pos[n] = [(d / max - .5) * 5.4, -k * 1.35, (i % 2 ? -1 : 1) * (list.length > 1 ? .75 : 0)];
  });
  return pos;
}

export function graphScene(canvas, edges, getState, onPick) {
  const pos = layout(edges);
  let yaw = -.32, pitch = .24, zoom = 1, drag = null, moved = 0, hover = null, shown = {};
  const stage = makeStage(canvas, (ctx, w, h, dt, t) => {
    const s = getState(), narrow = w < 820, R = Math.min(w / 7.4, h / 4.4) * zoom, cx = w / 2, cy = h * .55;
    const P = p => { const q = rot(p, pitch, yaw), k = 9 / (9 - q[2]); return [cx + q[0] * R * k, cy - q[1] * R * k, q[2], k]; };
    ctx.clearRect(0, 0, w, h);
    // ground grid for depth
    ctx.strokeStyle = "rgba(255,255,255,.055)"; ctx.lineWidth = 1;
    for (let i = -4; i <= 4; i++) for (const [a, b] of [[[i, -2.1, -2], [i, -2.1, 2]], [[-4, -2.1, i / 2], [4, -2.1, i / 2]]]) { const p = P(a), q = P(b); ctx.beginPath(); ctx.moveTo(p[0], p[1]); ctx.lineTo(q[0], q[1]); ctx.stroke(); }
    for (const [a, b] of edges) {
      const hot = s.hot.has(`${a}>${b}`), A = pos[a], B = pos[b], M = [(A[0] + B[0]) / 2, (A[1] + B[1]) / 2 + .32, (A[2] + B[2]) / 2];
      const q = Array.from({ length: 21 }, (_, i) => { const u = i / 20, v = 1 - u; return P([0, 1, 2].map(k => v * v * A[k] + 2 * u * v * M[k] + u * u * B[k])); });
      ctx.beginPath(); q.forEach((p, i) => i ? ctx.lineTo(p[0], p[1]) : ctx.moveTo(p[0], p[1]));
      ctx.strokeStyle = hot ? "rgba(255,107,94,.9)" : "rgba(163,167,176,.32)"; ctx.lineWidth = hot ? 2 : 1; ctx.stroke();
      for (let k = 0; k < (hot ? 3 : 1); k++) {
        const u = ((t * (hot ? .32 : .12) + k / 3 + a.length * .13) % 1) * 20, p = q[Math.floor(u)], n = q[Math.min(20, Math.floor(u) + 1)], f = u % 1;
        ctx.beginPath(); ctx.arc(p[0] + (n[0] - p[0]) * f, p[1] + (n[1] - p[1]) * f, hot ? 4.2 : 2.4, 0, 7); ctx.fillStyle = hot ? "rgb(255,196,188)" : "rgb(163,167,176)"; ctx.fill();
      }
    }
    shown = {};
    const order = Object.keys(pos).map(n => [n, P(pos[n])]).sort((a, b) => a[1][2] - b[1][2]);
    for (const [n, p] of order) {
      const tone = s.tones[n] || "ok", root = s.root === n, r = (root ? 25 : 18) * p[3] * Math.min(1, R / 105 + .25);
      shown[n] = [p[0], p[1], r];
      const [rx, ry] = [r * 1.22, r * .92], g = ctx.createRadialGradient(p[0] - rx * .35, p[1] - ry * .45, r * .08, p[0], p[1], rx * 1.05), c = C[tone].split(",").map(Number);
      g.addColorStop(0, `rgb(${mix(c, [255, 255, 255], .6).map(Math.round)})`); g.addColorStop(.45, `rgb(${c})`); g.addColorStop(1, `rgb(${mix(c, [0, 0, 0], .72).map(Math.round)})`);
      ctx.beginPath(); ctx.ellipse(p[0], p[1], rx, ry, 0, 0, 7); ctx.fillStyle = g; ctx.fill();
      if (n === hover || root) { ctx.beginPath(); ctx.ellipse(p[0], p[1], rx + 6, ry + 6, 0, 0, 7); ctx.strokeStyle = `rgba(${C[tone]},.5)`; ctx.lineWidth = 2; ctx.stroke(); }
      ctx.textAlign = "center"; ctx.fillStyle = "#F2F3F5"; ctx.font = `${root ? 600 : 500} ${narrow ? 11 : 14}px "Hanken Grotesk",sans-serif`;
      if (!narrow || tone !== "ok" || n === hover || !Object.keys(s.tones).length) ctx.fillText(n, p[0], p[1] + r * .92 + 24);
      if (root) { ctx.font = '400 13px "Hanken Grotesk",sans-serif'; ctx.fillStyle = "#A3A7B0"; ctx.fillText("started here", p[0], p[1] - r * .92 - 14); }
    }
  });
  const pick = e => { const b = canvas.getBoundingClientRect(), x = e.clientX - b.left, y = e.clientY - b.top; return Object.entries(shown).filter(([, p]) => Math.hypot(p[0] - x, p[1] - y) < Math.max(26, p[2] * 1.3)).sort((a, c) => Math.hypot(a[1][0] - x, a[1][1] - y) - Math.hypot(c[1][0] - x, c[1][1] - y))[0]?.[0]; };
  const down = e => { drag = [e.clientX, e.clientY]; moved = 0; }, up = e => { if (drag && moved < 6 && e.target === canvas) { const n = pick(e); if (n) onPick(n); } drag = null; };
  canvas.addEventListener("pointerdown", down); addEventListener("pointerup", up);
  const move = e => {
    if (drag) { const dx = e.clientX - drag[0], dy = e.clientY - drag[1]; moved += Math.abs(dx) + Math.abs(dy); yaw += dx * .006; pitch = Math.max(-.9, Math.min(1.1, pitch + dy * .005)); drag = [e.clientX, e.clientY]; }
    else { hover = pick(e); canvas.style.cursor = hover ? "pointer" : "grab"; }
    stage.poke();
  };
  canvas.addEventListener("pointermove", move);
  return { zoom: k => { zoom = Math.max(.6, Math.min(2.2, zoom * k)); stage.poke(); }, reset: () => { yaw = -.32; pitch = .24; zoom = 1; stage.poke(); }, destroy: () => { stage.destroy(); removeEventListener("pointerup", up); } };
}
