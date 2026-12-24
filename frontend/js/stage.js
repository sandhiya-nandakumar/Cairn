// Shared canvas loop: device-pixel sizing, pause, off-screen sleep, reduced motion.
export const rot = ([x, y, z], a, b) => {
  const cb = Math.cos(b), sb = Math.sin(b), x1 = x * cb + z * sb, z1 = -x * sb + z * cb, ca = Math.cos(a), sa = Math.sin(a);
  return [x1, y * ca - z1 * sa, y * sa + z1 * ca];
};
export const mix = (a, b, t) => a.map((v, i) => v + (b[i] - v) * t);

export function makeStage(canvas, draw) {
  const ctx = canvas.getContext("2d"), still = matchMedia("(prefers-reduced-motion: reduce)").matches;
  let w = 0, h = 0, raf = 0, last = 0, t = 0, paused = still, visible = true, wake = 0;
  const frame = now => {
    raf = 0; const dt = Math.min(.05, (now - last) / 1000 || .016); last = now;
    if (!paused || wake > 0) { t += paused ? 0 : dt; wake -= dt; draw(ctx, w, h, dt, t); }
    if (visible && (!paused || wake > 0)) raf = requestAnimationFrame(frame);
  };
  const go = () => { if (!raf && visible) { last = performance.now(); raf = requestAnimationFrame(frame); } };
  const poke = (s = .4) => { wake = Math.max(wake, s); go(); };
  const size = () => {
    const d = Math.min(devicePixelRatio || 1, 2); w = canvas.clientWidth; h = canvas.clientHeight;
    canvas.width = w * d; canvas.height = h * d; ctx.setTransform(d, 0, 0, d, 0, 0); poke(1);
  };
  const ro = new ResizeObserver(size); ro.observe(canvas);
  const io = new IntersectionObserver(e => { visible = e[0].isIntersecting; go(); }); io.observe(canvas);
  size();
  return { get paused() { return paused; }, pause(v) { paused = v; poke(); }, poke, destroy() { visible = false; cancelAnimationFrame(raf); ro.disconnect(); io.disconnect(); } };
}
