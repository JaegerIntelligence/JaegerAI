"""The start of a new chat: Maeve's portrait, a greeting and a few things to ask her."""
import jaeger_brand as _jaeger_brand; _jaeger_brand.install()  # JaegerAI: her name and colors

import tkinter as tk

from pathlib import Path

from maeve_appearance import portrait_for
from maeve_pictures import fitted
from maeve_soft import SoftButton, frame_points, glow_line


# (label, text, send now). Text that ends in a space is left in the box for the user to finish.
SUGGESTIONS = (
    ("Look at my screen", "Take a look at my screen and tell me what you see.", False),
    ("Send me a photo", "Send me a photo of you ", False),
    ("Fix some code", "Help me fix a bug in ", False),
    ("Read the Bible", "Read me Psalm 23 in the ESV.", False),
    ("Search The Archives", "Search The Archives for ", False),
    ("Look something up", "Look up ", False),
    ("Organize a folder", "/organize", True),
    ("Check for driver updates", "/drivers updates", True),
)
# Regular Maeve's start screen shows her animated core instead of a photo (Private Maeve keeps her portrait).
CORE_FRAMES = Path(__file__).resolve().parent / "assets" / "maeve-core"
CORE_PROFILES = {"professional"}
CORE_DELAY_MS = 33
GREETINGS = {
    "personal": ("Hey, love.", "Tell me what’s on your mind. I’m here."),
    "professional": ("Maeve", "Ask me anything, or tell me what to do."),
}


class WelcomePage:
    def __init__(self, parent, *, family, display_family, prefill, send, profile, colors):
        self.prefill = prefill
        self.send = send
        self.colors = colors
        self.frame = tk.Frame(parent, bg=colors["surface"])
        self.lookup_feedback = tk.StringVar(master=self.frame)
        self.buttons = []
        column = tk.Frame(self.frame, bg=colors["surface"])
        column.place(relx=0.5, rely=0.46, anchor="center")
        self.column = column
        self.portrait = None
        self.portrait_path = portrait_for(profile)
        self.portrait_height = 0
        self.core = CoreSprite(self.frame) if profile in CORE_PROFILES else None
        if self.core is not None and not self.core.sources:
            self.core = None
        self.picture = tk.Canvas(column, bg=colors["surface"], highlightthickness=0, borderwidth=0,
                                 width=1, height=1)
        self.picture.pack(pady=(0, 12))
        self.frame.bind("<Configure>", self.resize, add=True)
        title, detail = GREETINGS.get(profile, GREETINGS["professional"])
        tk.Label(column, text=title, bg=colors["surface"], fg=colors["accent"],
                 font=(display_family, 30)).pack()
        tk.Label(column, text=detail, bg=colors["surface"], fg=colors["muted"],
                 font=(family, 12)).pack(pady=(2, 20))
        grid = tk.Frame(column, bg=colors["surface"])
        grid.pack()
        for index, (label, text, now) in enumerate(SUGGESTIONS):
            chip = SoftButton(grid, text=label, command=lambda t=text, n=now: self.choose(t, n),
                              bg=colors["card"], fg=colors["ink"], accent=colors["accent"],
                              disabled_fg=colors["muted"], font=(family, 10), padx=18, pady=9, radius=14, width=22)
            chip.grid(row=index // 2, column=index % 2, padx=6, pady=6, sticky="ew")
            self.buttons.append(chip)
        tk.Label(column, text="Drop files anywhere to ask about them.", bg=colors["surface"], fg=colors["muted"],
                 font=(family, 9)).pack(pady=(16, 0))

    def resize(self, event):
        # The portrait grows with the space so a new chat isn't mostly empty.
        height = int(max(130, min(event.height * 0.44, event.height - 360, 520)))
        if abs(height - self.portrait_height) < 10:
            return
        self.portrait_height = height
        if self.core is not None:
            self.show_core(height)
            return
        self.portrait = fitted(self.portrait_path, height * 0.8, height, self.frame)
        canvas, c = self.picture, self.colors
        canvas.delete("all")
        if self.portrait is None:
            canvas.configure(width=1, height=1)
            return
        pad = 9
        width, tall = self.portrait.width() + 2 * pad, self.portrait.height() + 2 * pad
        canvas.configure(width=width, height=tall)
        points = frame_points(3, 3, width - 3, tall - 3, 10)
        canvas.create_polygon(points, fill=c["card"], outline="")
        canvas.create_image(width / 2, tall / 2, image=self.portrait)
        glow_line(canvas, points, c["accent"], c["surface"], width=1, closed=True, strength=0.9)

    def show_core(self, height):
        canvas, c = self.picture, self.colors
        canvas.delete("all")
        side = int(height * 0.92)
        pad = 9
        width = tall = side + 2 * pad
        canvas.configure(width=width, height=tall)
        points = frame_points(3, 3, width - 3, tall - 3, 10)
        canvas.create_polygon(points, fill=c["card"], outline="")
        item = canvas.create_image(width / 2, tall / 2)
        glow_line(canvas, points, c["accent"], c["surface"], width=1, closed=True, strength=0.9)
        self.core.attach(canvas, item, side)

    def choose(self, text, now):
        if now:
            self.send(text)
        else:
            self.prefill(text)

    def show(self, _page=None):
        pass

    def set_busy(self, busy):
        for button in self.buttons:
            button.configure(state="disabled" if busy else "normal")


class CoreSprite:
    """Loops the pre-rendered core frames on a canvas item, only while the start screen is visible."""

    def __init__(self, master):
        self.master = master
        self.sources = []
        try:
            from PIL import Image
            for path in sorted(CORE_FRAMES.glob("core_*.jpg")):
                with Image.open(path) as frame:
                    self.sources.append(frame.convert("RGB"))
        except (ImportError, OSError):
            self.sources = []
        self.cache = {}
        self.size = 0
        self.index = 0
        self.canvas = None
        self.item = None
        self.job = None

    def attach(self, canvas, item, size):
        self.canvas, self.item = canvas, item
        if size != self.size:
            self.size, self.cache = size, {}
        if self.job is None:
            self.tick()

    def frame(self, index):
        picture = self.cache.get(index)
        if picture is None:
            from PIL import Image, ImageTk
            source = self.sources[index]
            picture = ImageTk.PhotoImage(source.resize((self.size, self.size), Image.Resampling.BILINEAR),
                                         master=self.master)
            self.cache[index] = picture
        return picture

    def tick(self):
        self.job = None
        try:
            if not self.canvas.winfo_exists():
                return
            if self.canvas.winfo_ismapped():
                self.canvas.itemconfigure(self.item, image=self.frame(self.index))
                self.index = (self.index + 1) % len(self.sources)
                delay = CORE_DELAY_MS
            else:
                delay = 400  # hidden behind a chat: check back now and then instead of drawing
        except tk.TclError:
            return
        self.job = self.master.after(delay, self.tick)
