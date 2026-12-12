"""Regular Maeve's launch: her core powers up, glides into the start screen's core, and fades away.

Frames come from tools/render_maeve_core_launch.py (assets/maeve-core-launch/launch_*.jpg). The last
launch frame equals loop frame core_000, so the hand-off to the start screen's CoreSprite is seamless.
The overlay is a borderless window over Maeve's own, so the app underneath keeps loading normally.
"""
import jaeger_brand as _jaeger_brand; _jaeger_brand.install()  # JaegerAI: her name and colors

from pathlib import Path
from time import perf_counter
import tkinter as tk

from maeve_art import MUTED, WINDOW


LAUNCH_FRAMES = Path(__file__).resolve().parent / "assets" / "maeve-core-launch"
FPS = 30
GLIDE_MS = 340
FADE_MS = 260
CORE_PAD = 9          # matches WelcomePage.show_core
FEATHER = .22         # how much of the square frame's edge melts into the window colour


def ease(x):
    x = min(1.0, max(0.0, x))
    return x * x * (3 - 2 * x)


def launch_frames():
    return sorted(LAUNCH_FRAMES.glob("launch_*.jpg"))


def feather_mask(size, amount):
    """Soft edge so the frame's square background blends into the window instead of showing a box.
    Pillow only (no numpy), built small and scaled up."""
    from PIL import Image, ImageChops

    vertical = Image.linear_gradient("L").point(lambda v: abs(2 * v - 255))
    square = ImageChops.lighter(vertical, vertical.transpose(Image.Transpose.ROTATE_90))
    # radial_gradient reaches 255 at the corners; rescale so 255 means 1.15x the half-width
    round_ = Image.radial_gradient("L").point(lambda v: min(255, round(v * 181 / 128 / 1.15)))
    distance = Image.blend(square, round_, .4)

    def level(v):
        m = min(1.0, max(0.0, (1 - v / 255) / FEATHER))
        m = m * m * (3 - 2 * m)
        return round(255 * (1 - (1 - m) * amount))
    return distance.point(level).resize((size, size), Image.Resampling.BILINEAR)


