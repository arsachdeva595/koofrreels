"""Sound design for Explainer Cut: one sound per move, made in code (no licence questions).

  whoosh  the screen changes layout or something slides in
  pop     a headline, number or logo lands
  tick    a number counts up (motion cards)

Sounds are synthesised with numpy into one effects bed the length of the reel, then mixed
quietly under the voice. The voice is normalised to -14 LUFS with peaks under -1 dB.
"""
from __future__ import annotations

import wave
from pathlib import Path

import numpy as np

SR = 48000


def _env(n: int, attack: float, release_curve: float = 4.0) -> np.ndarray:
    a = max(1, int(n * attack))
    up = np.linspace(0, 1, a)
    down = np.exp(-release_curve * np.linspace(0, 1, n - a))
    return np.concatenate([up, down])


def whoosh(dur: float = 0.42, seed: int = 1) -> np.ndarray:
    rng = np.random.default_rng(seed)
    n = int(SR * dur)
    noise = rng.standard_normal(n)
    # band-limit with a moving cutoff: cheap one-pole low-pass whose coefficient sweeps up
    sweep = np.linspace(0.04, 0.35, n) ** 1.2
    out = np.empty(n)
    y = 0.0
    for i in range(n):  # n is ~20k samples, fine in Python for a one-off
        y += sweep[i] * (noise[i] - y)
        out[i] = y
    out -= np.convolve(out, np.ones(64) / 64, mode="same")  # remove rumble
    env = np.sin(np.linspace(0, np.pi, n)) ** 1.6
    return out * env / (np.abs(out * env).max() + 1e-9)


def pop(dur: float = 0.11, f0: float = 900, f1: float = 260) -> np.ndarray:
    n = int(SR * dur)
    f = np.geomspace(f0, f1, n)
    phase = 2 * np.pi * np.cumsum(f) / SR
    sig = np.sin(phase) * _env(n, 0.03, 7.0)
    return sig / (np.abs(sig).max() + 1e-9)


def tick(dur: float = 0.035) -> np.ndarray:
    n = int(SR * dur)
    t = np.arange(n) / SR
    sig = np.sin(2 * np.pi * 2400 * t) * np.exp(-t * 160)
    return sig / (np.abs(sig).max() + 1e-9)


SOUNDS = {"whoosh": (whoosh, 0.30), "pop": (pop, 0.22), "tick": (tick, 0.12)}  # name: (maker, gain)


def plan_sfx(segments: list[dict]) -> list[dict]:
    """Derive sound events from the rendered timeline."""
    events, prev_layout, prev_head = [], None, None
    for s in segments:
        lay = s["layout_render"]
        if prev_layout is not None and lay != prev_layout:
            events.append({"t": max(0.0, s["out_start"] - 0.16), "sfx": "whoosh"})
        if s.get("headline") and s["headline"] != prev_head:
            events.append({"t": s["out_start"] + 0.03, "sfx": "pop"})
        if lay == "card" and s.get("big_text"):
            events.append({"t": s["out_start"] + 0.15, "sfx": "pop"})
        for t in s.get("motion_pops") or []:
            events.append({"t": s["out_start"] + t, "sfx": "pop"})
        for lg in s.get("logos") or []:
            events.append({"t": s["out_start"] + float(lg.get("at", 0.0)), "sfx": "pop"})
        for tk in s.get("ticks") or []:  # motion cards report their counter window
            a, b = s["out_start"] + tk[0], s["out_start"] + tk[1]
            t = a
            while t < b:
                events.append({"t": t, "sfx": "tick"})
                t += 0.07
        prev_layout, prev_head = lay, s.get("headline") or prev_head
    # no two sounds closer than 80 ms (keeps it quiet and clean)
    events.sort(key=lambda e: e["t"])
    kept = []
    for e in events:
        if not kept or e["t"] - kept[-1]["t"] >= 0.08 or e["sfx"] == "tick":
            kept.append(e)
    return kept


def render_bed(events: list[dict], total: float, path: Path) -> Path:
    n = int(SR * (total + 1.0))
    bed = np.zeros(n)
    cache = {}
    for e in events:
        maker, gain = SOUNDS[e["sfx"]]
        if e["sfx"] not in cache:
            cache[e["sfx"]] = maker()
        snd = cache[e["sfx"]] * gain
        i = int(e["t"] * SR)
        j = min(n, i + len(snd))
        if i < n:
            bed[i:j] += snd[: j - i]
    bed = np.clip(bed, -1, 1)
    stereo = (np.repeat(bed[:, None], 2, axis=1) * 32767).astype(np.int16)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(stereo.tobytes())
    return path


# ffmpeg audio graph for the final mix: voice → -14 LUFS, effects bed under it, peak limiter.
def mix_filter(voice_label: str, bed_label: str, music_label: str | None = None) -> str:
    parts = [f"[{voice_label}]loudnorm=I=-14:TP=-1.5:LRA=11,aresample=48000[vo]"]
    ins = ["[vo]", f"[{bed_label}]"]
    if music_label:
        # duck music under the voice
        parts[0] = parts[0].replace("[vo]", "[vo0]")
        parts.append("[vo0]asplit=2[vo][vkey]")
        parts.append(f"[{music_label}]volume=0.18[mu]")
        parts.append("[mu][vkey]sidechaincompress=threshold=0.03:ratio=8:attack=20:release=300[mud]")
        ins.append("[mud]")
    parts.append(f"{''.join(ins)}amix=inputs={len(ins)}:normalize=0:duration=first,"
                 "alimiter=limit=0.89:level=false[aout]")
    return ";".join(parts)
