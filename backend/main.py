from __future__ import annotations

import json
import threading
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

import asyncio
import subprocess

from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

# Load .env for local runs (on the deploy server systemd already provides these via
# EnvironmentFile). Must run before backend.config, which reads env at import.
# Existing env vars win (override=False), so shell/systemd values take precedence.
try:
    from dotenv import load_dotenv
    load_dotenv(Path(__file__).resolve().parent.parent / ".env")
except Exception:
    pass

from backend.config import MUSIC_LIBRARY_PATH, UPLOADS_DIR, PROJECTS_DIR
from backend.job_manager import JobStatus, job_manager
from backend.pipeline_runner import run_pipeline
from backend.meme_runner import run_meme_pipeline
from backend.audio_runner import run_audio_pipeline
from backend.stock_runner import run_stock_pipeline
from backend.studio_runner import run_studio_pipeline
from backend.explainer_runner import project_dir as explainer_project_dir
from backend.explainer_runner import run_explainer_pipeline, run_explainer_revision
from backend.faceless_runner import project_dir as faceless_project_dir
from backend.faceless_runner import run_faceless_pipeline, run_faceless_revision
from backend.ai_runner import run_ai_pipeline, regenerate_cinematic_keyframe, regenerate_ai_clip
from starlette.concurrency import run_in_threadpool
from backend.studio_constants import MODEL_LIBRARY
from backend.model_presets import MODEL_PRESETS
from backend import settings_manager, queue_manager
from tools.koofr.koofr_browser import KoofrBrowser
from tools.publer.publer_client import PublerClient

# Apply saved settings to env on startup
settings_manager.load()

app = FastAPI(title="KoofrReels", version="1.0.0")


@app.exception_handler(Exception)
async def _unhandled(request: Request, exc: Exception):
    return JSONResponse(status_code=500, content={"detail": str(exc)})


# ── Static frontend ────────────────────────────────────────────────────────────
frontend_dir = Path(__file__).parent.parent / "frontend"
if frontend_dir.exists():
    app.mount("/static", StaticFiles(directory=str(frontend_dir)), name="static")


@app.get("/", response_class=HTMLResponse)
async def root():
    index = frontend_dir / "index.html"
    if index.exists():
        return HTMLResponse(index.read_text())
    return HTMLResponse("<h1>KoofrReels</h1><p>Frontend not found.</p>")


@app.get("/settings", response_class=HTMLResponse)
async def settings_page():
    page = frontend_dir / "settings.html"
    if page.exists():
        return HTMLResponse(page.read_text())
    raise HTTPException(status_code=404, detail="Settings page not found")


@app.get("/help", response_class=HTMLResponse)
async def help_page():
    page = frontend_dir / "help.html"
    if page.exists():
        return HTMLResponse(page.read_text())
    raise HTTPException(status_code=404, detail="Help page not found")


@app.get("/explainer", response_class=HTMLResponse)
async def explainer_page():
    page = frontend_dir / "explainer.html"
    if page.exists():
        return HTMLResponse(page.read_text())
    raise HTTPException(status_code=404, detail="Explainer page not found")


@app.get("/faceless", response_class=HTMLResponse)
async def faceless_page():
    page = frontend_dir / "faceless.html"
    if page.exists():
        return HTMLResponse(page.read_text())
    raise HTTPException(status_code=404, detail="Faceless page not found")


@app.get("/history", response_class=HTMLResponse)
async def history_page():
    page = frontend_dir / "history.html"
    if page.exists():
        return HTMLResponse(page.read_text())
    raise HTTPException(status_code=404, detail="History page not found")


# ── History / past generations ───────────────────────────────────────────────
_MODE_LABELS = {"ai": "AI Reels", "proj": "Reels", "stock": "Stock",
                "meme": "Meme", "audio": "Audio", "studio": "Studio",
                "explainer": "Explainer Cut", "faceless": "Faceless"}


def _find_output_video(project_dir: Path) -> Path | None:
    """The delivered reel for a project, if any (largest mp4 in output/)."""
    out = project_dir / "output"
    if out.exists():
        vids = sorted(out.glob("*.mp4"), key=lambda p: p.stat().st_size, reverse=True)
        if vids:
            return vids[0]
    return None


@app.get("/api/history")
async def list_history():
    """List past generations (newest first) — successes (have a delivered reel) and
    incomplete/failed runs. Scans the projects directory on disk."""
    items = []
    if PROJECTS_DIR.exists():
        for d in PROJECTS_DIR.iterdir():
            if not d.is_dir():
                continue
            prefix = d.name.split("-")[0]
            mode = _MODE_LABELS.get(prefix, prefix)
            if (d / "cinematic_contract.json").exists():
                mode = "Cinematic"
            vid = _find_output_video(d)
            st = d.stat()
            item = {
                "project_id": d.name,
                "mode": mode,
                "created": datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M"),
                "created_epoch": st.st_mtime,
                "status": "success" if vid else "incomplete",
            }
            if vid:
                item["filename"] = vid.name
                item["size_mb"] = round(vid.stat().st_size / 1e6, 1)
            items.append(item)
    items.sort(key=lambda x: x["created_epoch"], reverse=True)
    return {"projects": items, "count": len(items)}


