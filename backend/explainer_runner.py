"""
Explainer Cut pipeline (raw talking-head footage → styled explainer reel):

  transcribe (word timestamps) → Claude edit director (takes, cuts, layouts, headlines, punchlines)
  → APPROVAL 1: the cut list
  → B-roll + motion cards → 5-second preview
  → APPROVAL 2: render it, or send notes / edits (loops back to a new preview)
  → full render vN (+ captionless copy) → self-check (safe zone, loudness, frozen frames,
    Claude looks at a contact sheet) → deliver

Revisions (notes after delivery) re-use the saved transcript and make v2, v3... never overwriting.
Style rules Claude follows: skills/pipelines/explainer/explainer-director.md
"""
from __future__ import annotations

import hashlib
import json
import uuid
from pathlib import Path
from typing import Any

from backend import settings_manager
from backend.config import PROJECTS_DIR
from backend.job_manager import Job, JobStatus
from tools.explainer import broll, edit_brain, motion, music, qa, styles
from tools.explainer.renderer import DEFAULT_STYLE, loudness, render_reel
from tools.explainer.transcriber import silence_gaps, transcribe

PREVIEW_SECONDS = 5.0


# ── project state on disk ─────────────────────────────────────────────────────

def project_dir(project_id: str) -> Path:
    d = (PROJECTS_DIR / project_id).resolve()
    if not d.is_relative_to(PROJECTS_DIR.resolve()) or not project_id.startswith("explainer-"):
        raise ValueError("bad project id")
    return d


def _save(path: Path, data: Any) -> None:
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False))


def _load(path: Path, default=None):
    return json.loads(path.read_text()) if path.exists() else default


def file_url(project_id: str, path: Path | str) -> str:
    return f"/explainer/file/{project_id}/{Path(path).name}"


def _next_version(out_dir: Path, project_id: str) -> int:
    n = 1
    while (out_dir / f"{project_id}_v{n}.mp4").exists():
        n += 1
    return n


def _style(params: dict) -> dict:
    """Style preset values, overridden by anything set explicitly on this request."""
    st = dict(styles.load(params.get("style") or "explainer")["params"])
    for k in ("speed", "brand_mark", "accent", "face_y"):
        if params.get(k) not in (None, ""):
            st[k] = params[k]
    st.setdefault("face_y", None)
    return st


def _rules(params: dict) -> str:
    return styles.rules_text(styles.load(params.get("style") or "explainer"))


def _learn_note(job: Job, params: dict, notes: str) -> float:
    rule, cost = styles.add_note(params.get("style") or "explainer", notes)
    if rule:
        job.begin_stage("rules", "New house rule", rule)
        job.end_stage("rules", f"Saved: {rule}")
    return cost


def _motion_cards(plan: dict, params: dict, pdir: Path) -> list[str]:
    """Render each motion segment with HyperFrames (cached by content + length)."""
    notes = []
    st = {**DEFAULT_STYLE, **_style(params)}
    speed = float(st["speed"] or 1.0)
    accent = st["accent"]
    mdir = pdir / "motion"
    mdir.mkdir(exist_ok=True)
    for k, s in enumerate(plan["segments"]):
        if s["layout"] != "motion" or not s.get("motion"):
            continue
        dur = round((s["src_end"] - s["src_start"]) / speed, 2)
        s["motion"].setdefault("title", s.get("headline", ""))
        key = hashlib.sha1(json.dumps([s["motion"], dur, accent], sort_keys=True).encode()).hexdigest()[:12]
        out, meta = mdir / f"card_{key}.mp4", mdir / f"card_{key}.json"
        try:
            if not (out.exists() and meta.exists()):
                r = motion.render(s["motion"], dur, out, mdir / f"build_{key}", accent, st["cream"])
                _save(meta, {"ticks": r["ticks"], "pops": r["pops"]})
            m = _load(meta)
            s.update(layout_render="motion", motion_path=str(out), ticks=m["ticks"], motion_pops=m["pops"])
        except Exception as e:
            # fall back to the big-number card with the hero value
            mo = s["motion"]
            big = mo.get("result") or (mo.get("items") or [{}])[-1].get("display") if mo.get("type") == "compare" else ""
            if mo.get("type") == "counter":
                big = f'{mo.get("prefix", "")}{mo.get("value", "")}{mo.get("suffix", "")}'
            s.update(layout_render="card" if big else "face", big_text=big or s.get("big_text", ""),
                     headline=s.get("headline") or mo.get("title", ""))
            notes.append(f"segment {k + 1}: motion card failed ({str(e)[:80]}), used a simple card")
    return notes


