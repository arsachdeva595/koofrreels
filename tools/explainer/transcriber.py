"""Word-level transcription for the Explainer Cut module.

Order of preference:
  1. ElevenLabs Scribe (uses the ELEVENLABS_API_KEY already in Settings)
  2. faster-whisper, if installed locally (pip install faster-whisper)

Returns a list of {"i", "text", "start", "end"} dicts, seconds in source time.
"""
from __future__ import annotations

import os
import subprocess
import tempfile
from pathlib import Path

import httpx


def extract_audio(video_path: str, out_path: str) -> str:
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-i", video_path, "-vn", "-ac", "1", "-ar", "16000",
         "-c:a", "pcm_s16le", out_path],
        check=True,
    )
    return out_path


def _scribe(audio_path: str, language: str | None) -> list[dict]:
    key = os.getenv("ELEVENLABS_API_KEY", "")
    if not key:
        raise RuntimeError("ELEVENLABS_API_KEY not set")
    data = {"model_id": "scribe_v1", "timestamps_granularity": "word", "tag_audio_events": "false"}
    if language:
        data["language_code"] = language
    with open(audio_path, "rb") as fh, httpx.Client(timeout=600) as client:
        r = client.post(
            "https://api.elevenlabs.io/v1/speech-to-text",
            headers={"xi-api-key": key},
            data=data,
            files={"file": (Path(audio_path).name, fh, "audio/wav")},
        )
    r.raise_for_status()
    words = []
    for w in r.json().get("words", []):
        if w.get("type") != "word":
            continue
        words.append({"text": w["text"].strip(), "start": float(w["start"]), "end": float(w["end"])})
    return words


def _whisper(audio_path: str, language: str | None) -> list[dict]:
    from faster_whisper import WhisperModel  # optional dependency

    model = WhisperModel(os.getenv("WHISPER_MODEL", "small"), device="cpu", compute_type="int8")
    segments, _ = model.transcribe(audio_path, word_timestamps=True, language=language, vad_filter=True)
    words = []
    for seg in segments:
        for w in seg.words or []:
            words.append({"text": w.word.strip(), "start": float(w.start), "end": float(w.end)})
    return words


def transcribe(video_path: str, language: str | None = None) -> tuple[list[dict], str]:
    """Return (words, engine_name)."""
    with tempfile.TemporaryDirectory() as td:
        audio = extract_audio(video_path, str(Path(td) / "audio.wav"))
        errors = []
        for name, fn in (("elevenlabs-scribe", _scribe), ("faster-whisper", _whisper)):
            try:
                words = [w for w in fn(audio, language) if w["text"]]
                if words:
                    for i, w in enumerate(words):
                        w["i"] = i
                    return words, name
            except Exception as e:  # try the next engine
                errors.append(f"{name}: {e}")
    raise RuntimeError("No transcription engine worked. " + " | ".join(errors))


def silence_gaps(words: list[dict], min_gap: float = 0.35) -> list[dict]:
    gaps = []
    for a, b in zip(words, words[1:]):
        if b["start"] - a["end"] >= min_gap:
            gaps.append({"after_word": a["i"], "seconds": round(b["start"] - a["end"], 2)})
    return gaps
