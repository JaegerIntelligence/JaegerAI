"""Maeve's launch: her core powering up, ending exactly on the first frame of the core loop.

Usage: render_maeve_core_launch.py OUT_DIR [size=520] [frames=48] [loop_frames=96]
The last launch frame hands off to loop frame core_000 (same palette and geometry as
render_maeve_core.py, which this mirrors)."""
import math, sys
from pathlib import Path
import numpy as np
from PIL import Image, ImageDraw, ImageFilter

S = int(sys.argv[2]) if len(sys.argv) > 2 else 520      # output size
N = int(sys.argv[3]) if len(sys.argv) > 3 else 48       # launch frames
LOOP = int(sys.argv[4]) if len(sys.argv) > 4 else 96    # frames in the core loop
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



def smooth(a, b, x):
    x = min(1.0, max(0.0, (x - a) / (b - a)))
    return x * x * (3 - 2 * x)


_Y, _X = np.mgrid[:W, :W]
SWEEP = np.abs(np.arctan2(_X - C, -(_Y - C))) / np.pi   # 0 at the top corner, 1 at the bottom


def traced(rings, frac):
    """Diamond outlines (drawn exactly like the loop's) revealed from the top corner down both sides."""
    layer = Image.new("RGB", (W, W))
    if frac <= 0:
        return layer
    d = ImageDraw.Draw(layer)
    for r, col, wdt in rings:
        d.polygon(diamond(W * r), outline=col, width=wdt)
    if frac >= 1:
        return layer
    mask = Image.fromarray(((SWEEP <= frac) * 255).astype(np.uint8))
    return Image.composite(layer, Image.new("RGB", (W, W)), mask)