def _prepare(plan: dict, words: list[dict], params: dict, pdir: Path) -> list[str]:
    edit_brain.attach_times(plan, words)
    notes, _ = broll.resolve(
        plan, uploads={Path(p).name: p for p in params.get("broll_paths") or []}, dl_dir=pdir / "broll",
        use_pexels=params.get("use_pexels", True), koofr_folder=params.get("koofr_broll_folder") or "",
        ai_budget=int(params.get("ai_broll_budget") or 0))
    return notes + _motion_cards(plan, params, pdir)


# ── self-check ───────────────────────────────────────────────────────────────

def _self_check(video: Path, render: dict, plan: dict, pdir: Path, version: int) -> tuple[dict, float]:
    sheet, times = qa.contact_sheet(str(video), render.get("cut_times", []),
                                    pdir / "output" / f"contact_v{version}.jpg", render["duration_seconds"])
    summary = "\n".join(f'{s["out_start"]:.1f}s {s["layout_render"]}: {s.get("headline", "")} {s.get("big_text", "")}'
                        for s in plan["segments"])
    review, cost = qa.vision_review(sheet, times, summary)
    # A motion card holds its last state on purpose while the voice finishes: not a frozen frame.
    held = [(s["out_start"], s["out_end"]) for s in plan["segments"] if s.get("layout_render") == "motion"]
    frozen = [f for f in qa.frozen_frames(str(video))
              if not any(a - 0.15 <= f["t"] and f["t"] + f["seconds"] <= b + 0.15 for a, b in held)]
    report = {
        "loudness": loudness(str(video)),
        "safe_zone_issues": render.get("safe_zone_issues", []),
        "frozen_frames": frozen,
        "review": review,
        "contact_sheet": sheet.name,
    }
    problems = (len(report["safe_zone_issues"]) + len(report["frozen_frames"])
                + len(review.get("issues") or []))
    lufs = report["loudness"].get("lufs")
    if lufs is not None and abs(lufs + 14) > 1.0:
        problems += 1
    report["ok"] = problems == 0
    _save(pdir / f"qa_v{version}.json", report)
    return report, cost


# ── full render + check, shared by first run and revisions ───────────────────

def _music(job: Job, plan: dict, params: dict, pdir: Path) -> str | None:
    """Uploaded track, or an instrumental composed to length (cached per length), or none."""
    if params.get("music_path"):
        return params["music_path"]
    if not params.get("music_ai"):
        return None
    speed = float(_style(params).get("speed") or 1.0)
    seconds = sum(s["src_end"] - s["src_start"] for s in plan["segments"]) / speed
    dest = pdir / f"music_{int(seconds)}.mp3"
    if not dest.exists():
        job.begin_stage("music", "Composing music", f"{seconds:.0f} s instrumental")
        try:
            music.compose(seconds, dest, params.get("music_prompt", ""))
            job.end_stage("music", "Music ready")
        except Exception as e:
            job.end_stage("music", f"Skipped music: {str(e)[:80]}")
            return None
    return str(dest)


