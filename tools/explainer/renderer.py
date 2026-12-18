"""FFmpeg + libass renderer for the Explainer Cut style.

Pipeline: one short encode per segment (layout + grade + speed) → concat (stream copy)
→ one final encode that burns the ASS layer (headlines, big numbers, captions, brand mark).
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

from tools.explainer import face as face_mod
from tools.explainer import logos as logo_mod
from tools.explainer import qa, sound

W, H = 1080, 1920
SPLIT_TOP = 1056          # top panel height in split layout (55%)
SAFE_TOP, SAFE_BOTTOM = 285, 1635   # keep all text here, clear of Instagram/TikTok buttons
HEAD_TOP = 360            # top-placed headlines start here (brand mark sits above, right)
FONTS_DIR = Path(__file__).resolve().parents[2] / "assets" / "fonts"

DEFAULT_STYLE = {
    "accent": "#FF5A2C",       # headline accent / glow
    "cream": "#F3E4C8",        # big numbers
    "brand_mark": "SWB",
    "speed": 1.0,              # 1.3 for the SWB house pace
    "face_y": None,            # where the face sits in the source (0 top, 1 bottom); None = detect
    "grade": True,
    "caption_y": 1590,
    "caption_case": "upper",   # upper | lower
    "caption_size": "small",   # small (reference look) | big (one big word at a time)
}


# ── helpers ───────────────────────────────────────────────────────────────────

def _run(cmd: list[str]) -> None:
    p = subprocess.run(cmd, capture_output=True, text=True)
    if p.returncode != 0:
        raise RuntimeError(f"ffmpeg failed: {p.stderr[-1500:]}")


def probe(path: str) -> dict:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration:stream=codec_type,width,height",
         "-of", "json", path], capture_output=True, text=True, check=True).stdout
    j = json.loads(out)
    v = next((s for s in j["streams"] if s["codec_type"] == "video"), {})
    return {
        "duration": float(j["format"].get("duration", 0)),
        "width": v.get("width", W), "height": v.get("height", H),
        "has_audio": any(s["codec_type"] == "audio" for s in j["streams"]),
    }


def _ass_color(hex_rgb: str, alpha: int = 0) -> str:
    h = hex_rgb.lstrip("#")
    r, g, b = h[0:2], h[2:4], h[4:6]
    return f"&H{alpha:02X}{b}{g}{r}".upper()


def _cover(w: int, h: int, fy: float = 0.5, anchor: float = 0.5) -> str:
    """Scale to fill w×h, crop horizontally centred; the point fy of the source lands at anchor of the frame."""
    return (f"scale={w}:{h}:force_original_aspect_ratio=increase,"
            f"crop={w}:{h}:(iw-{w})/2:'max(0,min(ih-{h},ih*{fy}-{h}*{anchor}))',setsar=1")


def card_background(path: Path, accent: str) -> Path:
    """Dark warm card with a soft glow, drawn once per job."""
    if path.exists():
        return path
    img = Image.new("RGB", (W, H), (13, 12, 11))
    glow = Image.new("L", (W, H), 0)
    ImageDraw.Draw(glow).ellipse((W * 0.05, H * 0.30, W * 0.95, H * 0.70), fill=70)
    glow = glow.filter(ImageFilter.GaussianBlur(220))
    a = accent.lstrip("#")
    tint = Image.new("RGB", (W, H), tuple(int(a[i:i + 2], 16) // 3 for i in (0, 2, 4)))
    img = Image.composite(tint, img, glow)
    img.save(path)
    return path


# ── per-segment encode ────────────────────────────────────────────────────────

def render_segment(seg: dict, source: str, src_info: dict, out: str, style: dict, card_bg: Path) -> None:
    speed = float(style["speed"])
    src_dur = seg["src_end"] - seg["src_start"]
    out_dur = src_dur / speed
    z = max(1.0, float(seg.get("zoom", 1.0)))
    fy = float((seg.get("face") or {}).get("cy", style["face_y"]))
    layout = seg["layout_render"]
    grade = ",eq=contrast=1.06:saturation=1.08:gamma=0.97,vignette=PI/5" if style["grade"] else ""

    cmd = ["ffmpeg", "-y", "-v", "error",
           "-ss", f"{seg['src_start']:.3f}", "-t", f"{src_dur:.3f}", "-i", source]
    extra = None
    if layout in ("split", "broll"):
        cmd += ["-stream_loop", "-1", "-t", f"{out_dur:.3f}", "-i", seg["broll_path"]]
        extra = 1
    elif layout == "card":
        cmd += ["-loop", "1", "-framerate", "30", "-t", f"{out_dur:.3f}", "-i", str(card_bg)]
        extra = 1
    elif layout == "motion":
        cmd += ["-i", seg["motion_path"]]
        extra = 1
    if not src_info["has_audio"]:
        cmd += ["-f", "lavfi", "-t", f"{out_dur:.3f}", "-i", "anullsrc=r=48000:cl=stereo"]

    face_pts = f"setpts=(PTS-STARTPTS)/{speed}"
    if layout == "face":
        zw, zh = int(W * z) // 2 * 2, int(H * z) // 2 * 2
        vf = (f"[0:v]{face_pts},{_cover(zw, zh, fy)},crop={W}:{H}:(iw-{W})/2:(ih-{H})*0.35"
              f"{grade},fps=30[v]")
    elif layout == "split":
        vf = (f"[{extra}:v]setpts=PTS-STARTPTS,{_cover(W, SPLIT_TOP)},eq=contrast=1.04:saturation=1.05,fps=30[top];"
              f"[0:v]{face_pts},{_cover(W, H - SPLIT_TOP, fy, 0.40)}{grade},fps=30[bot];"
              f"[top][bot]vstack=inputs=2,drawbox=x=0:y={SPLIT_TOP - 3}:w={W}:h=6:"
              f"color={style['accent']}@0.95:t=fill[v]")
    elif layout == "broll":
        vf = (f"[{extra}:v]setpts=PTS-STARTPTS,{_cover(W, H)},"
              f"eq=contrast=1.05:saturation=1.05:brightness=-0.03,vignette=PI/4,fps=30[v]")
    elif layout == "motion":
        vf = (f"[{extra}:v]setpts=PTS-STARTPTS,scale={W}:{H},format=yuv420p,"
              f"tpad=stop_mode=clone:stop_duration=2,fps=30[v]")   # hold last frame if a hair short
    else:  # card
        vf = f"[{extra}:v]scale={W}:{H},format=yuv420p,noise=alls=6:allf=t,fps=30[v]"

    a_in = "0:a" if src_info["has_audio"] else f"{(extra or 0) + 1}:a"
    tempo = f",atempo={speed}" if abs(speed - 1.0) > 0.001 else ""
    af = (f"[{a_in}]asetpts=PTS-STARTPTS{tempo},aresample=48000,"
          f"afade=t=in:d=0.012,afade=t=out:st={max(0, out_dur - 0.025):.3f}:d=0.025[a]")

    cmd += ["-filter_complex", f"{vf};{af}", "-map", "[v]", "-map", "[a]",
            "-t", f"{out_dur:.3f}", "-r", "30",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "19", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "160k", "-ar", "48000", "-ac", "2", out]
    _run(cmd)


# ── ASS layer ─────────────────────────────────────────────────────────────────

def _t(sec: float) -> str:
    sec = max(0.0, sec)
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return f"{int(h)}:{int(m):02d}:{s:05.2f}"


def _esc(text: str) -> str:
    return text.replace("\\", "").replace("{", "(").replace("}", ")").replace("\n", " ")


def _accent(text: str, accent: str) -> str:
    """'NOT JUST IN *LABS*' → libass colour overrides."""
    parts = _esc(text).split("*")
    out = []
    for k, p in enumerate(parts):
        out.append(("{\\c" + _ass_color(accent) + "&}" + p + "{\\c&HFFFFFF&}") if k % 2 else p)
    return "".join(out)


def caption_chunks(words: list[dict], segments: list[dict], speed: float, case: str = "upper",
                   max_words: int = 2) -> list[tuple]:
    """Map kept words to output time and group into 1-2 word captions."""
    timed = []
    for s in segments:
        for w in words[s["w_start"]: s["w_end"] + 1]:
            a = s["out_start"] + (w["start"] - s["src_start"]) / speed
            b = s["out_start"] + (w["end"] - s["src_start"]) / speed
            a = min(max(a, s["out_start"]), s["out_end"])
            b = min(max(b, a + 0.05), s["out_end"])
            text = w["text"].strip(" ,.?!;:\"'")
            text = text.lower() if case == "lower" else text.upper()
            if text:
                timed.append([a, b, text, s.get("cap_y")])
    chunks, k = [], 0
    while k < len(timed):
        a, b, t, y = timed[k]
        if k + 1 < len(timed) and max_words > 1:
            a2, b2, t2, y2 = timed[k + 1]
            if len(t) + len(t2) <= 12 and a2 - b < 0.15 and len(t) <= 6 and y2 == y:
                b, t = b2, f"{t} {t2}"
                k += 1
        chunks.append([a, b, t, y])
        k += 1
    for i in range(len(chunks) - 1):           # hold until the next caption, no flicker
        if chunks[i + 1][0] - chunks[i][1] < 0.35:
            chunks[i][1] = chunks[i + 1][0]
    return [tuple(c) for c in chunks]


def build_ass(plan: dict, words: list[dict], style: dict, path: Path, captions: bool = True) -> Path:
    acc, cream = style["accent"], style["cream"]
    total = plan["segments"][-1]["out_end"]
    head = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {W}
PlayResY: {H}
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Cap,DM Sans,46,&H00FFFFFF,&H00FFFFFF,&H00000000,&H90000000,1,0,0,0,100,100,0,0,1,0,3,5,40,40,0,1
Style: HeadBox,Anton,92,&H00FFFFFF,&H00FFFFFF,&H40121110,&H00000000,0,0,0,0,100,100,1,0,3,12,0,8,70,70,0,1
Style: HeadCard,Anton,104,&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,0,0,0,0,100,100,1,0,1,0,0,8,60,60,0,1
Style: Sub,Anton,42,{_ass_color(acc)},&H00FFFFFF,&H00000000,&H00000000,0,0,0,0,100,100,2,0,1,0,0,8,60,60,0,1
Style: Big,Anton,320,{_ass_color(cream)},&H00FFFFFF,{_ass_color(acc)},&H00000000,0,0,0,0,100,100,2,0,1,5,0,5,40,40,0,1
Style: Brand,Anton,44,&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,0,0,0,0,100,100,1,0,1,0,0,9,0,0,0,1
Style: Credit,DM Sans,22,&H50FFFFFF,&H00FFFFFF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,0,0,7,0,0,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    ev = []
    mark = _esc(style.get("brand_mark") or "")
    if mark:
        ev.append(f"Dialogue: 5,{_t(0)},{_t(total)},Brand,,0,0,0,,"
                  f"{{\\pos({W - 44},{SAFE_TOP + 4})}}{mark}{{\\c{_ass_color(acc)}&}}.")

    # Headlines: merge consecutive segments that share headline + placement, so the text
    # stays put while cuts happen underneath (as in the reference).
    def place(seg):
        lay = seg["layout_render"]
        if lay == "split":
            return "seam"
        return "top"

    groups = []
    for s in plan["segments"]:
        if not s.get("headline") or s["layout_render"] == "motion":
            continue
        key = (s["headline"], place(s), s["layout_render"] == "card")
        if groups and groups[-1]["key"] == key and abs(groups[-1]["end"] - s["out_start"]) < 0.05:
            groups[-1]["end"] = s["out_end"]
            groups[-1]["sub"] = groups[-1]["sub"] or s.get("subline", "")
        else:
            groups.append({"key": key, "start": s["out_start"], "end": s["out_end"], "sub": s.get("subline", "")})
    for g in groups:
        text, where, is_card = g["key"]
        a, b = _t(g["start"]), _t(g["end"])
        if where == "seam":
            ev.append(f"Dialogue: 3,{a},{b},HeadBox,,0,0,0,,{{\\an2\\pos(540,{SPLIT_TOP - 26})\\fad(90,0)}}"
                      + _accent(text, acc))
        else:
            st = "HeadCard" if is_card else "HeadBox"
            ev.append(f"Dialogue: 3,{a},{b},{st},,0,0,0,,"
                      f"{{\\an8\\move(540,{HEAD_TOP + 22},540,{HEAD_TOP},0,160)\\fad(90,0)}}" + _accent(text, acc))
        if g["sub"]:
            ev.append(f"Dialogue: 3,{a},{b},Sub,,0,0,0,,{{\\an8\\pos(540,{HEAD_TOP + 130 if where == 'top' else SAFE_TOP + 20})"
                      f"\\fad(120,0)}}{_esc(g['sub'])}")

    for s in plan["segments"]:
        a, b = _t(s["out_start"]), _t(s["out_end"])
        if s["layout_render"] == "card" and s.get("big_text"):
            big = _esc(s["big_text"])
            ev.append(f"Dialogue: 2,{a},{b},Big,,0,0,0,,{{\\pos(540,930)\\blur14\\fscx55\\fscy55"
                      f"\\t(0,170,\\fscx108\\fscy108)\\t(170,280,\\fscx100\\fscy100)\\fad(80,0)}}{big}")
            ev.append(f"Dialogue: 3,{a},{b},Big,,0,0,0,,{{\\pos(540,930)\\bord0\\fscx55\\fscy55"
                      f"\\t(0,170,\\fscx108\\fscy108)\\t(170,280,\\fscx100\\fscy100)\\fad(80,0)}}{big}")
        if s.get("credit"):
            ev.append(f"Dialogue: 4,{a},{b},Credit,,0,0,0,,{{\\pos(44,{SAFE_TOP + 6})}}{_esc(s['credit'])}")

    big = style.get("caption_size") == "big"
    chunks = caption_chunks(words, plan["segments"], float(style["speed"]), style.get("caption_case", "upper"),
                            1 if big else 2) if captions else []
    size = "\\fs84" if big else ""
    for a, b, text, y in chunks:
        ev.append(f"Dialogue: 6,{_t(a)},{_t(b)},Cap,,0,0,0,,{{\\pos(540,{y or style['caption_y']}){size}}}{_esc(text)}")

    path.write_text(head + "\n".join(ev) + "\n", encoding="utf-8")
    return path


# ── whole reel ────────────────────────────────────────────────────────────────

def _logo_xy(seg: dict, tw: int, th: int) -> tuple[int, int]:
    """Top-left of a logo tile: somewhere free of the face, headlines and captions."""
    lay = seg["layout_render"]
    if lay == "split":
        cx, cy = W // 2, 560
    elif lay == "broll":
        cx, cy = W // 2, 900
    elif lay == "card":
        cx, cy = W // 2, 1290 if seg.get("big_text") else 930
    else:
        box = seg.get("_face_box")
        top = box[0] if box else 600
        if top - 40 - th / 2 >= 640:                 # room above the head, under the headline zone
            cx, cy = W // 2, int(top - 40 - th / 2)
        else:                                        # beside the head
            cx, cy = 60 + tw // 2, int((box[0] + box[1]) / 2) if box else 900
    x, y = int(cx - tw / 2), int(cy - th / 2)
    cap = seg.get("cap_y")
    if cap and y - 40 < cap < y + th + 40:          # never on the caption line
        y = int(cap - 70 - th) if cap - 70 - th >= 600 else int(cap + 70)
    return x, y


def place_logos(plan: dict, words: list[dict], speed: float) -> None:
    for seg in plan["segments"]:
        placed = []
        for lg in seg.get("logos") or []:
            png = logo_mod.tile(lg["brand"])
            if not png or not (0 <= lg["word"] < len(words)):
                continue
            with Image.open(png) as im:
                tw, th = im.size
            at = max(0.0, (words[lg["word"]]["start"] - seg["src_start"]) / speed)
            dur = seg["out_end"] - seg["out_start"] - at
            if dur < 0.6:
                continue
            x, y = _logo_xy(seg, tw, th)
            placed.append({**lg, "png": str(png), "at": round(at, 3), "x": x, "y": y,
                           "t0": round(seg["out_start"] + at, 3), "t1": seg["out_end"]})
        seg["logos"] = placed


def lay_out_timeline(plan: dict, speed: float) -> dict:
    t = 0.0
    for s in plan["segments"]:
        s["out_start"] = round(t, 3)
        t += (s["src_end"] - s["src_start"]) / speed
        s["out_end"] = round(t, 3)
    return plan


def render_reel(plan: dict, words: list[dict], source: str, work_dir: Path, out_path: Path,
                style: dict, on_progress=None, preview_seconds: float | None = None,
                music_path: str | None = None, export_clean: bool = True) -> dict:
    style = {**DEFAULT_STYLE, **{k: v for k, v in (style or {}).items() if v not in (None, "")}}
    work_dir.mkdir(parents=True, exist_ok=True)
    info = probe(source)
    lay_out_timeline(plan, float(style["speed"]))
    if style.get("face_y") is None:
        style["face"] = face_mod.detect(source, info["duration"])
        style["face_y"] = style["face"]["cy"]
    else:
        style["face"] = {**face_mod.DEFAULT_FACE, "cy": float(style["face_y"])}
    detector = face_mod._detector() if style["face"].get("found") else None
    for seg in plan["segments"]:
        seg_face = None
        if detector is not None and seg["layout_render"] in ("face", "split"):
            a, b = seg["src_start"], seg["src_end"]
            seg_face = face_mod.detect_at(source, [a + (b - a) * 0.3, a + (b - a) * 0.7], detector)
        seg["face"] = seg_face or style["face"]
        box = face_mod.face_box_out(seg["layout_render"], float(seg.get("zoom", 1.0)),
                                    info["width"], info["height"], seg["face"], W, H, SPLIT_TOP)
        seg["cap_y"] = face_mod.caption_y(seg["layout_render"], box, style["caption_y"],
                                          SAFE_TOP, SAFE_BOTTOM, SPLIT_TOP)
        seg["_face_box"] = box
    place_logos(plan, words, float(style["speed"]))
    bg = card_background(work_dir / "card_bg.png", style["accent"])

    if preview_seconds:  # only the segments the preview needs
        keep = [sg for sg in plan["segments"] if sg["out_start"] < preview_seconds]
        plan = {**plan, "segments": keep}
    parts = []
    n = len(plan["segments"])
    for k, seg in enumerate(plan["segments"]):
        part = work_dir / f"seg_{k:03d}.mp4"
        render_segment(seg, source, info, str(part), style, bg)
        parts.append(part)
        if on_progress:
            on_progress(k + 1, n)

    concat_list = work_dir / "concat.txt"
    concat_list.write_text("".join(f"file '{p.resolve()}'\n" for p in parts))
    joined = work_dir / "joined.mp4"
    _run(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(concat_list),
          "-c", "copy", str(joined)])

    total = plan["segments"][-1]["out_end"]
    events = sound.plan_sfx(plan["segments"])
    bed = sound.render_bed(events, total, work_dir / "sfx_bed.wav")
    plan["sfx"] = events

    finish(plan, words, joined, bed, work_dir, out_path, style, music_path=music_path,
           preview_seconds=preview_seconds, export_clean=export_clean)
    result = {"output_path": str(out_path), "duration_seconds": total, "segments": n,
              "sfx_count": len(events), "face": style["face"],
              "safe_zone_issues": qa.safe_zone(work_dir / "overlay.ass", total, FONTS_DIR),
              "cut_times": [sg["out_start"] for sg in plan["segments"][1:]]}
    clean = out_path.with_name(out_path.stem + "_nocaptions.mp4")
    if export_clean and not preview_seconds and clean.exists():
        result["clean_path"] = str(clean)
    return result


def _ass_filter(path: Path) -> str:
    a = str(path.resolve()).replace(":", r"\:").replace("'", r"\'")
    f = str(FONTS_DIR).replace(":", r"\:")
    return f"ass='{a}':fontsdir='{f}'"


def finish(plan: dict, words: list[dict], joined: Path, bed: Path, work_dir: Path, out_path: Path,
           style: dict, music_path: str | None = None, preview_seconds: float | None = None,
           export_clean: bool = True) -> None:
    """One encode: overlays + ASS text + sound mix. Optionally a captionless copy and a preview."""
    full_ass = build_ass(plan, words, style, work_dir / "overlay.ass", captions=True)
    inputs = ["-i", str(joined), "-i", str(bed)]
    music_label = None
    if music_path:
        inputs += ["-stream_loop", "-1", "-i", music_path]
        music_label = "2:a"

    graph, vin, k = [], "0:v", 0
    extra_idx = 2 + (1 if music_path else 0)
    for seg in plan["segments"]:
        for lg in seg.get("logos") or []:
            dur = lg["t1"] - lg["t0"]
            inputs += ["-loop", "1", "-framerate", "30", "-t", f"{dur:.3f}", "-i", lg["png"]]
            t0 = lg["t0"]
            graph.append(
                f"[{extra_idx}:v]format=rgba,fade=t=in:st=0:d=0.12:alpha=1,"
                f"fade=t=out:st={max(0.0, dur - 0.15):.3f}:d=0.15:alpha=1,setpts=PTS-STARTPTS+{t0}/TB[lg{k}];"
                f"[{vin}][lg{k}]overlay=x={lg['x']}:y='{lg['y']}+40*max(0,1-(t-{t0})/0.18)':eval=frame:"
                f"enable='between(t,{t0},{lg['t1']})'[vl{k}]")
            vin, extra_idx, k = f"vl{k}", extra_idx + 1, k + 1
    graph.append(f"[{vin}]null[vb]")
    graph.append(sound.mix_filter("0:a", "1:a", music_label))

    clean = export_clean and not preview_seconds
    if preview_seconds:
        graph.append(f"[vb]{_ass_filter(full_ass)},scale=540:-2[vf]")
    elif clean:
        clean_ass = build_ass(plan, words, style, work_dir / "overlay_clean.ass", captions=False)
        graph.append(f"[vb]split=2[v1][v2];[v1]{_ass_filter(full_ass)}[vf];[v2]{_ass_filter(clean_ass)}[vc]")
        graph.append("[aout]asplit=2[af][ac]")
    else:
        graph.append(f"[vb]{_ass_filter(full_ass)}[vf]")

    a_main = "[af]" if clean else "[aout]"
    q = ["-preset", "ultrafast", "-crf", "28"] if preview_seconds else ["-preset", "veryfast", "-crf", "19"]
    cmd = ["ffmpeg", "-y", "-v", "error", *inputs, "-filter_complex", ";".join(graph),
           "-map", "[vf]", "-map", a_main, "-c:v", "libx264", *q, "-pix_fmt", "yuv420p",
           "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart"]
    main_len = preview_seconds or plan["segments"][-1]["out_end"]
    cmd += ["-t", f"{main_len:.3f}", str(out_path)]
    if clean:
        cmd += ["-map", "[vc]", "-map", "[ac]", "-c:v", "libx264", *q, "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart",
                "-t", f"{plan['segments'][-1]['out_end']:.3f}",
                str(out_path.with_name(out_path.stem + "_nocaptions.mp4"))]
    _run(cmd)


def loudness(path: str) -> dict:
    """Integrated loudness (LUFS) and true peak (dBTP) of a finished file."""
    p = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", path, "-af", "ebur128=peak=true",
                        "-f", "null", "-"], capture_output=True, text=True)
    txt = p.stderr[p.stderr.rfind("Summary:"):]
    import re
    i = re.search(r"I:\s+(-?[\d.]+) LUFS", txt)
    tp = re.search(r"Peak:\s+(-?[\d.]+) dBFS", txt)
    return {"lufs": float(i.group(1)) if i else None, "true_peak": float(tp.group(1)) if tp else None}
