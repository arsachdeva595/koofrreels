"""Render a faceless reel: scene plan + voiceover → 1080x1920 MP4 in one of the templates.

Each template is a canvas page (templates/<slug>.js on the shared templates/common.js) that draws
any frame from its time alone. We wrap it as a HyperFrames composition, render it with the
HyperFrames CLI that Explainer Cut already uses, then mix the voice, a sound-effects bed and
optional music with ffmpeg.
"""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

from tools.explainer import sound
from tools.explainer.motion import RUNTIME, available

HERE = Path(__file__).resolve().parent
TEMPLATES = HERE / "templates"
FONTS = HERE.parents[1] / "assets" / "fonts"
W, H, FPS = 1080, 1920, 30

# template slug → (display name, font files {css family: file}, extra scripts)
TEMPLATE_INFO = {
    "marker": {
        "name": "Marker on paper",
        "about": "Hand-written with a marker on white paper. Blue for what's given, red for the answer. Best for worked-out maths, money and 'how much' explainers.",
        "fonts": {"KalamB": "Kalam-Bold.ttf", "Kalam": "Kalam-Regular.ttf"},
        "scripts": ["ink.js"],
        "defaults": {"accent": "#E23B2E", "brand_mark": "SWB"},
    },
    "swiss": {
        "name": "Swiss motion",
        "about": "Flat grid, huge grotesk type, one signal red, everything moves on the beat. Best for punchy statements, lists and hot takes.",
        "fonts": {"Archivo": "Archivo.ttf"},
        "scripts": [],
        "defaults": {"accent": "#E30613", "brand_mark": "SWB"},
    },
    "dataviz": {
        "name": "Data story",
        "about": "Editorial charts on warm paper: serif titles, mono labels, hand-written notes on the key point. Best for numbers, trends and comparisons.",
        "fonts": {"News": "Newsreader.ttf", "Mono": "IBMPlexMono-Regular.ttf", "MonoM": "IBMPlexMono-Medium.ttf",
                  "Hand": "Kalam-Regular.ttf", "HandB": "Kalam-Bold.ttf"},
        "scripts": [],
        "defaults": {"accent": "#C8323C", "brand_mark": "SWB"},
    },
}


def list_templates() -> list[dict]:
    return [{"slug": k, "name": v["name"], "about": v["about"], "defaults": v["defaults"]} for k, v in TEMPLATE_INFO.items()]


def _page(template: str, dur: float) -> str:
    info = TEMPLATE_INFO[template]
    faces = "\n".join(f"@font-face{{font-family:{fam};src:url(fonts/{f})}}" for fam, f in info["fonts"].items())
    warm = "".join(f'<span style="font-family:{fam}">Aa₹1</span>' for fam in info["fonts"])
    scripts = "".join(f'<script src="{s}"></script>' for s in ["data.js", "gsap.min.js", "common.js", *info["scripts"], f"{template}.js"])
    return f"""<!doctype html>
<html lang="en"><head><meta charset="UTF-8" />
<meta name="viewport" content="width={W}, height={H}" />
<style>
{faces}
*{{margin:0;padding:0;box-sizing:border-box}}
html,body{{width:{W}px;height:{H}px;overflow:hidden;background:#000}}
#root{{position:relative;width:{W}px;height:{H}px;overflow:hidden}}
#cv{{position:absolute;left:0;top:0;width:{W}px;height:{H}px}}
#warm{{position:absolute;left:-9999px;top:0;font-size:20px}}
</style></head><body>
<div id="root" data-composition-id="main" data-start="0" data-duration="{dur:.3f}" data-width="{W}" data-height="{H}">
 <div id="stage" class="clip" data-start="0" data-duration="{dur:.3f}" data-track-index="0"><canvas id="cv" width="{W}" height="{H}"></canvas></div>
 <div id="warm">{warm}</div>
</div>
{scripts}
</body></html>"""


def build_project(template: str, reel: dict, proj: Path) -> Path:
    """Write a self-contained HyperFrames project for this reel."""
    if template not in TEMPLATE_INFO:
        raise ValueError(f"unknown template {template!r}")
    if proj.exists():
        shutil.rmtree(proj)
    (proj / "fonts").mkdir(parents=True)
    for f in set(TEMPLATE_INFO[template]["fonts"].values()):
        shutil.copy(FONTS / f, proj / "fonts" / f)
    for s in ["common.js", *TEMPLATE_INFO[template]["scripts"], f"{template}.js"]:
        shutil.copy(TEMPLATES / s, proj / s)
    shutil.copy(RUNTIME / "node_modules" / "gsap" / "dist" / "gsap.min.js", proj / "gsap.min.js")
    (proj / "data.js").write_text("window.REEL = " + json.dumps(reel, ensure_ascii=False) + ";\n", encoding="utf-8")
    (proj / "index.html").write_text(_page(template, reel["dur"]), encoding="utf-8")
    (proj / "hyperframes.json").write_text(json.dumps({"name": proj.name}))
    return proj


def render_picture(proj: Path, out_mp4: Path, start: float | None = None, end: float | None = None,
                   quality: str = "looks") -> Path:
    if not available():
        raise RuntimeError("HyperFrames runtime not installed (cd tools/explainer/motion_runtime && npm install)")
    cli = RUNTIME / "node_modules" / ".bin" / "hyperframes"
    cmd = [str(cli), "render", str(proj), "-o", str(out_mp4), "--quiet", "--fps", str(FPS), "--quality", quality]
    if start is not None:
        cmd += ["--start", f"{start:.2f}"]
    if end is not None:
        cmd += ["--end", f"{end:.2f}"]
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=3600, cwd=str(RUNTIME))
    if p.returncode != 0 or not out_mp4.exists():
        raise RuntimeError(f"hyperframes render failed: {(p.stderr or p.stdout)[-1200:]}")
    return out_mp4


def mux(picture: Path, voice: str, events: list[dict], dur: float, out: Path, work: Path,
        music_path: str | None = None, preview_seconds: float | None = None) -> Path:
    """Voice (-14 LUFS) + effects bed + ducked music under the picture."""
    bed = sound.render_bed(events, dur, work / "sfx_bed.wav")
    inputs = ["-i", str(picture), "-i", voice, "-i", str(bed)]
    music_label = None
    if music_path:
        inputs += ["-stream_loop", "-1", "-i", music_path]
        music_label = "3:a"
    # a little more headroom than the shared mix: AAC pushes true peaks up by a few tenths of a dB
    graph = sound.mix_filter("1:a", "2:a", music_label).replace("alimiter=limit=0.89", "alimiter=limit=0.84")
    length = preview_seconds or dur
    vf = ["-vf", "scale=540:-2"] if preview_seconds else []
    q = ["-preset", "ultrafast", "-crf", "28"] if preview_seconds else ["-c:v", "copy"]
    vcodec = ["-c:v", "libx264", *q, "-pix_fmt", "yuv420p"] if preview_seconds else q
    cmd = ["ffmpeg", "-y", "-v", "error", *inputs, "-filter_complex", graph, "-map", "0:v", "-map", "[aout]",
           *vf, *vcodec, "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-movflags", "+faststart",
           "-t", f"{length:.3f}", str(out)]
    p = subprocess.run(cmd, capture_output=True, text=True)
    if p.returncode != 0:
        raise RuntimeError(f"ffmpeg mix failed: {p.stderr[-1200:]}")
    return out
