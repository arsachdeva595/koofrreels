"""
Faceless reels: a voiceover becomes a 9:16 reel drawn entirely in code, in one of the templates
(Marker on paper, Swiss motion, Data story). No face, no stock footage.

  voice (ElevenLabs from the script, or an uploaded recording) → word timings
  → Claude plans scenes (statement / number / compare / steps / timeline / trend)
  → APPROVAL 1: the scene list
  → 5-second preview → APPROVAL 2: render, or notes (loops back)
  → full render vN → self-check (loudness, frozen frames, Claude looks at a contact sheet) → deliver

Notes after delivery make v2, v3... from the saved voice and words, never overwriting.
Rules Claude follows: skills/pipelines/faceless/faceless-director.md
"""
from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any

from backend import settings_manager
from backend.config import PROJECTS_DIR
from backend.job_manager import Job, JobStatus
from tools.explainer import edit_brain, music, qa
from tools.explainer.renderer import loudness
from tools.faceless import planner, render, voice

PREVIEW_SECONDS = 5.0


def project_dir(project_id: str) -> Path:
    d = (PROJECTS_DIR / project_id).resolve()
    if not d.is_relative_to(PROJECTS_DIR.resolve()) or not project_id.startswith("faceless-"):
        raise ValueError("bad project id")
    return d


def _save(path: Path, data: Any) -> None:
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False))


def _load(path: Path, default=None):
    return json.loads(path.read_text()) if path.exists() else default


def file_url(project_id: str, path: Path | str) -> str:
    return f"/faceless/file/{project_id}/{Path(path).name}"


def _reel(plan: dict, words: list[dict], dur: float, params: dict) -> dict:
    """Everything the template page needs, in one dict (becomes data.js)."""
    tpl = params.get("template") or "marker"
    style = {**render.TEMPLATE_INFO[tpl]["defaults"]}
    for k in ("brand_mark", "accent"):
        if params.get(k) not in (None, ""):
            style[k] = params[k]
    scenes = planner.timeline(plan, words, dur)
    return {"dur": round(dur, 3), "style": style, "scenes": scenes,
            "captions": planner.captions(words) if params.get("captions", True) else []}


def _music(job: Job, params: dict, pdir: Path, dur: float) -> str | None:
    if params.get("music_path"):
        return params["music_path"]
    if not params.get("music_ai"):
        return None
    dest = pdir / f"music_{int(dur)}.mp3"
    if not dest.exists():
        job.begin_stage("music", "Composing music", f"{dur:.0f} s instrumental")
        try:
            music.compose(dur, dest, params.get("music_prompt", ""))
            job.end_stage("music", "Music ready")
        except Exception as e:
            job.end_stage("music", f"Skipped music: {str(e)[:80]}")
            return None
    return str(dest)


def _render(job: Job | None, project_id: str, plan: dict, words: list[dict], params: dict,
            out: Path, preview: bool = False) -> dict:
    pdir = project_dir(project_id)
    dur = float(_load(pdir / "voice.json")["duration"])
    reel = _reel(plan, words, dur, params)
    proj = render.build_project(params.get("template") or "marker", reel, pdir / ("page_preview" if preview else "page"))
    picture = pdir / "work" / ("preview_picture.mp4" if preview else "picture.mp4")
    picture.parent.mkdir(exist_ok=True)
    render.render_picture(proj, picture, end=PREVIEW_SECONDS if preview else None, quality="draft" if preview else "looks")
    events = planner.sfx_events(reel["scenes"])
    music_path = None if preview or job is None else _music(job, params, pdir, dur)
    render.mux(picture, str(pdir / "voice.wav"), events, dur, out, pdir / "work",
               music_path=music_path, preview_seconds=PREVIEW_SECONDS if preview else None)
    return {"duration_seconds": dur, "scenes": len(reel["scenes"]), "sfx_count": len(events),
            "cut_times": [s["t0"] for s in reel["scenes"][1:]], "reel": reel}


def _self_check(video: Path, info: dict, pdir: Path, version: int) -> tuple[dict, float]:
    sheet, times = qa.contact_sheet(str(video), info["cut_times"], pdir / "output" / f"contact_v{version}.jpg",
                                    info["duration_seconds"])
    summary = "\n".join(f'{s["t0"]:.1f}s {s["type"]}: {s.get("text", "")} {s.get("display", "")}'
                        for s in info["reel"]["scenes"])
    review, cost = qa.vision_review(sheet, times, summary)
    report = {"loudness": loudness(str(video)), "safe_zone_issues": [],
              "frozen_frames": qa.frozen_frames(str(video), min_dur=1.5),
              "review": review, "contact_sheet": sheet.name}
    problems = len(report["frozen_frames"]) + len(review.get("issues") or [])
    lufs = report["loudness"].get("lufs")
    if lufs is not None and abs(lufs + 14) > 1.0:
        problems += 1
    report["ok"] = problems == 0
    _save(pdir / f"qa_v{version}.json", report)
    return report, cost


