"""B-roll resolver for Explainer Cut. Tries real footage before stock, stock before AI.

Order per split/broll segment:
  1. upload   a clip the creator uploaded for this video (Claude picked it by filename)
  2. capture  a website the creator named: recorded as a smooth scroll of the real page (proof)
  3. koofr    the creator's own footage library on Koofr, matched by Claude from file/folder names
  4. pexels   stock, for generic shots
  5. ai       Veo on the creator's Vertex project, capped per reel, labelled "AI ILLUSTRATION"
  6. none     split falls back to the creator's face, broll to a headline card
Every segment records which source it got (seg["broll_source"]) so the creator can see and swap it.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from urllib.parse import urlparse

from tools.explainer.motion import RUNTIME

def _h(text: str) -> str:
    return hashlib.sha1(text.encode()).hexdigest()[:10]


VIDEO_EXT = {".mp4", ".mov", ".m4v", ".mkv", ".webm"}


# ── website capture → scroll clip ────────────────────────────────────────────

def capture_scroll(url: str, dest: Path, seconds: float = 6.0) -> Path | None:
    """Screenshot the real page with HyperFrames capture and pan down it."""
    if urlparse(url).scheme not in ("http", "https"):
        return None
    cli = RUNTIME / "node_modules" / ".bin" / "hyperframes"
    if not cli.exists():
        return None
    work = dest.with_suffix("")
    if work.exists():
        shutil.rmtree(work)
    p = subprocess.run([str(cli), "capture", url, "-o", str(work), "--skip-vision", "--skip-assets",
                        "--max-screenshots", "2", "--json"], capture_output=True, text=True, timeout=240,
                       cwd=str(RUNTIME))
    shot = work / "screenshots" / "full-page.png"
    if p.returncode != 0 or not shot.exists():
        return None
    # page scaled to 1080 wide, pan the top 1.6 screens with an ease (no frantic scrolling)
    probe = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=width,height", "-of", "csv=p=0",
                            str(shot)], capture_output=True, text=True).stdout.strip().split(",")
    w, h = int(probe[0]), int(probe[1])
    zw = 1080 if w <= 900 else 1760            # desktop pages: zoom so the centre column reads on a phone
    sh = int(h * zw / w)
    travel = max(0, min(sh - 1920, int(1920 * 0.9)))
    ease = f"(1-cos(PI*min(t/{seconds:.2f},1)))/2"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-loop", "1", "-framerate", "30", "-t", f"{seconds:.2f}",
                    "-i", str(shot), "-vf",
                    f"scale={zw}:-2,crop=1080:'min(ih,1920)':(iw-1080)/2:'{travel}*{ease}',pad=1080:1920:0:0:0x0d0c0b,"
                    "format=yuv420p", "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", str(dest)],
                   check=True)
    return dest if dest.exists() else None


# ── Koofr library match ──────────────────────────────────────────────────────

def koofr_index(folder: str, cache: Path) -> list[dict]:
    if cache.exists():
        return json.loads(cache.read_text())
    from tools.koofr.koofr_browser import KoofrBrowser
    r = KoofrBrowser().execute({"operation": "list_clips", "path": folder, "recursive": True})
    if not r.success:
        return []
    clips = [{"path": c["path"], "mount_id": r.data["mount_id"], "size": c.get("size_bytes", 0)}
             for c in r.data["clips"]]
    cache.write_text(json.dumps(clips))
    return clips


def koofr_match(needs: list[dict], clips: list[dict]) -> tuple[dict[int, str], float]:
    """One Claude call: for each segment need, the best library clip path or nothing."""
    if not needs or not clips:
        return {}, 0.0
    import anthropic
    key = os.getenv("ANTHROPIC_API_KEY", "")
    if not key:
        return {}, 0.0
    lib = "\n".join(c["path"] for c in clips[:1500])
    want = "\n".join(f'{n["k"]}: {n["what"]}' for n in needs)
    resp = anthropic.Anthropic(api_key=key).messages.create(
        model=os.getenv("EXPLAINER_MODEL", "claude-sonnet-4-6"), max_tokens=1500,
        system=("You match B-roll needs to a creator's own footage library using only file and folder names "
                "(folders usually name the place, event or product). Pick a clip only when its path clearly "
                "shows what the segment needs; otherwise leave it out. A wrong clip is worse than none."),
        messages=[{"role": "user", "content":
                   f"Segment needs (index: what to show):\n{want}\n\nLibrary paths:\n{lib}\n\n"
                   'Return ONLY JSON: {"<index>": "<exact path>"} for confident matches.'}])
    text = resp.content[0].text
    m = re.search(r"\{.*\}", text, re.S)
    out = {}
    paths = {c["path"] for c in clips}
    for k, v in (json.loads(m.group(0)) if m else {}).items():
        if str(v) in paths and str(k).isdigit():
            out[int(k)] = str(v)
    cost = resp.usage.input_tokens / 1e6 * 3.0 + resp.usage.output_tokens / 1e6 * 15.0
    return out, cost


def koofr_fetch(path: str, clips: list[dict], dest_dir: Path) -> str | None:
    from tools.koofr.koofr_downloader import KoofrDownloader
    mount = next((c["mount_id"] for c in clips if c["path"] == path), None)
    if not mount:
        return None
    safe = re.sub(r"[^A-Za-z0-9._-]+", "_", path.strip("/"))
    r = KoofrDownloader().execute({"mount_id": mount, "file_path": path, "dest_dir": str(dest_dir),
                                   "filename": safe})
    return r.data["local_path"] if r.success else None


# ── AI shot (Veo) ────────────────────────────────────────────────────────────

def ai_shot(prompt: str, dest: Path, layout: str) -> str | None:
    from backend import settings_manager
    from tools.ai.veo3_client import Veo3Client
    project = settings_manager.get("vertex_project_id")
    if not project or not prompt:
        return None
    r = Veo3Client().execute({
        "operation": "text_to_video",
        "prompt": prompt + " Vertical framing, no text, no logos, no captions on screen.",
        "dest_path": str(dest), "vertex_project_id": project,
        "vertex_location": settings_manager.get("vertex_location", "us-central1"),
        "duration": 4, "aspect_ratio": "9:16" if layout == "broll" else "16:9",
        "model": settings_manager.get("veo_standard_model") or None,
    })
    return r.data["local_path"] if r.success else None


# ── the resolver ─────────────────────────────────────────────────────────────

def resolve(plan: dict, *, uploads: dict[str, str], dl_dir: Path, use_pexels: bool = True,
            koofr_folder: str = "", ai_budget: int = 0) -> tuple[list[str], float]:
    """Fill seg broll_path / broll_source / credit / layout_render. Returns (notes, cost)."""
    from tools.video.pexels_downloader import PexelsDownloader
    dl_dir.mkdir(parents=True, exist_ok=True)
    cache_file = dl_dir / "resolved.json"   # persists across previews and versions: no re-downloads
    cache = json.loads(cache_file.read_text()) if cache_file.exists() else {}
    pex_cache = {k[4:]: v for k, v in cache.items() if k.startswith("pex:") and (v is None or Path(v).exists())}
    cap_cache = {k[4:]: v for k, v in cache.items() if k.startswith("cap:") and v and Path(v).exists()}
    ai_cache = {k[3:]: v for k, v in cache.items() if k.startswith("ai:") and v and Path(v).exists()}
    notes, cost = [], 0.0
    segs = plan["segments"]
    for s in segs:
        s["layout_render"] = s["layout"]
        for k in ("broll_path", "credit", "broll_source"):
            s.pop(k, None)
    wanting = [k for k, s in enumerate(segs) if s["layout"] in ("split", "broll")]

    # 1. uploads
    for k in wanting:
        p = uploads.get(segs[k].get("broll_file") or "")
        if p:
            segs[k].update(broll_path=p, broll_source="upload")

    # 2. website capture
    for k in wanting:
        s = segs[k]
        url = (s.get("capture_url") or "").strip()
        if s.get("broll_path") or not url:
            continue
        if url not in cap_cache:
            got = capture_scroll(url, dl_dir / f"capture_{_h(url)}.mp4")
            cap_cache[url] = str(got) if got else None
        if cap_cache[url]:
            s.update(broll_path=cap_cache[url], broll_source="capture",
                     credit=f"Source: {urlparse(url).netloc}")

    # 3. Koofr library (one Claude call for all open segments)
    if koofr_folder:
        clips = koofr_index(koofr_folder, dl_dir / "koofr_index.json")
        needs = [{"k": k, "what": " / ".join(x for x in (segs[k].get("broll_query"), segs[k].get("headline", "").replace("*", ""),
                                                          segs[k].get("ai_prompt")) if x)}
                 for k in wanting if not segs[k].get("broll_path")]
        matches, c = koofr_match(needs, clips)
        cost += c
        for k, path in matches.items():
            local = koofr_fetch(path, clips, dl_dir)
            if local:
                segs[k].update(broll_path=local, broll_source="koofr")

    # 4. Pexels
    if use_pexels:
        for k in wanting:
            s = segs[k]
            q = s.get("broll_query")
            if s.get("broll_path") or not q:
                continue
            if q not in pex_cache:
                r = PexelsDownloader().execute({"query": q, "dest_dir": str(dl_dir), "max_results": 1, "min_duration": 3,
                                                "orientation": "portrait" if s["layout"] == "broll" else "landscape"})
                pex_cache[q] = r.data["clips"][0]["local_path"] if r.success and r.data.get("clips") else None
            if pex_cache[q]:
                s.update(broll_path=pex_cache[q], broll_source="pexels", credit="Video: Pexels")

    # 5. AI, capped
    used = 0
    for k in wanting:
        s = segs[k]
        if s.get("broll_path") or used >= ai_budget or not s.get("ai_prompt"):
            continue
        p = ai_cache.get(s["ai_prompt"])
        if not p:
            p = ai_shot(s["ai_prompt"], dl_dir / f"ai_{_h(s['ai_prompt'])}.mp4", s["layout"])
            ai_cache[s["ai_prompt"]] = p
        if p:
            used += 1
            s.update(broll_path=p, broll_source="ai", credit="AI ILLUSTRATION")

    cache = {**{f"pex:{k}": v for k, v in pex_cache.items()}, **{f"cap:{k}": v for k, v in cap_cache.items()},
             **{f"ai:{k}": v for k, v in ai_cache.items() if v}}
    cache_file.write_text(json.dumps(cache))

    # 6. nothing found
    for k in wanting:
        s = segs[k]
        if s.get("broll_path"):
            continue
        s["broll_source"] = "none"
        if s["layout"] == "broll" and s.get("headline"):
            s["layout_render"] = "card"      # the headline carries it on a dark card
        else:
            s["layout_render"] = "face"
        notes.append(f"segment {k + 1}: no visual for '{s.get('broll_query') or s.get('broll_file') or s.get('headline')}', "
                     f"used {s['layout_render']}")
    return notes, cost