def _safe_project_dir(project_id: str) -> Path:
    d = (PROJECTS_DIR / Path(project_id).name).resolve()
    if PROJECTS_DIR.resolve() not in d.parents or not d.is_dir():
        raise HTTPException(status_code=404, detail="Project not found")
    return d


@app.get("/api/history/{project_id}/video")
async def history_video(project_id: str):
    """Stream a past project's delivered reel (for in-page preview)."""
    vid = _find_output_video(_safe_project_dir(project_id))
    if not vid:
        raise HTTPException(status_code=404, detail="No delivered reel for this project")
    return FileResponse(str(vid), media_type="video/mp4")


@app.get("/api/history/{project_id}/download")
async def history_download(project_id: str):
    """Download a past project's delivered reel."""
    vid = _find_output_video(_safe_project_dir(project_id))
    if not vid:
        raise HTTPException(status_code=404, detail="No delivered reel for this project")
    return FileResponse(str(vid), media_type="video/mp4", filename=f"{Path(project_id).name}.mp4")


# ── Koofr endpoints ────────────────────────────────────────────────────────────

@app.get("/koofr/folders")
async def list_folders():
    browser = KoofrBrowser()
    result = browser.execute({"operation": "list_folders"})
    if not result.success:
        raise HTTPException(status_code=502, detail=result.error)
    return result.data


@app.get("/koofr/clips")
async def list_clips(path: str = "/"):
    browser = KoofrBrowser()
    result = browser.execute({"operation": "list_clips", "path": path})
    if not result.success:
        raise HTTPException(status_code=502, detail=result.error)
    return result.data


# ── Music library ──────────────────────────────────────────────────────────────

@app.get("/music/tracks")
async def list_music():
    tracks = []
    if MUSIC_LIBRARY_PATH.exists():
        for ext in ["*.mp3", "*.m4a", "*.wav", "*.ogg"]:
            for f in MUSIC_LIBRARY_PATH.glob(ext):
                tracks.append({"filename": f.name, "size_bytes": f.stat().st_size})
    return {"tracks": tracks}


# ── Settings ───────────────────────────────────────────────────────────────────

@app.get("/api/settings")
async def get_settings():
    s = settings_manager.load()
    # Mask secrets before sending to frontend
    masked = dict(s)
    for key in ["koofr_app_password", "anthropic_api_key", "publer_api_key", "pexels_api_key", "elevenlabs_api_key", "fal_api_key", "wavespeed_api_key"]:
        if masked.get(key):
            masked[key] = "••••••••"
    return masked


class SettingsUpdate(BaseModel):
    koofr_email: str | None = None
    koofr_app_password: str | None = None
    anthropic_api_key: str | None = None
    publer_api_key: str | None = None
    publer_workspace_id: str | None = None
    pexels_api_key: str | None = None
    koofr_default_folder: str | None = None
    brand_voice: str | None = None
    publer_enabled: bool | None = None
    publer_default_account_ids: list[str] | None = None
    publer_auto_schedule: bool | None = None
    publer_schedule_time: str | None = None
    pexels_gap_fill_enabled: bool | None = None
    queue_auto_run: bool | None = None
    queue_run_interval_hours: int | None = None
    elevenlabs_api_key: str | None = None
    elevenlabs_voice_id: str | None = None
    meme_master_prompt: str | None = None
    local_output_dir: str | None = None
    fal_api_key: str | None = None
    wavespeed_api_key: str | None = None
    vertex_project_id: str | None = None
    vertex_location: str | None = None
    google_credentials_path: str | None = None
    veo_standard_model: str | None = None
    veo_reference_model: str | None = None
    ai_video_provider: str | None = None
    fal_video_endpoint: str | None = None
    wavespeed_video_model: str | None = None
    cinematic_keyframe_provider: str | None = None
    cinematic_keyframe_endpoint: str | None = None
    cinematic_keyframe_google_model: str | None = None
    cinematic_keyframe_wavespeed_model: str | None = None
    cinematic_chaining_strategy: str | None = None
    cinematic_shot_seconds: float | None = None


@app.post("/api/settings")
async def update_settings(body: SettingsUpdate):
    updates = {k: v for k, v in body.model_dump().items() if v is not None}
    # Don't overwrite secrets with mask placeholder
    updates = {k: v for k, v in updates.items() if v != "••••••••"}
    saved = settings_manager.save(updates)
    _secret_keys = {"koofr_app_password", "anthropic_api_key", "publer_api_key", "pexels_api_key", "elevenlabs_api_key", "fal_api_key", "wavespeed_api_key"}
    return {"ok": True, "settings": {k: ("••••••••" if k in _secret_keys and v else v) for k, v in saved.items()}}


