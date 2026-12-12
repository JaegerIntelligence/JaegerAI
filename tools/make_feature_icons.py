"""Draws Maeve's feature icons (Tales, Books, Music, Studio, 3D view, Gallery) as SVG and renders PNG/ICO sets.

Style: Maeve's core logo family. A neon diamond frame on deep plum for big sizes; the emblem alone for small sizes
and the header buttons. Emblems are drawn in cream, rose, lilac and gold with dark plum outlines and a magenta glow.

Run: python3 make_icons.py OUT_DIR   (needs playwright + Chrome to rasterize)
"""

import asyncio
import re
import io
import sys
from pathlib import Path

from PIL import Image

INK = "#2a0f33"        # outline plum
CREAM = "#f7ecf2"
PAGE2 = "#e6cadb"
ROSE = "#d6a0b5"
LILAC = "#b98cf2"
LILAC2 = "#8d5fd6"
MAGENTA = "#d24bf0"
GOLD = "#e0bb84"
GOLD2 = "#a9814f"
SILVER = "#e4dbef"
SILVER2 = "#a99abf"

DEFS = f"""
<defs>
  <filter id="glow" x="-40%" y="-40%" width="180%" height="180%">
    <feGaussianBlur in="SourceAlpha" stdDeviation="7" result="b"/>
    <feFlood flood-color="{MAGENTA}" flood-opacity="0.85"/>
    <feComposite in2="b" operator="in" result="g"/>
    <feMerge><feMergeNode in="g"/><feMergeNode in="SourceGraphic"/></feMerge>
  </filter>
  <filter id="softglow" x="-50%" y="-50%" width="200%" height="200%">
    <feGaussianBlur stdDeviation="4"/>
  </filter>
  <linearGradient id="page" x1="0" y1="0" x2="0" y2="1">
    <stop offset="0" stop-color="{CREAM}"/><stop offset="1" stop-color="{PAGE2}"/>
  </linearGradient>
  <linearGradient id="cover" x1="0" y1="0" x2="1" y2="1">
    <stop offset="0" stop-color="#7a2a95"/><stop offset="1" stop-color="#4a1660"/>
  </linearGradient>
  <linearGradient id="blade" x1="0" y1="0" x2="1" y2="0">
    <stop offset="0" stop-color="#f4f0fa"/><stop offset="0.5" stop-color="{SILVER}"/><stop offset="0.51" stop-color="{SILVER2}"/>
    <stop offset="1" stop-color="#8f80a8"/>
  </linearGradient>
  <linearGradient id="gold" x1="0" y1="0" x2="1" y2="1">
    <stop offset="0" stop-color="#f3d7a6"/><stop offset="1" stop-color="{GOLD2}"/>
  </linearGradient>
  <linearGradient id="die" x1="0" y1="0" x2="0" y2="1">
    <stop offset="0" stop-color="#e9d9ff"/><stop offset="1" stop-color="{LILAC}"/>
  </linearGradient>
  <linearGradient id="dieDark" x1="0" y1="0" x2="0" y2="1">
    <stop offset="0" stop-color="{LILAC}"/><stop offset="1" stop-color="{LILAC2}"/>
  </linearGradient>
  <radialGradient id="vinyl" cx="0.5" cy="0.5" r="0.5">
    <stop offset="0" stop-color="#3b1a48"/><stop offset="0.7" stop-color="#241029"/><stop offset="1" stop-color="#1a0a1f"/>
  </radialGradient>
  <radialGradient id="core" cx="0.5" cy="0.5" r="0.5">
    <stop offset="0" stop-color="#ffffff"/><stop offset="0.25" stop-color="#f7b8ff"/>
    <stop offset="0.7" stop-color="{MAGENTA}" stop-opacity="0.6"/><stop offset="1" stop-color="{MAGENTA}" stop-opacity="0"/>
  </radialGradient>
  <linearGradient id="tile" x1="0" y1="0" x2="0" y2="1">
    <stop offset="0" stop-color="#2d1238"/><stop offset="1" stop-color="#12071a"/>
  </linearGradient>
  <linearGradient id="sky" x1="0" y1="0" x2="0" y2="1">
    <stop offset="0" stop-color="#4a1f66"/><stop offset="1" stop-color="#c46fd8"/>
  </linearGradient>
</defs>"""