def _render_version(job: Job, project_id: str, plan: dict, words: list[dict], params: dict, cost: float) -> None:
    pdir = project_dir(project_id)
    out_dir = pdir / "output"
    version = 1
    while (out_dir / f"{project_id}_v{version}.mp4").exists():
        version += 1
    out = out_dir / f"{project_id}_v{version}.mp4"
    job.begin_stage("compose", f"Rendering v{version}", "Drawing every frame...")
    job.update(progress_pct=60)
    info = _render(job, project_id, plan, words, params, out)
    _save(pdir / f"plan_v{version}.json", plan)
    job.end_stage("compose", f"v{version}: {info['scenes']} scenes, {info['duration_seconds']:.1f}s")

    job.begin_stage("review", "Self-check", "Loudness, frozen frames, contact sheet...")
    job.update(progress_pct=90)
    report, c = _self_check(out, info, pdir, version)
    cost += c
    issues = len(report["review"].get("issues") or []) + len(report["frozen_frames"])
    job.end_stage("review", "All clear" if report["ok"] else f"{issues} thing(s) to look at")

    versions = _load(pdir / "versions.json", [])
    versions.append({"version": version, "video": file_url(project_id, out), "clean": None,
                     "contact_sheet": file_url(project_id, out_dir / report["contact_sheet"]),
                     "duration": info["duration_seconds"], "qa_ok": report["ok"]})
    _save(pdir / "versions.json", versions)
    job.update(status=JobStatus.COMPLETED, progress_pct=100, message=f"v{version} ready",
               result={"output_path": str(out), "project_id": project_id, "version": version, "versions": versions,
                       "qa": report, "cost_usd": round(cost, 4), "title": plan.get("title", ""),
                       "duration_seconds": info["duration_seconds"], "segments": info["scenes"]})


def _approval_payload(stage: str, project_id: str, plan: dict, words: list[dict], **extra) -> dict:
    return {"module": "faceless", "stage": stage, "project_id": project_id, "plan": plan,
            "words": [{"i": w["i"], "t": w["text"], "s": round(w["start"], 2)} for w in words], **extra}


def _apply_response(job: Job, plan: dict, words: list[dict], resp: dict) -> tuple[dict, float]:
    cost = 0.0
    if resp.get("plan"):
        plan = planner.repair(resp["plan"], words)
    if resp.get("notes"):
        job.begin_stage("storyboard", "Applying your notes", resp["notes"][:80])
        revised, cost = planner.revise(plan, words, resp["notes"])
        plan = planner.repair(revised, words)
        job.end_stage("storyboard", f"{len(plan['scenes'])} scenes")
    return plan, cost


def run_faceless_pipeline(job: Job, params: dict[str, Any]) -> None:
    project_id = f"faceless-{uuid.uuid4().hex[:8]}"
    pdir = project_dir(project_id)
    for d in ("work", "output"):
        (pdir / d).mkdir(parents=True, exist_ok=True)
    _save(pdir / "params.json", params)
    cost = 0.0
    try:
        job.update(status=JobStatus.RUNNING, progress_pct=3, result={"project_id": project_id})
        job.begin_stage("voice", "Voiceover", "Recording the script..." if not params.get("voice_path") else "Preparing your recording...")
        wav, dur, words, engine = voice.voice_and_words(
            pdir / "work", script=params.get("script", ""), upload=params.get("voice_path"),
            voice_id=params.get("voice_id") or settings_manager.get("elevenlabs_voice_id", "") or None,
            speed=float(params.get("speed") or 1.0), language=params.get("language") or None)
        (pdir / "voice.wav").write_bytes(Path(wav).read_bytes())
        cost += edit_brain.romanize_if_needed(words)
        _save(pdir / "transcript.json", words)
        _save(pdir / "voice.json", {"duration": dur, "engine": engine})
        job.end_stage("voice", f"{dur:.1f}s, {len(words)} words via {engine}")
        job.update(progress_pct=20)

        job.begin_stage("storyboard", "Claude is planning scenes", "Numbers, comparisons, steps...")
        raw, c = planner.plan(words, params.get("template") or "marker", params.get("brief", ""),
                              settings_manager.get_brand_voice() if params.get("use_brand_voice", True) else "")
        cost += c
        plan = planner.repair(raw, words)
        _save(pdir / "plan_claude.json", plan)
        job.end_stage("storyboard", f"{len(plan['scenes'])} scenes planned")
        job.update(progress_pct=35)

        if not params.get("auto_approve"):
            job.request_approval(_approval_payload("cutlist", project_id, plan, words))
            if not job.wait_for_approval(timeout=3600):
                raise RuntimeError("Approval timed out")
            plan, c = _apply_response(job, plan, words, job.approval_response or {})
            cost += c
            n = 0
            while True:
                n += 1
                job.begin_stage("preview", "5-second test", "Drawing the opening...")
                prev = pdir / "output" / f"preview_{n}.mp4"
                _render(None, project_id, plan, words, params, prev, preview=True)
                job.end_stage("preview", "Preview ready")
                job.update(progress_pct=50)
                job.request_approval(_approval_payload("preview", project_id, plan, words,
                                                       preview_url=file_url(project_id, prev)))
                if not job.wait_for_approval(timeout=3600):
                    raise RuntimeError("Approval timed out")
                resp = job.approval_response or {}
                plan, c = _apply_response(job, plan, words, resp)
                cost += c
                if resp.get("action") == "render":
                    break
        _render_version(job, project_id, plan, words, params, cost)
    except Exception as e:
        job.update(status=JobStatus.FAILED, error=str(e), message=f"Failed: {e}")
        raise


def run_faceless_revision(job: Job, project_id: str, plan: dict | None, notes: str) -> None:
    try:
        pdir = project_dir(project_id)
        params = _load(pdir / "params.json")
        words = _load(pdir / "transcript.json")
        versions = _load(pdir / "versions.json", [])
        last = _load(pdir / f"plan_v{versions[-1]['version']}.json") if versions else _load(pdir / "plan_claude.json")
        job.update(status=JobStatus.RUNNING, progress_pct=5, result={"project_id": project_id})
        plan, cost = _apply_response(job, planner.repair(plan or last, words), words, {"notes": notes})
        _render_version(job, project_id, plan, words, params, cost)
    except Exception as e:
        job.update(status=JobStatus.FAILED, error=str(e), message=f"Failed: {e}")
        raise
