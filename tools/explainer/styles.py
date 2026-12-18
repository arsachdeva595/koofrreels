"""Edit styles for Explainer Cut: presets, learning a style from reference reels, notes → rules.

A style is a markdown file in skills/pipelines/explainer/styles/<slug>.md:

    ---
    name: Explainer (Dev-style)
    accent: "#FF5A2C"
    cream: "#F3E4C8"
    speed: 1.0
    brand_mark: SWB
    caption_case: upper      # upper | lower
    caption_size: small      # small | big (one big word under the face)
    ---
    ## Rules
    - extra rules Claude follows on top of explainer-director.md
    ## Notes log
    - 2026-12-18: a note the creator gave

A note given twice becomes a rule (Claude decides whether a new note repeats an old one).
"""
from __future__ import annotations

import base64
import datetime as dt
import json
import os
import re
import subprocess
from pathlib import Path

from backend.config import SKILLS_DIR

STYLES_DIR = Path(SKILLS_DIR) / "pipelines" / "explainer" / "styles"
PARAM_KEYS = ("accent", "cream", "speed", "brand_mark", "caption_case", "caption_size")


def _slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:40] or "style"


def _model() -> str:
    return os.getenv("EXPLAINER_MODEL", "claude-sonnet-4-6")


def _client():
    import anthropic
    key = os.getenv("ANTHROPIC_API_KEY", "")
    if not key:
        raise RuntimeError("ANTHROPIC_API_KEY not set")
    return anthropic.Anthropic(api_key=key)


# ── read / write ─────────────────────────────────────────────────────────────

def load(slug: str) -> dict:
    path = STYLES_DIR / f"{_slug(slug)}.md"
    if not path.exists():
        return {"slug": slug, "name": slug, "params": {}, "rules": [], "notes": []}
    text = path.read_text(encoding="utf-8")
    params, name = {}, slug
    m = re.match(r"---\n(.*?)\n---\n", text, re.S)
    if m:
        for line in m.group(1).splitlines():
            if ":" not in line:
                continue
            k, v = line.split(":", 1)
            v = v.strip()
            v = v.split('"')[1] if v.startswith('"') else v.split(" #")[0].strip()
            if k.strip() == "name":
                name = v
            elif k.strip() in PARAM_KEYS:
                params[k.strip()] = float(v) if k.strip() == "speed" else v
    def section(title):
        mm = re.search(rf"## {title}\n(.*?)(?=\n## |\Z)", text, re.S)
        return [ln[2:].strip() for ln in (mm.group(1).splitlines() if mm else []) if ln.startswith("- ")]
    return {"slug": _slug(slug), "name": name, "params": params, "rules": section("Rules"), "notes": section("Notes log")}


def save(style: dict) -> Path:
    STYLES_DIR.mkdir(parents=True, exist_ok=True)
    p = style.get("params", {})
    head = [f"name: {style['name']}"] + [f'{k}: "{p[k]}"' if isinstance(p[k], str) else f"{k}: {p[k]}"
                                         for k in PARAM_KEYS if k in p]
    body = ("---\n" + "\n".join(head) + "\n---\n## Rules\n" + "".join(f"- {r}\n" for r in style.get("rules", []))
            + "\n## Notes log\n" + "".join(f"- {n}\n" for n in style.get("notes", [])))
    path = STYLES_DIR / f"{_slug(style['slug'])}.md"
    path.write_text(body, encoding="utf-8")
    return path


def list_styles() -> list[dict]:
    if not STYLES_DIR.exists():
        return []
    out = []
    for f in sorted(STYLES_DIR.glob("*.md")):
        s = load(f.stem)
        out.append({"slug": s["slug"], "name": s["name"], "params": s["params"], "rules": len(s["rules"])})
    return out


def rules_text(style: dict) -> str:
    if not style.get("rules"):
        return ""
    return "\n\n## House rules for this style (they override the defaults above)\n" + \
        "\n".join(f"- {r}" for r in style["rules"])


# ── notes → rules ────────────────────────────────────────────────────────────