def sparkle(x, y, r, color=GOLD):
    s = r * 0.28
    return (f'<path class="spark" d="M{x},{y - r} L{x + s},{y - s} L{x + r},{y} L{x + s},{y + s} L{x},{y + r} L{x - s},{y + s} '
            f'L{x - r},{y} L{x - s},{y - s} Z" fill="{color}" stroke="{INK}" stroke-width="2.5" '
            f'stroke-linejoin="round"/>')


def tales():
    """Open spellbook, a sword plunged into it, and a d20 in front (from the user's two references)."""
    sw = 6
    lines_left = "".join(
        f'<path d="M{54 + i * 1},{150 + i * 14} q8,-5 16,0 t16,0 t16,0" fill="none" stroke="{ROSE}" '
        f'stroke-width="4" stroke-linecap="round"/>' for i in range(4))
    lines_right = "".join(
        f'<path d="M{140},{146 + i * 14} q8,-5 16,0 t16,0 t16,0 t12,0" fill="none" stroke="{ROSE}" '
        f'stroke-width="4" stroke-linecap="round"/>' for i in range(3))
    book = f"""
  <g filter="url(#glow)">
    <path d="M22,138 Q75,124 128,146 Q181,124 234,138 L238,226 Q183,212 128,232 Q73,212 18,226 Z"
          fill="url(#cover)" stroke="{INK}" stroke-width="{sw}" stroke-linejoin="round"/>
    <path d="M34,128 Q82,112 128,136 L128,220 Q82,198 30,212 Z" fill="url(#page)" stroke="{INK}"
          stroke-width="{sw}" stroke-linejoin="round"/>
    <path d="M222,128 Q174,112 128,136 L128,220 Q174,198 226,212 Z" fill="url(#page)" stroke="{INK}"
          stroke-width="{sw}" stroke-linejoin="round"/>
    {lines_left}{lines_right}
  </g>"""
    # sword drawn pointing down along +y, then rotated into the left page
    sword = f"""
  <g transform="translate(92,150) rotate(28)" filter="url(#glow)">
    <path d="M-11,-108 L11,-108 L11,-6 L0,10 L-11,-6 Z" fill="url(#blade)" stroke="{INK}" stroke-width="{sw}"
          stroke-linejoin="round"/>
    <line x1="0" y1="-104" x2="0" y2="-10" stroke="#ffffff" stroke-opacity="0.6" stroke-width="2.5"/>
    <rect x="-34" y="-122" width="68" height="15" rx="7" fill="url(#gold)" stroke="{INK}" stroke-width="{sw}"/>
    <rect x="-8" y="-160" width="16" height="40" rx="5" fill="#7a2a95" stroke="{INK}" stroke-width="{sw}"/>
    <path d="M-8,-150 L8,-142 M-8,-138 L8,-130" stroke="{GOLD}" stroke-width="3"/>
    <path d="M0,-182 L12,-168 L0,-154 L-12,-168 Z" fill="{MAGENTA}" stroke="{INK}" stroke-width="5"
          stroke-linejoin="round"/>
  </g>"""
    # d20: hexagon silhouette, center triangle face with "20"
    cx, cy, r = 192, 190, 56
    import math
    hexpts = [(cx + r * math.cos(math.radians(a)), cy + r * math.sin(math.radians(a))) for a in range(-90, 270, 60)]
    hexd = "M" + " L".join(f"{x:.1f},{y:.1f}" for x, y in hexpts) + " Z"
    t = [(cx, cy - r * 0.62), (cx + r * 0.6, cy + r * 0.36), (cx - r * 0.6, cy + r * 0.36)]
    tri = "M" + " L".join(f"{x:.1f},{y:.1f}" for x, y in t) + " Z"
    edges = ""
    links = [(0, 0), (0, 1), (1, 1), (2, 1), (2, 2), (3, 2), (4, 2), (4, 0), (5, 0)]
    for h, k in links:
        edges += (f'<line x1="{hexpts[h][0]:.1f}" y1="{hexpts[h][1]:.1f}" x2="{t[k][0]:.1f}" y2="{t[k][1]:.1f}" '
                  f'stroke="{INK}" stroke-width="4" stroke-linejoin="round"/>')
    die = f"""
  <g filter="url(#glow)">
    <path d="{hexd}" fill="url(#dieDark)" stroke="{INK}" stroke-width="{sw}" stroke-linejoin="round"/>
    <path d="{tri}" fill="url(#die)" stroke="{INK}" stroke-width="4" stroke-linejoin="round"/>
    {edges}
    <text x="{cx}" y="{cy + 13}" text-anchor="middle" font-family="Georgia, 'DejaVu Serif', serif"
          font-weight="bold" font-size="30" fill="{INK}">20</text>
  </g>"""
    return sword + book + die + sparkle(214, 54, 18) + sparkle(44, 92, 11, ROSE) + sparkle(238, 116, 9, LILAC)


