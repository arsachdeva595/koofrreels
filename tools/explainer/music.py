"""Optional background music for Explainer Cut.

Either the creator uploads a track, or ElevenLabs Music composes an instrumental the exact
length of the reel. The mix ducks it under the voice (see sound.mix_filter); keep it quiet.
"""
from __future__ import annotations

import os
from pathlib import Path

import httpx

DEFAULT_PROMPT = ("Minimal modern instrumental bed for a fast explainer video: soft pulsing synth, light "
                  "percussion, curious and confident, no vocals, steady energy, no big drops.")


def compose(seconds: float, dest: Path, prompt: str = "") -> Path:
    key = os.getenv("ELEVENLABS_API_KEY", "")
    if not key:
        raise RuntimeError("ELEVENLABS_API_KEY not set")
    body = {
        "prompt": (prompt or DEFAULT_PROMPT)[:4000],
        "music_length_ms": int(min(600000, max(3000, seconds * 1000 + 500))),
        "model_id": os.getenv("ELEVENLABS_MUSIC_MODEL", "music_v2"),
        "force_instrumental": True,
    }
    with httpx.Client(timeout=300) as c:
        r = c.post("https://api.elevenlabs.io/v1/music", headers={"xi-api-key": key}, json=body)
    r.raise_for_status()
    dest.write_bytes(r.content)
    return dest
