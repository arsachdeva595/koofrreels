// Swiss template: flat grid, heavy grotesk set flush left in lowercase, one signal red.
// Everything enters on a hard ease-out and lands on the word that says it. A red disc travels
// between scenes; scenes change with a red panel wipe.
(function () {
  const { W, H, clamp, lerp, seg, ease, fit, numberParts, fmt } = F;
  const ST = REEL.style || {};
  const RED = ST.accent || '#E30613', INK = '#111111', BG = '#EFEEE9', GRID = '#DCDAD3', GREY = '#CFCDC6';
  const X0 = 70, XW = 940;
  const f = (wt, s) => `${wt} ${s}px Archivo`;
  const lower = s => String(s ?? '').toLowerCase();
  const BAND0 = 430, BAND1 = 1400;
  const centre = h => BAND0 + Math.max(0, (BAND1 - BAND0 - h) / 2);

  function grid(ctx) {
    ctx.fillStyle = BG; ctx.fillRect(0, 0, W, H);
    ctx.strokeStyle = GRID; ctx.lineWidth = 2;
    for (let i = 0; i <= 6; i++) { const x = X0 + XW * i / 6; ctx.beginPath(); ctx.moveTo(x, 0); ctx.lineTo(x, H); ctx.stroke(); }
    for (let y = 300; y < H; y += 160) { ctx.beginPath(); ctx.moveTo(0, y); ctx.lineTo(W, y); ctx.stroke(); }
  }

  // the disc: a target per scene type, eased between scenes, breathing slowly
  const DISC = {   // [x, y, r] in free space for each scene type (content sits flush left)
    statement: [1040, 1430, 190], number: [990, 1390, 150], compare: [1060, 1300, 130], steps: [1090, 570, 100],
    timeline: [1090, 570, 100], trend: [930, 690, 70],
  };
  function disc(ctx, t) {
    const { k, s, lt } = F.sceneAt(t);
    const to = DISC[s.type] || DISC.statement, from = k > 0 ? (DISC[REEL.scenes[k - 1].type] || DISC.statement) : to;
    const e = ease.io3(seg(lt, 0, .55));
    const r = lerp(from[2], to[2], e) * (1 + .03 * Math.sin(t * 1.7));
    ctx.fillStyle = RED;
    ctx.beginPath(); ctx.arc(lerp(from[0], to[0], e), lerp(from[1], to[1], e), r, 0, 6.3); ctx.fill();
  }

  // lines slide up out of a mask, one after another
  function setLines(ctx, L, x, y, lt, at, wt, size, color = INK, stagger = .07) {
    const lh = size * .95;
    L.lines.forEach((ln, i) => {
      const p = ease.outExpo(seg(lt, at + i * stagger, at + i * stagger + .5));
      if (p <= 0) return;
      const by = y + size * .82 + i * lh;
      ctx.save();
      ctx.beginPath(); ctx.rect(0, by - size * .95, W, size * 1.25); ctx.clip();
      ctx.translate(0, (1 - p) * size * 1.1);
      ctx.font = f(wt, size);
      for (const w of ln.words) { ctx.fillStyle = w.accent ? RED : color; ctx.fillText(w.text, x + w.x, by); }
      ctx.restore();
    });
    return y + L.lines.length * lh;
  }
  function layout(ctx, text, wt, sizes, lines, maxW = XW) {
    ctx.letterSpacing = '-2px';
    return fit(ctx, lower(text), s => f(wt, s), sizes, maxW, lines);
  }

  function kicker(ctx, s, lt) {
    if (!s.kicker) return;
    const p = ease.outExpo(seg(lt, .05, .5));
    ctx.fillStyle = INK; ctx.fillRect(X0, 352, 60 * p, 8);
    ctx.font = f(700, 34); ctx.letterSpacing = '3px';
    ctx.globalAlpha = p; ctx.fillText(String(s.kicker).toUpperCase(), X0 + 80, 368); ctx.globalAlpha = 1;
    ctx.letterSpacing = '0px';
  }
  function brand(ctx, t) {
    const b = ST.brand_mark; if (!b) return;
    ctx.font = f(800, 40); ctx.letterSpacing = '1px'; ctx.textAlign = 'right'; ctx.fillStyle = INK;
    ctx.fillText(b.toUpperCase(), W - X0, 370); ctx.textAlign = 'left';
    const n = REEL.scenes.length, { k } = F.sceneAt(t);
    ctx.fillStyle = RED; ctx.fillRect(W - X0 - ctx.measureText(b.toUpperCase()).width - 30, 342, 16, 16);
    ctx.font = f(500, 26); ctx.fillStyle = INK; ctx.textAlign = 'right';
    ctx.fillText(`${String(k + 1).padStart(2, '0')}/${String(n).padStart(2, '0')}`, W - X0, 406); ctx.textAlign = 'left';
    ctx.letterSpacing = '0px';
  }
  const cueAt = (s, i, from, step = .5) => Math.max(0, (s.cues && s.cues[i] != null) ? s.cues[i] - s.t0 : from + i * step);

  const P = {};
  P.statement = (ctx, s, lt) => {
    const L = layout(ctx, s.text, 800, [168, 150, 134, 120, 106, 94, 84], 7);
    setLines(ctx, L, X0, centre(L.lines.length * L.size * .95), lt, .08, 800, L.size);
  };

  function titleBlock(ctx, s, lt, y) {
    if (!s.text) return y;
    const L = layout(ctx, s.text, 800, [96, 86, 76, 68], 2);
    return setLines(ctx, L, X0, y, lt, .05, 800, L.size) + 40;
  }
  const titleH = (ctx, s) => s.text ? layout(ctx, s.text, 800, [96, 86, 76, 68], 2).lines.length * 88 + 40 : 0;

  P.number = (ctx, s, lt) => {
    const n = numberParts(s.display, s.value), land = cueAt(s, 0, .4);
    const full = `${n.pre}${fmt(n.v, n.dec)}${n.post}`;
    let size = 360; ctx.letterSpacing = '-8px'; ctx.font = f(900, size);
    while (ctx.measureText(full).width > XW && size > 140) { size -= 10; ctx.font = f(900, size); }
    let y = centre(titleH(ctx, s) + size + (s.label ? 220 : 0));
    y = titleBlock(ctx, s, lt, y);
    const p = ease.outExpo(seg(lt, land, land + 1.1));
    const shown = `${n.pre}${fmt(n.v * p, n.dec)}${n.post}`;
    ctx.save(); ctx.beginPath(); ctx.rect(0, y, W, size * 1.05); ctx.clip();
    ctx.font = f(900, size); ctx.letterSpacing = '-8px'; ctx.fillStyle = INK;
    ctx.fillText(shown, X0 - 8, y + size * .86 + (1 - ease.outExpo(seg(lt, land - .1, land + .35))) * size);
    ctx.restore(); ctx.letterSpacing = '0px';
    const ry = y + size + 30;
    ctx.fillStyle = RED; ctx.fillRect(X0, ry, XW * ease.outExpo(seg(lt, land + .3, land + .9)), 14);
    if (s.label) { const L = layout(ctx, s.label, 600, [58, 50, 44], 3); setLines(ctx, L, X0, ry + 44, lt, land + .5, 600, L.size); }
  };

  P.compare = (ctx, s, lt) => {
    const items = s.items || [], n = items.length, vals = items.map(it => numberParts(it.display, it.value).v), mx = Math.max(...vals, 1e-9);
    const rowH = n <= 2 ? 290 : 210;
    let y = titleBlock(ctx, s, lt, centre(titleH(ctx, s) + n * rowH + (s.result ? 260 : 0)));
    items.forEach((it, i) => {
      const t0 = cueAt(s, i, .4), last = i === n - 1, ry = y + i * rowH;
      const p = ease.outExpo(seg(lt, t0, t0 + .8));
      ctx.font = f(700, 34); ctx.letterSpacing = '3px'; ctx.fillStyle = INK; ctx.globalAlpha = clamp(p * 3);
      ctx.fillText(String(it.label || '').toUpperCase(), X0, ry + 34); ctx.globalAlpha = 1; ctx.letterSpacing = '0px';
      const w = Math.max(18, XW * vals[i] / mx) * p, bh = n <= 2 ? 150 : 110;
      ctx.fillStyle = GREY; ctx.fillRect(X0, ry + 56, XW, bh);
      ctx.fillStyle = last ? RED : INK; ctx.fillRect(X0, ry + 56, w, bh);
      const np = numberParts(it.display, it.value), v = `${np.pre}${fmt(np.v * p, np.dec)}${np.post}`;
      ctx.font = f(800, n <= 2 ? 92 : 70); ctx.letterSpacing = '-2px';
      const vw = ctx.measureText(v).width, inside = w > vw + 60;
      ctx.fillStyle = inside ? (last ? '#fff' : BG) : INK;
      if (p > 0) ctx.fillText(v, inside ? X0 + w - vw - 28 : X0 + w + 24, ry + 56 + bh / 2 + (n <= 2 ? 32 : 25));
      ctx.letterSpacing = '0px';
    });
    if (s.result) {
      const t0 = cueAt(s, n, .4) + .2, size = 230;
      ctx.save(); ctx.beginPath(); ctx.rect(0, y + n * rowH + 10, W, size); ctx.clip();
      ctx.font = f(900, size); ctx.letterSpacing = '-8px'; ctx.fillStyle = RED;
      ctx.fillText(lower(s.result), X0 - 6, y + n * rowH + size * .84 + (1 - ease.outExpo(seg(lt, t0, t0 + .5))) * size);
      ctx.restore(); ctx.letterSpacing = '0px';
    }
  };

  P.steps = (ctx, s, lt) => {
    const items = s.items || [], n = items.length, gap = Math.min(250, 860 / Math.max(1, n));
    let y = titleBlock(ctx, s, lt, centre(titleH(ctx, s) + n * gap));
    items.forEach((it, i) => {
      const t0 = cueAt(s, i, .4), ry = y + i * gap, p = ease.outExpo(seg(lt, t0, t0 + .6));
      if (p <= 0) return;
      ctx.fillStyle = INK; ctx.fillRect(X0, ry, XW * p, 4);
      ctx.save(); ctx.beginPath(); ctx.rect(0, ry + 6, W, gap - 6); ctx.clip();
      const dy = (1 - p) * gap * .6;
      ctx.font = f(900, 120); ctx.letterSpacing = '-4px'; ctx.fillStyle = i === n - 1 ? RED : INK;
      ctx.fillText(String(i + 1).padStart(2, '0'), X0 - 4, ry + 118 + dy);
      ctx.letterSpacing = '0px';
      const L = layout(ctx, String(it.text ?? it), 700, [66, 58, 50], 2, XW - 220);
      ctx.font = f(700, L.size); ctx.fillStyle = INK;
      L.lines.forEach((ln, j) => ln.words.forEach(w => { ctx.fillStyle = w.accent ? RED : INK; ctx.fillText(w.text, X0 + 220 + w.x, ry + 30 + L.size + j * L.size * 1.02 + dy); }));
      ctx.restore();
    });
  };

  P.timeline = (ctx, s, lt) => {
    const items = s.items || [], n = items.length, gap = Math.min(250, 860 / Math.max(1, n));
    let y = titleBlock(ctx, s, lt, centre(titleH(ctx, s) + n * gap));
    items.forEach((it, i) => {
      const t0 = cueAt(s, i, .4), ry = y + i * gap, p = ease.outExpo(seg(lt, t0, t0 + .6)), last = i === n - 1;
      if (p <= 0) return;
      ctx.fillStyle = last ? RED : INK; ctx.fillRect(X0, ry, 26, (gap - 30) * p);
      ctx.save(); ctx.beginPath(); ctx.rect(X0 + 50, ry - 10, W, gap); ctx.clip(); ctx.globalAlpha = clamp(p * 2);
      const dx = (1 - p) * -120;
      ctx.font = f(900, 112); ctx.letterSpacing = '-4px'; ctx.fillStyle = last ? RED : INK;
      ctx.fillText(String(it.when || ''), X0 + 60 + dx, ry + 96);
      ctx.letterSpacing = '0px';
      const L = layout(ctx, String(it.text || ''), 600, [54, 48, 42], 2, XW - 80);
      ctx.font = f(600, L.size); ctx.fillStyle = INK;
      L.lines.forEach((ln, j) => ctx.fillText(ln.words.map(w => w.text).join(' '), X0 + 64 + dx, ry + 150 + j * L.size * 1.05));
      ctx.restore();
    });
  };

  P.trend = (ctx, s, lt) => {
    const items = s.items || [], n = items.length;
    if (n < 2) return P.statement(ctx, s, lt);
    const vals = items.map(it => numberParts(it.display, it.value).v), mx = Math.max(...vals, 1e-9);
    const gh = 560;
    let y = titleBlock(ctx, s, lt, centre(titleH(ctx, s) + gh + 220));
    const gap = 14, bw = (XW - gap * (n - 1)) / n, base = Math.min(y + 170 + gh, 1380);
    const last = n - 1, tEnd = cueAt(s, last, .4 + (n - 1) * .15, 0);
    items.forEach((it, i) => {
      const t0 = Math.min(cueAt(s, i, .4, .15), .4 + i * (Math.max(.4, tEnd - .4) / n));
      const p = ease.outExpo(seg(lt, t0, t0 + .7)), h = gh * vals[i] / mx * p;
      ctx.fillStyle = i === last ? RED : INK;
      ctx.fillRect(X0 + i * (bw + gap), base - h, bw, h);
      ctx.font = f(600, 30); ctx.fillStyle = INK; ctx.textAlign = 'center';
      ctx.fillText(String(it.label || ''), X0 + i * (bw + gap) + bw / 2, base + 46); ctx.textAlign = 'left';
    });
    const hv = String(items[last].display || items[last].value || ''), p = ease.outExpo(seg(lt, tEnd + .3, tEnd + .9));
    ctx.font = f(900, 150); ctx.letterSpacing = '-6px'; ctx.fillStyle = RED; ctx.globalAlpha = p;
    ctx.fillText(hv, X0 - 4, y + 150); ctx.globalAlpha = 1; ctx.letterSpacing = '0px';
  };

  function caption(ctx, t) {
    const c = F.captionAt(t); if (!c) return;
    ctx.font = f(800, 60); ctx.letterSpacing = '-1px';
    const tw = ctx.measureText(c.text).width, y = 1470;
    ctx.fillStyle = INK; ctx.fillRect(X0, y, tw + 60, 96);
    ctx.fillStyle = RED; ctx.fillRect(X0, y, 12, 96);
    ctx.fillStyle = '#fff'; ctx.fillText(c.text, X0 + 34, y + 68);
    ctx.letterSpacing = '0px';
  }

  const WIPE = .34;
  function frame(ctx, t) {
    const { k, s, lt } = F.sceneAt(t);
    grid(ctx);
    disc(ctx, t);
    brand(ctx, t);
    ctx.save();
    const z = 1 + .03 * clamp(lt / Math.max(1, s.t1 - s.t0));   // slow push-in on the content
    ctx.translate(X0, 900); ctx.scale(z, z); ctx.translate(-X0, -900);
    kicker(ctx, s, lt);
    ctx.textBaseline = 'alphabetic';
    (P[s.type] || P.statement)(ctx, s, lt);
    ctx.restore();
    if (k > 0 && lt < WIPE) {                 // red panel sweeps up and off
      const e = ease.io3(lt / WIPE);
      ctx.fillStyle = RED; ctx.fillRect(0, -H * e, W, H);
    }
    caption(ctx, t);
  }
  F.boot(frame);
})();