@app.get("/api/settings/brand-voice")
async def get_brand_voice():
    return {"brand_voice": settings_manager.get_brand_voice()}


# ── Publer endpoints ───────────────────────────────────────────────────────────

@app.get("/api/publer/accounts")
async def publer_accounts():
    client = PublerClient()
    result = await asyncio.to_thread(client.execute, {"operation": "list_accounts"})
    if not result.success:
        raise HTTPException(status_code=502, detail=result.error)
    return result.data


class PublerPushRequest(BaseModel):
    job_id: str
    account_ids: list[str]
    caption: str = ""
    schedule_at: str | None = None


@app.post("/api/publer/push")
async def publer_push(req: PublerPushRequest):
    job = job_manager.get(req.job_id)
    if not job or job.status != JobStatus.COMPLETED:
        raise HTTPException(status_code=400, detail="Job not completed")

    output_path = job.result.get("output_path")
    if not output_path or not Path(output_path).exists():
        raise HTTPException(status_code=404, detail="Output file not found")

    client = PublerClient()

    # Upload media — run in thread to avoid blocking the async event loop
    upload = await asyncio.to_thread(
        client.execute, {"operation": "upload_media", "file_path": output_path}
    )
    if not upload.success:
        raise HTTPException(status_code=502, detail=f"Media upload failed: {upload.error}")

    media_id = upload.data["media_id"]

    # Schedule post
    schedule_params: dict[str, Any] = {
        "operation": "schedule_post",
        "account_ids": req.account_ids,
        "caption": req.caption,
        "media_ids": [media_id],
    }
    if req.schedule_at:
        schedule_params["schedule_at"] = req.schedule_at

    post = await asyncio.to_thread(client.execute, schedule_params)
    if not post.success:
        raise HTTPException(status_code=502, detail=f"Scheduling failed: {post.error}")

    return {"ok": True, "post_id": post.data.get("post_id"), "media_id": media_id}


# ── Native folder picker ───────────────────────────────────────────────────────

@app.post("/api/pick-folder")
async def pick_folder():
    """Open a native macOS folder-picker dialog and return the chosen path."""
    import platform
    if platform.system() != "Darwin":
        raise HTTPException(status_code=501, detail="Native folder picker is only available on macOS. Set the output folder path manually in Settings.")

    def _run_picker():
        return subprocess.run(
            ["osascript", "-e",
             'POSIX path of (choose folder with prompt "Select output folder for KoofrReels")'],
            capture_output=True, text=True, timeout=120,
        )
    r = await asyncio.to_thread(_run_picker)
    if r.returncode != 0:
        raise HTTPException(status_code=400, detail="No folder selected")
    return {"path": r.stdout.strip()}


# ── Reel generation ────────────────────────────────────────────────────────────

class GenerateRequest(BaseModel):
    mode: str = Field(default="random", pattern="^(random|describe|browse|folder)$")
    target_duration_seconds: float = Field(default=30, ge=15, le=90)
    koofr_folder: str | None = None
    clip_ids: list[str] | None = None
    prompt: str | None = None
    music_file: str | None = None
    include_text: bool = True
    include_voiceover: bool = True
    text_hints: str | None = None


@app.post("/reel/generate")
async def generate_reel(req: GenerateRequest):
    # Apply default folder from settings if not specified
    params = req.model_dump()
    if not params.get("koofr_folder") and params.get("mode") == "folder":
        params["koofr_folder"] = settings_manager.get_koofr_folder()

    job = job_manager.create()

    def run():
        try:
            run_pipeline(job, params)
        except Exception:
            pass

    threading.Thread(target=run, daemon=True).start()
    return {"job_id": job.job_id, "status": job.status}


@app.get("/reel/status/{job_id}")
async def get_status(job_id: str):
    job = job_manager.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    return job.to_dict()


class ApprovalRequest(BaseModel):
    text_plan: dict | None = None       # legacy
    scenes: list[dict] | None = None    # new per-scene edits


@app.post("/reel/{job_id}/approve")
async def approve_step(job_id: str, body: ApprovalRequest):
    job = job_manager.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    if job.status != JobStatus.AWAITING_APPROVAL:
        raise HTTPException(status_code=400, detail=f"Job is not awaiting approval (status: {job.status})")
    job.submit_approval(body.model_dump(exclude_none=True))
    return {"ok": True}


