// The hero: the data stream as a field of points. Calm when the pipeline is healthy; the surface breaks upward where a service has failed.
import { makeStage, rot } from "./stage.js";

const COLS = 300, ROWS = 120, W = 17, D = 7.4, DUST = 260, MAX = 12, CAM = 9;
const TONE = { warn: [.55, "245,184,75"], bad: [1, "255,107,94"] };

const VERT = `
attribute vec4 a; uniform vec2 size, center, tilt, look; uniform float R, t, dpr, quiet; uniform vec4 node[${MAX}]; uniform vec3 ripple[4];
varying vec4 c; varying float soft;
void main() {
  vec3 p = a.xyz; float heat = 0.;
  if (a.w < .5) {
    p.y = .40 * sin(.62 * p.x + .30 * t) + .28 * sin(1.05 * p.z + .55 * p.x - .24 * t) + .13 * sin(1.7 * p.x - .9 * p.z + .42 * t);
    for (int i = 0; i < ${MAX}; i++) { vec2 d = p.xz - node[i].xy; float g = node[i].z * exp(-dot(d, d) * 3.4); p.y += g * (1.25 + .10 * sin(2.6 * t + float(i))); heat += g; }
    for (int i = 0; i < 4; i++) { float d = distance(p.xz, ripple[i].xy) - ripple[i].z * 2.4; p.y += .32 * exp(-d * d * 7.) * max(0., 1. - ripple[i].z / 2.4) * step(.001, ripple[i].z); }
  } else { p.y += .5 * sin(.17 * t + a.w * 9.); p.x += .4 * sin(.11 * t + a.w * 5.); }
  float cb = cos(tilt.y), sb = sin(tilt.y), ca = cos(tilt.x), sa = sin(tilt.x);
  vec3 q = vec3(p.x * cb + p.z * sb, 0., -p.x * sb + p.z * cb); q.y = p.y * ca - q.z * sa; q.z = p.y * sa + q.z * ca;
  float k = ${CAM}. / (${CAM}. - q.z); vec2 s = center + vec2(q.x, -q.y) * R * k;
  gl_Position = vec4(s.x / size.x * 2. - 1., 1. - s.y / size.y * 2., 0., 1.);
  float near = clamp((q.z + 4.2) / 8.4, 0., 1.);
  vec3 col = mix(vec3(.20, .88, .90), vec3(.42, .42, 1.), smoothstep(-5.2, .2, p.x)); col = mix(col, vec3(1., .33, .52), smoothstep(-.2, 4.4, p.x + p.y));
  col = mix(col, vec3(1., .45, .36), clamp(heat * 1.5, 0., 1.)); col += .30 * clamp(p.y, 0., 1.);
  float edge = smoothstep(${(W / 2).toFixed(1)}, ${(W / 2 - 2.5).toFixed(1)}, abs(a.x)) * smoothstep(${(D / 2).toFixed(1)}, ${(D / 2 - 1.1).toFixed(1)}, abs(a.z));
  if (a.w < .5) { soft = .5; gl_PointSize = (1.25 + 2.1 * near + 1.1 * min(heat, 1.)) * dpr; c = vec4(col, (.34 + .66 * near) * (.62 + .75 * smoothstep(-.35, .75, p.y)) * edge); }
  else { float big = step(.80, a.w); soft = mix(.4, .02, big); gl_PointSize = mix(1.6 + 2. * near, 9. + 26. * fract(a.w * 37.), big) * dpr; c = vec4(col, mix(.7, .16, big)); }
}`;
const FRAG = `precision mediump float; varying vec4 c; varying float soft;
void main() { float d = length(gl_PointCoord - .5); float m = smoothstep(.5, .5 * soft, d); gl_FragColor = vec4(c.rgb * c.a * m, c.a * m); }`;

const height = (x, z, t) => .40 * Math.sin(.62 * x + .30 * t) + .28 * Math.sin(1.05 * z + .55 * x - .24 * t) + .13 * Math.sin(1.7 * x - .9 * z + .42 * t);

