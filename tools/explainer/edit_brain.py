"""Claude as the editor: transcript in, cut list out.

The style rules live in skills/pipelines/explainer/explainer-director.md so they can be tuned
without touching code. This module only builds the prompt, calls Claude, and repairs the plan.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

import anthropic

from backend.config import SKILLS_DIR

LAYOUTS = ("face", "split", "broll", "card", "motion")
MOTION_TYPES = ("counter", "compare", "steps", "timeline")
PUNCH_ZOOM = 1.2
DEFAULT_MODEL = "claude-sonnet-4-6"


def _model() -> str:
    return os.getenv("EXPLAINER_MODEL", DEFAULT_MODEL)


def _client() -> anthropic.Anthropic:
    key = os.getenv("ANTHROPIC_API_KEY", "")
    if not key:
        raise RuntimeError("ANTHROPIC_API_KEY not set")
    return anthropic.Anthropic(api_key=key)


def _json_from(text: str):
    text = text.strip()
    m = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    if m:
        text = m.group(1)
    start = min([i for i in (text.find("{"), text.find("[")) if i >= 0], default=0)
    return json.loads(text[start:])


def style_guide() -> str:
    return (Path(SKILLS_DIR) / "pipelines" / "explainer" / "explainer-director.md").read_text()


def plan_edit(words: list[dict], gaps: list[dict], broll_files: list[str], brief: str = "",
              brand_voice: str = "", style_rules: str = "") -> tuple[dict, float]:
    """Ask Claude for a cut list. Returns (plan, cost_usd)."""
    lines = [f'{w["i"]}\t{w["start"]:.2f}\t{w["text"]}' for w in words]
    user = (
        f"Creator's note about this video: {brief or '(none)'}\n"
        f"Brand voice notes: {brand_voice or '(none)'}\n"
        f"Uploaded B-roll files: {', '.join(broll_files) if broll_files else '(none, use broll_query)'}\n"
        f"Source duration: {words[-1]['end']:.1f}s, {len(words)} words.\n\n"
        f"Silence gaps (after word index, seconds): {json.dumps(gaps)}\n\n"
        "Transcript (index, start seconds, word):\n" + "\n".join(lines) +
        "\n\nReturn the JSON cut list now."
    )
    resp = _client().messages.create(
        model=_model(),
        max_tokens=8000,
        system=style_guide() + style_rules,
        messages=[{"role": "user", "content": user}],
    )
    plan = _json_from(resp.content[0].text)
    cost = resp.usage.input_tokens / 1e6 * 3.0 + resp.usage.output_tokens / 1e6 * 15.0
    return plan, cost


def romanize_if_needed(words: list[dict]) -> float:
    """Captions must be Roman-script Hinglish. Transliterate in place if the ASR gave Devanagari."""
    non_ascii = sum(1 for w in words if re.search(r"[\u0900-\u097F]", w["text"]))
    if non_ascii < max(3, len(words) * 0.1):
        return 0.0
    cost = 0.0
    client = _client()
    for start in range(0, len(words), 300):
        chunk = words[start:start + 300]
        resp = client.messages.create(
            model=_model(),
            max_tokens=6000,
            system=("Transliterate each Hindi/Hinglish word to casual Roman Hinglish as Indian creators "
                    "type it (e.g. 'है'→'hai', 'क्यों'→'kyun'). English words stay as they are. "
                    "Return ONLY a JSON array of strings, exactly one per input word, same order."),
            messages=[{"role": "user", "content": json.dumps([w["text"] for w in chunk], ensure_ascii=False)}],
        )
        out = _json_from(resp.content[0].text)
        if isinstance(out, list) and len(out) == len(chunk):
            for w, t in zip(chunk, out):
                w["text"] = str(t)
        cost += resp.usage.input_tokens / 1e6 * 3.0 + resp.usage.output_tokens / 1e6 * 15.0
    return cost


def repair_plan(plan: dict, words: list[dict], broll_files: list[str]) -> dict:
    """Make Claude's plan safe to render: valid indices, no overlaps, layout + zoom rules."""
    n = len(words)
    segs, last_end = [], -1
    for s in sorted(plan.get("segments", []), key=lambda s: int(s.get("w_start", 0))):
        a, b = int(s.get("w_start", 0)), int(s.get("w_end", 0))
        a = max(a, last_end + 1)
        b = min(b, n - 1)
        if a > b:
            continue
        layout = s.get("layout", "face")
        if layout not in LAYOUTS:
            layout = "face"
        mo = s.get("motion") if isinstance(s.get("motion"), dict) else None
        if layout == "motion" and (not mo or mo.get("type") not in MOTION_TYPES):
            layout = "card" if s.get("big_text") else "face"
            mo = None
        bf = s.get("broll_file") or ""
        if bf and bf not in broll_files:
            bf = ""
        segs.append({
            "w_start": a, "w_end": b, "layout": layout,
            "zoom": float(s.get("zoom", 1.0) or 1.0),
            "headline": (s.get("headline") or "").upper(),
            "subline": (s.get("subline") or "").upper(),
            "big_text": s.get("big_text") or "",
            "broll_file": bf,
            "broll_query": s.get("broll_query") or "",
            "capture_url": (s.get("capture_url") or "") if str(s.get("capture_url") or "").startswith(("http://", "https://")) else "",
            "ai_prompt": s.get("ai_prompt") or "",
            "punch_word": s.get("punch_word"),
            "motion": mo if layout == "motion" else None,
            "logos": [{"brand": str(lg.get("brand", "")).strip(), "word": int(lg["word"])}
                      for lg in (s.get("logos") or [])
                      if isinstance(lg, dict) and lg.get("brand") and isinstance(lg.get("word"), int)][:1],
            "why": s.get("why") or "",
        })
        last_end = b

    # Zoom only on punchlines: split a face segment at its punch word into a 1.0x part and a
    # 1.2x part (a jump zoom exactly on the word). Everything else stays at 1.0x.
    out, last_punch_word = [], -10**9
    for s in segs:
        pw = s.get("punch_word")
        s["zoom"] = 1.0
        ok = isinstance(pw, int) and s["layout"] == "face" and s["w_start"] <= pw <= s["w_end"]
        if ok and last_punch_word >= 0:
            ok = words[pw]["start"] - words[last_punch_word]["start"] >= 8.0   # max one punch per 8 s
        if not ok:
            s["punch_word"] = None
            out.append(s)
            continue
        last_punch_word = pw
        logos_before = [lg for lg in s["logos"] if lg["word"] < pw]
        logos_after = [lg for lg in s["logos"] if lg["word"] >= pw]
        if pw > s["w_start"]:
            out.append({**s, "w_end": pw - 1, "punch_word": None, "logos": logos_before})
        out.append({**s, "w_start": pw, "zoom": PUNCH_ZOOM, "punch_word": pw, "logos": logos_after})
    segs = out
    for s in segs:  # a logo's word must be inside its segment
        s["logos"] = [lg for lg in s["logos"] if s["w_start"] <= lg["word"] <= s["w_end"]]
    return {"title": plan.get("title", "Explainer"), "segments": segs}


