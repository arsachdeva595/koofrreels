// Marker template: one idea per sheet of white paper, written with a black marker.
// Blue marks what is given, red marks the answer. Sheets change with a peel.
(function () {
  const { W, H, clamp, lerp, seg, ease, hash, fit, numberParts } = F;
  const ST = REEL.style || {};
  const INKS = { black: 'rgba(27,28,32,.96)', blue: 'rgba(36,86,214,.92)', red: ST.accent || 'rgba(226,59,46,.94)' };
  const PAPER = '#FAF9F5';
  const X0 = 96, XW = 888;            // writing column
  const fontB = s => `${s}px KalamB`, fontR = s => `${s}px Kalam`;

  // paper: warm white, faint grain and fibres, a soft lamp falloff (baked once)
  const paper = document.createElement('canvas');
  paper.width = W; paper.height = H;
  (function bake() {
    const c = paper.getContext('2d');
    c.fillStyle = PAPER; c.fillRect(0, 0, W, H);
    const g = c.createRadialGradient(150, 100, 100, 300, 400, 2100);
    g.addColorStop(0, 'rgba(255,255,255,0)'); g.addColorStop(1, 'rgba(90,70,40,.045)');
    c.fillStyle = g; c.fillRect(0, 0, W, H);
    const img = c.getImageData(0, 0, W, H), d = img.data;
    let s = 7;
    for (let i = 0; i < d.length; i += 4) {
      s = (s * 16807) % 2147483647; const n = (s / 2147483647 - .5) * 4;
      d[i] += n; d[i + 1] += n; d[i + 2] += n;
    }
    c.putImageData(img, 0, 0);
    c.strokeStyle = 'rgba(120,110,90,.07)'; c.lineWidth = 1;
    for (let k = 0; k < 260; k++) {
      const x = hash(k * 3.1) * W, y = hash(k * 7.7) * H, a = hash(k * 1.3) * 6.28, l = 6 + hash(k) * 16;
      c.beginPath(); c.moveTo(x, y); c.quadraticCurveTo(x + Math.cos(a) * l * .5 + 3, y + Math.sin(a) * l * .5, x + Math.cos(a) * l, y + Math.sin(a) * l); c.stroke();
    }
  })();

  // ── hand lettering: letters appear in writing order, chars per second ────
  function layoutText(ctx, text, sizes, maxLines, bold = true) {
    const f = fit(ctx, text, bold ? fontB : fontR, sizes, XW, maxLines);
    return { ...f, bold, lh: f.size * 1.08, chars: f.lines.reduce((a, l) => a + l.words.reduce((b, w) => b + w.text.length + 1, 0), 0) };
  }
  // write a laid-out text with its top-left at (x, y); n = characters written so far
  function write(ctx, L, x, y, n, color = 'black', align = 'left') {
    ctx.font = (L.bold ? fontB : fontR)(L.size);
    ctx.textBaseline = 'alphabetic';
    let left = n;
    L.lines.forEach((ln, i) => {
      const bx = align === 'center' ? x + (XW - ln.width) / 2 : x;
      const by = y + L.size * .9 + i * L.lh;
      for (const w of ln.words) {
        if (left <= 0) return;
        const shown = w.text.slice(0, Math.ceil(Math.min(left, w.text.length)));
        const tilt = (hash(w.x + i * 31 + w.text.length) - .5) * .03;
        ctx.save(); ctx.translate(bx + w.x, by); ctx.rotate(tilt);
        ctx.fillStyle = INKS[w.accent ? 'red' : color];
        ctx.fillText(shown, 0, 0);
        ctx.restore();
        left -= w.text.length + 1;
      }
    });
    return y + L.lines.length * L.lh;
  }
  // red underline strokes under accent words, once the text is written
  function accentLines(L, x, y, align = 'left') {
    const out = [];
    L.lines.forEach((ln, i) => {
      const bx = align === 'center' ? x + (XW - ln.width) / 2 : x;
      const by = y + L.size * 1.02 + i * L.lh;
      const acc = ln.words.filter(w => w.accent);
      if (acc.length) out.push(INK.line(bx + acc[0].x - 6, by, bx + acc[acc.length - 1].x + acc[acc.length - 1].w + 8, by + 4,
        { color: 'red', w: 9, over: 0 }));
    });
    return out;
  }
  const CPS = 17;   // letters per second
  const writeTime = (chars, dur) => Math.min(chars / CPS, Math.max(.5, dur * .55));

  function kicker(ctx, s, lt) {
    if (!s.kicker) return;
    ctx.font = fontR(46); ctx.fillStyle = INKS.blue;
    const txt = String(s.kicker).toUpperCase();
    ctx.fillText(txt.slice(0, Math.ceil(lt * CPS * 1.4)), X0, 380);
  }
  function brand(ctx) {
    const b = ST.brand_mark; if (!b) return;
    ctx.font = fontB(46); ctx.textAlign = 'right'; ctx.fillStyle = INKS.black;
    ctx.fillText(b, W - 96, 380); ctx.textAlign = 'left';
    const w = ctx.measureText(b).width;
    ctx.beginPath(); ctx.arc(W - 96 - w / 2, 340, w / 2 + 34, 0, 6.3); ctx.lineWidth = 5; ctx.strokeStyle = INKS.red; ctx.stroke();
  }

  // ── scene painters (lt: seconds into the scene, dur: scene length) ────────
  const P = {};

  P.statement = (ctx, s, lt, dur) => {
    const L = layoutText(ctx, s.text, [138, 124, 112, 100, 90, 80, 72], 7);
    const y = centre(L.lines.length * L.lh);
    const wt = writeTime(L.chars, dur);
    write(ctx, L, X0, y, seg(lt, 0, wt) * L.chars);
    INK.draw(ctx, accentLines(L, X0, y), seg(lt, wt, wt + .35), INKS);
  };

  P.number = (ctx, s, lt, dur) => {
    const nh = (s.text ? 220 : 0) + 420 + (s.label ? 200 : 0);
    let y = centre(nh);
    if (s.text) {
      const T = layoutText(ctx, s.text, [92, 80, 70], 2);
      y = write(ctx, T, X0, y, seg(lt, 0, writeTime(T.chars, dur * .4)) * T.chars) + 40;
    }
    const n = numberParts(s.display, s.value);
    const big = s.display || `${s.prefix || ''}${s.value ?? ''}${s.suffix || ''}`;
    const land = Math.max(0, (s.cues?.[0] ?? s.t0 + .4) - s.t0);
    let size = 300; ctx.font = fontB(size);
    while (ctx.measureText(big).width > 820 && size > 120) { size -= 10; ctx.font = fontB(size); }
    const bw = ctx.measureText(big).width, cx = W / 2, cy = y + size * .62 + 30;
    const k = seg(lt, land, land + big.length / 9);
    ctx.fillStyle = INKS.red; ctx.textAlign = 'left';
    ctx.fillText(big.slice(0, Math.ceil(k * big.length)), cx - bw / 2, cy + size * .33);
    INK.reseed(900 + s.k);
    INK.draw(ctx, [INK.circle(cx, cy, bw / 2 + 70, { ry: size * .62, color: 'red', w: 10 })], seg(lt, land + .45, land + .95), INKS);
    if (s.label) {
      const Lb = layoutText(ctx, s.label, [64, 56, 50], 3, false);
      const lt0 = land + .6;
      write(ctx, Lb, X0, cy + size * .62 + 70, seg(lt, lt0, lt0 + writeTime(Lb.chars, dur * .4)) * Lb.chars, 'black', 'center');
    }
    void n;
  };

  const BAND0 = 450, BAND1 = 1400;        // content band (kicker above, caption slip below)
  const centre = h => BAND0 + Math.max(0, (BAND1 - BAND0 - h) / 2);
  function titleH(ctx, s) { if (!s.text) return 0; const T = layoutText(ctx, s.text, [92, 82, 72, 64], 2); return T.lines.length * T.lh + 50; }
  function title(ctx, s, lt, dur, y = 450) {
    if (!s.text) return y;
    const T = layoutText(ctx, s.text, [92, 82, 72, 64], 2);
    const yy = write(ctx, T, X0, y, seg(lt, 0, writeTime(T.chars, dur * .3)) * T.chars);
    INK.draw(ctx, accentLines(T, X0, y), seg(lt, writeTime(T.chars, dur * .3), writeTime(T.chars, dur * .3) + .3), INKS);
    return yy + 50;
  }
  const cueAt = (s, i, n, from) => Math.max(0, ((s.cues && s.cues[i] != null) ? s.cues[i] - s.t0 : from + i * .6));

  P.compare = (ctx, s, lt, dur) => {
    const items = s.items || [], n = items.length;
    const vals = items.map(it => numberParts(it.display, it.value).v), mx = Math.max(...vals, 1e-9);
    const rowH = n <= 2 ? 270 : 200, bw = 700;
    let y = title(ctx, s, lt, dur, centre(titleH(ctx, s) + n * rowH + (s.result ? 280 : 0)));
    INK.reseed(500 + s.k);
    items.forEach((it, i) => {
      const t0 = cueAt(s, i, n, .5), last = i === n - 1;
      const ry = y + i * rowH;
      ctx.font = fontB(62); ctx.fillStyle = INKS.black;
      const lab = String(it.label || '');
      ctx.fillText(lab.slice(0, Math.ceil(seg(lt, t0, t0 + .4) * lab.length)), X0, ry + 50);
      const w = Math.max(24, bw * vals[i] / mx), by = ry + 90, bh = 104;
      INK.draw(ctx, INK.rect(X0, by, w, bh, { w: 8 }), seg(lt, t0 + .2, t0 + .7), INKS);
      INK.draw(ctx, INK.hatch(X0, by, w, bh, { color: last ? 'red' : 'blue', spacing: 15 }), seg(lt, t0 + .55, t0 + 1.1), INKS);
      const disp = String(it.display || it.value || '');
      ctx.font = fontB(74); ctx.fillStyle = INKS[last ? 'red' : 'blue'];
      const dx = Math.min(X0 + w + 26, W - 100 - ctx.measureText(disp).width);
      const dy = X0 + w + 26 > dx ? by - 16 : by + 76;
      ctx.fillText(disp.slice(0, Math.ceil(seg(lt, t0 + .9, t0 + 1.2) * disp.length)), dx, dy);
    });
    if (s.result) {
      const t0 = cueAt(s, n, n, .5) + .3, ry = y + n * rowH + 190;
      ctx.font = fontB(200); const rw = ctx.measureText(s.result).width;
      ctx.fillStyle = INKS.red;
      ctx.fillText(s.result.slice(0, Math.ceil(seg(lt, t0, t0 + .35) * s.result.length)), W / 2 - rw / 2, ry);
      INK.draw(ctx, [INK.circle(W / 2, ry - 58, rw / 2 + 60, { ry: 125, color: 'red', w: 9 })], seg(lt, t0 + .35, t0 + .8), INKS);
    }
  };

  P.steps = (ctx, s, lt, dur) => {
    const items = s.items || [], n = items.length, gap = Math.min(240, 820 / Math.max(1, n));
    let y = title(ctx, s, lt, dur, centre(titleH(ctx, s) + 30 + n * gap)) + 30;
    INK.reseed(700 + s.k);
    items.forEach((it, i) => {
      const t0 = cueAt(s, i, n, .5), ry = y + i * gap;
      INK.draw(ctx, [INK.circle(X0 + 50, ry + 50, 52, { w: 8 })], seg(lt, t0, t0 + .35), INKS);
      ctx.font = fontB(70); ctx.fillStyle = INKS.blue; ctx.textAlign = 'center';
      if (lt > t0 + .2) ctx.fillText(String(i + 1), X0 + 50, ry + 76);
      ctx.textAlign = 'left';
      const L = layoutText(ctx, String(it.text ?? it), [74, 64, 56], 2);
      ctx.save(); ctx.translate(140, 0);
      const Lx = { ...L, lines: L.lines };
      write(ctx, Lx, X0, ry + 4 - (L.lines.length > 1 ? L.lh / 2 : 0), seg(lt, t0 + .3, t0 + .3 + writeTime(L.chars, 1.6)) * L.chars);
      ctx.restore();
    });
  };

  P.timeline = (ctx, s, lt, dur) => {
    const items = s.items || [], n = items.length, gap = Math.min(250, 800 / Math.max(1, n));
    let y = title(ctx, s, lt, dur, centre(titleH(ctx, s) + 40 + (n - 1) * gap + 190)) + 20;
    const lx = X0 + 30;
    INK.reseed(800 + s.k);
    INK.draw(ctx, [INK.line(lx, y + 20, lx, y + 20 + (n - 1) * gap + 40, { w: 7 })], seg(lt, .3, .3 + n * .35), INKS);
    items.forEach((it, i) => {
      const t0 = cueAt(s, i, n, .6), ry = y + 20 + i * gap;
      INK.draw(ctx, [INK.circle(lx, ry + 20, 16, { w: 12, color: i === n - 1 ? 'red' : 'black' })], seg(lt, t0, t0 + .25), INKS);
      ctx.font = fontB(84); ctx.fillStyle = INKS[i === n - 1 ? 'red' : 'blue'];
      const when = String(it.when || '');
      ctx.fillText(when.slice(0, Math.ceil(seg(lt, t0 + .1, t0 + .4) * when.length)), lx + 54, ry + 50);
      const L = layoutText(ctx, String(it.text || ''), [64, 56, 48], 2);
      ctx.save(); ctx.translate(lx + 54 - X0, 0);
      write(ctx, L, X0, ry + 66, seg(lt, t0 + .35, t0 + .35 + writeTime(L.chars, 1.4)) * L.chars);
      ctx.restore();
    });
  };

  P.trend = (ctx, s, lt, dur) => {
    const items = s.items || [], n = items.length;
    if (n < 2) return P.statement(ctx, s, lt, dur);
    let y = title(ctx, s, lt, dur, centre(titleH(ctx, s) + 40 + 700 + 120)) + 40;
    const vals = items.map(it => numberParts(it.display, it.value).v);
    const lo = Math.min(0, ...vals), hi = Math.max(...vals) || 1;
    const gx = X0 + 40, gw = XW - 120, gy = y + 40, gh = Math.min(700, 1340 - y - 120);
    const px = i => gx + gw * i / (n - 1), py = v => gy + gh - gh * (v - lo) / ((hi - lo) || 1);
    INK.reseed(600 + s.k);
    INK.draw(ctx, [INK.line(gx, gy - 20, gx, gy + gh, { w: 7 }), INK.line(gx, gy + gh, gx + gw + 30, gy + gh, { w: 7 })], seg(lt, .2, .7), INKS);
    const pts = vals.map((v, i) => [px(i), py(v)]);
    const draw0 = .7, draw1 = Math.max(draw0 + .8, Math.min(dur * .7, (s.cues?.[n - 1] ?? s.t0 + dur * .6) - s.t0));
    INK.draw(ctx, [new INK.Stroke(pts.flat(), { w: 8, smooth: 1, jitter: .6 })], seg(lt, draw0, draw1), INKS);
    const lastT = draw1;
    INK.draw(ctx, [INK.circle(pts[n - 1][0], pts[n - 1][1], 30, { color: 'red', w: 8 })], seg(lt, lastT, lastT + .35), INKS);
    ctx.font = fontR(52); ctx.fillStyle = INKS.black;
    const a = String(items[0].label || ''), b = String(items[n - 1].label || '');
    if (lt > .6) { ctx.fillText(a, gx - 10, gy + gh + 60); ctx.textAlign = 'right'; ctx.fillText(b, gx + gw + 20, gy + gh + 60); ctx.textAlign = 'left'; }
    const hv = String(items[n - 1].display || items[n - 1].value || '');
    ctx.font = fontB(72); ctx.fillStyle = INKS.red; ctx.textAlign = 'right';
    if (lt > lastT + .2) ctx.fillText(hv, pts[n - 1][0] - 46, Math.max(gy - 30, pts[n - 1][1] - 52));
    ctx.textAlign = 'left';
  };

  // ── captions on a torn paper slip ─────────────────────────────────────────
  function caption(ctx, t) {
    const c = F.captionAt(t); if (!c) return;
    ctx.font = fontB(58);
    const tw = ctx.measureText(c.text).width, w = Math.max(260, tw + 90), x = (W - w) / 2, y = 1468, h = 104;
    ctx.save();
    ctx.beginPath(); ctx.moveTo(x, y);
    for (let i = 0; i <= 6; i++) ctx.lineTo(x + w + (hash(i + c.t0) - .5) * 14, y + h * i / 6);
    for (let i = 6; i >= 0; i--) ctx.lineTo(x + (hash(i * 3 + c.t0) - .5) * 14, y + h * i / 6);
    ctx.closePath();
    ctx.fillStyle = 'rgba(255,255,253,.97)'; ctx.fill();
    ctx.strokeStyle = 'rgba(60,55,45,.18)'; ctx.lineWidth = 1.5; ctx.stroke();
    ctx.fillStyle = INKS.black; ctx.textAlign = 'center';
    ctx.fillText(c.text, W / 2, y + 72);
    ctx.restore();
  }

  function sheet(ctx, s, lt, dur, t) {
    ctx.drawImage(paper, 0, 0);
    const z = 1 + .03 * clamp(lt / Math.max(1, dur));     // the camera leans in slowly: a held sheet is never frozen
    ctx.translate(W / 2, 900); ctx.scale(z, z); ctx.translate(-W / 2, -900);
    INK.setBoil(Math.floor(t * 12) % 3);     // lines breathe on twos, so a held sheet is never frozen
    INK.reseed(100 + s.k * 37);
    brand(ctx);
    kicker(ctx, s, lt);
    (P[s.type] || P.statement)(ctx, s, lt, dur);
  }

  const off = document.createElement('canvas'); off.width = W; off.height = H;
  const PEEL = .42;
  function frame(ctx, t) {
    const { k, s, lt, dur } = F.sceneAt(t);
    s.k = k;
    ctx.save(); sheet(ctx, s, lt, dur, t); ctx.restore();
    if (k > 0 && lt < PEEL) {                 // the previous sheet peels up and away
      const p = REEL.scenes[k - 1]; p.k = k - 1;
      const oc = off.getContext('2d');
      oc.save(); sheet(oc, p, p.t1 - p.t0, p.t1 - p.t0, t); oc.restore();
      const e = ease.io3(lt / PEEL);
      ctx.save();
      ctx.shadowColor = 'rgba(70,63,51,.25)'; ctx.shadowBlur = 40; ctx.shadowOffsetY = 18;
      ctx.translate(W * .1 * e, -H * 1.05 * e); ctx.rotate(-.12 * e);
      ctx.drawImage(off, 0, 0);
      ctx.restore();
    }
    caption(ctx, t);
  }
  F.boot(frame);
})();