@app.get("/reel/download/{job_id}")
async def download_reel(job_id: str, request: Request):
    job = job_manager.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    if job.status != JobStatus.COMPLETED:
        raise HTTPException(status_code=409, detail=f"Job is {job.status}, not completed")

    output_path = job.result.get("output_path")
    if not output_path or not Path(output_path).exists():
        raise HTTPException(status_code=404, detail="Output file not found")

    # On the server, use X-Accel-Redirect so nginx serves the file directly
    # (much faster than streaming through uvicorn). Falls back to FileResponse locally.
    accel_base = "/opt/koofrreels/"
    if Path(output_path).is_absolute() and output_path.startswith(accel_base):
        relative = output_path[len(accel_base):]
        return JSONResponse(
            content={},
            headers={
                "X-Accel-Redirect": f"/internal-files/{relative}",
                "Content-Type": "video/mp4",
                "Content-Disposition": 'attachment; filename="reel.mp4"',
            },
        )

    return FileResponse(path=output_path, media_type="video/mp4", filename="reel.mp4")


@app.get("/jobs")
async def list_jobs():
    return {"jobs": job_manager.all()}


# ── Queue endpoints ────────────────────────────────────────────────────────────

@app.get("/api/queue")
async def get_queue():
    return {"queue": queue_manager.list_queue()}


class QueueIdeaRequest(BaseModel):
    mode: str = "random"
    target_duration_seconds: float = 30
    koofr_folder: str | None = None
    prompt: str | None = None
    music_file: str | None = None
    include_text: bool = True
    text_hints: str | None = None
    notes: str = ""
    publer_push: bool = False
    publer_account_ids: list[str] = []
    publer_caption: str = ""
    publer_schedule_at: str | None = None


@app.post("/api/queue")
async def add_to_queue(req: QueueIdeaRequest):
    entry = queue_manager.add_idea(req.model_dump())
    return {"ok": True, "entry": entry}


@app.delete("/api/queue/{idea_id}")
async def remove_from_queue(idea_id: str):
    ok = queue_manager.delete_idea(idea_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Queue item not found")
    return {"ok": True}


# ── Meme Clip endpoints ────────────────────────────────────────────────────────

class MemeGenerateRequest(BaseModel):
    prompt: str = ""
    clip_id: str | None = None
    koofr_folder: str | None = None
    target_duration_seconds: float = Field(default=8.0, ge=3, le=30)
    music_file: str | None = None
    include_voiceover: bool = True


@app.post("/meme/generate")
async def generate_meme(req: MemeGenerateRequest):
    params = req.model_dump()
    if not params.get("koofr_folder"):
        params["koofr_folder"] = settings_manager.get_koofr_folder()

    job = job_manager.create()

    def run():
        try:
            run_meme_pipeline(job, params)
        except Exception:
            pass

    threading.Thread(target=run, daemon=True).start()
    return {"job_id": job.job_id, "status": job.status}


# ── Audio Clip endpoints ───────────────────────────────────────────────────────

class AudioGenerateRequest(BaseModel):
    prompt: str = ""
    audio_path: str | None = None    # absolute path (from upload)
    audio_file: str | None = None    # filename in music library
    koofr_folder: str | None = None
    mode: str = "describe"
    include_voiceover: bool = True


@app.post("/audio/generate")
async def generate_audio(req: AudioGenerateRequest):
    params = req.model_dump()

    # Resolve audio to an absolute path
    if params.get("audio_file"):
        resolved = MUSIC_LIBRARY_PATH / params["audio_file"]
        if not resolved.exists():
            raise HTTPException(status_code=404, detail="Audio file not found in library")
        params["audio_path"] = str(resolved)

    if not params.get("audio_path"):
        raise HTTPException(status_code=400, detail="audio_path or audio_file is required")

    if not params.get("koofr_folder"):
        params["koofr_folder"] = settings_manager.get_koofr_folder()

    job = job_manager.create()

    def run():
        try:
            run_audio_pipeline(job, params)
        except Exception:
            pass

    threading.Thread(target=run, daemon=True).start()
    return {"job_id": job.job_id, "status": job.status}


@app.post("/api/audio/upload")
async def upload_audio(file: UploadFile = File(...)):
    audio_dir = UPLOADS_DIR / "audio"
    audio_dir.mkdir(parents=True, exist_ok=True)

    suffix = Path(file.filename or "audio.mp3").suffix or ".mp3"
    safe_name = f"{uuid.uuid4().hex[:8]}{suffix}"
    dest = audio_dir / safe_name

    content = await file.read()
    dest.write_bytes(content)

    return {"path": str(dest), "filename": file.filename or safe_name}


# ── Stock (Pexels) endpoints ───────────────────────────────────────────────────

class StockGenerateRequest(BaseModel):
    target_duration_seconds: float = Field(default=30, ge=15, le=90)
    prompt: str | None = None
    music_file: str | None = None
    include_text: bool = True
    include_voiceover: bool = True
    use_brand_guidelines: bool = True
    text_hints: str | None = None
    skip_storyboard: bool = False                 # use prompt as raw scene script, skip Claude


@app.post("/stock/generate")
async def generate_stock(req: StockGenerateRequest):
    params = req.model_dump()
    job = job_manager.create()

    def run():
        try:
            run_stock_pipeline(job, params)
        except Exception:
            pass

    threading.Thread(target=run, daemon=True).start()
    return {"job_id": job.job_id, "status": job.status}


# ── AI Reels (Veo3) endpoints ─────────────────────────────────────────────────

class AIGenerateRequest(BaseModel):
    target_duration_seconds: float = Field(default=30, ge=15, le=90)
    prompt: str | None = None
    music_file: str | None = None
    include_text: bool = True
    include_voiceover: bool = True
    use_brand_guidelines: bool = True
    text_hints: str | None = None
    reel_type: str = "story"                      # "story" | "character" | "none" | "product" | "ugc" | "cinematic"
    character_image_path: str | None = None
    product_image_path: str | None = None         # product mode — anchors hero scenes
    keyframe_paths: list[str] | None = None
    skip_storyboard: bool = False                 # use prompt as raw scene script, skip Claude
    skip_edit_planner: bool = False               # use clips as-is, skip cut planning
    framework: str = "abt"                        # script framework: abt|pas|aida|hvc|hpsp
    visual_filter: str = "kodak_nostalgic"        # see backend/visual_filters.py
    library_model_id: str | None = None           # preset model id — see backend/model_presets.py
    voice_id: str | None = None                   # explicit ElevenLabs voice override for this reel


@app.post("/ai/generate")
async def generate_ai_reel(req: AIGenerateRequest):
    params = req.model_dump()
    job = job_manager.create()

    def run():
        try:
            run_ai_pipeline(job, params)
        except Exception:
            pass

    threading.Thread(target=run, daemon=True).start()
    return {"job_id": job.job_id, "status": job.status}


@app.post("/ai/{job_id}/approve")
async def approve_ai(job_id: str, body: ApprovalRequest):
    job = job_manager.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    if job.status != JobStatus.AWAITING_APPROVAL:
        raise HTTPException(status_code=400, detail=f"Job is not awaiting approval (status: {job.status})")
    job.submit_approval(body.model_dump(exclude_none=True))
    return {"ok": True}


@app.get("/api/ai/keyframe/{job_id}/{filename}")
async def serve_ai_keyframe(job_id: str, filename: str):
    """Serve a cinematic keyframe still for the continuity review modal."""
    job = job_manager.get(job_id)
    ctx = getattr(job, "cinematic_ctx", None) if job else None
    if not ctx:
        raise HTTPException(status_code=404, detail="No keyframes for this job")
    kf_dir = Path(ctx["keyframes_dir"]).resolve()
    target = (kf_dir / filename).resolve()
    # Path-traversal guard: target must stay inside the keyframes dir.
    if kf_dir not in target.parents or not target.exists():
        raise HTTPException(status_code=404, detail="Keyframe not found")
    return FileResponse(path=str(target), media_type="image/png")


class RegenerateKeyframeRequest(BaseModel):
    kf_id: str
    image_prompt: str | None = None


@app.post("/ai/{job_id}/regenerate-keyframe")
async def regenerate_ai_keyframe(job_id: str, body: RegenerateKeyframeRequest):
    """Reshoot a single cinematic keyframe during the continuity gate (C6)."""
    job = job_manager.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    if job.status != JobStatus.AWAITING_APPROVAL:
        raise HTTPException(status_code=400, detail="Job is not at the continuity gate")
    try:
        updated = await run_in_threadpool(regenerate_cinematic_keyframe, job, body.kf_id, body.image_prompt)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))
    return {"ok": True, "keyframe": updated}