def add_note(slug: str, note: str) -> tuple[str | None, float]:
    """Log the note. If it repeats an earlier note, promote it to a rule. Returns (new rule or None, cost)."""
    style = load(slug)
    note = " ".join(note.split())
    earlier = [re.sub(r"^\d{4}-\d{2}-\d{2}: ", "", n) for n in style["notes"]]
    style["notes"].append(f"{dt.date.today().isoformat()}: {note}")
    rule, cost = None, 0.0
    if earlier and os.getenv("ANTHROPIC_API_KEY"):
        resp = _client().messages.create(
            model=_model(), max_tokens=300,
            system=("You keep an editor's style rules. A note the creator has given before becomes a standing rule. "
                    "Only general, reusable preferences count (pacing, captions, zooms, sound, layout choices); "
                    "notes about one specific video's content never do."),
            messages=[{"role": "user", "content":
                       f"Earlier notes:\n" + "\n".join(f"- {n}" for n in earlier[-40:]) +
                       f"\n\nCurrent rules:\n" + "\n".join(f"- {r}" for r in style["rules"]) +
                       f"\n\nNew note: {note}\n\nDoes the new note repeat an earlier note and is not already a rule? "
                       'Return ONLY JSON: {"rule": "<one-line rule in plain words>"} or {"rule": null}'}])
        m = re.search(r"\{.*\}", resp.content[0].text, re.S)
        rule = (json.loads(m.group(0)) if m else {}).get("rule")
        cost = resp.usage.input_tokens / 1e6 * 3.0 + resp.usage.output_tokens / 1e6 * 15.0
        if rule:
            style["rules"].append(rule)
    save(style)
    return rule, cost


# ── learn a style from reference reels ───────────────────────────────────────

def _ref_stats(path: str) -> dict:
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path],
                         capture_output=True, text=True).stdout.strip()
    dur = float(out or 0)
    p = subprocess.run(["ffmpeg", "-hide_banner", "-i", path, "-filter:v", "select='gt(scene,0.3)',showinfo",
                        "-an", "-f", "null", "-"], capture_output=True, text=True)
    cuts = [float(x) for x in re.findall(r"pts_time:([\d.]+)", p.stderr)]
    return {"duration": round(dur, 1), "cuts": len(cuts),
            "avg_shot_seconds": round(dur / (len(cuts) + 1), 2) if dur else None,
            "cut_times": [round(c, 1) for c in cuts[:60]]}


def _sheet(path: str, out: Path, duration: float) -> Path:
    n = max(8, min(40, int(duration)))
    fps = n / max(duration, 1)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", path, "-vf",
                    f"fps={fps:.4f},scale=180:320,tile=8x{(n + 7) // 8}", "-frames:v", "1", "-q:v", "5", str(out)],
                   check=True)
    return out


def learn(name: str, video_paths: list[str], work: Path) -> tuple[dict, float]:
    """Study 1-5 reference reels and write a style file. Returns (style, cost)."""
    work.mkdir(parents=True, exist_ok=True)
    content, stats = [], []
    for k, p in enumerate(video_paths[:5]):
        st = _ref_stats(p)
        stats.append(st)
        sheet = _sheet(p, work / f"ref_{k}.jpg", st["duration"])
        content.append({"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                                     "data": base64.b64encode(sheet.read_bytes()).decode()}})
        content.append({"type": "text", "text": f"Reference {k + 1}: frames sampled evenly, left to right, top to bottom. "
                                                 f"Measured: {json.dumps(st)}"})
    content.append({"type": "text", "text": (
        "These are short vertical reels whose editing the creator loves. Study them like an editor and write the "
        "style our renderer should follow. Our renderer has fixed fonts (a heavy condensed display face and a clean "
        "sans), layouts face / split / broll / card / motion, captions, headlines with accent words, punch-in zooms "
        "and whoosh/pop/tick sounds. Describe what to DO with those: pacing (how often to cut, given the measured "
        "shot length), which layouts and how often, headline habits, caption case and size, when to zoom, colour "
        "accent, what they never do. Patterns that show in several references matter most; borrow pacing and "
        "habits, never their footage or branding.\n"
        'Return ONLY JSON: {"accent": "#RRGGBB", "cream": "#RRGGBB", "speed": 1.0, "caption_case": "upper|lower", '
        '"caption_size": "small|big", "rules": ["8-15 short, concrete rules"]}')})
    resp = _client().messages.create(model=_model(), max_tokens=2000, messages=[{"role": "user", "content": content}])
    m = re.search(r"\{.*\}", resp.content[0].text, re.S)
    data = json.loads(m.group(0))
    params = {k: data[k] for k in ("accent", "cream", "speed", "caption_case", "caption_size") if data.get(k)}
    if not re.fullmatch(r"#[0-9A-Fa-f]{6}", str(params.get("accent", ""))):
        params.pop("accent", None)
    if not re.fullmatch(r"#[0-9A-Fa-f]{6}", str(params.get("cream", ""))):
        params.pop("cream", None)
    params["speed"] = min(1.6, max(0.9, float(params.get("speed", 1.0))))
    style = {"slug": _slug(name), "name": name, "params": params, "rules": [str(r) for r in data.get("rules", [])][:15],
             "notes": [f"{dt.date.today().isoformat()}: learned from {len(stats)} reference reel(s), "
                       f"avg shot {', '.join(str(s['avg_shot_seconds']) for s in stats)} s"]}
    save(style)
    cost = resp.usage.input_tokens / 1e6 * 3.0 + resp.usage.output_tokens / 1e6 * 15.0
    return style, cost
