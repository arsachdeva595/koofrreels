"""HyperFrames motion cards for Explainer Cut.

Claude chooses a template and fills it with data from what the creator said; this module turns
that into a HyperFrames composition (HTML + GSAP, seeked frame by frame, deterministic) and renders
it to an MP4 the exact length of the segment. Templates are locked to the Explainer look, so a
card can't drift off-style. If anything fails, the segment falls back to the big-number card.

Templates (seg["motion"]["type"]):
  counter   one number counts up        {"value": 4300, "prefix": "₹", "suffix": "", "label": "..."}
  compare   2-4 bars with values        {"items": [{"label": "Udaipur", "value": 180, "display": "₹180"}, ...], "result": "24X"}
  steps     2-5 numbered steps          {"items": ["Get IEC", "Find a buyer", "Ship a sample"]}
  timeline  2-5 dated events            {"items": [{"when": "1870", "text": "Johnson & Co opens"}, ...]}
All take an optional "title" (ALL CAPS, *accent* words).

Needs Node and the `hyperframes` npm package (see tools/explainer/motion_runtime/package.json).
"""
from __future__ import annotations

import html
import json
import re
import shutil
import subprocess
from pathlib import Path

RUNTIME = Path(__file__).resolve().parent / "motion_runtime"
FONTS = Path(__file__).resolve().parents[2] / "assets" / "fonts"
TYPES = ("counter", "compare", "steps", "timeline")


def _title_html(title: str) -> str:
    parts = html.escape(title or "").split("*")
    return "".join(f"<b>{p}</b>" if k % 2 else p for k, p in enumerate(parts))


def _num(v) -> float:
    try:
        return float(re.sub(r"[^\d.\-]", "", str(v)) or 0)
    except ValueError:
        return 0.0


def _shell(d: float, accent: str, cream: str, title: str, body: str, css: str, js: str) -> str:
    return f"""<!doctype html>
<html lang="en"><head><meta charset="UTF-8" />
<meta name="viewport" content="width=1080, height=1920" />
<script src="assets/gsap.min.js"></script>
<style>
@font-face{{font-family:Anton;src:url(assets/fonts/Anton-Regular.ttf)}}
@font-face{{font-family:DMS;src:url(assets/fonts/DMSans.ttf)}}
:root{{--bg:#0d0c0b;--acc:{accent};--cream:{cream};--mute:#8a8077;--track:#1f1b18}}
*{{margin:0;padding:0;box-sizing:border-box}}
html,body{{width:1080px;height:1920px;overflow:hidden;background:var(--bg)}}
#root{{position:relative;width:1080px;height:1920px;font-family:Anton;color:#fff;overflow:hidden;
 background:radial-gradient(ellipse 75% 42% at 50% 50%,color-mix(in srgb,var(--acc) 22%,#0d0c0b) 0%,var(--bg) 72%)}}
#title{{position:absolute;top:360px;left:70px;width:940px;text-align:center;font-size:96px;line-height:1.02;letter-spacing:1px}}
#title b{{color:var(--acc);font-weight:400}}
{css}
</style></head><body>
<div id="root" data-composition-id="main" data-start="0" data-duration="{d:.3f}" data-width="1080" data-height="1920">
 <div id="title" class="clip" data-start="0" data-duration="{d:.3f}" data-track-index="0"><span id="tt">{_title_html(title)}</span></div>
 {body}
</div>
<script>
const D={d:.4f};
const tl=gsap.timeline({{paused:true}});
const S=t=>Math.min(t, D*0.8);   // squeeze the choreography into short segments
const fmt=(v,dec)=>v.toLocaleString("en-IN",{{maximumFractionDigits:dec,minimumFractionDigits:dec}});
tl.from("#tt",{{y:28,opacity:0,duration:.3,ease:"power3.out"}},0);
{js}
window.__timelines["main"]=tl;tl.seek(0);
</script></body></html>"""