function field() {
  const v = [], rnd = (s => () => (s = (s * 16807) % 2147483647) / 2147483647)(11);
  for (let j = 0; j < ROWS; j++) for (let i = 0; i < COLS; i++) v.push((i / (COLS - 1) - .5) * W, 0, (j / (ROWS - 1) - .5) * D, 0);
  for (let i = 0; i < DUST; i++) v.push((rnd() - .5) * 13, rnd() * 3.4 - .8, (rnd() - .5) * 6, .5 + rnd() * .5);
  return new Float32Array(v);
}

function painter(canvas) {
  const gl = canvas.getContext("webgl", { alpha: true, antialias: false, premultipliedAlpha: true }); if (!gl) return null;
  const prog = gl.createProgram();
  for (const [type, src] of [[gl.VERTEX_SHADER, VERT], [gl.FRAGMENT_SHADER, FRAG]]) { const s = gl.createShader(type); gl.shaderSource(s, src); gl.compileShader(s); gl.attachShader(prog, s); }
  gl.linkProgram(prog); if (!gl.getProgramParameter(prog, gl.LINK_STATUS)) { console.warn("Particle field unavailable:", gl.getProgramInfoLog(prog)); return null; }
  gl.useProgram(prog); const data = field();
  gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer()); gl.bufferData(gl.ARRAY_BUFFER, data, gl.STATIC_DRAW);
  const at = gl.getAttribLocation(prog, "a"); gl.enableVertexAttribArray(at); gl.vertexAttribPointer(at, 4, gl.FLOAT, false, 0, 0);
  gl.enable(gl.BLEND); gl.blendFunc(gl.ONE, gl.ONE); // light adds up, as it does on a screen
  const u = n => gl.getUniformLocation(prog, n), U = Object.fromEntries(["size", "center", "tilt", "R", "t", "dpr", "node", "ripple"].map(n => [n, u(n)]));
  return { free: () => gl.getExtension("WEBGL_lose_context")?.loseContext(), draw(w, h, v) {
    const d = Math.min(devicePixelRatio || 1, 2);
    if (canvas.width !== Math.round(w * d) || canvas.height !== Math.round(h * d)) { canvas.width = Math.round(w * d); canvas.height = Math.round(h * d); }
    gl.viewport(0, 0, canvas.width, canvas.height); gl.clearColor(0, 0, 0, 0); gl.clear(gl.COLOR_BUFFER_BIT);
    gl.uniform2f(U.size, w, h); gl.uniform2f(U.center, v.cx, v.cy); gl.uniform2f(U.tilt, v.rx, v.ry); gl.uniform1f(U.R, v.R); gl.uniform1f(U.t, v.t); gl.uniform1f(U.dpr, d);
    gl.uniform4fv(U.node, v.nodes); gl.uniform3fv(U.ripple, v.ripples); gl.drawArrays(gl.POINTS, 0, data.length / 4);
  } };
}

