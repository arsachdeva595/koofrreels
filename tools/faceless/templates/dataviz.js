// Data story template: editorial charts on warm dotted paper. Serif titles, mono labels and
// axes, blue for context, one red for the point, and a hand-written note on the value that matters.
(function () {
  const { W, H, clamp, lerp, seg, ease, fit, numberParts, fmt, hash } = F;
  const ST = REEL.style || {};
  const RED = ST.accent || '#C8323C', BLUE = '#2F6FA8', BLUE2 = '#9EC0DE', INK = '#2A2622', MUTE = '#7A7066',
        BG = '#F4EFE6', DOT = '#D8D0C2', HI = 'rgba(200,50,60,.16)';
  const X0 = 80, XW = 920;
  const serif = (s, wt = 600) => `${wt} ${s}px News`, mono = s => `${s}px Mono`, monoM = s => `${s}px MonoM`, hand = s => `${s}px HandB`;
  const BAND0 = 440, BAND1 = 1390;
  const centre = h => BAND0 + Math.max(0, (BAND1 - BAND0 - h) / 2);
  const cueAt = (s, i, from, step = .5) => Math.max(0, (s.cues && s.cues[i] != null) ? s.cues[i] - s.t0 : from + i * step);

  const paper = document.createElement('canvas'); paper.width = W; paper.height = H;
  (function bake() {
    const c = paper.getContext('2d');
    c.fillStyle = BG; c.fillRect(0, 0, W, H);
    c.fillStyle = DOT;
    for (let y = 18; y < H; y += 36) for (let x = 18; x < W; x += 36) { c.beginPath(); c.arc(x, y, 1.6, 0, 6.3); c.fill(); }
    c.strokeStyle = 'rgba(150,130,100,.05)'; c.lineWidth = 1.2;
    for (let k = 0; k < 400; k++) {
      const x = hash(k * 2.7) * W, y = hash(k * 5.3) * H, a = hash(k) * 6.28, l = 10 + hash(k * 9) * 30;
      c.beginPath(); c.moveTo(x, y); c.quadraticCurveTo(x + 8, y + 6, x + Math.cos(a) * l, y + Math.sin(a) * l); c.stroke();
    }
  })();

  // serif text with accent words in red over a highlighter swipe
  function setText(ctx, L, x, y, lt, at, wt, color = INK) {
    const lh = L.size * 1.12;
    L.lines.forEach((ln, i) => {
      const p = ease.out3(seg(lt, at + i * .09, at + i * .09 + .45));
      if (p <= 0) return;
      const by = y + L.size * .85 + i * lh;
      ctx.globalAlpha = p;
      ctx.font = serif(L.size, wt);
      const acc = ln.words.filter(w => w.accent);
      if (acc.length) {
        const hp = ease.io3(seg(lt, at + .5 + i * .09, at + .95 + i * .09));
        const a = acc[0].x - 8, b = acc[acc.length - 1].x + acc[acc.length - 1].w + 8;
        ctx.fillStyle = HI; ctx.fillRect(x + a, by - L.size * .62, (b - a) * hp, L.size * .78);
      }
      for (const w of ln.words) { ctx.fillStyle = w.accent ? RED : color; ctx.fillText(w.text, x + w.x, by + (1 - p) * 24); }
      ctx.globalAlpha = 1;
    });
    return y + L.lines.length * lh;
  }
  const lay = (ctx, text, sizes, lines, wt = 600, maxW = XW) => fit(ctx, String(text ?? ''), s => serif(s, wt), sizes, maxW, lines);
  const titleL = (ctx, s) => lay(ctx, s.text, [84, 76, 68, 60], 3);
  const titleH = (ctx, s) => s.text ? titleL(ctx, s).lines.length * titleL(ctx, s).size * 1.12 + 50 : 0;
  function titleBlock(ctx, s, lt, y) { return s.text ? setText(ctx, titleL(ctx, s), X0, y, lt, .05, 600) + 50 : y; }

  // hand-written note with a curved leader to (tx, ty)
  function note(ctx, text, x, y, tx, ty, p, size = 66) {
    if (p <= 0) return;
    ctx.font = hand(size); ctx.fillStyle = RED; ctx.strokeStyle = RED; ctx.lineWidth = 4; ctx.lineCap = 'round';
    const shown = text.slice(0, Math.ceil(clamp(p * 1.6) * text.length));
    ctx.fillText(shown, x, y);
    const lp = clamp((p - .45) / .55);
    if (lp > 0) {
      const sx = x + ctx.measureText(text).width + 14, sy = y - size * .35, cx = (sx + tx) / 2 + 60, cy = (sy + ty) / 2;
      ctx.beginPath();
      for (let i = 0; i <= 20 * lp; i++) {
        const u = i / 20, qx = (1 - u) * (1 - u) * sx + 2 * u * (1 - u) * cx + u * u * tx, qy = (1 - u) * (1 - u) * sy + 2 * u * (1 - u) * cy + u * u * ty;
        i ? ctx.lineTo(qx, qy) : ctx.moveTo(qx, qy);
      }
      ctx.stroke();
    }
  }
  function ring(ctx, x, y, r, p) {
    if (p <= 0) return;
    ctx.strokeStyle = RED; ctx.lineWidth = 4;
    ctx.beginPath(); ctx.arc(x, y, r, -1.9, -1.9 + 6.6 * p); ctx.stroke();
  }

  function kicker(ctx, s, lt) {
    if (!s.kicker) return;
    ctx.globalAlpha = ease.out3(seg(lt, 0, .4));
    ctx.font = monoM(32); ctx.fillStyle = MUTE; ctx.letterSpacing = '2px';
    ctx.fillText(String(s.kicker).toUpperCase(), X0, 372); ctx.letterSpacing = '0px';
    ctx.globalAlpha = 1;
  }
  function brand(ctx) {
    const b = ST.brand_mark; if (!b) return;
    ctx.font = monoM(32); ctx.fillStyle = INK; ctx.textAlign = 'right';
    ctx.fillText(b.toUpperCase(), W - X0, 372); ctx.textAlign = 'left';
    ctx.fillStyle = RED; ctx.beginPath(); ctx.arc(W - X0 - ctx.measureText(b.toUpperCase()).width - 22, 361, 8, 0, 6.3); ctx.fill();
  }

  const P = {};
  P.statement = (ctx, s, lt) => {
    const L = lay(ctx, s.text, [128, 116, 104, 94, 84, 76], 7, 600);
    setText(ctx, L, X0, centre(L.lines.length * L.size * 1.12), lt, .1, 600);
  };

  P.number = (ctx, s, lt) => {
    const n = numberParts(s.display, s.value), land = cueAt(s, 0, .4);
    const full = `${n.pre}${fmt(n.v, n.dec)}${n.post}`;
    let size = 300; ctx.font = serif(size, 500);
    while (ctx.measureText(full).width > XW && size > 120) { size -= 10; ctx.font = serif(size, 500); }
    let y = titleBlock(ctx, s, lt, centre(titleH(ctx, s) + size + (s.label ? 200 : 40)));
    const p = ease.out3(seg(lt, land, land + 1.2));
    ctx.font = serif(size, 500); ctx.fillStyle = INK; ctx.globalAlpha = clamp(p * 4);
    ctx.fillText(`${n.pre}${fmt(n.v * p, n.dec)}${n.post}`, X0 - 6, y + size * .82);
    ctx.globalAlpha = 1;
    const ry = y + size + 10;
    ctx.fillStyle = INK; ctx.fillRect(X0, ry, XW * ease.io3(seg(lt, land + .2, land + .8)), 3);
    if (s.label) {
      const L = lay(ctx, s.label, [50, 44, 40], 3, 400);
      setText(ctx, L, X0, ry + 30, lt, land + .5, 400, MUTE);
    }
  };

  P.compare = (ctx, s, lt) => {
    const items = s.items || [], n = items.length, vals = items.map(it => numberParts(it.display, it.value).v), mx = Math.max(...vals, 1e-9);
    const rowH = n <= 2 ? 250 : 190, bh = n <= 2 ? 110 : 84;
    let y = titleBlock(ctx, s, lt, centre(titleH(ctx, s) + n * rowH + (s.result ? 200 : 0)));
    const ax = X0, aw = XW - 170;
    ctx.fillStyle = INK; ctx.fillRect(ax, y, 3, n * rowH * ease.io3(seg(lt, .2, .6)));
    let lastEnd = [ax, y];
    items.forEach((it, i) => {
      const t0 = cueAt(s, i, .4), last = i === n - 1, ry = y + i * rowH;
      const p = ease.out3(seg(lt, t0, t0 + .9));
      ctx.font = monoM(32); ctx.fillStyle = MUTE; ctx.globalAlpha = clamp(p * 4);
      ctx.fillText(String(it.label || '').toUpperCase(), ax + 20, ry + 50); ctx.globalAlpha = 1;
      const w = Math.max(10, aw * vals[i] / mx) * p;
      ctx.fillStyle = last ? RED : (i % 2 ? BLUE2 : BLUE);
      ctx.fillRect(ax + 3, ry + 72, w, bh);
      const np = numberParts(it.display, it.value);
      ctx.font = monoM(44); ctx.fillStyle = last ? RED : INK;
      if (p > 0) ctx.fillText(`${np.pre}${fmt(np.v * p, np.dec)}${np.post}`, ax + 20 + w, ry + 72 + bh / 2 + 15);
      if (last) lastEnd = [ax + 3 + w, ry + 72];
    });
    if (s.result) {
      const t0 = cueAt(s, n, .4) + .3, p = ease.out3(seg(lt, t0, t0 + .9));
      ctx.font = hand(130); const rw = ctx.measureText(s.result).width;
      const ny = y + n * rowH + 170, nx = Math.max(X0 + 40, Math.min(lastEnd[0] - rw - 140, W - X0 - rw));
      note(ctx, s.result, nx, ny, lastEnd[0] - 30, lastEnd[1] + bh + 14, p, 130);
    }
  };

  P.steps = (ctx, s, lt) => {
    const items = s.items || [], n = items.length, gap = Math.min(220, 820 / Math.max(1, n));
    let y = titleBlock(ctx, s, lt, centre(titleH(ctx, s) + n * gap));
    items.forEach((it, i) => {
      const t0 = cueAt(s, i, .4), ry = y + i * gap, p = ease.out3(seg(lt, t0, t0 + .6));
      ctx.globalAlpha = p;
      ctx.font = monoM(46); ctx.fillStyle = i === n - 1 ? RED : BLUE;
      ctx.fillText(String(i + 1).padStart(2, '0'), X0, ry + 62);
      const L = lay(ctx, String(it.text ?? it), [64, 56, 50], 2, 500, XW - 150);
      ctx.font = serif(L.size, 500); ctx.fillStyle = INK;
      L.lines.forEach((ln, j) => ln.words.forEach(w => { ctx.fillStyle = w.accent ? RED : INK; ctx.fillText(w.text, X0 + 130 + w.x + (1 - p) * 30, ry + 62 + j * L.size * 1.1); }));
      ctx.strokeStyle = DOT; ctx.lineWidth = 3; ctx.setLineDash([2, 12]);
      ctx.beginPath(); ctx.moveTo(X0, ry + gap - 40); ctx.lineTo(X0 + XW * p, ry + gap - 40); ctx.stroke(); ctx.setLineDash([]);
      ctx.globalAlpha = 1;
    });
  };

  P.timeline = (ctx, s, lt) => {
    const items = s.items || [], n = items.length, gap = Math.min(240, 820 / Math.max(1, n));
    let y = titleBlock(ctx, s, lt, centre(titleH(ctx, s) + n * gap));
    const lx = X0 + 200;
    ctx.fillStyle = INK; ctx.fillRect(lx, y, 3, (n - 1) * gap * ease.io3(seg(lt, .2, .2 + n * .4)) + 20);
    items.forEach((it, i) => {
      const t0 = cueAt(s, i, .5), ry = y + i * gap, p = ease.out3(seg(lt, t0, t0 + .6)), last = i === n - 1;
      ctx.globalAlpha = p;
      ctx.font = monoM(44); ctx.fillStyle = last ? RED : BLUE; ctx.textAlign = 'right';
      ctx.fillText(String(it.when || ''), lx - 36, ry + 30); ctx.textAlign = 'left';
      ctx.fillStyle = last ? RED : BLUE; ctx.beginPath(); ctx.arc(lx + 1.5, ry + 15, 15 * p, 0, 6.3); ctx.fill();
      const L = lay(ctx, String(it.text || ''), [54, 48, 42], 2, 500, XW - 260);
      ctx.font = serif(L.size, 500); ctx.fillStyle = INK;
      L.lines.forEach((ln, j) => ctx.fillText(ln.words.map(w => w.text).join(' '), lx + 44 + (1 - p) * 30, ry + 32 + j * L.size * 1.1));
      ctx.globalAlpha = 1;
      if (last) ring(ctx, lx + 1.5, ry + 15, 34, ease.io3(seg(lt, t0 + .5, t0 + 1)));
    });
  };

  P.trend = (ctx, s, lt) => {
    const items = s.items || [], n = items.length;
    if (n < 2) return P.statement(ctx, s, lt);
    const vals = items.map(it => numberParts(it.display, it.value).v);
    const raw = (Math.max(...vals) - Math.min(0, ...vals)) / 4 || 1, mag = Math.pow(10, Math.floor(Math.log10(raw)));
    const step = [1, 2, 2.5, 5, 10].map(m => m * mag).find(v => v >= raw);
    const lo = Math.floor(Math.min(0, ...vals) / step) * step, hi = lo + Math.max(4, Math.ceil((Math.max(...vals) - lo) / step)) * step;
    const gh = 560;
    let y = titleBlock(ctx, s, lt, centre(titleH(ctx, s) + gh + 180)) + 70;
    const gx = X0 + 110, gw = XW - 180;
    const px = i => gx + gw * i / (n - 1), py = v => y + gh - gh * (v - lo) / ((hi - lo) || 1);
    const gp = ease.out3(seg(lt, .2, .7));
    ctx.globalAlpha = gp;
    ctx.font = mono(28); ctx.fillStyle = MUTE; ctx.textAlign = 'right';
    for (let k = 0, v = lo; v <= hi + step * 1e-6; k++, v = lo + k * step) {
      const yy = py(v);
      ctx.strokeStyle = k ? 'rgba(42,38,34,.12)' : INK; ctx.lineWidth = k ? 2 : 3;
      ctx.beginPath(); ctx.moveTo(gx - 10, yy); ctx.lineTo(gx + gw + 20, yy); ctx.stroke();
      ctx.fillText(fmt(v, step < 1 ? 1 : 0), gx - 24, yy + 10);
    }
    ctx.textAlign = 'center';
    items.forEach((it, i) => { if (i === 0 || i === n - 1 || n <= 7) ctx.fillText(String(it.label || ''), px(i), y + gh + 50); });
    ctx.textAlign = 'left'; ctx.globalAlpha = 1;
    const tEnd = Math.max(1.4, cueAt(s, n - 1, .7 + (n - 1) * .25, 0));
    const lp = seg(lt, .7, tEnd) * (n - 1);
    ctx.strokeStyle = INK; ctx.lineWidth = 5; ctx.lineJoin = 'round';
    ctx.beginPath(); ctx.moveTo(px(0), py(vals[0]));
    for (let i = 1; i <= Math.floor(lp) && i < n; i++) ctx.lineTo(px(i), py(vals[i]));
    const fi = Math.floor(lp);
    if (fi < n - 1) { const u = lp - fi; ctx.lineTo(lerp(px(fi), px(fi + 1), u), lerp(py(vals[fi]), py(vals[fi + 1]), u)); }
    ctx.stroke();
    for (let i = 0; i < n && i <= lp + 1e-6; i++) {
      const last = i === n - 1;
      ctx.fillStyle = BG; ctx.strokeStyle = INK; ctx.lineWidth = 3;
      ctx.beginPath(); ctx.arc(px(i), py(vals[i]), last ? 16 : 12, 0, 6.3);
      ctx.fillStyle = last ? RED : lerp(0, 1, i / (n - 1)) > .6 ? '#E9A39A' : BLUE2; ctx.fill(); ctx.stroke();
    }
    const np = ease.out3(seg(lt, tEnd + .2, tEnd + 1.2));
    const hv = String(items[n - 1].display || items[n - 1].value || '');
    ring(ctx, px(n - 1), py(vals[n - 1]), 34, np);
    note(ctx, hv, Math.max(X0, px(n - 1) - 460), Math.max(y - 20, py(vals[n - 1]) - 70), px(n - 1) - 38, py(vals[n - 1]) - 12, np, 96);
  };

  function caption(ctx, t) {
    const c = F.captionAt(t); if (!c) return;
    ctx.font = monoM(50);
    const tw = ctx.measureText(c.text).width, w = tw + 64, x = (W - w) / 2, y = 1474;
    ctx.fillStyle = INK; ctx.fillRect(x, y, w, 92);
    ctx.fillStyle = BG; ctx.textAlign = 'center'; ctx.fillText(c.text, W / 2, y + 62); ctx.textAlign = 'left';
  }

  const FADE = .32;
  function scene(ctx, k, t) {
    const s = REEL.scenes[k], lt = t - s.t0;
    const z = 1 + .03 * clamp(lt / Math.max(1, s.t1 - s.t0));   // slow push-in: a held chart is never frozen
    ctx.translate(W / 2, 900); ctx.scale(z, z); ctx.translate(-W / 2, -900);
    kicker(ctx, s, lt);
    (P[s.type] || P.statement)(ctx, s, lt);
  }
  const offA = document.createElement('canvas'), offB = document.createElement('canvas');
  offA.width = offB.width = W; offA.height = offB.height = H;
  function layer(cv, k, t) {
    const c = cv.getContext('2d'); c.setTransform(1, 0, 0, 1, 0, 0); c.clearRect(0, 0, W, H);
    c.textBaseline = 'alphabetic'; c.save(); scene(c, k, t); c.restore(); return cv;
  }
  function frame(ctx, t) {
    const { k, lt } = F.sceneAt(t);
    ctx.drawImage(paper, 0, 0);
    brand(ctx);
    ctx.textBaseline = 'alphabetic';
    if (k > 0 && lt < FADE) {                  // old scene drifts up and fades as the new one arrives
      const e = ease.io3(lt / FADE), p = REEL.scenes[k - 1];
      ctx.globalAlpha = 1 - e; ctx.drawImage(layer(offA, k - 1, p.t1 - 1e-3), 0, -40 * e);
      ctx.globalAlpha = e; ctx.drawImage(layer(offB, k, t), 0, 0);
      ctx.globalAlpha = 1;
    } else scene(ctx, k, t);
    caption(ctx, t);
  }
  F.boot(frame);
})();