def _counter(m: dict, d: float):
    v = _num(m.get("value"))
    dec = 0 if v == int(v) else 1
    pre, suf = html.escape(str(m.get("prefix", ""))), html.escape(str(m.get("suffix", "")))
    label = html.escape(str(m.get("label", "")))
    body = f"""<div id="num" class="clip" data-start="0" data-duration="{d:.3f}" data-track-index="1"><span id="nv">{pre}0{suf}</span></div>
 <div id="lab" class="clip" data-start="0" data-duration="{d:.3f}" data-track-index="2"><span id="lv">{label}</span></div>"""
    css = """#num{position:absolute;top:760px;left:40px;width:1000px;text-align:center;font-size:250px;color:var(--cream);
 text-shadow:0 0 50px var(--acc)}
#lab{position:absolute;top:1100px;left:90px;width:900px;text-align:center;font-family:DMS;font-weight:700;font-size:46px;
 color:var(--mute);letter-spacing:2px;text-transform:uppercase}"""
    js = f"""const n={{v:0}};
tl.from("#nv",{{scale:.6,opacity:0,duration:.25,ease:"back.out(2)"}},S(.15));
tl.to(n,{{v:{v},duration:Math.max(.5,S(1.1)-S(.2)),ease:"power2.out",onUpdate:()=>{{document.getElementById("nv").textContent="{pre}"+fmt(n.v,{dec})+"{suf}"}}}},S(.2));
tl.from("#lv",{{y:20,opacity:0,duration:.3}},S(.9));"""
    ticks = [[min(0.2, d * .8), min(1.1, d * .8)]]
    return body, css, js, ticks, []


def _compare(m: dict, d: float):
    items = [i for i in (m.get("items") or []) if isinstance(i, dict)][:4] or [{"label": "", "value": 1}]
    mx = max(_num(i.get("value")) for i in items) or 1
    n = len(items)
    gap = 250 if n <= 2 else 200
    top0 = 720 if n <= 2 else 640
    rows, js = [], []
    for k, it in enumerate(items):
        v = _num(it.get("value"))
        disp = html.escape(str(it.get("display") or f"{v:g}"))
        pre, suf = re.match(r"^([^\d\-]*)[\d,.\-]*(.*)$", disp).groups()
        dec = 0 if v == int(v) else 1
        last = k == n - 1
        rows.append(f"""<div id="r{k}" class="row clip" data-start="0" data-duration="{d:.3f}" data-track-index="{k + 1}" style="top:{top0 + k * gap}px">
  <div class="lab">{html.escape(str(it.get('label', '')))}</div><div class="val" id="v{k}">{pre}0{suf}</div>
  <div class="track"><div class="fill{' hot' if last else ''}" id="f{k}"></div></div></div>""")
        t0 = 0.35 + k * 0.35
        js.append(f"""const n{k}={{v:0}};
tl.from("#r{k}",{{x:-40,opacity:0,duration:.25}},S({0.15 + k * 0.12:.2f}));
tl.to("#f{k}",{{width:"{max(3, 100 * v / mx):.1f}%",duration:.7,ease:"power3.out"}},S({t0:.2f}));
tl.to(n{k},{{v:{v},duration:.7,ease:"power3.out",onUpdate:()=>{{document.getElementById("v{k}").textContent="{pre}"+fmt(n{k}.v,{dec})+"{suf}"}}}},S({t0:.2f}));""")
    result = html.escape(str(m.get("result", "")))
    res_html = (f'<div id="res" class="clip" data-start="0" data-duration="{d:.3f}" data-track-index="9"><span id="rv">{result}</span></div>'
                if result else "")
    if result:
        js.append(f'tl.from("#rv",{{scale:.4,opacity:0,duration:.28,ease:"back.out(2.5)"}},S({0.35 + n * 0.35 + 0.4:.2f}));')
    css = f""".row{{position:absolute;left:110px;width:860px}}
.lab{{font-family:DMS;font-weight:700;font-size:38px;color:var(--mute);letter-spacing:3px;text-transform:uppercase}}
.val{{position:absolute;right:0;top:-8px;font-size:66px}}
.track{{margin-top:16px;height:110px;border-radius:14px;background:var(--track);overflow:hidden}}
.fill{{height:100%;width:0;border-radius:14px;background:var(--cream)}}
.fill.hot{{background:var(--acc);box-shadow:0 0 60px var(--acc)}}
#res{{position:absolute;top:{top0 + n * gap + 10}px;width:100%;text-align:center;font-size:200px;color:var(--cream);text-shadow:0 0 40px var(--acc)}}"""
    ticks = [[min(0.35 + k * 0.35, d * .8), min(1.05 + k * 0.35, d * .8)] for k in range(n)]
    pops = [min(0.35 + n * 0.35 + 0.4, d * .8)] if result else []
    return "\n ".join(rows) + res_html, css, "\n".join(js), ticks, pops