class RegenerateClipRequest(BaseModel):
    order: int
    prompt: str | None = None


@app.post("/ai/{job_id}/regenerate-clip")
async def regenerate_ai_video_clip(job_id: str, body: RegenerateClipRequest):
    """Retry a single failed video clip during the Clip Review gate."""
    job = job_manager.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    if job.status != JobStatus.AWAITING_APPROVAL:
        raise HTTPException(status_code=400, detail="Job is not at the clip review gate")
    try:
        updated = await run_in_threadpool(regenerate_ai_clip, job, body.order, body.prompt)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))
    return {"ok": True, "clip": updated}


@app.post("/api/ai/upload-image")
async def upload_ai_image(file: UploadFile = File(...)):
    img_dir = UPLOADS_DIR / "ai"
    img_dir.mkdir(parents=True, exist_ok=True)
    content = await file.read()
    original_suffix = Path(file.filename or "image.jpg").suffix.lower()
    safe_stem = uuid.uuid4().hex[:8]

    _PASSTHROUGH = {".jpg", ".jpeg", ".png", ".webp"}
    if original_suffix not in _PASSTHROUGH:
        try:
            import io
            import pillow_heif
            pillow_heif.register_heif_opener()
            from PIL import Image as _PImage
            img = _PImage.open(io.BytesIO(content)).convert("RGB")
            buf = io.BytesIO()
            img.save(buf, format="JPEG", quality=95)
            content = buf.getvalue()
            original_suffix = ".jpg"
        except Exception:
            pass

    safe_name = f"{safe_stem}{original_suffix}"
    dest = img_dir / safe_name
    dest.write_bytes(content)
    return {"path": str(dest), "filename": safe_name}


