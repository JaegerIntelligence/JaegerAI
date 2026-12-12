"""Draws Maeve's notification-area (system tray) icons: her neon diamond core, small enough to read at 16 px.

States: off (she isn't running: a dim, empty frame), idle (running, nothing to do: a steady rose core) and three
working colours that pulse over FRAMES frames: think (chat, Books, Tales), draw (pictures, album covers) and
animate (videos, 3D). Each .ico holds 16, 20, 24, 32, 40 and 48 px, drawn separately so the small ones stay sharp.

Run with Maeve's Python (Pillow only):  python tools/make_tray_icons.py [OUT_DIR]   (default assets/icons/tray)
"""

import math
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

SIZES = (16, 20, 24, 32, 40, 48)
FRAMES = 12
SS = 8  # supersample

FRAME_PINK = (255, 60, 190)
FRAME_DIM = (120, 92, 128)
PLUM = (34, 12, 40)
WHITE = (255, 244, 252)
TINTS = {
    "idle": (255, 120, 220),
    "think": (255, 92, 210),     # Maeve's hot pink
    "draw": (255, 196, 120),     # gold
    "animate": (176, 120, 255),  # lilac
}


def _diamond(w, inset):
    c = w / 2
    r = c - inset
    return [(c, c - r), (c + r, c), (c, c + r), (c - r, c)]


def draw(size, state, phase=0.0):
    """One icon. phase 0..1 drives the pulse for the working states."""
    w = size * SS
    img = Image.new("RGBA", (w, w), (0, 0, 0, 0))
    px = w / size  # one output pixel, in supersampled units
    c = w / 2
    off = state == "off"
    tint = TINTS.get(state, TINTS["idle"])
    pulse = 0.5 - 0.5 * math.cos(2 * math.pi * phase) if state in ("think", "draw", "animate") else 0.35

    # deep plum diamond body so the core reads on light and dark taskbars alike
    body = Image.new("RGBA", (w, w), (0, 0, 0, 0))
    ImageDraw.Draw(body).polygon(_diamond(w, px * 0.5), fill=PLUM + (235 if not off else 170,))
    img.alpha_composite(body)

    # glow behind the core
    if not off:
        glow = Image.new("RGBA", (w, w), (0, 0, 0, 0))
        g = ImageDraw.Draw(glow)
        gr = w * (0.24 + 0.08 * pulse)
        g.ellipse((c - gr, c - gr, c + gr, c + gr), fill=tint + (int(150 + 90 * pulse),))
        glow = glow.filter(ImageFilter.GaussianBlur(w * 0.07))
        mask = Image.new("L", (w, w), 0)
        ImageDraw.Draw(mask).polygon(_diamond(w, px * 0.5), fill=255)
        clipped = Image.new("RGBA", (w, w), (0, 0, 0, 0))
        clipped.paste(glow, (0, 0), mask)
        img.alpha_composite(clipped)

    # the neon frame: thicker at small sizes so it survives downscaling
    stroke = px * (1.6 if size <= 20 else 1.4 if size <= 32 else 1.8)
    frame_colour = FRAME_DIM if off else tuple(int(a + (b - a) * 0.35 * pulse) for a, b in zip(FRAME_PINK, WHITE))
    d = ImageDraw.Draw(img)
    pts = _diamond(w, stroke / 2 + px * 0.3)
    d.line(pts + [pts[0]], fill=frame_colour + (255,), width=round(stroke), joint="curve")
    if size >= 32 and not off:  # an inner hairline like her big logo
        inner = _diamond(w, stroke + px * 2.2)
        d.line(inner + [inner[0]], fill=frame_colour + (150,), width=max(1, round(px * 0.8)), joint="curve")

    # the core itself
    if off:
        r = w * 0.07
        d.ellipse((c - r, c - r, c + r, c + r), fill=FRAME_DIM + (200,))
    else:
        r = w * (0.15 + 0.045 * pulse)
        d.ellipse((c - r, c - r, c + r, c + r), fill=tint + (255,))
        r2 = r * (0.55 + 0.1 * pulse)
        d.ellipse((c - r2, c - r2, c + r2, c + r2), fill=WHITE + (255,))
    return img.resize((size, size), Image.Resampling.LANCZOS)


def save_ico(path, state, phase=0.0):
    images = [draw(s, state, phase) for s in SIZES]
    big = images[-1]
    big.save(path, format="ICO", sizes=[(s, s) for s in SIZES], append_images=images[:-1])


def main(out):
    out.mkdir(parents=True, exist_ok=True)
    save_ico(out / "off.ico", "off")
    save_ico(out / "idle.ico", "idle")
    for state in ("think", "draw", "animate"):
        for n in range(FRAMES):
            save_ico(out / f"{state}-{n:02d}.ico", state, n / FRAMES)


if __name__ == "__main__":
    here = Path(__file__).resolve().parent.parent
    main(Path(sys.argv[1]) if len(sys.argv) > 1 else here / "assets/icons/tray")
