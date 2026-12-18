"""Find where the face sits in the raw footage, and where it lands in each layout.

Uses YuNet (OpenCV's small face detector, MIT licence, bundled in assets/models).
If nothing is found we fall back to sensible defaults.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

import numpy as np

DEFAULT_FACE = {"cx": 0.5, "cy": 0.38, "h": 0.20, "found": False}


_MODEL = Path(__file__).resolve().parents[2] / "assets" / "models" / "face_detection_yunet_2023mar.onnx"
_DW, _DH = 270, 480   # detection size; the source is letterboxed to this aspect only for detection


def _detector():
    """YuNet face detector (MIT, bundled). None if OpenCV or the model is missing."""
    try:
        import cv2
        if not _MODEL.exists():
            return None
        return cv2.FaceDetectorYN.create(str(_MODEL), "", (_DW, _DH), 0.75)
    except Exception:
        return None


def detect_at(video: str, times: list[float], detector=None) -> dict | None:
    """Median face over the given source times, or None if no face was seen."""
    detector = detector or _detector()
    if detector is None:
        return None
    found = []
    for t in times:
        raw = subprocess.run(
            ["ffmpeg", "-v", "error", "-ss", f"{t:.2f}", "-i", video, "-frames:v", "1",
             "-vf", f"scale={_DW}:{_DH}", "-pix_fmt", "bgr24", "-f", "rawvideo", "-"],
            capture_output=True).stdout
        if len(raw) != _DW * _DH * 3:
            continue
        img = np.frombuffer(raw, np.uint8).reshape(_DH, _DW, 3)
        _, faces = detector.detect(img)
        if faces is not None and len(faces):
            x, y, w, fh = max(faces, key=lambda f: f[2] * f[3])[:4]  # biggest face = the speaker
            found.append(((x + w / 2) / _DW, (y + fh / 2) / _DH, fh / _DH))
    if not found:
        return None
    arr = np.median(np.array(found), axis=0)
    return {"cx": float(arr[0]), "cy": float(arr[1]), "h": float(arr[2]), "found": True, "hits": len(found)}


def detect(video: str, duration: float, samples: int = 9) -> dict:
    times = [duration * (k + 0.5) / samples for k in range(samples)]
    return detect_at(video, times) or dict(DEFAULT_FACE)


def _cover_scale(src_w: int, src_h: int, w: int, h: int) -> float:
    return max(w / src_w, h / src_h)


def face_box_out(layout: str, zoom: float, src_w: int, src_h: int, face: dict,
                 W: int = 1080, H: int = 1920, split_top: int = 1056, split_anchor: float = 0.40):
    """(top, bottom) of the face in output pixels for this layout, or None if no face on screen."""
    fh_src = face["h"] * src_h
    cy_src = face["cy"] * src_h
    if layout == "face":
        zw, zh = int(W * zoom) // 2 * 2, int(H * zoom) // 2 * 2
        s = _cover_scale(src_w, src_h, zw, zh)
        ih = src_h * s
        y1 = min(max(ih * face["cy"] - zh / 2, 0), ih - zh)       # first crop (cover, centred on face)
        y2 = (zh - H) * 0.35                                       # zoom crop
        cy = cy_src * s - y1 - y2
        half = fh_src * s * 0.5
    elif layout == "split":
        ph = H - split_top
        s = _cover_scale(src_w, src_h, W, ph)
        ih = src_h * s
        y1 = min(max(ih * face["cy"] - ph * split_anchor, 0), ih - ph)
        cy = split_top + cy_src * s - y1
        half = fh_src * s * 0.5
    else:
        return None
    # YuNet's box runs roughly hairline to chin; pad slightly for the chin
    return (cy - half, cy + half * 1.08)


def caption_y(layout: str, box, default: int, safe_top: int, safe_bottom: int,
              split_top: int = 1056, head_zone_bottom: int = 600) -> int:
    """Captions sit under the face, never over it, and never on the headlines."""
    if not box:
        return default
    top, chin = box
    band = 45
    if default + band < top or default - band > chin:          # default spot is clear
        return default
    below = chin + 70
    if below + band <= safe_bottom:
        return int(below)
    if layout == "split":
        room = top - split_top
        if room >= 2 * band + 30:                                # gap between seam and head
            return int(split_top + room / 2)
        return int(split_top - 290)          # face fills the panel: caption goes up on the B-roll, above the seam headline
    above = top - 70
    if above - band >= head_zone_bottom:                        # above the head, under the headline zone
        return int(above)
    return int(min(safe_bottom - band, max(default, chin + 40)))
