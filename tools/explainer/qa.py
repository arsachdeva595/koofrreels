"""Checks run on every render, before anyone sees it.

- safe_zone: renders the text layer alone (no video under it) and finds any text pixel
  outside 285-1635 px from the top, where Instagram/TikTok buttons sit.
- contact_sheet: one frame per second plus a frame just after every cut, for the vision review.
- frozen_frames / loudness: mechanical checks with ffmpeg.
- vision_review: Claude looks at the contact sheet and reports problems a human would catch.
"""
from __future__ import annotations

import base64
import json
import os
import re
import subprocess
from pathlib import Path

import numpy as np

W, H = 1080, 1920


def safe_zone(ass_path: Path, duration: float, fonts_dir: Path, top: int = 285, bottom: int = 1635,
              fps: float = 4.0) -> list[dict]:
    """Return [{t, outside_px, rows}] for sampled moments with text outside the zone."""
    a = str(ass_path.resolve()).replace(":", r"\:").replace("'", r"\'")
    f = str(fonts_dir).replace(":", r"\:")
    sw, sh = W // 4, H // 4  # quarter size is plenty to find stray text
    cmd = ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"color=black:s={W}x{H}:r={fps}:d={duration:.2f}",
           "-vf", f"ass='{a}':fontsdir='{f}',scale={sw}:{sh},format=gray", "-f", "rawvideo", "-"]
    raw = subprocess.run(cmd, capture_output=True, check=True).stdout
    frames = np.frombuffer(raw, np.uint8).reshape(-1, sh, sw)
    t_top, t_bot = top // 4, bottom // 4
    issues = []
    for k, fr in enumerate(frames):
        lit = fr > 60
        out_rows = np.concatenate([lit[:t_top].any(axis=1).nonzero()[0],
                                   lit[t_bot:].any(axis=1).nonzero()[0] + t_bot])
        if out_rows.size:
            issues.append({"t": round(k / fps, 2), "outside_px": int(lit[:t_top].sum() + lit[t_bot:].sum()) * 16,
                           "rows": [int(out_rows.min()) * 4, int(out_rows.max()) * 4]})
    return issues


def contact_sheet(video: str, cut_times: list[float], out_path: Path, duration: float) -> tuple[Path, list[float]]:
    times = sorted({round(t, 2) for t in [*np.arange(0.5, duration, 1.0), *[c + 0.12 for c in cut_times]]
                    if t < duration - 0.05})
    times = times[:48]
    tiles = []
    for i, t in enumerate(times):
        p = out_path.parent / f"_cs_{i:03d}.jpg"
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", f"{t:.2f}", "-i", video, "-frames:v", "1",
                        "-vf", "scale=216:384", "-q:v", "4", str(p)], check=True)
        tiles.append(p)
    cols = 8
    rows = (len(tiles) + cols - 1) // cols
    while len(tiles) < rows * cols:  # pad the grid with the last tile
        tiles.append(tiles[-1])
    args = []
    for p in tiles:
        args += ["-i", str(p)]
    layout = "|".join(f"{(i % cols) * 216}_{(i // cols) * 384}" for i in range(len(tiles)))
    subprocess.run(["ffmpeg", "-v", "error", "-y", *args, "-filter_complex",
                    f"xstack=inputs={len(tiles)}:layout={layout}", "-q:v", "4", str(out_path)], check=True)
    for p in set(tiles):
        p.unlink(missing_ok=True)
    return out_path, times


def frozen_frames(video: str, min_dur: float = 0.8) -> list[dict]:
    p = subprocess.run(["ffmpeg", "-hide_banner", "-i", video, "-vf", f"freezedetect=n=0.002:d={min_dur}",
                        "-map", "0:v", "-f", "null", "-"], capture_output=True, text=True)
    starts = re.findall(r"freeze_start: ([\d.]+)", p.stderr)
    durs = re.findall(r"freeze_duration: ([\d.]+)", p.stderr)
    return [{"t": float(s), "seconds": float(d)} for s, d in zip(starts, durs)]


def vision_review(sheet: Path, times: list[float], plan_summary: str) -> tuple[dict, float]:
    """Claude looks at the contact sheet. Returns ({ok, issues:[{t, problem, fix}]}, cost)."""
    import anthropic

    key = os.getenv("ANTHROPIC_API_KEY", "")
    if not key:
        return {"ok": None, "issues": [], "note": "ANTHROPIC_API_KEY not set, vision review skipped"}, 0.0
    img = base64.b64encode(sheet.read_bytes()).decode()
    prompt = (
        "This is a contact sheet of a 9:16 reel, read left to right, top to bottom. "
        f"Tile times in seconds: {json.dumps(times)}.\n"
        f"Edit plan summary:\n{plan_summary}\n\n"
        "Check like a senior editor before posting: cut-off heads or faces cropped badly, captions "
        "covering the face or mouth, text cut off at edges, headlines that overlap each other, "
        "misspelled or garbled text, black or broken frames, B-roll that does not match its headline. "
        "Ignore anything that is fine. Return ONLY JSON: "
        '{"ok": true|false, "issues": [{"t": seconds, "problem": "...", "fix": "..."}]}'
    )
    client = anthropic.Anthropic(api_key=key)
    resp = client.messages.create(
        model=os.getenv("EXPLAINER_MODEL", "claude-sonnet-4-6"), max_tokens=1500,
        messages=[{"role": "user", "content": [
            {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": img}},
            {"type": "text", "text": prompt}]}],
    )
    text = resp.content[0].text
    m = re.search(r"\{.*\}", text, re.S)
    out = json.loads(m.group(0)) if m else {"ok": None, "issues": [], "note": text[:300]}
    cost = resp.usage.input_tokens / 1e6 * 3.0 + resp.usage.output_tokens / 1e6 * 15.0
    return out, cost
