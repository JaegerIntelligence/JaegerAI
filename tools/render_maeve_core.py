"""Maeve's animated core: a glowing orb in a geodesic lattice inside a diamond frame.
Original design rendered procedurally; every element is periodic so the loop is seamless."""
import math, sys
from pathlib import Path
import numpy as np
from PIL import Image, ImageDraw, ImageFilter

S = int(sys.argv[2]) if len(sys.argv) > 2 else 420      # output size
N = int(sys.argv[3]) if len(sys.argv) > 3 else 72       # frames per loop
OUT = Path(sys.argv[1] if len(sys.argv) > 1 else "frames")
OUT.mkdir(parents=True, exist_ok=True)
SS = 2                                                   # supersample
W = S * SS
C = W / 2

# Maeve's neon palette
BG = (21, 10, 23)
PLUM = (42, 18, 48)
FRAME = (163, 56, 156)
PINK = (255, 60, 190)
HOT = (255, 111, 216)
ROSE = (255, 156, 230)
LILAC = (190, 120, 255)
WHITE = (255, 240, 250)

rng = np.random.default_rng(7)


def icosphere(freq=3):
    t = (1 + 5 ** 0.5) / 2
    v = np.array([(-1, t, 0), (1, t, 0), (-1, -t, 0), (1, -t, 0), (0, -1, t), (0, 1, t),
                  (0, -1, -t), (0, 1, -t), (t, 0, -1), (t, 0, 1), (-t, 0, -1), (-t, 0, 1)], float)
    f = [(0, 11, 5), (0, 5, 1), (0, 1, 7), (0, 7, 10), (0, 10, 11), (1, 5, 9), (5, 11, 4), (11, 10, 2),
         (10, 7, 6), (7, 1, 8), (3, 9, 4), (3, 4, 2), (3, 2, 6), (3, 6, 8), (3, 8, 9), (4, 9, 5),
         (2, 4, 11), (6, 2, 10), (8, 6, 7), (9, 8, 1)]
    pts, idx, edges = [], {}, set()

    def key(p):
        p = p / np.linalg.norm(p)
        k = tuple(np.round(p, 5))
        if k not in idx:
            idx[k] = len(pts); pts.append(p)
        return idx[k]
    for a, b, c in f:
        A, B, Cc = v[a], v[b], v[c]
        grid = {}
        for i in range(freq + 1):
            for j in range(freq + 1 - i):
                k = freq - i - j
                grid[i, j] = key((A * k + B * i + Cc * j) / freq)
        for i in range(freq + 1):
            for j in range(freq + 1 - i):
                for di, dj in ((1, 0), (0, 1), (-1, 1)):
                    if (i + di, j + dj) in grid:
                        e = tuple(sorted((grid[i, j], grid[i + di, j + dj])))
                        edges.add(e)
    pts = np.array(pts)
    # align a 5-fold vertex axis (vertex 0 direction) with +y so a 72 degree spin loops perfectly
    a = v[0] / np.linalg.norm(v[0]); y = np.array([0, 1, 0.])
    ax = np.cross(a, y); s = np.linalg.norm(ax); cth = a @ y; ax /= s
    K = np.array([[0, -ax[2], ax[1]], [ax[2], 0, -ax[0]], [-ax[1], ax[0], 0]])
    R = np.eye(3) + s * K + (1 - cth) * K @ K
    return pts @ R.T, sorted(edges)


VERTS, EDGES = icosphere(3)
VERTS2, EDGES2 = icosphere(1)

# sparks: (radius, angle, speed-int, phase, size, color)
SPARKS = [(rng.uniform(0.05, 0.47), rng.uniform(0, 2 * np.pi), int(rng.integers(1, 3)) * rng.choice([-1, 1]),
           rng.uniform(0, 1), rng.uniform(0.6, 1.8), [ROSE, PINK, LILAC, WHITE][rng.integers(0, 4)]) for _ in range(70)]
INNER = [(rng.uniform(0, 1), rng.uniform(0, 1), rng.uniform(0, 1), rng.uniform(0.6, 1.4)) for _ in range(60)]


