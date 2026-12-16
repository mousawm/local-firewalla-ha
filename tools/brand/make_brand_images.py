"""Draw the Local Firewalla HA icon and logo.

This script is the source of every brand image in the repository: edit it and
run it again rather than editing the PNG files.

    python tools/brand/make_brand_images.py [--font PATH_TO_BOLD_TTF]

The icon is a shield (the firewall) holding a house (the local network) with a
switch in it (control from Home Assistant). It is drawn here from plain shapes
and uses no Firewalla artwork. The logo text uses DejaVu Sans Bold, a free
font found at /usr/share/fonts/truetype/dejavu on most Linux systems.
"""

from __future__ import annotations

import argparse
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[2]
COMPONENT = ROOT / "custom_components" / "local_firewalla"
BRAND = COMPONENT / "brand"
ASSETS = ROOT / "docs" / "assets"
DEFAULT_FONT = Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf")

# Everything is drawn on a 1024 grid, four times larger than needed, then
# scaled down so the edges come out smooth.
GRID = 1024
SUPERSAMPLE = 4

SHIELD_TOP = (66, 165, 245)  # light blue
SHIELD_BOTTOM = (21, 101, 192)  # deep blue
SHIELD_SHADE = 0.86  # the right half is a little darker
SWITCH_ON = (30, 136, 229)
WHITE = (255, 255, 255)

TEXT_LIGHT = (31, 41, 55)  # name on a light background
TEXT_DARK = (243, 244, 246)  # name on a dark background
SUBTITLE_LIGHT = (30, 136, 229)
SUBTITLE_DARK = (100, 181, 246)


def _cubic(
    p0: tuple[float, float],
    p1: tuple[float, float],
    p2: tuple[float, float],
    p3: tuple[float, float],
    steps: int = 64,
) -> list[tuple[float, float]]:
    points = []
    for index in range(1, steps + 1):
        t = index / steps
        u = 1 - t
        weights = (u**3, 3 * u**2 * t, 3 * u * t**2, t**3)
        points.append(
            (
                sum(w * p[0] for w, p in zip(weights, (p0, p1, p2, p3), strict=True)),
                sum(w * p[1] for w, p in zip(weights, (p0, p1, p2, p3), strict=True)),
            )
        )
    return points


def _shield_outline(scale: float) -> list[tuple[float, float]]:
    """Return the shield's outline, inset so a round stroke can finish it."""
    right: list[tuple[float, float]] = [(512, 92), (850, 210), (850, 470)]
    right += _cubic((850, 470), (850, 720), (700, 880), (512, 940))
    left = [(1024 - x, y) for x, y in reversed(right[:-1])]
    return [(x * scale, y * scale) for x, y in [*right, *left]]


def _shield_mask(size: int) -> Image.Image:
    scale = size / GRID
    outline = _shield_outline(scale)
    mask = Image.new("L", (size, size), 0)
    draw = ImageDraw.Draw(mask)
    draw.polygon(outline, fill=255)
    # A thick round-jointed stroke grows the shape and rounds its corners.
    draw.line([*outline, outline[0]], fill=255, width=round(64 * scale), joint="curve")
    radius = 32 * scale
    for x, y in outline:
        draw.ellipse((x - radius, y - radius, x + radius, y + radius), fill=255)
    return mask