def music():
    """A neon record with Maeve's core at the label and a music note."""
    return f"""
  <g filter="url(#glow)">
    <circle cx="112" cy="140" r="96" fill="url(#vinyl)" stroke="{INK}" stroke-width="6"/>
    <circle cx="112" cy="140" r="78" fill="none" stroke="{LILAC2}" stroke-opacity="0.55" stroke-width="2.5"/>
    <circle cx="112" cy="140" r="64" fill="none" stroke="{LILAC2}" stroke-opacity="0.55" stroke-width="2.5"/>
    <path d="M60,96 A70,70 0 0 1 112,70" fill="none" stroke="#ffffff" stroke-opacity="0.55" stroke-width="5"
          stroke-linecap="round"/>
    <circle cx="112" cy="140" r="34" fill="{ROSE}" stroke="{INK}" stroke-width="5"/>
    <circle cx="112" cy="140" r="26" fill="url(#core)"/>
    <circle cx="112" cy="140" r="6" fill="{INK}"/>
  </g>
  <g filter="url(#glow)">
    <path d="M178,64 L236,48 L236,170" fill="none" stroke="{INK}" stroke-width="20" stroke-linejoin="round"
          stroke-linecap="round"/>
    <path d="M178,64 L236,48 L236,170" fill="none" stroke="url(#gold)" stroke-width="9" stroke-linejoin="round"
          stroke-linecap="round"/>
    <path d="M178,64 L178,196" fill="none" stroke="{INK}" stroke-width="20" stroke-linecap="round"/>
    <path d="M178,64 L178,196" fill="none" stroke="url(#gold)" stroke-width="9" stroke-linecap="round"/>
    <ellipse cx="160" cy="200" rx="25" ry="19" transform="rotate(-20 160 200)" fill="url(#gold)" stroke="{INK}"
             stroke-width="6"/>
    <ellipse cx="218" cy="174" rx="25" ry="19" transform="rotate(-20 218 174)" fill="url(#gold)" stroke="{INK}"
             stroke-width="6"/>
  </g>""" + sparkle(40, 42, 15) + sparkle(232, 226, 10, ROSE)


def studio():
    """A faceted 3D gem-cube (models) with a sound wave and sparkles: Maeve's workshop."""
    top = "M128,30 L222,82 L128,134 L34,82 Z"
    left = "M34,82 L128,134 L128,232 L34,180 Z"
    right = "M222,82 L128,134 L128,232 L222,180 Z"
    return f"""
  <g filter="url(#glow)">
    <path d="{left}" fill="{LILAC2}" stroke="{INK}" stroke-width="6" stroke-linejoin="round"/>
    <path d="{right}" fill="#6a3aa8" stroke="{INK}" stroke-width="6" stroke-linejoin="round"/>
    <path d="{top}" fill="url(#die)" stroke="{INK}" stroke-width="6" stroke-linejoin="round"/>
    <path d="M81,56 L175,108 M175,56 L81,108" stroke="{INK}" stroke-opacity="0.35" stroke-width="3"/>
    <path d="M34,131 L128,183 L222,131 M81,108 L81,206 M175,108 L175,206" fill="none" stroke="{CREAM}"
          stroke-opacity="0.35" stroke-width="3"/>
    <circle cx="128" cy="82" r="22" fill="url(#core)"/>
  </g>""" + sparkle(226, 34, 16) + sparkle(36, 30, 10, ROSE) + sparkle(232, 220, 11, LILAC)