class CoreLaunchIntro:
    """Owned overlay that plays once. Click, Enter or Esc skips."""

    def __init__(self, root, family, pages, on_done):
        from PIL import Image

        self.root = root
        self.pages = pages
        self.on_done = on_done
        self.paths = launch_frames()
        if not self.paths:
            raise OSError("No launch frames")
        self.background = Image.new("RGB", (1, 1), WINDOW)
        self.decoded = {}
        self.masks = {}
        self.photo = None
        self.timer = None
        self.finished = False
        self.opacity = 1.0
        self.glide = None       # (start x, y, size, end x, y, size) once the launch frames are done
        self.loop_start = 0
        self.surface = tk.Toplevel(root)
        self.surface.withdraw()
        self.surface.overrideredirect(True)
        self.surface.transient(root)
        self.surface.configure(bg=WINDOW)
        self.canvas = tk.Canvas(self.surface, bg=WINDOW, highlightthickness=0, cursor="hand2", takefocus=True)
        self.canvas.place(relwidth=1, relheight=1)
        self.item = self.canvas.create_image(0, 0)
        self.hint = self.canvas.create_text(0, 0, text="Click, Enter, or Esc to skip", fill=MUTED, font=(family, 10))
        for sequence in ("<Button-1>", "<Escape>", "<Return>"):
            self.canvas.bind(sequence, self.dismiss)
        self.owner_bindings = [
            (name, root.bind(name, action, add=True)) for name, action in (
                ("<Configure>", self.place_surface), ("<Unmap>", self.owner_hidden),
            )
        ]
        self.place_surface()
        self.surface.deiconify()
        self.surface.lift(root)
        self.canvas.focus_set()
        self.started = perf_counter()
        self.timer = root.after_idle(self.tick)

    # --- window ---------------------------------------------------------------------
    def place_surface(self, event=None):
        if event is not None and event.widget is not self.root:
            return
        width, height = self.root.winfo_width(), self.root.winfo_height()
        self.surface.geometry(f"{width}x{height}+{self.root.winfo_rootx()}+{self.root.winfo_rooty()}")

    def owner_hidden(self, event):
        if event.widget is self.root:
            self.dismiss()

    def start(self, reduced_motion):
        if reduced_motion:
            self.dismiss()

    # --- frames ---------------------------------------------------------------------
    def source(self, index):
        from PIL import Image

        picture = self.decoded.get(index)
        if picture is None:
            with Image.open(self.paths[index]) as frame:
                picture = frame.convert("RGB")
            self.decoded[index] = picture
        return picture

    def loop_source(self, index):
        core = getattr(self.pages, "core", None)
        sources = getattr(core, "sources", None)
        if sources:
            return sources[index % len(sources)]
        return self.source(len(self.paths) - 1)

    def render(self, picture, size, feather):
        from PIL import Image, ImageTk

        size = max(16, int(size))
        scaled = picture.resize((size, size), Image.Resampling.BILINEAR)
        key = size, round(feather, 2)
        if feather > 0.01:
            mask = self.masks.get(key)
            if mask is None:
                mask = self.masks[key] = feather_mask(size, feather)
                if len(self.masks) > 24:
                    self.masks.pop(next(iter(self.masks)))
            scaled = Image.composite(scaled, self.background.resize((size, size)), mask)
        self.photo = ImageTk.PhotoImage(scaled, master=self.canvas)
        self.canvas.itemconfigure(self.item, image=self.photo)

    def home_size(self):
        width, height = self.canvas.winfo_width(), self.canvas.winfo_height()
        return width / 2, height / 2 - 12, min(520, max(160, min(width, height) * .62))

    def target(self):
        """Where the start screen's core sits, in overlay coordinates (None if it isn't showing)."""
        picture = getattr(self.pages, "picture", None)
        if getattr(self.pages, "core", None) is None or picture is None:
            return None
        try:
            if not picture.winfo_ismapped() or picture.winfo_width() <= 2 * CORE_PAD + 16:
                return None
            x = picture.winfo_rootx() - self.root.winfo_rootx() + picture.winfo_width() / 2
            y = picture.winfo_rooty() - self.root.winfo_rooty() + picture.winfo_height() / 2
            return x, y, picture.winfo_width() - 2 * CORE_PAD
        except tk.TclError:
            return None

    # --- playback -------------------------------------------------------------------
    def tick(self):
        self.timer = None
        if self.finished:
            return
        try:
            self.draw((perf_counter() - self.started) * 1000)
        except Exception:  # noqa: BLE001 - an optional intro must never get stuck over the app
            self.dismiss()
            return
        if not self.finished:
            self.timer = self.root.after(1000 // FPS, self.tick)

    def draw(self, elapsed_ms):
        launch_ms = len(self.paths) * 1000 / FPS
        x, y, size = self.home_size()
        self.canvas.coords(self.hint, x, self.canvas.winfo_height() - 28)
        if elapsed_ms < launch_ms:
            self.canvas.coords(self.item, x, y)
            self.render(self.source(int(elapsed_ms * FPS / 1000)), size, 1.0)
            return
        loop_index = int((elapsed_ms - launch_ms) * FPS / 1000)
        if self.glide is None:
            self.canvas.itemconfigure(self.hint, state="hidden")
            self.glide = (x, y, size, *(self.target() or (x, y, size)))
        x0, y0, s0, x1, y1, s1 = self.glide
        u = ease((elapsed_ms - launch_ms) / GLIDE_MS)
        self.canvas.coords(self.item, x0 + (x1 - x0) * u, y0 + (y1 - y0) * u)
        self.render(self.loop_source(loop_index), s0 + (s1 - s0) * u, 1 - u)
        fade = (elapsed_ms - launch_ms - GLIDE_MS) / FADE_MS
        if fade <= 0:
            return
        if self.opacity == 1.0:
            # The start screen's core picks up exactly where this one is, so nothing jumps when it shows.
            core = getattr(self.pages, "core", None)
            if core is not None and getattr(core, "sources", None):
                core.index = loop_index % len(core.sources)
        if fade >= 1:
            self.dismiss()
            return
        self.opacity = 1 - ease(fade)
        try:
            self.surface.attributes("-alpha", self.opacity)
        except tk.TclError:
            self.dismiss()

    def dismiss(self, _event=None):
        if self.finished:
            return "break"
        self.finished = True
        if self.timer is not None:
            try:
                self.root.after_cancel(self.timer)
            except tk.TclError:
                pass
            self.timer = None
        for name, binding in self.owner_bindings:
            try:
                self.root.unbind(name, binding)
            except tk.TclError:
                pass
        try:
            self.surface.destroy()
        except tk.TclError:
            pass
        self.decoded.clear()
        self.masks.clear()
        self.photo = None
        self.on_done()
        return "break"
