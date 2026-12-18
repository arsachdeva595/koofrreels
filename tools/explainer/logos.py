"""Real brand logos for Explainer Cut.

When you name a company or tool, Claude tags the word; we fetch that brand's real logo from
Iconify (the "logos" set is CC0, "simple-icons" as fallback), put it on a white tile and pop it
in on that word. Never generated: if no real logo is found, nothing is shown.
"""
from __future__ import annotations

import io
import os
import re
from pathlib import Path

import httpx
from PIL import Image, ImageDraw, ImageFilter

API = "https://api.iconify.design"
CACHE = Path(os.getenv("LOGO_CACHE", Path(__file__).resolve().parents[2] / "cache" / "logos"))


def _slug(brand: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", brand.lower()).strip("-")


def _pick(names: list[str], slug: str) -> str | None:
    best, score = None, 0
    for full in names:
        name = full.split(":", 1)[1]
        s = 0
        if name == f"{slug}-icon":
            s = 5        # square icon version: best on a tile
        elif name == slug:
            s = 4
        elif name.replace("-", "") == slug.replace("-", ""):
            s = 3
        if s > score:
            best, score = full, s
    return best


def find(brand: str) -> str | None:
    """Return an Iconify icon id like 'logos:amazon-icon' for this brand, or None."""
    slug = _slug(brand)
    if not slug:
        return None
    # Exact name matches only: a near miss ("amazon-chime" for Amazon) is worse than no logo.
    with httpx.Client(timeout=15) as c:
        for prefix in ("logos", "simple-icons"):
            r = c.get(f"{API}/search", params={"query": slug.replace("-", " "), "prefix": prefix, "limit": 64})
            if r.status_code == 200:
                hit = _pick(r.json().get("icons", []), slug)
                if hit:
                    return hit
            # search can rank the exact icon low; ask for it directly
            for name in (f"{slug}-icon", slug):
                rr = c.get(f"{API}/{prefix}.json", params={"icons": name})
                if rr.status_code == 200 and name in (rr.json().get("icons") or {}):
                    return f"{prefix}:{name}"
    return None


def _svg(icon_id: str) -> bytes:
    prefix, name = icon_id.split(":", 1)
    params = {"height": "512"}
    if prefix == "simple-icons":
        params["color"] = "#111111"
    with httpx.Client(timeout=15) as c:
        r = c.get(f"{API}/{prefix}/{name}.svg", params=params)
    r.raise_for_status()
    return r.content


def tile(brand: str) -> Path | None:
    """PNG of the logo on a white rounded tile with a soft shadow (cached). None if not found."""
    CACHE.mkdir(parents=True, exist_ok=True)
    out = CACHE / f"{_slug(brand)}.png"
    miss = CACHE / f"{_slug(brand)}.none"
    if out.exists():
        return out
    if miss.exists():
        return None
    try:
        icon_id = find(brand)
        if not icon_id:
            miss.touch()
            return None
        import cairosvg
        png = cairosvg.svg2png(bytestring=_svg(icon_id), output_height=512)
    except Exception:
        return None
    logo = Image.open(io.BytesIO(png)).convert("RGBA")
    logo = logo.crop(logo.getbbox() or (0, 0, *logo.size))
    wide = logo.width / max(1, logo.height) > 1.6
    tw, th = (460, 210) if wide else (280, 280)
    pad = 48 if wide else 52
    logo.thumbnail((tw - 2 * pad, th - 2 * pad), Image.LANCZOS)
    shadow_pad = 40
    canvas = Image.new("RGBA", (tw + 2 * shadow_pad, th + 2 * shadow_pad), (0, 0, 0, 0))
    sh = Image.new("L", canvas.size, 0)
    ImageDraw.Draw(sh).rounded_rectangle((shadow_pad, shadow_pad + 10, shadow_pad + tw, shadow_pad + th + 10), 44, fill=150)
    canvas.putalpha(sh.filter(ImageFilter.GaussianBlur(18)))
    canvas = Image.composite(Image.new("RGBA", canvas.size, (0, 0, 0, 255)), Image.new("RGBA", canvas.size, (0, 0, 0, 0)), canvas.split()[3])
    card = Image.new("RGBA", (tw, th), (0, 0, 0, 0))
    ImageDraw.Draw(card).rounded_rectangle((0, 0, tw - 1, th - 1), 44, fill=(255, 255, 255, 255))
    card.alpha_composite(logo, ((tw - logo.width) // 2, (th - logo.height) // 2))
    canvas.alpha_composite(card, (shadow_pad, shadow_pad))
    canvas.save(out)
    return out