def attach_times(plan: dict, words: list[dict], pad_in: float = 0.06, pad_out: float = 0.10) -> dict:
    """Convert word ranges to source seconds with a little breathing room, never overlapping."""
    segs = plan["segments"]
    for k, s in enumerate(segs):
        start = words[s["w_start"]]["start"] - pad_in
        end = words[s["w_end"]]["end"] + pad_out
        if k > 0:
            start = max(start, segs[k - 1]["src_end"])
        # don't bleed into the next kept word
        if s["w_end"] + 1 < len(words):
            end = min(end, words[s["w_end"] + 1]["start"])
        s["src_start"], s["src_end"] = round(max(0.0, start), 3), round(end, 3)
    return plan


def revise_plan(plan: dict, words: list[dict], notes: str, rules: str = "") -> tuple[dict, float]:
    """Apply the creator's notes to an existing cut list. Returns (plan, cost)."""
    lines = [f'{w["i"]}\t{w["start"]:.2f}\t{w["text"]}' for w in words]
    slim = {"title": plan.get("title", ""), "segments": [
        {k: s.get(k) for k in ("w_start", "w_end", "layout", "headline", "subline", "big_text",
                               "broll_file", "broll_query", "capture_url", "ai_prompt", "punch_word", "logos", "motion", "why")}
        for s in plan["segments"]]}
    user = (
        f"Creator's notes on the current edit:\n{notes}\n\n"

        f"Current cut list:\n{json.dumps(slim, ensure_ascii=False)}\n\n"
        "Transcript (index, start seconds, word):\n" + "\n".join(lines) +
        "\n\nApply the notes. Change only what the notes ask for, keep everything else exactly. "
        "Return the full JSON cut list in the same format."
    )
    resp = _client().messages.create(model=_model(), max_tokens=8000, system=style_guide() + rules,
                                     messages=[{"role": "user", "content": user}])
    out = _json_from(resp.content[0].text)
    cost = resp.usage.input_tokens / 1e6 * 3.0 + resp.usage.output_tokens / 1e6 * 15.0
    return out, cost