# ── Studio endpoints ───────────────────────────────────────────────────────────

class StudioGenerateRequest(BaseModel):
    product_image_path: str
    model_image_path: str | None = None
    library_model_id: str | None = None
    product_name: str = "tote bag"
    style_prompt: str | None = None
    music_file: str | None = None
    shot_controls: dict | None = None


@app.post("/studio/generate")
async def generate_studio(req: StudioGenerateRequest):
    if not Path(req.product_image_path).exists():
        raise HTTPException(status_code=400, detail="product_image_path does not exist on disk")

    params = req.model_dump()
    job = job_manager.create()

    def run():
        try:
            run_studio_pipeline(job, params)
        except Exception:
            pass

    threading.Thread(target=run, daemon=True).start()
    return {"job_id": job.job_id, "status": job.status}


@app.post("/api/studio/upload-image")
async def upload_studio_image(file: UploadFile = File(...)):
    img_dir = UPLOADS_DIR / "studio"
    img_dir.mkdir(parents=True, exist_ok=True)
    content = await file.read()
    original_suffix = Path(file.filename or "image.jpg").suffix.lower()
    safe_stem = uuid.uuid4().hex[:8]

    # Convert HEIC/HEIF and any non-JPEG/PNG format to JPEG
    _PASSTHROUGH = {".jpg", ".jpeg", ".png", ".webp"}
    if original_suffix not in _PASSTHROUGH:
        try:
            import io
            import pillow_heif
            pillow_heif.register_heif_opener()
            from PIL import Image as _PImage
            img = _PImage.open(io.BytesIO(content)).convert("RGB")
            buf = io.BytesIO()
            img.save(buf, format="JPEG", quality=95)
            content = buf.getvalue()
            original_suffix = ".jpg"
        except Exception:
            pass  # fall through and save as-is if conversion fails

    safe_name = f"{safe_stem}{original_suffix}"
    dest = img_dir / safe_name
    dest.write_bytes(content)
    return {"path": str(dest), "filename": safe_name}


@app.get("/api/studio/models")
async def studio_models():
    return {"models": MODEL_LIBRARY}


@app.get("/api/ai/model-presets")
async def ai_model_presets():
    # `photo` (used server-side as character_image_path) lives under frontend/, which is
    # mounted at /static — derive the browser-facing thumbnail URL from it here so
    # model_presets.py stays free of web-serving concerns.
    presets = [
        {**p, "thumbnail_url": "/static/" + p["photo"].removeprefix("frontend/")}
        for p in MODEL_PRESETS
    ]
    return {"presets": presets}


@app.post("/studio/{job_id}/approve")
async def approve_studio(job_id: str, body: ApprovalRequest):
    job = job_manager.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    if job.status != JobStatus.AWAITING_APPROVAL:
        raise HTTPException(status_code=400, detail=f"Job is not awaiting approval (status: {job.status})")
    job.submit_approval(body.model_dump(exclude_none=True))
    return {"ok": True}


@app.post("/api/queue/{idea_id}/run")
async def run_queue_item(idea_id: str):
    items = queue_manager.list_queue()
    item = next((i for i in items if i["id"] == idea_id), None)
    if not item:
        raise HTTPException(status_code=404, detail="Queue item not found")

    job = job_manager.create()
    queue_manager.update_idea(idea_id, {"status": "running", "job_id": job.job_id})

    def run():
        try:
            run_pipeline(job, item["brief"])
            queue_manager.update_idea(idea_id, {"status": "completed", "job_id": job.job_id})

            # Auto-push to Publer if configured
            if item.get("publer_push") and job.status == JobStatus.COMPLETED:
                output_path = job.result.get("output_path")
                if output_path and Path(output_path).exists():
                    client = PublerClient()
                    upload = client.execute({"operation": "upload_media", "file_path": output_path})
                    if upload.success:
                        client.execute({
                            "operation": "schedule_post",
                            "account_ids": item.get("publer_account_ids", []),
                            "caption": item.get("publer_caption", ""),
                            "media_ids": [upload.data["media_id"]],
                            "schedule_at": item.get("publer_schedule_at"),
                        })
        except Exception:
            queue_manager.update_idea(idea_id, {"status": "failed"})

    threading.Thread(target=run, daemon=True).start()
    return {"job_id": job.job_id, "status": "running"}


# ── Explainer Cut (raw talking-head footage → styled explainer reel) ─────────

_VIDEO_EXTS = {".mp4", ".mov", ".m4v", ".mkv", ".webm", ".mp3", ".wav", ".m4a", ".aac"}  # audio for music