def _render_version(job: Job, project_id: str, plan: dict, words: list[dict], params: dict,
                    cost: float) -> None:
    pdir = project_dir(project_id)
    out_dir = pdir / "output"
    version = _next_version(out_dir, project_id)
    out_path = out_dir / f"{project_id}_v{version}.mp4"

    job.begin_stage("compose", f"Rendering v{version}", "Cutting segments...")

    def prog(done: int, total: int) -> None:
        job.update(progress_pct=55 + int(30 * done / total), message=f"Segment {done}/{total}")

    render = render_reel(plan, words, params["video_path"], pdir / "work", out_path, _style(params),
                         on_progress=prog, music_path=_music(job, plan, params, pdir))
    _save(pdir / f"plan_v{version}.json", plan)
    job.end_stage("compose", f"v{version}: {render['segments']} segments, {render['duration_seconds']:.1f}s")

    job.begin_stage("review", "Self-check", "Safe zone, loudness, frozen frames, contact sheet...")
    job.update(progress_pct=88)
    report, c = _self_check(out_path, render, plan, pdir, version)
    cost += c
    issues = len(report["review"].get("issues") or []) + len(report["safe_zone_issues"]) + len(report["frozen_frames"])
    job.end_stage("review", "All clear" if report["ok"] else f"{issues} thing(s) to look at")

    versions = _load(pdir / "versions.json", [])
    versions.append({"version": version, "video": file_url(project_id, out_path),
                     "clean": file_url(project_id, render["clean_path"]) if render.get("clean_path") else None,
                     "contact_sheet": file_url(project_id, out_dir / report["contact_sheet"]),
                     "duration": render["duration_seconds"], "qa_ok": report["ok"]})
    _save(pdir / "versions.json", versions)

    job.update(
        status=JobStatus.COMPLETED, progress_pct=100, message=f"v{version} ready",
        result={**render, "output_path": str(out_path), "project_id": project_id, "version": version,
                "versions": versions, "qa": report, "cost_usd": round(cost, 4),
                "title": plan.get("title", "")},
    )


def _preview_loop(job: Job, project_id: str, plan: dict, words: list[dict], params: dict) -> tuple[dict, float]:
    """Render 5-second previews until the creator says go. Returns (final plan, cost)."""
    pdir = project_dir(project_id)
    cost, round_n = 0.0, 0
    while True:
        round_n += 1
        job.begin_stage("clip_selection", "Finding visuals", "Matching B-roll to each segment...")
        notes = _prepare(plan, words, params, pdir)
        job.end_stage("clip_selection", "; ".join(notes) or "All visuals found")
        job.update(progress_pct=45)

        job.begin_stage("preview", "5-second test", "Rendering the opening...")
        prev = pdir / "output" / f"preview_{round_n}.mp4"
        render_reel(json.loads(json.dumps(plan)), words, params["video_path"], pdir / "work_preview", prev,
                    _style(params), preview_seconds=PREVIEW_SECONDS, export_clean=False)
        job.end_stage("preview", "Preview ready")

        job.request_approval({
            "module": "explainer", "stage": "preview", "project_id": project_id,
            "preview_url": file_url(project_id, prev), "plan": plan, "broll_notes": notes,
            "words": [{"i": w["i"], "t": w["text"], "s": round(w["start"], 2)} for w in words],
            "broll_files": [Path(p).name for p in params.get("broll_paths") or []],
        })
        if not job.wait_for_approval(timeout=3600):
            raise RuntimeError("Approval timed out")
        resp = job.approval_response or {}
        if resp.get("plan"):
            plan = edit_brain.repair_plan(resp["plan"], words, [Path(p).name for p in params.get("broll_paths") or []])
        if resp.get("notes"):
            job.begin_stage("storyboard", "Applying your notes", resp["notes"][:80])
            revised, c = edit_brain.revise_plan(plan, words, resp["notes"], _rules(params))
            cost += c + _learn_note(job, params, resp["notes"])
            plan = edit_brain.repair_plan(revised, words, [Path(p).name for p in params.get("broll_paths") or []])
            job.end_stage("storyboard", f"{len(plan['segments'])} segments")
        if resp.get("action") == "render":
            return plan, cost


# ── entry points ─────────────────────────────────────────────────────────────