def viewer():
    """Maeve's core floating over a turntable, ringed by an orbit: her 3D view."""
    return f"""
  <g filter="url(#glow)">
    <ellipse cx="128" cy="210" rx="96" ry="28" fill="#4a1660" stroke="{INK}" stroke-width="6"/>
    <ellipse cx="128" cy="202" rx="96" ry="28" fill="url(#cover)" stroke="{INK}" stroke-width="6"/>
    <ellipse cx="128" cy="202" rx="70" ry="18" fill="none" stroke="{ROSE}" stroke-width="3" stroke-opacity="0.8"/>
    <path d="M128,40 L176,108 L128,176 L80,108 Z" fill="url(#die)" stroke="{INK}" stroke-width="6"
          stroke-linejoin="round"/>
    <path d="M80,108 L176,108 M128,40 L110,108 L128,176 L146,108 Z" fill="none" stroke="{INK}" stroke-width="3.5"
          stroke-linejoin="round"/>
    <circle cx="128" cy="108" r="30" fill="url(#core)"/>
    <ellipse cx="128" cy="112" rx="104" ry="30" fill="none" stroke="url(#gold)" stroke-width="7"
             transform="rotate(-14 128 112)" stroke-dasharray="250 40"/>
  </g>""" + sparkle(212, 44, 16) + sparkle(40, 60, 10, ROSE)


def gallery():
    """A framed picture: crescent moon over hills, in Maeve's colors."""
    return f"""
  <g filter="url(#glow)">
    <rect x="26" y="42" width="204" height="172" rx="14" fill="url(#gold)" stroke="{INK}" stroke-width="6"/>
    <rect x="44" y="60" width="168" height="136" rx="6" fill="url(#sky)" stroke="{INK}" stroke-width="5"/>
    <path d="M46,194 L46,160 Q90,118 132,158 Q162,132 210,150 L210,194 Z" fill="#3a1450" stroke="{INK}"
          stroke-width="5" stroke-linejoin="round"/>
    <circle cx="160" cy="98" r="22" fill="{CREAM}" stroke="{INK}" stroke-width="4"/>
    <circle cx="171" cy="90" r="19" fill="#5a2a78"/>
  </g>""" + sparkle(84, 92, 10, CREAM) + sparkle(222, 34, 15)


def books():
    """An open book: prose on the left page, manga panels with a speech balloon on the right, a quill writing."""
    sw = 6
    prose = "".join(f'<line x1="{44 + (i % 2) * 4}" y1="{110 + i * 16}" x2="{110 - (i == 4) * 26}" y2="{106 + i * 16}" '
                    f'stroke="{ROSE}" stroke-width="4" stroke-linecap="round"/>' for i in range(5))
    book = f"""
  <g filter="url(#glow)">
    <path d="M18,92 Q73,78 128,100 Q183,78 238,92 L242,214 Q185,198 128,222 Q71,198 14,214 Z"
          fill="url(#cover)" stroke="{INK}" stroke-width="{sw}" stroke-linejoin="round"/>
    <path d="M30,82 Q80,66 128,90 L128,206 Q80,184 26,198 Z" fill="url(#page)" stroke="{INK}"
          stroke-width="{sw}" stroke-linejoin="round"/>
    <path d="M226,82 Q176,66 128,90 L128,206 Q176,184 230,198 Z" fill="url(#page)" stroke="{INK}"
          stroke-width="{sw}" stroke-linejoin="round"/>
    {prose}
    <path d="M140,92 L176,84 L176,130 L140,136 Z" fill="#3a1450" stroke="{INK}" stroke-width="4" stroke-linejoin="round"/>
    <path d="M182,82 L216,80 L218,124 L182,128 Z" fill="url(#sky)" stroke="{INK}" stroke-width="4" stroke-linejoin="round"/>
    <path d="M140,142 L218,130 L220,184 L140,192 Z" fill="#5a2a78" stroke="{INK}" stroke-width="4" stroke-linejoin="round"/>
    <circle cx="160" cy="112" r="9" fill="url(#core)"/>
    <ellipse cx="182" cy="158" rx="26" ry="15" fill="#ffffff" stroke="{INK}" stroke-width="4"/>
    <path d="M168,170 L160,184 L178,172" fill="#ffffff" stroke="{INK}" stroke-width="4" stroke-linejoin="round"/>
    <path d="M170,158 h24" stroke="{INK}" stroke-width="3.5" stroke-linecap="round"/>
  </g>"""
    quill = f"""
  <g transform="translate(96,196) rotate(-38)" filter="url(#glow)">
    <path d="M0,0 C-14,-50 -10,-120 0,-168 C10,-120 14,-50 0,0 Z" fill="url(#die)" stroke="{INK}" stroke-width="5"
          stroke-linejoin="round"/>
    <path d="M0,-6 L0,-150" stroke="{LILAC2}" stroke-width="3"/>
    <path d="M0,-40 L-9,-56 M0,-70 L-10,-88 M0,-100 L-9,-118 M0,-48 L9,-64 M0,-80 L10,-98" stroke="{INK}"
          stroke-opacity="0.45" stroke-width="2.5"/>
    <path d="M-5,4 L0,22 L5,4 Z" fill="url(#gold)" stroke="{INK}" stroke-width="4" stroke-linejoin="round"/>
  </g>"""
    return book + quill + sparkle(220, 46, 17) + sparkle(40, 50, 11, ROSE) + sparkle(236, 226, 9, LILAC)