@app.post("/api/explainer/upload")
async def upload_explainer_media(file: UploadFile = File(...)):
    """Upload raw footage, a B-roll clip, a reference reel or a music track. Keeps the original name."""
    suffix = Path(file.filename or "clip.mp4").suffix.lower() or ".mp4"
    if suffix not in _VIDEO_EXTS:
        raise HTTPException(status_code=400, detail=f"Unsupported video type: {suffix}")
    dest_dir = UPLOADS_DIR / "explainer" / uuid.uuid4().hex[:8]
    dest_dir.mkdir(parents=True, exist_ok=True)
    stem = "".join(c if c.isalnum() or c in "-_ " else "_" for c in Path(file.filename or "clip").stem)
    dest = dest_dir / f"{stem.strip() or 'clip'}{suffix}"
    with dest.open("wb") as fh:
        while chunk := await file.read(1024 * 1024):
            fh.write(chunk)
    return {"path": str(dest.resolve()), "filename": dest.name}


class ExplainerGenerateRequest(BaseModel):
    video_path: str
    broll_paths: list[str] = Field(default_factory=list)
    brief: str = ""
    language: str | None = None          # e.g. "hi" or "en"; None = auto-detect
    style: str = "explainer"              # a preset in skills/pipelines/explainer/styles/
    speed: float | None = Field(default=None, ge=0.8, le=1.6)   # None = the style's value
    brand_mark: str | None = None
    accent: str | None = None
    face_y: float | None = Field(default=None, ge=0.1, le=0.9)   # None = detect the face
    use_pexels: bool = True
    koofr_broll_folder: str = ""         # e.g. "/SWB B-roll"; empty = don't search Koofr
    ai_broll_budget: int = Field(default=0, ge=0, le=4)   # max Veo shots per reel (costs Vertex credits)
    music_path: str | None = None         # an uploaded track
    music_ai: bool = False                # compose an instrumental with ElevenLabs Music
    music_prompt: str = ""
    use_brand_voice: bool = True
    auto_approve: bool = False


def _inside_uploads(p: str) -> bool:
    try:
        Path(p).resolve().relative_to(UPLOADS_DIR.resolve())
        return True
    except ValueError:
        return False


@app.post("/explainer/generate")
async def generate_explainer(req: ExplainerGenerateRequest):
    params = req.model_dump()
    for p in [params["video_path"], *params["broll_paths"], *([params["music_path"]] if params.get("music_path") else [])]:
        if not _inside_uploads(p) or not Path(p).exists():
            raise HTTPException(status_code=400, detail=f"Not an uploaded file: {p}")

    job = job_manager.create()

    def run():
        try:
            run_explainer_pipeline(job, params)
        except Exception:
            pass

    threading.Thread(target=run, daemon=True).start()
    return {"job_id": job.job_id, "status": job.status}


class ExplainerApproval(BaseModel):
    plan: dict | None = None
    notes: str = ""
    action: str = "render"   # cut list: always continues; preview: "render" or "revise"


@app.post("/explainer/{job_id}/approve")
async def approve_explainer(job_id: str, body: ExplainerApproval):
    job = job_manager.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    if job.status != JobStatus.AWAITING_APPROVAL:
        raise HTTPException(status_code=400, detail=f"Job is not awaiting approval (status: {job.status})")
    job.submit_approval(body.model_dump(exclude_none=True))
    return {"ok": True}


@app.get("/explainer/file/{project_id}/{name}")
async def explainer_file(project_id: str, name: str):
    """Previews, versions and contact sheets of an Explainer Cut project."""
    try:
        out_dir = explainer_project_dir(project_id) / "output"
    except ValueError:
        raise HTTPException(status_code=400, detail="Bad project id")
    path = (out_dir / name).resolve()
    if path.parent != out_dir.resolve() or not path.exists():
        raise HTTPException(status_code=404, detail="File not found")
    return FileResponse(str(path))