def frame(n):
    p = n / (N - 1)
    t = ((n - N + 1) / LOOP) % 1.0          # loop phase: the last frame equals loop frame 0
    ph = 2 * np.pi * t
    pulse = 0.5 + 0.5 * math.sin(ph)

    draw_on = smooth(0.00, 0.34, p)          # diamond frame traces itself in
    gather = smooth(0.18, 0.60, p)           # sparks pull inward, lattice assembles
    ignite = smooth(0.58, 0.66, p)           # the core catches
    settle = smooth(0.66, 1.00, p)           # bloom eases back to the resting loop
    flash = ignite * (1 - settle) ** 1.6
    spin = (1 - smooth(0.2, 0.9, p)) ** 2 * 0.9   # lattice spins up, then slows to loop speed
    ring_u = smooth(0.60, 0.92, p)

    img = np.zeros((W, W, 3))
    img += np.array(BG) / 255.0
    img += radial(W * 0.62, PLUM, 1.2, 0.9 * (0.25 + 0.75 * max(draw_on, ignite)))

    # --- diamond frame ---------------------------------------------------------
    band = 0.15 + 0.85 * smooth(0.25, 0.62, p)
    fr = traced([(r, col, int(wdt * SS / 2)) for r, col, wdt in
                 ((0.49, (78, 20, 76), 30), (0.445, (120, 30, 110), 10), (0.40, (58, 14, 60), 26))], draw_on)
    d = ImageDraw.Draw(fr)
    for side in range(4):
        for k in range(1, 7):
            u = k / 7
            p1 = np.array(diamond(W * 0.485)[side]); q1 = np.array(diamond(W * 0.485)[(side + 1) % 4])
            p2 = np.array(diamond(W * 0.40)[side]); q2 = np.array(diamond(W * 0.40)[(side + 1) % 4])
            d.line([tuple(p1 + (q1 - p1) * u), tuple(p2 + (q2 - p2) * u)], fill=(30, 8, 34), width=3 * SS)
    img = add(img, fr, gain=0.85 * band)

    glow = traced([(r, FRAME, 2 * SS) for r in (0.485, 0.40)], draw_on); g = ImageDraw.Draw(glow)
    # the bright tips of the outline while it draws on
    if 0 < draw_on < 1:
        th = draw_on * np.pi
        for sgn in (1, -1):
            for r in (0.485, 0.40):
                k = W * r / (abs(math.sin(th)) + abs(math.cos(th)))
                tip = (C + sgn * k * math.sin(th), C - k * math.cos(th))
                rad = (7 if r > 0.45 else 5) * SS
                g.ellipse([tip[0] - rad, tip[1] - rad, tip[0] + rad, tip[1] + rad], fill=WHITE)
    # runners along the edges join in once the core is lit
    run = smooth(0.62, 0.9, p)
    for off in (0.0, 0.5):
        u = (t + off) % 1 * 4
        side = int(u); f_ = u - side
        for rr in (0.485, 0.40):
            dm = diamond(W * rr)
            a, b = np.array(dm[side]), np.array(dm[(side + 1) % 4])
            for tail in range(14):
                ft = f_ - tail * 0.018
                if ft < 0: continue
                pt = a + (b - a) * ft
                rad = (5 - tail * 0.3) * SS
                col = ROSE if tail < 3 else PINK
                g.ellipse([pt[0] - rad, pt[1] - rad, pt[0] + rad, pt[1] + rad], fill=tuple(int(c * run) for c in col))
    # corner beacons light one by one as the outline reaches them (top, then sides, then bottom)
    for k, (x, y) in enumerate(diamond(W * 0.445)):
        reach = {0: 0.0, 1: 0.5, 3: 0.5, 2: 1.0}[k]
        on = smooth(reach * 0.34, reach * 0.34 + 0.06, p) if reach else smooth(0, 0.05, p)
        b = 0.5 + 0.5 * math.sin(ph + k * np.pi / 2)
        rad = (4 + 3 * b) * SS * (1 + 0.6 * flash)
        g.ellipse([x - rad, y - rad, x + rad, y + rad], fill=tuple(int(c * (0.5 + 0.5 * b) * on) for c in ROSE))
    img = add(img, glow, blur=6 * SS, gain=1.3 * (1 + 0.8 * flash))
    img = add(img, glow, gain=0.9)

    # --- orb -------------------------------------------------------------------
    seed = smooth(0.02, 0.2, p)               # a single spark at the center
    orb = 0.12 * seed + 0.45 * gather + 0.43 * ignite
    R = W * 0.205 * (1 + 0.015 * math.sin(ph * 2)) * (0.35 + 0.65 * smooth(0.15, 0.66, p)) * (1 + 0.12 * flash)
    flicker = 1.0 if ignite else 0.75 + 0.25 * math.sin(n * 2.3) * math.sin(n * 0.7)
    img += radial(R * 2.0, PINK, 2.4, (0.45 + 0.15 * pulse) * orb * (1 + 1.2 * flash))
    img += radial(R * 1.02, (230, 30, 160), 0.6, 0.5 * orb)
    img += radial(R * 0.75, HOT, 1.6, 0.7 * max(orb, 0.3 * seed))
    img += radial(R * 0.5, WHITE, 1.7, (1.3 + 0.3 * pulse) * max(orb, 0.5 * seed) * flicker)
    img += radial(W * 0.33, (120, 20, 110), 1.0, 0.35 * orb)
    if flash > 0.01:
        img += radial(W * 0.5, WHITE, 1.8, 1.1 * flash)
        img += radial(W * 0.5, PINK, 1.0, 0.5 * flash)
    rim = Image.new('RGB', (W, W)); ImageDraw.Draw(rim).ellipse([C - R, C - R, C + R, C + R], outline=HOT, width=int(2 * SS))
    img = add(img, rim, blur=5 * SS, gain=0.9 * orb)
    img = add(img, rim, gain=0.35 * orb)

    # shockwave ring when the core catches
    if 0 < ring_u < 1:
        rr = R * 1.1 + (W * 0.56 - R * 1.1) * ring_u
        fade = (1 - ring_u) ** 1.5
        ring = Image.new('RGB', (W, W)); rd = ImageDraw.Draw(ring)
        rd.ellipse([C - rr, C - rr, C + rr, C + rr], outline=ROSE, width=int((3 + 5 * (1 - ring_u)) * SS))
        img = add(img, ring, blur=7 * SS, gain=1.6 * fade)
        img = add(img, ring, gain=0.8 * fade)

    # inner motes
    mo = Image.new("RGB", (W, W)); m = ImageDraw.Draw(mo)
    for a, b, c, sz in INNER:
        ang = 2 * np.pi * (a + t * (1 if b > 0.5 else -1))
        rr = R * (0.15 + 0.8 * b) * (0.85 + 0.15 * math.sin(2 * np.pi * (c + t)))
        x = C + rr * math.cos(ang); y = C + rr * math.sin(ang) * 0.9
        tw = 0.5 + 0.5 * math.sin(2 * np.pi * (c + 2 * t))
        s = sz * SS * (1 + tw)
        m.ellipse([x - s, y - s, x + s, y + s], fill=tuple(int(v * (0.4 + 0.6 * tw)) for v in WHITE))
    img = add(img, mo, blur=1.5 * SS, gain=smooth(0.45, 0.7, p))

    # --- geodesic lattices: assemble outward and spin up -----------------------------
    cage = gather
    la = Image.new("RGB", (W, W)); L = ImageDraw.Draw(la)
    M = rot(t + spin)
    P = VERTS @ M.T
    rad = R * 1.2 * (0.55 + 0.45 * cage)
    for e, (i, j) in enumerate(EDGES):
        appear = smooth(((e * 37) % 100) / 100 * 0.7, ((e * 37) % 100) / 100 * 0.7 + 0.3, cage)
        if appear <= 0: continue
        z = (P[i, 2] + P[j, 2]) / 2
        bright = (0.35 + 0.65 * (z + 1) / 2) * appear * (1 + 0.6 * flash)
        col = LILAC if abs(VERTS[i, 1] + VERTS[j, 1]) < 0.25 else PINK
        L.line([(C + P[i, 0] * rad, C - P[i, 1] * rad), (C + P[j, 0] * rad, C - P[j, 1] * rad)],
               fill=tuple(min(255, int(c * bright)) for c in col), width=max(1, int(1.2 * SS)))
    for k, pp in enumerate(P):
        if pp[2] > -0.2:
            b = 0.5 + 0.5 * math.sin(ph * 2 + 3 * VERTS[k, 1])
            s = (1.2 + 1.6 * b) * SS
            x, y = C + pp[0] * rad, C - pp[1] * rad
            L.ellipse([x - s, y - s, x + s, y + s], fill=tuple(int(c * cage) for c in ROSE))
    M2 = rot(-t - spin * 0.7, tilt=-0.6)
    P2 = VERTS2 @ M2.T
    rad2 = R * 1.42 * (0.7 + 0.3 * smooth(0.4, 0.7, p))
    outer = smooth(0.4, 0.7, p)
    for i, j in EDGES2:
        z = (P2[i, 2] + P2[j, 2]) / 2
        bright = (0.25 + 0.5 * (z + 1) / 2) * outer
        L.line([(C + P2[i, 0] * rad2, C - P2[i, 1] * rad2), (C + P2[j, 0] * rad2, C - P2[j, 1] * rad2)],
               fill=tuple(int(c * bright) for c in LILAC), width=max(1, int(SS)))
    img = add(img, la, blur=4 * SS, gain=1.1)
    img = add(img, la, gain=0.9)

    # --- sparks: streak in from the frame, then drift like the loop -------------------
    sp = Image.new("RGB", (W, W)); s_ = ImageDraw.Draw(sp)
    for r0, a0, spd, phz, sz, col in SPARKS:
        u = (phz + t) % 1
        ang = a0 + 0.35 * spd * u
        rr = W * (r0 + 0.07 * u)
        fade = math.sin(np.pi * u) ** 2
        if p < 0.62:   # inbound: from the frame band toward the core
            inbound = smooth(0.1, 0.62, p)
            k = smooth(phz * 0.4, phz * 0.4 + 0.6, inbound)
            rr = W * (0.47 - (0.47 - 0.06) * k)
            ang = a0 + 1.2 * spd * k
            fade = math.sin(np.pi * k) * smooth(0.08, 0.25, p)
        else:
            fade *= smooth(0.62, 0.85, p)
        x = C + rr * math.cos(ang); y = C + rr * math.sin(ang) - (W * 0.03 * u if p >= 0.62 else 0)
        s = sz * SS * (0.6 + fade)
        s_.ellipse([x - s, y - s, x + s, y + s], fill=tuple(int(c * fade) for c in col))
    img = add(img, sp, blur=3 * SS, gain=1.4)
    img = add(img, sp, gain=1.0)

    lum = img.max(axis=2, keepdims=True)
    img = img / np.maximum(lum, 1e-6) * (1 - np.exp(-lum * 1.3))
    img = img + np.clip(lum - 1.2, 0, None) * 0.25
    out = Image.fromarray((np.clip(img, 0, 1) * 255).astype(np.uint8))
    return out.resize((S, S), Image.LANCZOS)


if __name__ == "__main__":
    for n in range(N):
        frame(n).save(OUT / f"launch_{n:03d}.jpg", quality=90)
    print("done", N)