def _list(m: dict, d: float, kind: str):
    items = (m.get("items") or [])[:5]
    n = max(1, len(items))
    step = min(0.45, (d * 0.75 - 0.3) / n)
    top0, gap = 640, 150 if n > 3 else 180
    rows, js, pops = [], [], []
    for k, it in enumerate(items):
        if kind == "steps":
            mark, text = str(k + 1), str(it if not isinstance(it, dict) else it.get("text", ""))
        else:
            mark = str(it.get("when", "")) if isinstance(it, dict) else ""
            text = str(it.get("text", "")) if isinstance(it, dict) else str(it)
        t = 0.3 + k * step
        rows.append(f"""<div id="i{k}" class="item clip" data-start="0" data-duration="{d:.3f}" data-track-index="{k + 1}" style="top:{top0 + k * gap}px">
  <div class="mk" id="m{k}">{html.escape(mark)}</div><div class="tx" id="t{k}">{html.escape(text)}</div></div>""")
        js.append(f'tl.from("#m{k}",{{scale:0,duration:.22,ease:"back.out(2.4)"}},S({t:.2f}));'
                  f'tl.from("#t{k}",{{x:-30,opacity:0,duration:.25,ease:"power2.out"}},S({t + .06:.2f}));')
        pops.append(min(t, d * .8))
    line = ""
    if kind == "timeline":
        line = (f'<div id="ln" class="clip" data-start="0" data-duration="{d:.3f}" data-track-index="8" '
                f'style="top:{top0 + 40}px;height:{(n - 1) * gap}px"></div>')
        js.insert(0, f'tl.from("#ln",{{scaleY:0,transformOrigin:"top",duration:{max(.3, step * n):.2f},ease:"none"}},S(.3));')
    mk_w = 120 if kind == "steps" else 210
    css = f""".item{{position:absolute;left:100px;width:880px;height:130px;display:flex;align-items:center;gap:36px}}
.mk{{flex:0 0 {mk_w}px;height:{110 if kind == 'steps' else 90}px;border-radius:{'55px' if kind == 'steps' else '16px'};background:var(--acc);
 color:#140a06;font-size:{64 if kind == 'steps' else 52}px;display:flex;align-items:center;justify-content:center}}
.tx{{font-family:DMS;font-weight:700;font-size:50px;line-height:1.1;color:#fff}}
#ln{{position:absolute;left:{100 + mk_w // 2 - 3}px;width:6px;background:var(--acc);opacity:.5}}"""
    return line + "\n ".join(rows), css, "\n".join(js), [], pops


def build(motion: dict, duration: float, accent: str, cream: str) -> tuple[str, list, list]:
    """Return (index.html, tick windows, pop times) for a motion card of this length."""
    kind = motion.get("type")
    d = max(1.2, float(duration))
    if kind == "counter":
        body, css, js, ticks, pops = _counter(motion, d)
    elif kind == "compare":
        body, css, js, ticks, pops = _compare(motion, d)
    elif kind in ("steps", "timeline"):
        body, css, js, ticks, pops = _list(motion, d, kind)
    else:
        raise ValueError(f"unknown motion type {kind!r}")
    return _shell(d, accent, cream, motion.get("title", ""), body, css, js), ticks, pops


def available() -> bool:
    return shutil.which("node") is not None and (RUNTIME / "node_modules" / "hyperframes").exists()


def render(motion: dict, duration: float, out_mp4: Path, work: Path, accent: str, cream: str) -> dict:
    """Render one motion card. Returns {"path", "ticks", "pops"}; raises on failure."""
    if not available():
        raise RuntimeError("HyperFrames runtime not installed (cd tools/explainer/motion_runtime && npm install)")
    proj = work
    if proj.exists():
        shutil.rmtree(proj)
    (proj / "assets" / "fonts").mkdir(parents=True)
    for f in ("Anton-Regular.ttf", "DMSans.ttf"):
        shutil.copy(FONTS / f, proj / "assets" / "fonts" / f)
    shutil.copy(RUNTIME / "node_modules" / "gsap" / "dist" / "gsap.min.js", proj / "assets" / "gsap.min.js")
    page, ticks, pops = build(motion, duration, accent, cream)
    (proj / "index.html").write_text(page, encoding="utf-8")
    (proj / "hyperframes.json").write_text(json.dumps({"name": proj.name}))
    cli = RUNTIME / "node_modules" / ".bin" / "hyperframes"
    p = subprocess.run([str(cli), "render", str(proj), "-o", str(out_mp4), "--quiet", "--fps", "30",
                        "--quality", "looks"], capture_output=True, text=True, timeout=600, cwd=str(RUNTIME))
    if p.returncode != 0 or not out_mp4.exists():
        raise RuntimeError(f"hyperframes render failed: {(p.stderr or p.stdout)[-800:]}")
    return {"path": str(out_mp4), "ticks": ticks, "pops": pops}
