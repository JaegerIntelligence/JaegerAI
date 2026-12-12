"""Portrait framing and celestial artwork for Maeve's desktop window."""
import jaeger_brand as _jaeger_brand; _jaeger_brand.install()  # JaegerAI: her name and colors

from pathlib import Path
import tkinter as tk


WINDOW = "#160f19"
RAIL = "#1d1320"
SURFACE = "#201623"
INPUT = "#2b1d2c"
BORDER = "#513746"
GOLD = "#c7a477"
TEXT = "#f5e9ed"
MUTED = "#c3acb9"
ACCENT = "#d6a0b5"
PORTRAIT = Path(__file__).resolve().parent / "assets/maeve-portrait.png"
ICON = PORTRAIT.with_name("maeve.ico")


def crescent(canvas, x, y, size, background):
    canvas.create_oval(x, y, x + size, y + size, fill=GOLD, outline="")
    canvas.create_oval(x + 0.30 * size, y - 0.15 * size, x + 1.12 * size, y + 0.70 * size,
                       fill=background, outline="")
    diamond(canvas, x + 0.89 * size, y + 0.32 * size, size * 0.27, ACCENT)


def diamond(canvas, x, y, radius, color):
    shoulder = radius * 0.26
    canvas.create_polygon(x, y - radius, x + shoulder, y - shoulder, x + radius, y,
                          x + shoulder, y + shoulder, x, y + radius, x - shoulder, y + shoulder,
                          x - radius, y, x - shoulder, y - shoulder, fill=color, outline="")


def portrait_frame(parent, *, small=False, background=RAIL):
    scale = 0.5 if small else 1
    canvas = tk.Canvas(parent, width=int(248 * scale), height=int(436 * scale), bg=background, highlightthickness=0)
    try:
        portrait = tk.PhotoImage(master=parent, file=str(PORTRAIT))
        canvas.portrait = portrait.subsample(2) if small else portrait
        canvas.create_image(18, 61, anchor="nw", image=canvas.portrait)
    except tk.TclError:
        canvas.create_rectangle(18, 61, 230, 347, fill=SURFACE, outline="")

    # Two mirrored curves trace the top of the arch and mask the photo corners.
    left = []
    for step in range(25):
        t = step / 24
        x = 18 * (1 - t) ** 2 + 2 * 23 * t * (1 - t) + 124 * t ** 2
        y = 135 * (1 - t) ** 2 + 2 * 88 * t * (1 - t) + 61 * t ** 2
        left.append((x, y))
    arch = left + [(248 - x, y) for x, y in reversed(left[:-1])]
    outline = [coordinate for point in arch for coordinate in point]
    mask_edge = [coordinate for point in reversed(arch) for coordinate in point]
    canvas.create_polygon(17, 59, 231, 59, *mask_edge, fill=background, outline="")
    canvas.create_line(18, 347, *outline, 230, 347, 18, 347, fill=GOLD, width=1)
    canvas.create_line(11, 133, 11, 355, 237, 355, 237, 133, fill=BORDER)
    for x in (43, 205):
        canvas.create_line(x, 40, 105 if x < 124 else 143, 40, fill=BORDER)
        canvas.create_oval(x - 2, 38, x + 2, 42, fill=ACCENT, outline="")
    diamond(canvas, 124, 40, 16, GOLD)
    canvas.create_line(30, 394, 94, 394, 112, 411, 136, 411, 154, 394, 218, 394, fill=BORDER)
    canvas.create_line(56, 405, 97, 405, 117, 425, 131, 425, 151, 405, 192, 405, fill=BORDER)
    canvas.create_polygon(124, 382, 135, 394, 124, 406, 113, 394, outline=GOLD, fill=background)
    diamond(canvas, 124, 394, 6, ACCENT)
    canvas.scale("all", 0, 0, scale, scale)
    return canvas