def run_explainer_pipeline(job: Job, params: dict[str, Any]) -> None:
    project_id = f"explainer-{uuid.uuid4().hex[:8]}"
    pdir = project_dir(project_id)
    for d in ("work", "work_preview", "output", "broll"):
        (pdir / d).mkdir(parents=True, exist_ok=True)
    _save(pdir / "params.json", params)
    broll_names = [Path(p).name for p in params.get("broll_paths") or []]
    cost = 0.0

    try:
        job.update(status=JobStatus.RUNNING, progress_pct=3, result={"project_id": project_id})

        job.begin_stage("transcribe", "Transcribing", "Getting word-level timestamps...")
        words, engine = transcribe(params["video_path"], params.get("language") or None)
        cost += edit_brain.romanize_if_needed(words)
        _save(pdir / "transcript.json", words)
        job.end_stage("transcribe", f"{len(words)} words via {engine}")
        job.update(progress_pct=20)

        job.begin_stage("storyboard", "Claude is editing", "Picking takes, cuts, layouts, punchlines...")
        raw_plan, c = edit_brain.plan_edit(
            words, silence_gaps(words), broll_names, params.get("brief", ""),
            settings_manager.get_brand_voice() if params.get("use_brand_voice", True) else "",
            _rules(params),
        )
        cost += c
        plan = edit_brain.repair_plan(raw_plan, words, broll_names)
        if not plan["segments"]:
            raise RuntimeError("Claude returned an empty cut list")
        _save(pdir / "plan_claude.json", plan)
        job.end_stage("storyboard", f"{len(plan['segments'])} segments planned")
        job.update(progress_pct=35)

        if not params.get("auto_approve"):
            job.request_approval({
                "module": "explainer", "stage": "cutlist", "project_id": project_id, "plan": plan,
                "words": [{"i": w["i"], "t": w["text"], "s": round(w["start"], 2)} for w in words],
                "broll_files": broll_names,
            })
            if not job.wait_for_approval(timeout=3600):
                raise RuntimeError("Approval timed out")
            if (job.approval_response or {}).get("plan"):
                plan = edit_brain.repair_plan(job.approval_response["plan"], words, broll_names)
            plan, c = _preview_loop(job, project_id, plan, words, params)
            cost += c
        _prepare(plan, words, params, pdir)   # cached sources: cheap, and the approved plan may be edited

        _render_version(job, project_id, plan, words, params, cost)
    except Exception as e:
        job.update(status=JobStatus.FAILED, error=str(e), message=f"Failed: {e}")
        raise


def run_explainer_revision(job: Job, project_id: str, plan: dict | None, notes: str) -> None:
    """Notes or edits after delivery: make the next version from the saved transcript."""
    try:
        pdir = project_dir(project_id)
        params = _load(pdir / "params.json")
        words = _load(pdir / "transcript.json")
        versions = _load(pdir / "versions.json", [])
        last = _load(pdir / f"plan_v{versions[-1]['version']}.json") if versions else _load(pdir / "plan_claude.json")
        broll_names = [Path(p).name for p in params.get("broll_paths") or []]
        job.update(status=JobStatus.RUNNING, progress_pct=5, result={"project_id": project_id})
        cost = 0.0
        plan = edit_brain.repair_plan(plan or last, words, broll_names)
        if notes:
            job.begin_stage("storyboard", "Applying your notes", notes[:80])
            revised, cost = edit_brain.revise_plan(plan, words, notes, _rules(params))
            cost += _learn_note(job, params, notes)
            plan = edit_brain.repair_plan(revised, words, broll_names)
            job.end_stage("storyboard", f"{len(plan['segments'])} segments")
        job.begin_stage("clip_selection", "Finding visuals", "")
        _prepare(plan, words, params, pdir)
        job.end_stage("clip_selection", "Done")
        _render_version(job, project_id, plan, words, params, cost)
    except Exception as e:
        job.update(status=JobStatus.FAILED, error=str(e), message=f"Failed: {e}")
        raise