def _shield_fill(size: int) -> Image.Image:
    fill = Image.new("RGB", (size, size))
    draw = ImageDraw.Draw(fill)
    for y in range(size):
        t = y / (size - 1)
        color = tuple(
            round(top + (bottom - top) * t)
            for top, bottom in zip(SHIELD_TOP, SHIELD_BOTTOM, strict=True)
        )
        shaded = tuple(round(channel * SHIELD_SHADE) for channel in color)
        draw.line((0, y, size // 2, y), fill=color)
        draw.line((size // 2, y, size, y), fill=shaded)
    return fill


def _draw_house(draw: ImageDraw.ImageDraw, scale: float) -> None:
    def box(x0: float, y0: float, x1: float, y1: float) -> tuple[float, ...]:
        return (x0 * scale, y0 * scale, x1 * scale, y1 * scale)

    # Roof: a wide triangle with rounded corners.
    roof = [(x * scale, y * scale) for x, y in ((512, 262), (744, 470), (280, 470))]
    draw.polygon(roof, fill=WHITE)
    draw.line([*roof, roof[0]], fill=WHITE, width=round(40 * scale), joint="curve")
    for x, y in roof:
        r = 20 * scale
        draw.ellipse((x - r, y - r, x + r, y + r), fill=WHITE)
    # Body.
    body_radius = round(34 * scale)
    draw.rounded_rectangle(box(338, 430, 686, 742), radius=body_radius, fill=WHITE)
    # A switch, turned on.
    switch_radius = round(60 * scale)
    draw.rounded_rectangle(
        box(392, 548, 632, 668), radius=switch_radius, fill=SWITCH_ON
    )
    draw.ellipse(box(520, 564, 608, 652), fill=WHITE)


def draw_icon(size: int) -> Image.Image:
    big = size * SUPERSAMPLE
    icon = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    icon.paste(_shield_fill(big), (0, 0), _shield_mask(big))
    _draw_house(ImageDraw.Draw(icon), big / GRID)
    return icon.resize((size, size), Image.Resampling.LANCZOS)


def draw_logo(height: int, font_path: Path, *, dark: bool) -> Image.Image:
    """Return the icon beside the name, trimmed to its content."""
    big = height * SUPERSAMPLE
    name_font = ImageFont.truetype(str(font_path), round(big * 0.36))
    subtitle_font = ImageFont.truetype(str(font_path), round(big * 0.17))
    name = "Local Firewalla"
    subtitle = "for Home Assistant"
    gap = round(big * 0.08)
    text_width = max(name_font.getbbox(name)[2], subtitle_font.getbbox(subtitle)[2])
    logo = Image.new("RGBA", (big + gap + text_width, big), (0, 0, 0, 0))
    logo.paste(draw_icon(big), (0, 0))
    draw = ImageDraw.Draw(logo)
    draw.text(
        (big + gap, round(big * 0.22)),
        name,
        font=name_font,
        fill=TEXT_DARK if dark else TEXT_LIGHT,
    )
    draw.text(
        (big + gap, round(big * 0.62)),
        subtitle,
        font=subtitle_font,
        fill=SUBTITLE_DARK if dark else SUBTITLE_LIGHT,
    )
    bbox = logo.getbbox()
    if bbox is not None:
        logo = logo.crop((0, 0, bbox[2], big))
    width = round(logo.width / SUPERSAMPLE)
    return logo.resize((width, height), Image.Resampling.LANCZOS)


def _banner(logo: Image.Image, width: int, height: int) -> Image.Image:
    """Center the logo on a transparent canvas of a fixed size."""
    fit = min((width * 0.92) / logo.width, (height * 0.8) / logo.height)
    scaled = logo.resize(
        (round(logo.width * fit), round(logo.height * fit)), Image.Resampling.LANCZOS
    )
    banner = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    banner.paste(
        scaled, ((width - scaled.width) // 2, (height - scaled.height) // 2), scaled
    )
    return banner


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--font", type=Path, default=DEFAULT_FONT)
    font = parser.parse_args().font

    BRAND.mkdir(parents=True, exist_ok=True)
    # Home Assistant reads brand/: icon 256 and 512 square, logo 128 and 256
    # high, each with a dark-theme twin where the colors differ.
    draw_icon(256).save(BRAND / "icon.png", optimize=True)
    draw_icon(512).save(BRAND / "icon@2x.png", optimize=True)
    for dark, prefix in ((False, ""), (True, "dark_")):
        draw_logo(128, font, dark=dark).save(BRAND / f"{prefix}logo.png", optimize=True)
        draw_logo(256, font, dark=dark).save(
            BRAND / f"{prefix}logo@2x.png", optimize=True
        )

    # Older Home Assistant versions and HACS read these.
    draw_icon(512).save(COMPONENT / "icon.png", optimize=True)
    draw_logo(256, font, dark=False).save(COMPONENT / "logo.png", optimize=True)

    # The README and docs.
    draw_icon(512).save(ASSETS / "icon.png", optimize=True)
    draw_logo(256, font, dark=False).save(ASSETS / "logo.png", optimize=True)
    draw_logo(256, font, dark=True).save(ASSETS / "logo-dark.png", optimize=True)
    big = draw_logo(512, font, dark=False)
    _banner(big, 1000, 267).save(ASSETS / "3-1 Logo Rectangle.png", optimize=True)
    _banner(big, 2000, 534).save(ASSETS / "3-1 Logo Rectangle@2x.png", optimize=True)


if __name__ == "__main__":
    main()
