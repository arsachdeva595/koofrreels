"""Claude plans the scenes of a faceless reel; this module calls Claude, repairs the plan, and turns
it into what a template draws (scene times, item cue times, captions, sound effects).

Rules Claude follows: skills/pipelines/faceless/faceless-director.md (tunable without code).
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from backend.config import SKILLS_DIR
from tools.explainer.edit_brain import _client, _json_from, _model

TYPES = ("statement", "number", "compare", "steps", "timeline", "trend")
MAX_ITEMS = {"compare": 4, "steps": 5, "timeline": 5, "trend": 12}
MIN_ITEMS = {"compare": 2, "steps": 2, "timeline": 2, "trend": 3}


def director() -> str:
    return (Path(SKILLS_DIR) / "pipelines" / "faceless" / "faceless-director.md").read_text()


def _cost(resp) -> float:
    return resp.usage.input_tokens / 1e6 * 3.0 + resp.usage.output_tokens / 1e6 * 15.0


def _transcript(words: list[dict]) -> str:
    return "\n".join(f'{w["i"]}\t{w["start"]:.2f}\t{w["text"]}' for w in words)


def plan(words: list[dict], template: str, brief: str = "", brand_voice: str = "") -> tuple[dict, float]:
    user = (
        f"Template: {template}\nCreator's note: {brief or '(none)'}\nBrand voice notes: {brand_voice or '(none)'}\n"
        f"Voiceover: {words[-1]['end']:.1f}s, {len(words)} words.\n\n"
        "Voiceover (index, start seconds, word):\n" + _transcript(words) + "\n\nReturn the JSON scene list now."
    )
    resp = _client().messages.create(model=_model(), max_tokens=8000, system=director(),
                                     messages=[{"role": "user", "content": user}])
    return _json_from(resp.content[0].text), _cost(resp)


def revise(plan_: dict, words: list[dict], notes: str) -> tuple[dict, float]:
    user = (
        f"Creator's notes on the current scenes:\n{notes}\n\nCurrent scene list:\n"
        f"{json.dumps({'title': plan_.get('title', ''), 'scenes': [_slim(s) for s in plan_['scenes']]}, ensure_ascii=False)}\n\n"
        "Voiceover (index, start seconds, word):\n" + _transcript(words) +
        "\n\nApply the notes. Change only what they ask for and keep everything else exactly. "
        "Return the full JSON scene list in the same format."
    )
    resp = _client().messages.create(model=_model(), max_tokens=8000, system=director(),
                                     messages=[{"role": "user", "content": user}])
    return _json_from(resp.content[0].text), _cost(resp)


_FIELDS = ("w_start", "w_end", "type", "kicker", "text", "display", "value", "label", "items", "result", "cue_words")


def _slim(s: dict) -> dict:
    return {k: s.get(k) for k in _FIELDS if s.get(k) not in (None, "", [])}


def _num(v):
    try:
        return float(re.sub(r"[^\d.\-]", "", str(v)) or "nan")
    except ValueError:
        return float("nan")


def repair(plan_: dict, words: list[dict]) -> dict:
    """Make the plan safe to draw: contiguous word ranges covering every word, valid types and items."""
    n = len(words)
    raw = sorted((s for s in plan_.get("scenes", []) if isinstance(s, dict)), key=lambda s: int(s.get("w_start", 0) or 0))
    scenes = []
    for s in raw:
        a = int(s.get("w_start", 0) or 0)
        b = min(int(s.get("w_end", a) or a), n - 1)
        a = scenes[-1]["w_end"] + 1 if scenes else 0      # back to back from word 0
        if a > b:
            continue
        t = s.get("type") if s.get("type") in TYPES else "statement"
        out = {"w_start": a, "w_end": b, "type": t,
               "kicker": str(s.get("kicker") or "")[:28], "text": str(s.get("text") or "")}
        items = s.get("items") if isinstance(s.get("items"), list) else []
        if t == "number":
            v = _num(s.get("value") if s.get("value") not in (None, "") else s.get("display"))
            if v != v:   # NaN: nothing to count
                t = out["type"] = "statement"
                out["text"] = out["text"] or str(s.get("display") or "")
            else:
                out.update(value=v, display=str(s.get("display") or f"{v:g}"), label=str(s.get("label") or ""))
        elif t in ("compare", "trend"):
            clean = []
            for it in items[:MAX_ITEMS[t]]:
                if isinstance(it, dict) and _num(it.get("value", it.get("display"))) == _num(it.get("value", it.get("display"))):
                    v = _num(it.get("value", it.get("display")))
                    clean.append({"label": str(it.get("label") or ""), "value": v,
                                  "display": str(it.get("display") or f"{v:g}")})
            items = clean
        elif t == "steps":
            items = [str(it.get("text", "") if isinstance(it, dict) else it) for it in items[:MAX_ITEMS[t]] if it]
        elif t == "timeline":
            items = [{"when": str(it.get("when", "")), "text": str(it.get("text", ""))}
                     for it in items[:MAX_ITEMS[t]] if isinstance(it, dict)]
        if t in MIN_ITEMS:
            if len(items) < MIN_ITEMS[t]:
                out["type"] = "statement"
                out["text"] = out["text"] or " ".join(w["text"] for w in words[a:b + 1][:9])
            else:
                out["items"] = items
                if t == "compare" and s.get("result"):
                    out["result"] = str(s["result"])
        if out["type"] == "statement" and not out["text"].strip():
            out["text"] = " ".join(w["text"] for w in words[a:b + 1][:9])
        cw = s.get("cue_words") if isinstance(s.get("cue_words"), list) else []
        out["cue_words"] = [int(c) if isinstance(c, (int, float)) and a <= int(c) <= b else None for c in cw[:13]]
        scenes.append(out)
    if not scenes:
        scenes = [{"w_start": 0, "w_end": n - 1, "type": "statement",
                   "text": " ".join(w["text"] for w in words[:9]), "kicker": "", "cue_words": []}]
    scenes[-1]["w_end"] = n - 1                            # the last scene runs to the last word
    return {"title": str(plan_.get("title") or "Faceless reel"), "scenes": scenes}


def captions(words: list[dict], case: str = "lower", max_chars: int = 16) -> list[list]:
    """1-2 word captions in voice time: [[start, end, text], ...], held until the next one."""
    timed = []
    for w in words:
        t = w["text"].strip(" ,.?!;:\"'")
        if t:
            timed.append([w["start"], w["end"], t.lower() if case == "lower" else t.upper() if case == "upper" else t])
    out, k = [], 0
    while k < len(timed):
        a, b, t = timed[k]
        if k + 1 < len(timed):
            a2, b2, t2 = timed[k + 1]
            if len(t) + len(t2) + 1 <= max_chars and a2 - b < .15 and len(t) <= 7:
                b, t = b2, f"{t} {t2}"
                k += 1
        out.append([round(a, 3), round(b, 3), t])
        k += 1
    for i in range(len(out) - 1):
        if out[i + 1][0] - out[i][1] < .35:
            out[i][1] = out[i + 1][0]
    return out


def timeline(plan_: dict, words: list[dict], dur: float) -> list[dict]:
    """Scene start/end seconds and absolute cue times for the template."""
    scenes = []
    for k, s in enumerate(plan_["scenes"]):
        t0 = 0.0 if k == 0 else words[s["w_start"]]["start"] - 0.08
        sc = {**{x: s[x] for x in s if x not in ("w_start", "w_end", "cue_words")}, "t0": round(max(0.0, t0), 3)}
        sc["cues"] = [round(words[c]["start"], 3) if c is not None else None for c in s.get("cue_words", [])]
        scenes.append(sc)
    for k, sc in enumerate(scenes):
        sc["t1"] = scenes[k + 1]["t0"] if k + 1 < len(scenes) else round(dur, 3)
    return scenes


def sfx_events(scenes: list[dict]) -> list[dict]:
    """A whoosh on every scene change, a pop when an item or number lands, ticks while a number counts."""
    ev = []
    for k, s in enumerate(scenes):
        if k:
            ev.append({"t": max(0.0, s["t0"] - .1), "sfx": "whoosh"})
        cues = [c for c in s.get("cues") or [] if c is not None]
        for c in cues:
            ev.append({"t": c, "sfx": "pop"})
        if s["type"] == "number":
            land = cues[0] if cues else s["t0"] + .4
            t = land
            while t < min(land + 1.0, s["t1"]):
                ev.append({"t": round(t, 3), "sfx": "tick"})
                t += .07
    ev.sort(key=lambda e: e["t"])
    kept = []
    for e in ev:
        if not kept or e["t"] - kept[-1]["t"] >= .08 or e["sfx"] == "tick":
            kept.append(e)
    return kept