EMBLEMS = {"tales": tales, "books": books, "music": music, "studio": studio, "viewer": viewer, "gallery": gallery}


def frame_svg(inner):
    """Big icon: Maeve's diamond core frame with the emblem over it."""
    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 256 256" width="256" height="256">{DEFS}
  <path d="M128,4 L252,128 L128,252 L4,128 Z" fill="url(#tile)" stroke="{MAGENTA}" stroke-width="3"
        filter="url(#glow)"/>
  <path d="M128,18 L238,128 L128,238 L18,128 Z" fill="none" stroke="#ff9cff" stroke-opacity="0.7" stroke-width="2"/>
  <circle cx="128" cy="128" r="80" fill="url(#core)" opacity="0.45"/>
  <g transform="translate(128 132) scale(0.74) translate(-128 -128)">{inner}</g>
</svg>"""


def bare_svg(inner):
    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 256 256" width="256" height="256">{DEFS}
  <g transform="translate(128 128) scale(1.0) translate(-128 -128)">{re.sub(r'<path class="spark"[^>]*/>', '', inner)}</g>
</svg>"""


async def render(svgs, size=512):
    from playwright.async_api import async_playwright

    out = {}
    async with async_playwright() as p:
        browser = await p.chromium.launch(executable_path="/usr/bin/google-chrome")
        page = await browser.new_page(viewport={"width": size, "height": size})
        for key, svg in svgs.items():
            html = (f'<html><body style="margin:0;background:transparent">'
                    f'{svg.replace("width=\"256\" height=\"256\"", f"width=\"{size}\" height=\"{size}\"")}</body></html>')
            await page.set_content(html)
            out[key] = await page.screenshot(omit_background=True, clip={"x": 0, "y": 0, "width": size, "height": size})
        await browser.close()
    return {key: Image.open(io.BytesIO(data)).convert("RGBA") for key, data in out.items()}


def tight(image):
    """Crop the emblem to its drawn area (square, small margin) so small icons use every pixel."""
    left, top, right, bottom = image.getchannel("A").point(lambda a: 255 if a > 40 else 0).getbbox()
    side = int(max(right - left, bottom - top) * 1.04)
    cx, cy = (left + right) // 2, (top + bottom) // 2
    box = Image.new("RGBA", (side, side))
    box.alpha_composite(image.crop((cx - side // 2, cy - side // 2, cx - side // 2 + side, cy - side // 2 + side)))
    return box


def main(out_dir):
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    svgs = {}
    for name, draw in EMBLEMS.items():
        inner = draw()
        svgs[f"{name}-frame"] = frame_svg(inner)
        svgs[f"{name}-bare"] = bare_svg(inner)
    images = asyncio.run(render(svgs))
    for name in EMBLEMS:
        big, small = images[f"{name}-frame"], tight(images[f"{name}-bare"])
        (out / name).mkdir(exist_ok=True)
        (out / name / f"{name}.svg").write_text(svgs[f"{name}-frame"], encoding="utf-8")
        for px in (256, 192, 128, 64):
            big.resize((px, px), Image.LANCZOS).save(out / name / f"icon-{px}.png")
        for px in (48, 32, 24, 20, 16):
            small.resize((px, px), Image.LANCZOS).save(out / name / f"icon-{px}.png")
        small.resize((256, 256), Image.LANCZOS).save(out / name / "emblem-256.png")
        # Windows .ico: emblem alone at 16-32 (reads better), framed at 48 and up, like maeve.ico
        sizes = [16, 24, 32, 48, 64, 128, 256]
        frames = [(small if s <= 32 else big).resize((s, s), Image.LANCZOS) for s in sizes]
        frames[-1].save(out / name / f"{name}.ico", sizes=[(s, s) for s in sizes], append_images=frames[:-1])
    return out


if __name__ == "__main__":
    print(main(sys.argv[1] if len(sys.argv) > 1 else "out"))
