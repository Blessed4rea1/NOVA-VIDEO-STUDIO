"""Branded graphics with Pillow: title cards, end cards, overlays, fallback backgrounds.

Only the brand colours (navy, gold, white) and their transparencies are used.
"""
from __future__ import annotations

import random
import textwrap
from pathlib import Path
from typing import List, Optional, Tuple

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from .config import FONTS_DIR, GOLD, NAVY, ROOT, WHITE
from .utils import hex_to_rgb

NAVY_RGB, GOLD_RGB, WHITE_RGB = hex_to_rgb(NAVY), hex_to_rgb(GOLD), hex_to_rgb(WHITE)

FONT_FILES = {
    "serif_bold": ["Cardo-Bold.ttf"],
    "serif": ["Cardo-Regular.ttf"],
    "serif_italic": ["Cardo-Italic.ttf"],
    "sans_bold": ["Montserrat-ExtraBold.ttf", "Montserrat-Bold.ttf"],
    "sans_semibold": ["Montserrat-Bold.ttf"],
    "sans": ["Montserrat-Medium.ttf"],
}
_SYSTEM_FALLBACKS = ["arialbd.ttf", "arial.ttf", "georgiab.ttf", "DejaVuSans-Bold.ttf", "DejaVuSans.ttf"]


def font(kind: str, size: int) -> ImageFont.FreeTypeFont:
    for name in FONT_FILES.get(kind, []):
        path = FONTS_DIR / name
        if path.exists():
            return ImageFont.truetype(str(path), size)
    for name in _SYSTEM_FALLBACKS:
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default()


def _text_width(draw: ImageDraw.ImageDraw, text: str, fnt, spacing: float = 0) -> float:
    if not spacing:
        return draw.textlength(text, font=fnt)
    return sum(draw.textlength(c, font=fnt) for c in text) + spacing * max(0, len(text) - 1)


def draw_spaced(draw, xy_centre: Tuple[float, float], text: str, fnt, fill, spacing: float = 0) -> float:
    """Draw text horizontally centred at xy_centre with letter spacing. Returns width."""
    width = _text_width(draw, text, fnt, spacing)
    x, y = xy_centre[0] - width / 2, xy_centre[1]
    if not spacing:
        draw.text((x, y), text, font=fnt, fill=fill)
        return width
    for c in text:
        draw.text((x, y), c, font=fnt, fill=fill)
        x += draw.textlength(c, font=fnt) + spacing
    return width


def _wrap_to_width(draw, text: str, fnt, max_width: int, max_lines: int) -> Optional[List[str]]:
    words = text.split()
    lines: List[str] = []
    current = ""
    for w in words:
        test = (current + " " + w).strip()
        if draw.textlength(test, font=fnt) <= max_width:
            current = test
        else:
            if current:
                lines.append(current)
            current = w
            if draw.textlength(w, font=fnt) > max_width:
                return None
    if current:
        lines.append(current)
    return lines if len(lines) <= max_lines else None


def title_card(title: str, eyebrow: str, path: Path, size=(1080, 1920), centre_y: int = 700,
               serif: bool = True) -> Path:
    w, h = size
    img = Image.new("RGBA", size, (0, 0, 0, 0))
    scratch = ImageDraw.Draw(img)
    kind = "serif_bold" if serif else "sans_bold"
    fsize, lines = 104, None
    while fsize >= 54:
        fnt = font(kind, fsize)
        lines = _wrap_to_width(scratch, title, fnt, w - 180, 3)
        if lines:
            break
        fsize -= 6
    if not lines:
        fnt = font(kind, 54)
        lines = textwrap.wrap(title, 26)[:3]
    line_h = int(fsize * 1.12)
    block_h = line_h * len(lines)
    top = centre_y - block_h // 2

    # soft navy band behind the title for contrast (feathered)
    band = Image.new("RGBA", size, (0, 0, 0, 0))
    bd = ImageDraw.Draw(band)
    pad = 150
    bd.rectangle([0, top - pad, w, top + block_h + pad], fill=NAVY_RGB + (165,))
    band = band.filter(ImageFilter.GaussianBlur(60))
    img = Image.alpha_composite(img, band)
    d = ImageDraw.Draw(img)

    eb_font = font("sans", 30)
    draw_spaced(d, (w / 2, top - 86), eyebrow.upper(), eb_font, GOLD_RGB + (255,), spacing=9)
    for i, line in enumerate(lines):
        y = top + i * line_h
        # subtle shadow
        draw_spaced(d, (w / 2 + 3, y + 4), line, fnt, NAVY_RGB + (200,))
        draw_spaced(d, (w / 2, y), line, fnt, WHITE_RGB + (255,))
    rule_y = top + block_h + 46
    d.line([(w / 2 - 90, rule_y), (w / 2 + 90, rule_y)], fill=GOLD_RGB + (255,), width=3)
    d.polygon([(w / 2, rule_y - 9), (w / 2 + 9, rule_y), (w / 2, rule_y + 9), (w / 2 - 9, rule_y)],
              fill=GOLD_RGB + (255,))
    img.save(path)
    return path