def rot(t, tilt=0.42):
    a = t * 2 * np.pi / 5
    ry = np.array([[math.cos(a), 0, math.sin(a)], [0, 1, 0], [-math.sin(a), 0, math.cos(a)]])
    rx = np.array([[1, 0, 0], [0, math.cos(tilt), -math.sin(tilt)], [0, math.sin(tilt), math.cos(tilt)]])
    rz = np.array([[math.cos(0.3), -math.sin(0.3), 0], [math.sin(0.3), math.cos(0.3), 0], [0, 0, 1]])
    return rz @ rx @ ry


def radial(r_px, color, power=2.0, alpha=1.0):
    y, x = np.ogrid[:W, :W]
    d = np.sqrt((x - C) ** 2 + (y - C) ** 2) / r_px
    a = np.clip(1 - d, 0, 1) ** power * alpha
    return np.dstack([np.full((W, W), c / 255.0) for c in color]) * a[..., None]


def add(base, layer_img, blur=0, gain=1.0):
    if blur:
        layer_img = layer_img.filter(ImageFilter.GaussianBlur(blur))
    return base + np.asarray(layer_img, float)[..., :3] / 255.0 * gain


def diamond(r):
    return [(C, C - r), (C + r, C), (C, C + r), (C - r, C)]


def frame(t):
    ph = 2 * np.pi * t
    pulse = 0.5 + 0.5 * math.sin(ph)
    img = np.zeros((W, W, 3))
    img += np.array(BG) / 255.0
    img += radial(W * 0.62, PLUM, 1.2, 0.9)

    # --- diamond mechanical frame -------------------------------------------
    fr = Image.new("RGB", (W, W)); d = ImageDraw.Draw(fr)
    for r, col, wdt in ((0.49, (78, 20, 76), 30), (0.445, (120, 30, 110), 10), (0.40, (58, 14, 60), 26)):
        d.polygon(diamond(W * r), outline=col, width=int(wdt * SS / 2))
    # panel seams / ribs on the frame band
    for side in range(4):
        a0 = side * np.pi / 2
        for k in range(1, 7):
            u = k / 7
            p = np.array(diamond(W * 0.485)[side]); q = np.array(diamond(W * 0.485)[(side + 1) % 4])
            p2 = np.array(diamond(W * 0.40)[side]); q2 = np.array(diamond(W * 0.40)[(side + 1) % 4])
            o = p + (q - p) * u; i = p2 + (q2 - p2) * u
            d.line([tuple(o), tuple(i)], fill=(30, 8, 34), width=3 * SS)
    img = add(img, fr, gain=0.85)

    glow = Image.new("RGB", (W, W)); g = ImageDraw.Draw(glow)
    for r in (0.485, 0.40):
        g.polygon(diamond(W * r), outline=FRAME, width=2 * SS)
    # light running along the frame edges (one full lap per loop, two runners)
    for off in (0.0, 0.5):
        u = (t + off) % 1 * 4
        side = int(u); f_ = u - side
        for rr in (0.485, 0.40):
            dm = diamond(W * rr)
            p = np.array(dm[side]); q = np.array(dm[(side + 1) % 4])
            for tail in range(14):
                ft = f_ - tail * 0.018
                if ft < 0: continue
                pt = p + (q - p) * ft
                rad = (5 - tail * 0.3) * SS
                g.ellipse([pt[0] - rad, pt[1] - rad, pt[0] + rad, pt[1] + rad], fill=ROSE if tail < 3 else PINK)
    # corner beacons
    for k, (x, y) in enumerate(diamond(W * 0.445)):
        b = 0.5 + 0.5 * math.sin(ph + k * np.pi / 2)
        rad = (4 + 3 * b) * SS
        g.ellipse([x - rad, y - rad, x + rad, y + rad], fill=tuple(int(c * (0.5 + 0.5 * b)) for c in ROSE))
    img = add(img, glow, blur=6 * SS, gain=1.3)
    img = add(img, glow, gain=0.9)

    # --- orb ----------------------------------------------------------------
    R = W * 0.205 * (1 + 0.015 * math.sin(ph * 2))
    img += radial(R * 2.0, PINK, 2.4, 0.45 + 0.15 * pulse)
    img += radial(R * 1.02, (230, 30, 160), 0.6, 0.5)
    img += radial(R * 0.75, HOT, 1.6, 0.7)
    img += radial(R * 0.5, WHITE, 1.7, 1.3 + 0.3 * pulse)
    img += radial(W * 0.33, (120, 20, 110), 1.0, 0.35)
    rim = Image.new('RGB', (W, W)); ImageDraw.Draw(rim).ellipse([C - R, C - R, C + R, C + R], outline=HOT, width=int(2 * SS))
    img = add(img, rim, blur=5 * SS, gain=0.9)
    img = add(img, rim, gain=0.35)

    # inner motes swirling inside the orb
    mo = Image.new("RGB", (W, W)); m = ImageDraw.Draw(mo)
    for a, b, c, sz in INNER:
        ang = 2 * np.pi * (a + t * (1 if b > 0.5 else -1))
        rr = R * (0.15 + 0.8 * b) * (0.85 + 0.15 * math.sin(2 * np.pi * (c + t)))
        x = C + rr * math.cos(ang); y = C + rr * math.sin(ang) * 0.9
        tw = 0.5 + 0.5 * math.sin(2 * np.pi * (c + 2 * t))
        s = sz * SS * (1 + tw)
        m.ellipse([x - s, y - s, x + s, y + s], fill=tuple(int(v * (0.4 + 0.6 * tw)) for v in WHITE))
    img = add(img, mo, blur=1.5 * SS, gain=1.0)

    # --- geodesic lattices --------------------------------------------------
    la = Image.new("RGB", (W, W)); L = ImageDraw.Draw(la)
    M = rot(t)
    P = VERTS @ M.T
    rad = R * 1.2
    for i, j in EDGES:
        z = (P[i, 2] + P[j, 2]) / 2
        bright = 0.35 + 0.65 * (z + 1) / 2
        col = LILAC if abs(VERTS[i, 1] + VERTS[j, 1]) < 0.25 else PINK
        L.line([(C + P[i, 0] * rad, C - P[i, 1] * rad), (C + P[j, 0] * rad, C - P[j, 1] * rad)],
               fill=tuple(int(c * bright) for c in col), width=max(1, int(1.2 * SS)))
    # nodes
    for k, p in enumerate(P):
        if p[2] > -0.2:
            b = 0.5 + 0.5 * math.sin(ph * 2 + 3 * VERTS[k, 1])
            s = (1.2 + 1.6 * b) * SS
            x, y = C + p[0] * rad, C - p[1] * rad
            L.ellipse([x - s, y - s, x + s, y + s], fill=ROSE)
    # second, coarser counter-rotating cage
    M2 = rot(-t, tilt=-0.6)
    P2 = VERTS2 @ M2.T
    rad2 = R * 1.42
    for i, j in EDGES2:
        z = (P2[i, 2] + P2[j, 2]) / 2
        bright = 0.25 + 0.5 * (z + 1) / 2
        L.line([(C + P2[i, 0] * rad2, C - P2[i, 1] * rad2), (C + P2[j, 0] * rad2, C - P2[j, 1] * rad2)],
               fill=tuple(int(c * bright) for c in LILAC), width=max(1, int(SS)))
    img = add(img, la, blur=4 * SS, gain=1.1)
    img = add(img, la, gain=0.9)

    # --- floating sparks ----------------------------------------------------
    sp = Image.new("RGB", (W, W)); s_ = ImageDraw.Draw(sp)
    for r0, a0, spd, phz, sz, col in SPARKS:
        u = (phz + t) % 1
        ang = a0 + 0.35 * spd * u
        rr = W * (r0 + 0.07 * u)
        x = C + rr * math.cos(ang); y = C + rr * math.sin(ang) - W * 0.03 * u
        fade = math.sin(np.pi * u) ** 2
        s = sz * SS * (0.6 + fade)
        s_.ellipse([x - s, y - s, x + s, y + s], fill=tuple(int(c * fade) for c in col))
    img = add(img, sp, blur=3 * SS, gain=1.4)
    img = add(img, sp, gain=1.0)

    # soft tone map so the highlights bloom to white instead of clipping harshly
    lum = img.max(axis=2, keepdims=True)
    img = img / np.maximum(lum, 1e-6) * (1 - np.exp(-lum * 1.3))
    img = img + np.clip(lum - 1.2, 0, None) * 0.25
    out = Image.fromarray((np.clip(img, 0, 1) * 255).astype(np.uint8))
    return out.resize((S, S), Image.LANCZOS)


for n in range(N):
    frame(n / N).save(OUT / f"core_{n:03d}.png")
print("done", N)