@app.get("/explainer/project/{project_id}")
async def explainer_project(project_id: str):
    try:
        pdir = explainer_project_dir(project_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Bad project id")
    vf = pdir / "versions.json"
    return {"project_id": project_id, "versions": json.loads(vf.read_text()) if vf.exists() else []}


class ExplainerRevision(BaseModel):
    plan: dict | None = None
    notes: str = ""


@app.post("/explainer/project/{project_id}/revise")
async def revise_explainer(project_id: str, body: ExplainerRevision):
    """Make the next version (v2, v3...) from notes and/or an edited cut list. Never overwrites."""
    try:
        pdir = explainer_project_dir(project_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Bad project id")
    if not (pdir / "transcript.json").exists():
        raise HTTPException(status_code=404, detail="Project not found")
    if not body.plan and not body.notes.strip():
        raise HTTPException(status_code=400, detail="Send notes or an edited plan")
    job = job_manager.create()

    def run():
        try:
            run_explainer_revision(job, project_id, body.plan, body.notes.strip())
        except Exception:
            pass

    threading.Thread(target=run, daemon=True).start()
    return {"job_id": job.job_id, "status": job.status}


# ── Explainer Cut styles ─────────────────────────────────────────────────────

@app.get("/api/explainer/styles")
async def explainer_styles():
    from tools.explainer import styles as explainer_styles_mod
    return {"styles": explainer_styles_mod.list_styles()}


class ExplainerLearnRequest(BaseModel):
    name: str = Field(min_length=2, max_length=60)
    video_paths: list[str] = Field(min_length=1, max_length=5)


@app.post("/api/explainer/styles/learn")
async def learn_explainer_style(req: ExplainerLearnRequest):
    """Study 1-5 uploaded reference reels and save them as a style preset."""
    for p in req.video_paths:
        if not _inside_uploads(p) or not Path(p).exists():
            raise HTTPException(status_code=400, detail=f"Not an uploaded file: {p}")
    from tools.explainer import styles as explainer_styles_mod
    job = job_manager.create()

    def run():
        try:
            job.update(status=JobStatus.RUNNING, progress_pct=10)
            job.begin_stage("learn", "Studying your references", "Cuts, layouts, captions, zooms...")
            style, cost = explainer_styles_mod.learn(req.name, req.video_paths,
                                                     UPLOADS_DIR / "explainer" / f"learn-{job.job_id[:8]}")
            job.end_stage("learn", f"{len(style['rules'])} rules")
            job.update(status=JobStatus.COMPLETED, progress_pct=100, message="Style saved",
                       result={"style": style, "cost_usd": round(cost, 4)})
        except Exception as e:
            job.update(status=JobStatus.FAILED, error=str(e), message=f"Failed: {e}")

    threading.Thread(target=run, daemon=True).start()
    return {"job_id": job.job_id, "status": job.status}


# ── Faceless reels (voiceover → reel drawn in code, no face) ─────────────────

@app.get("/api/faceless/templates")
async def faceless_templates():
    from tools.faceless.render import list_templates
    return {"templates": list_templates()}


class FacelessGenerateRequest(BaseModel):
    template: str = "marker"              # marker | swiss | dataviz
    script: str = ""                      # spoken with ElevenLabs, unless voice_path is given
    voice_path: str | None = None         # an uploaded voiceover (audio or video)
    voice_id: str | None = None           # ElevenLabs voice for this reel; empty = Settings
    speed: float = Field(default=1.0, ge=0.8, le=1.6)
    language: str | None = None
    brief: str = ""
    brand_mark: str | None = None
    accent: str | None = None
    captions: bool = True
    music_path: str | None = None
    music_ai: bool = False
    music_prompt: str = ""
    use_brand_voice: bool = True
    auto_approve: bool = False


@app.post("/faceless/generate")
async def generate_faceless(req: FacelessGenerateRequest):
    from tools.faceless.render import TEMPLATE_INFO
    params = req.model_dump()
    if params["template"] not in TEMPLATE_INFO:
        raise HTTPException(status_code=400, detail=f"Unknown template: {params['template']}")
    if not params["voice_path"] and not params["script"].strip():
        raise HTTPException(status_code=400, detail="Write a script or upload a voiceover")
    for p in [params.get("voice_path"), params.get("music_path")]:
        if p and (not _inside_uploads(p) or not Path(p).exists()):
            raise HTTPException(status_code=400, detail=f"Not an uploaded file: {p}")
    job = job_manager.create()

    def run():
        try:
            run_faceless_pipeline(job, params)
        except Exception:
            pass

    threading.Thread(target=run, daemon=True).start()
    return {"job_id": job.job_id, "status": job.status}


@app.post("/faceless/{job_id}/approve")
async def approve_faceless(job_id: str, body: ExplainerApproval):
    job = job_manager.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    if job.status != JobStatus.AWAITING_APPROVAL:
        raise HTTPException(status_code=400, detail=f"Job is not awaiting approval (status: {job.status})")
    job.submit_approval(body.model_dump(exclude_none=True))
    return {"ok": True}


@app.get("/faceless/file/{project_id}/{name}")
async def faceless_file(project_id: str, name: str):
    try:
        out_dir = faceless_project_dir(project_id) / "output"
    except ValueError:
        raise HTTPException(status_code=400, detail="Bad project id")
    path = (out_dir / name).resolve()
    if path.parent != out_dir.resolve() or not path.exists():
        raise HTTPException(status_code=404, detail="File not found")
    return FileResponse(str(path))


@app.post("/faceless/project/{project_id}/revise")
async def revise_faceless(project_id: str, body: ExplainerRevision):
    try:
        pdir = faceless_project_dir(project_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Bad project id")
    if not (pdir / "transcript.json").exists():
        raise HTTPException(status_code=404, detail="Project not found")
    if not body.plan and not body.notes.strip():
        raise HTTPException(status_code=400, detail="Send notes or an edited plan")
    job = job_manager.create()

    def run():
        try:
            run_faceless_revision(job, project_id, body.plan, body.notes.strip())
        except Exception:
            pass

    threading.Thread(target=run, daemon=True).start()
    return {"job_id": job.job_id, "status": job.status}
