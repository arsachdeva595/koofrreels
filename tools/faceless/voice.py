"""The voiceover for a faceless reel, and its word timings.

Either the script is spoken with ElevenLabs (the voice from Settings, or one chosen per reel), or
the creator uploads their own recording (audio or video). Optional speed-up keeps the pitch.
Word timings come from the same transcriber Explainer Cut uses (ElevenLabs Scribe, then faster-whisper).
"""
from __future__ import annotations

import subprocess
from pathlib import Path

from tools.explainer.transcriber import transcribe


def _duration(path: Path) -> float:
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
                         capture_output=True, text=True).stdout.strip()
    return float(out or 0)


def speak(script: str, dest: Path, voice_id: str | None = None) -> Path:
    from tools.ai.elevenlabs_tts import ElevenLabsTTS
    r = ElevenLabsTTS().execute({"text": script, "output_path": str(dest), **({"voice_id": voice_id} if voice_id else {})})
    if not r.success:
        raise RuntimeError(f"Voiceover failed: {r.error}")
    return dest


def prepare(source: Path, dest: Path, speed: float = 1.0) -> tuple[Path, float]:
    """Stereo 48 kHz WAV of the voice, sped up if asked, trimmed of leading/trailing silence."""
    af = ["silenceremove=start_periods=1:start_threshold=-50dB:start_silence=0.05",
          "areverse", "silenceremove=start_periods=1:start_threshold=-50dB:start_silence=0.25", "areverse"]
    if abs(speed - 1.0) > 1e-3:
        af.append(f"atempo={speed}")
    af.append("apad=pad_dur=0.6")    # a breath after the last word
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(source), "-vn", "-af", ",".join(af),
                    "-ac", "2", "-ar", "48000", "-c:a", "pcm_s16le", str(dest)], check=True)
    return dest, _duration(dest)


def voice_and_words(work: Path, script: str = "", upload: str | None = None, voice_id: str | None = None,
                    speed: float = 1.0, language: str | None = None) -> tuple[Path, float, list[dict], str]:
    """Return (voice wav, duration, words, transcription engine)."""
    work.mkdir(parents=True, exist_ok=True)
    if upload:
        src = Path(upload)
    elif script.strip():
        src = speak(script.strip(), work / "voice_tts.mp3", voice_id)
    else:
        raise RuntimeError("Give a script or upload a voiceover")
    wav, dur = prepare(src, work / "voice.wav", speed)
    words, engine = transcribe(str(wav), language)
    return wav, dur, words, engine
