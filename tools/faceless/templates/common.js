// Shared runtime for faceless reel templates (KoofrReels).
// A template page loads data.js (window.REEL), this file, then its own draw code, and calls
// F.boot(drawFrame). drawFrame(ctx, t) must paint the whole 1080x1920 frame for second t, and
// depend on t alone: HyperFrames seeks frames in any order and in parallel workers.
(function () {
  const W = 1080, H = 1920;
  const SAFE = { top: 285, bottom: 1635, left: 70, right: 1010 };   // clear of Instagram/TikTok buttons
  const clamp = (x, a = 0, b = 1) => Math.max(a, Math.min(b, x));
  const lerp = (a, b, t) => a + (b - a) * t;
  const seg = (t, a, b) => clamp((t - a) / ((b - a) || 1e-6));
  const ease = {
    out3: t => 1 - Math.pow(1 - clamp(t), 3),
    in3: t => Math.pow(clamp(t), 3),
    io3: t => { t = clamp(t); return t < .5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2; },
    outExpo: t => (t = clamp(t)) >= 1 ? 1 : 1 - Math.pow(2, -10 * t),
    back: (t, s = 1.7) => { t = clamp(t) - 1; return 1 + t * t * ((s + 1) * t + s); },
  };
  const hash = n => { n = Math.sin(n * 127.1 + 311.7) * 43758.5453; return n - Math.floor(n); };
  const vnoise = x => { const i = Math.floor(x), f = x - i, u = f * f * (3 - 2 * f); return lerp(hash(i), hash(i + 1), u); };

  // "MOST PEOPLE *GIVE UP*" → [{text, accent}] word runs
  function runs(text) {
    const out = [];
    String(text || '').split('*').forEach((part, k) => {
      part.split(/\s+/).filter(Boolean).forEach(w => out.push({ text: w, accent: k % 2 === 1 }));
    });
    return out;
  }

  // Greedy word wrap of accent runs into lines no wider than maxW (ctx.font must be set).
  function wrap(ctx, text, maxW) {
    const words = runs(text), lines = [];
    let line = [], width = 0;
    const space = ctx.measureText(' ').width;
    for (const w of words) {
      const ww = ctx.measureText(w.text).width;
      if (line.length && width + space + ww > maxW) { lines.push({ words: line, width }); line = []; width = 0; }
      if (line.length) width += space;
      line.push({ ...w, x: width, w: ww });
      width += ww;
    }
    if (line.length) lines.push({ words: line, width });
    return lines;
  }

  // Largest font size (from sizes, biggest first) at which text fits in maxW x maxLines.
  function fit(ctx, text, fontFn, sizes, maxW, maxLines) {
    for (const s of sizes) {
      ctx.font = fontFn(s);
      const lines = wrap(ctx, text, maxW);
      if (lines.length <= maxLines && lines.every(l => l.width <= maxW)) return { size: s, lines };
    }
    const s = sizes[sizes.length - 1];
    ctx.font = fontFn(s);
    return { size: s, lines: wrap(ctx, text, maxW) };
  }

  function fmt(v, dec) {
    return Number(v).toLocaleString('en-IN', { maximumFractionDigits: dec, minimumFractionDigits: dec });
  }
  // "₹4,300" or {value:4300, prefix:"₹"} → parts to count up
  function numberParts(display, value) {
    const d = String(display ?? '');
    const m = d.match(/^([^\d\-]*)(-?[\d,]*\.?\d+)(.*)$/);
    const v = value != null && value !== '' ? Number(String(value).replace(/[^\d.\-]/g, '')) : (m ? Number(m[2].replace(/,/g, '')) : 0);
    const dec = m && m[2].includes('.') ? m[2].split('.')[1].length : (v % 1 ? 1 : 0);
    return { pre: m ? m[1] : '', post: m ? m[3] : '', v: isFinite(v) ? v : 0, dec };
  }

  // the scene on screen at t, with its local progress
  function sceneAt(t) {
    const S = REEL.scenes;
    let k = 0;
    while (k + 1 < S.length && S[k + 1].t0 <= t) k++;
    const s = S[k];
    return { k, s, lt: t - s.t0, dur: s.t1 - s.t0 };
  }

  function captionAt(t) {
    for (const c of REEL.captions || []) if (t >= c[0] && t < c[1]) return { text: c[2], t0: c[0] };
    return null;
  }

  function boot(draw) {
    const cv = document.getElementById('cv');
    const ctx = cv.getContext('2d');
    const D = REEL.dur;
    const proxy = { t: 0 };
    const paint = () => { ctx.save(); draw(ctx, Math.min(proxy.t, D - 1e-3)); ctx.restore(); };
    const tl = gsap.timeline({ paused: true });
    tl.to(proxy, { t: D, duration: D, ease: 'none', onUpdate: paint }, 0);
    window.__timelines = window.__timelines || {};
    window.__timelines.main = tl;
    window.FDRAW = t => { proxy.t = t; paint(); };   // for still checks outside HyperFrames
    tl.seek(0);
    paint();
  }

  window.F = { W, H, SAFE, clamp, lerp, seg, ease, hash, vnoise, runs, wrap, fit, fmt, numberParts, sceneAt, captionAt, boot };
})();