def end_card(brand: dict, cta: str, sub: str, path: Path, size=(1080, 1920)) -> Path:
    w, h = size
    img = Image.new("RGB", size, NAVY_RGB)
    # gentle gold glow
    glow = Image.new("RGBA", size, (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    gd.ellipse([w * 0.1, h * 0.22, w * 0.9, h * 0.62], fill=GOLD_RGB + (26,))
    glow = glow.filter(ImageFilter.GaussianBlur(160))
    img = Image.alpha_composite(img.convert("RGBA"), glow)
    d = ImageDraw.Draw(img)
    # inset frame
    m = 54
    d.rectangle([m, m, w - m, h - m], outline=GOLD_RGB + (200,), width=2)
    d.rectangle([m + 14, m + 14, w - m - 14, h - m - 14], outline=GOLD_RGB + (70,), width=1)

    y = 640
    logo_rel = brand.get("logo") or ""
    logo_path = ROOT / logo_rel if logo_rel else None
    if logo_path and logo_path.exists():
        logo = Image.open(logo_path).convert("RGBA")
        logo.thumbnail((620, 360))
        img.alpha_composite(logo, (int((w - logo.width) / 2), int(y - logo.height / 2)))
        y += logo.height // 2 + 70
    else:
        name = brand.get("name", "NOVA LINKS").upper()
        parts = name.split(" ", 1)
        draw_spaced(d, (w / 2, y - 120), parts[0], font("serif_bold", 150), WHITE_RGB + (255,), spacing=18)
        if len(parts) > 1:
            draw_spaced(d, (w / 2, y + 60), parts[1], font("sans_semibold", 54), GOLD_RGB + (255,), spacing=26)
        y += 190
    d.line([(w / 2 - 140, y), (w / 2 + 140, y)], fill=GOLD_RGB + (255,), width=2)
    tagline = brand.get("tagline", "")
    if tagline:
        draw_spaced(d, (w / 2, y + 34), tagline, font("serif_italic", 46), WHITE_RGB + (235,))
    # CTA
    cta = (cta or "").strip()
    cy = 1230
    if cta:
        cfont = font("sans_bold", 44)
        lines = _wrap_to_width(d, cta.upper(), cfont, w - 300, 2) or [cta.upper()[:28]]
        box_h = 70 * len(lines) + 70
        bw = max(d.textlength(l, font=cfont) for l in lines) + 120
        d.rounded_rectangle([w / 2 - bw / 2, cy, w / 2 + bw / 2, cy + box_h], radius=18,
                            outline=GOLD_RGB + (255,), width=3, fill=NAVY_RGB + (255,))
        for i, line in enumerate(lines):
            draw_spaced(d, (w / 2, cy + 38 + i * 70), line, cfont, GOLD_RGB + (255,), spacing=2)
        cy += box_h
    if sub:
        draw_spaced(d, (w / 2, cy + 50), sub, font("sans", 36), WHITE_RGB + (230,))
    bottom = []
    if brand.get("website"):
        bottom.append(brand["website"])
    if brand.get("handle"):
        bottom.append(brand["handle"])
    if bottom:
        draw_spaced(d, (w / 2, h - 300), "   |   ".join(bottom), font("sans", 36), WHITE_RGB + (255,), spacing=3)
    img.convert("RGB").save(path)
    return path


def caption_scrim(path: Path, size=(1080, 1920)) -> Path:
    """Transparent navy gradients top and bottom to keep captions readable over bright footage."""
    w, h = size
    alpha = Image.new("L", (1, h), 0)
    for y in range(h):
        a = 0
        if y > h * 0.55:
            a = int(175 * ((y - h * 0.55) / (h * 0.45)) ** 1.4)
        elif y < h * 0.14:
            a = int(110 * (1 - y / (h * 0.14)) ** 1.6)
        alpha.putpixel((0, y), a)
    alpha = alpha.resize(size)
    img = Image.new("RGBA", size, NAVY_RGB + (0,))
    img.putalpha(alpha)
    img.save(path)
    return path


def branded_background(path: Path, seed: str, size=(1212, 2152)) -> Path:
    """Abstract navy/gold bokeh background used only when no footage is available."""
    rng = random.Random(seed)
    w, h = size
    img = Image.new("RGBA", size, NAVY_RGB + (255,))
    layer = Image.new("RGBA", size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    for _ in range(38):
        r = rng.randint(30, 170)
        x, y = rng.randint(-r, w + r), rng.randint(-r, h + r)
        col = GOLD_RGB if rng.random() < 0.75 else WHITE_RGB
        d.ellipse([x - r, y - r, x + r, y + r], fill=col + (rng.randint(18, 60),))
    layer = layer.filter(ImageFilter.GaussianBlur(28))
    img = Image.alpha_composite(img, layer)
    img.convert("RGB").save(path)
    return path


def thumbnail_overlay(frame_path: Path, title: str, out_path: Path) -> Path:
    """Simple branded thumbnail from a video frame."""
    base = Image.open(frame_path).convert("RGBA").resize((1080, 1920))
    over = Image.open(str(title_card(title, "NOVA LINKS", out_path.with_suffix(".tmp.png"), centre_y=960)))
    base = Image.alpha_composite(base, over)
    base.convert("RGB").save(out_path, quality=90)
    try:
        out_path.with_suffix(".tmp.png").unlink()
    except OSError:
        pass
    return out_path