export function heroScene(canvas, getState) {
  const back = document.createElement("canvas"); back.setAttribute("aria-hidden", "true"); canvas.before(back);
  const paint = painter(back), ripples = [], heat = [];
  let yaw = 0, pitch = .40, tx = 0, ty = 0, zoom = 1, explore = false, drag = null, view = null;
  const stage = makeStage(canvas, (ctx, w, h, dt, t) => {
    const s = getState(), narrow = w < 820, n = Math.min(MAX, s.nodes.length);
    const v = view = { t, R: (narrow ? w / 6.4 : w / 11.5) * zoom, cx: w / 2, cy: h * (explore ? .56 : narrow ? .72 : .70), rx: pitch + (explore ? 0 : ty * .04), ry: yaw + (explore ? 0 : tx * .07), nodes: new Float32Array(MAX * 4), ripples: new Float32Array(12) };
    const spot = s.nodes.slice(0, n).map((node, i) => {
      const x = ((i + .5) / n - .5) * (narrow ? 5.4 : 9.6), z = [.9, -.7, .2][i % 3], want = TONE[node.tone]?.[0] || 0;
      heat[i] = (heat[i] || 0) + (want - (heat[i] || 0)) * Math.min(1, dt * 2.2); v.nodes.set([x, z, heat[i], 0], i * 4); return [node, x, z, heat[i]];
    });
    for (let i = ripples.length; i--;) if ((ripples[i][2] += dt) > 2.4) ripples.splice(i, 1);
    ripples.slice(-4).forEach((r, i) => v.ripples.set(r, i * 3));
    paint?.draw(w, h, v);
    ctx.clearRect(0, 0, w, h);
    const P = p => { const q = rot(p, v.rx, v.ry), k = CAM / (CAM - q[2]); return [v.cx + q[0] * v.R * k, v.cy - q[1] * v.R * k, q[2]]; };
    if (!paint) for (let j = 0; j < 34; j++) for (let i = 0; i < 90; i++) { // no WebGL: a sparser field, same shape
      const x = (i / 89 - .5) * W, z = (j / 33 - .5) * D; let y = height(x, z, t); for (const [, nx, nz, a] of spot) y += a * 1.25 * Math.exp(-((x - nx) ** 2 + (z - nz) ** 2) * 3.4);
      const q = P([x, y, z]); ctx.fillStyle = `hsla(${190 + (x + W / 2) / W * 150},70%,66%,${.2 + .5 * j / 33})`; ctx.fillRect(q[0], q[1], 1.6, 1.6);
    }
    ctx.font = '500 14px "Hanken Grotesk",sans-serif'; ctx.textAlign = "center";
    for (const [node, x, z, a] of spot) {
      if (!explore && (node.tone === "ok" || narrow)) continue;
      const q = P([x, height(x, z, t) + a * 1.3 + .12, z]), c = TONE[node.tone]?.[1] || "242,243,245";
      ctx.strokeStyle = `rgba(${c},.55)`; ctx.lineWidth = 1; ctx.beginPath(); ctx.moveTo(q[0], q[1]); ctx.lineTo(q[0], q[1] - 26); ctx.stroke();
      ctx.fillStyle = node.tone === "ok" ? "rgba(242,243,245,.7)" : "#F2F3F5"; ctx.fillText(node.name, q[0], q[1] - 34);
    }
  });
  const onMove = e => {
    const r = canvas.getBoundingClientRect(); tx = ((e.clientX - r.left) / r.width - .5) * 2; ty = ((e.clientY - r.top) / r.height - .5) * 2;
    if (drag && explore) { yaw += (e.clientX - drag[0]) * .004; pitch = Math.max(.05, Math.min(1.35, pitch + (e.clientY - drag[1]) * .004)); drag = [e.clientX, e.clientY]; }
    stage.poke();
  };
  const onDown = e => {
    drag = [e.clientX, e.clientY]; if (!view) return; const r = canvas.getBoundingClientRect();
    ripples.push([(e.clientX - r.left - view.cx) / view.R, Math.max(-3, Math.min(3, (e.clientY - r.top - view.cy) / view.R / Math.sin(view.rx))), .01]); stage.poke(2.6);
  };
  const onUp = () => { drag = null; }, onWheel = e => { if (!explore) return; e.preventDefault(); zoom = Math.max(.6, Math.min(2.4, zoom * Math.exp(-e.deltaY * .001))); stage.poke(); };
  canvas.addEventListener("pointermove", onMove); canvas.addEventListener("pointerdown", onDown); addEventListener("pointerup", onUp); canvas.addEventListener("wheel", onWheel, { passive: false });
  return {
    get paused() { return stage.paused; }, pause: v => stage.pause(v),
    explore: v => { explore = v; if (!v) { zoom = 1; pitch = .40; yaw = 0; } stage.poke(); },
    destroy: () => { stage.destroy(); paint?.free(); back.remove(); removeEventListener("pointerup", onUp); },
  };
}
