// Marker ink: hand-drawn strokes drawn up to a length, for the Marker template.
// Stroke geometry (resample, Chaikin smoothing, arm wobble along the normal, overshot corners,
// bullet-nib ribbon) is adapted from Lemo-Opuscar's styles/marker-paper/demo/pen.js,
// Copyright (c) 2026 Lemomo (LemoLab), MIT License, https://github.com/lemomo-ai/lemo-opuscar
// (see tools/faceless/templates/LICENSE-lemo-opuscar-MIT.txt). Simplified: no density layers.
(function () {
  const { clamp, lerp, hash, vnoise } = F;
  const TAU = Math.PI * 2;
  let SEED = 11, BOIL = 0;

  function resample(p, step) {
    const o = [p[0], p[1]]; let carry = 0;
    for (let i = 2; i < p.length; i += 2) {
      const ax = p[i - 2], ay = p[i - 1], bx = p[i], by = p[i + 1], d = Math.hypot(bx - ax, by - ay);
      let s = step - carry;
      while (s <= d) { o.push(ax + (bx - ax) * s / d, ay + (by - ay) * s / d); s += step; }
      carry = d - (s - step);
    }
    const n = p.length;
    if (Math.hypot(o[o.length - 2] - p[n - 2], o[o.length - 1] - p[n - 1]) > step * .25) o.push(p[n - 2], p[n - 1]);
    return o;
  }
  function chaikin(p, it) {
    for (let k = 0; k < it; k++) {
      const o = [p[0], p[1]];
      for (let i = 0; i < p.length - 2; i += 2) {
        const ax = p[i], ay = p[i + 1], bx = p[i + 2], by = p[i + 3];
        o.push(ax * .75 + bx * .25, ay * .75 + by * .25, ax * .25 + bx * .75, ay * .25 + by * .75);
      }
      o.push(p[p.length - 2], p[p.length - 1]); p = o;
    }
    return p;
  }

  class Stroke {
    constructor(pts, o = {}) {
      this.color = o.color || 'black'; this.w = o.w ?? 9;
      this.seed = o.seed ?? (SEED += 7);
      const step = Math.max(2, this.w * .45);
      let p = resample(o.smooth ? chaikin(pts, o.smooth) : pts, step);
      const J = o.jitter ?? 1, wav = o.wav ?? 260;
      if (J > 0 && p.length > 4) {
        const q = p.slice(); let s = 0;
        for (let i = 0; i < p.length; i += 2) {
          const j = Math.min(i, p.length - 4), tx = p[j + 2] - p[j], ty = p[j + 3] - p[j + 1], tl = Math.hypot(tx, ty) || 1;
          if (i) s += Math.hypot(p[i] - p[i - 2], p[i + 1] - p[i - 1]);
          const off = J * (1.9 * ((vnoise(s / wav + this.seed * 7.31) - .5) * 2) + .35 * ((vnoise(s / 11 + this.seed * 3.1) - .5) * 2))
            + (BOIL ? .85 * ((vnoise(s / 70 + this.seed * 2.3 + BOIL * 17.1) - vnoise(s / 70 + this.seed * 2.3)) * 1.6) : 0);
          q[i] = p[i] - ty / tl * off; q[i + 1] = p[i + 1] + tx / tl * off;
        }
        p = q;
      }
      if (o.over && p.length > 4) {   // the hand runs a little past the corner
        const n = p.length, tx = p[n - 2] - p[n - 4], ty = p[n - 1] - p[n - 3], tl = Math.hypot(tx, ty) || 1;
        const hk = (hash(this.seed) - .5) * .5;
        for (let k = 1; k <= 4; k++) {
          const f = o.over * k / 4, a = hk * k / 4;
          p.push(p[n - 2] + (tx / tl * Math.cos(a) - ty / tl * Math.sin(a)) * f, p[n - 1] + (ty / tl * Math.cos(a) + tx / tl * Math.sin(a)) * f);
        }
      }
      this.pts = p;
      const n = p.length / 2; this.cum = new Array(n).fill(0);
      for (let i = 1; i < n; i++) this.cum[i] = this.cum[i - 1] + Math.hypot(p[2 * i] - p[2 * i - 2], p[2 * i + 1] - p[2 * i - 1]);
      this.len = this.cum[n - 1] || .001;
    }
    at(L) {
      const c = this.cum, p = this.pts; L = clamp(L, 0, this.len);
      let lo = 0, hi = c.length - 1; while (hi - lo > 1) { const m = (lo + hi) >> 1; if (c[m] < L) lo = m; else hi = m; }
      const u = (L - c[lo]) / ((c[hi] - c[lo]) || 1);
      return [lerp(p[2 * lo], p[2 * hi], u), lerp(p[2 * lo + 1], p[2 * hi + 1], u)];
    }
    get end() { const n = this.pts.length; return [this.pts[n - 2], this.pts[n - 1]]; }
  }

  // bullet-nib ribbon up to length upTo: soft touch-down, slight lift at the end
  function ribbon(ctx, s0, upTo) {
    let pts = s0.pts, cum = s0.cum;
    if (upTo < s0.len - .01) {
      let k = 0; while (k < cum.length - 1 && cum[k + 1] <= upTo) k++;
      const hd = s0.at(upTo);
      pts = pts.slice(0, 2 * (k + 1)); cum = cum.slice(0, k + 1);
      if (upTo - cum[k] > .3) { pts.push(hd[0], hd[1]); cum.push(upTo); }
    }
    const n = cum.length, w = s0.w;
    if (n < 2) { ctx.moveTo(pts[0] + w * .5, pts[1]); ctx.arc(pts[0], pts[1], w * .5, 0, TAU); return; }
    const Hh = [], nx = [], ny = [];
    for (let i = 0; i < n; i++) {
      const a = Math.max(0, i - 1), b = Math.min(n - 1, i + 1);
      const tx = pts[2 * b] - pts[2 * a], ty = pts[2 * b + 1] - pts[2 * a + 1], tl = Math.hypot(tx, ty) || 1;
      nx[i] = -ty / tl; ny[i] = tx / tl;
      const d = cum[i];
      const pr = Math.min(1, .86 + d / (w * 3)) * (1 - .1 * clamp((d - (s0.len - w * 2)) / (w * 2)));
      Hh[i] = w * .5 * pr * (.97 + .06 * vnoise(d / 31 + s0.seed));
    }
    ctx.moveTo(pts[0] + nx[0] * Hh[0], pts[1] + ny[0] * Hh[0]);
    for (let i = 1; i < n; i++) ctx.lineTo(pts[2 * i] + nx[i] * Hh[i], pts[2 * i + 1] + ny[i] * Hh[i]);
    const ae = Math.atan2(ny[n - 1], nx[n - 1]); ctx.arc(pts[2 * n - 2], pts[2 * n - 1], Hh[n - 1], ae, ae - Math.PI, true);
    for (let i = n - 2; i >= 0; i--) ctx.lineTo(pts[2 * i] - nx[i] * Hh[i], pts[2 * i + 1] - ny[i] * Hh[i]);
    const as = Math.atan2(-ny[0], -nx[0]); ctx.arc(pts[0], pts[1], Hh[0], as, as - Math.PI, true);
    ctx.closePath();
  }

  // draw a list of strokes in order: the first `progress` (0..1) of their total length
  function draw(ctx, strokes, progress, inks) {
    strokes = strokes.flat();
    const total = strokes.reduce((a, s) => a + s.len, 0);
    let left = clamp(progress) * total;
    for (const s of strokes) {
      if (left <= 0) break;
      const ink = inks[s.color] || inks.black;
      ctx.beginPath(); ribbon(ctx, s, Math.min(left, s.len));
      ctx.fillStyle = ink; ctx.fill();
      left -= s.len;
    }
  }

  const line = (x0, y0, x1, y1, o = {}) => {
    const d = Math.hypot(x1 - x0, y1 - y0) || 1, bow = (o.bow ?? .012) * d * (hash(SEED * 1.7) - .5) * 2;
    const mx = (x0 + x1) / 2, my = (y0 + y1) / 2, nx = -(y1 - y0) / d, ny = (x1 - x0) / d;
    return new Stroke([x0, y0, mx + nx * bow, my + ny * bow, x1, y1], { smooth: 2, ...o });
  };
  function arc(cx, cy, r, a0, a1, o = {}) {
    const n = Math.max(10, Math.ceil(Math.abs(a1 - a0) * r / 7)), p = [], ry = o.ry ?? r;
    for (let i = 0; i <= n; i++) { const a = lerp(a0, a1, i / n); p.push(cx + Math.cos(a) * r, cy + Math.sin(a) * ry); }
    return new Stroke(p, { wav: 300, ...o });
  }
  const circle = (cx, cy, r, o = {}) => { const a0 = o.a0 ?? -2.2; return arc(cx, cy, r, a0, a0 + TAU + (o.lap ?? .22), o); };
  function rect(x, y, w, h, o = {}) {
    const ov = o.over ?? 7;
    return [line(x, y, x + w, y, { ...o, over: ov }), line(x + w, y, x + w, y + h, { ...o, over: ov }),
            line(x + w, y + h, x, y + h, { ...o, over: ov }), line(x, y + h, x, y, { ...o, over: ov })];
  }
  function arrow(x0, y0, x1, y1, o = {}) {
    const sh = line(x0, y0, x1, y1, { over: 0, ...o });
    const [ex, ey] = sh.end, [px, py] = sh.at(sh.len - 24), a = Math.atan2(ey - py, ex - px), hl = o.head ?? 30, sp = 2.6;
    const q = { ...o, bow: 0, jitter: .4 };
    return [sh, line(ex + Math.cos(a + sp) * hl, ey + Math.sin(a + sp) * hl, ex, ey, q),
            line(ex, ey, ex + Math.cos(a - sp) * hl * .95, ey + Math.sin(a - sp) * hl * .95, q)];
  }
  // parallel hatch strokes filling an axis-aligned box (a marker "fill")
  function hatch(x, y, w, h, o = {}) {
    const sp = o.spacing ?? 16, out = [];
    for (let d = sp * .5; d < w + h; d += sp) {
      const x0 = x + Math.max(0, d - h), y0 = y + Math.min(h, d);
      const x1 = x + Math.min(w, d), y1 = y + Math.max(0, d - w);
      if (Math.hypot(x1 - x0, y1 - y0) > 8) out.push(line(x0 + 3, y0 - 3, x1 - 3, y1 + 3, { w: o.w ?? 7, jitter: .3, bow: 0, ...o }));
    }
    return out;
  }

  window.INK = {
    Stroke, draw, line, arc, circle, rect, arrow, hatch,
    reseed: s => { SEED = s; }, setBoil: b => { BOIL = b; },
  };
})();
