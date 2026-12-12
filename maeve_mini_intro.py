"""Mini Maeve opening and Secret entry sequences."""
import jaeger_brand as _jaeger_brand; _jaeger_brand.install()  # JaegerAI: her name and colors

from collections import OrderedDict
from time import perf_counter
import tkinter as tk

from maeve_art import BORDER, MUTED, WINDOW
from maeve_chat_room import ROOM_ART
from maeve_mini_assets import ASSETS, FRAME_SIZE, MiniAssets, load_pillow
from maeve_mini_companion import (
    motion_sample, presentation_delay, presentation_elapsed, timed_motion_sample, warm_motion_assets,
)


FULL_SIZE = (768, 432)
COMPACT_SIZE = (384, 216)
START_MS = 1150
WALK_MS = 1400
STOP_MS = 3800
IDLE_MS = 4080
WAVE_MS = 4350
FADE_MS = 5950
DURATION_MS = 6400
ANCHOR = (256, 468)
SPRITE_SCALE = .39
STAGE_FLOOR = .83
ENTRY_X = -.25
STOP_X = .67
WALK_CYCLES = 3
LAUNCHED_FROM_HUB = "MAEVE_LAUNCHED_FROM_HUB"
ROOM_DIRECTORY = ROOM_ART.parent / "mini-maeve"
STARTUP_ROOM = ROOM_DIRECTORY / ROOM_ART.name
SECRET_ROOM = ROOM_DIRECTORY / "hub-games.webp"
SECRET_WAVE = (
    ("idle", 230),
    ("secret_wave_lift", 130),
    ("secret_wave_raise", 170),
    ("secret_wave_center", 110),
    ("secret_wave_out", 160),
    ("secret_wave_center", 120),
    ("secret_wave_in", 170),
    ("secret_wave_center", 120),
    ("secret_wave_raise", 130),
    ("secret_wave_lower", 130),
    ("secret_wave_lift", 75),
    ("idle", 55),
)
SECRET_DURATION_MS = sum(duration for _, duration in SECRET_WAVE)
SECRET_TAGS = tuple(dict.fromkeys(tag for tag, _ in SECRET_WAVE))
SPRITE_TAGS = ("start_right", "walk_right", "stop_right", *SECRET_TAGS)


def clip_size(width, height):
    return FULL_SIZE if width >= 820 and height >= 590 else COMPACT_SIZE


def pose_at(elapsed_ms):
    """Return the clip, phase progress, and horizontal boot position."""
    if elapsed_ms < START_MS or elapsed_ms >= DURATION_MS:
        return None, 0, ENTRY_X
    if elapsed_ms < WALK_MS:
        return "start_right", (elapsed_ms - START_MS) / (WALK_MS - START_MS), ENTRY_X
    if elapsed_ms < STOP_MS:
        progress = (elapsed_ms - WALK_MS) / (STOP_MS - WALK_MS)
        distance = ENTRY_X + (STOP_X - ENTRY_X) * progress
        return "walk_right", progress * WALK_CYCLES % 1, distance
    if elapsed_ms < IDLE_MS:
        return "stop_right", (elapsed_ms - STOP_MS) / (IDLE_MS - STOP_MS), STOP_X
    if WAVE_MS <= elapsed_ms < FADE_MS:
        return secret_pose_at(elapsed_ms - WAVE_MS), 0, STOP_X
    return "idle", 0, STOP_X


def startup_opacity(elapsed_ms):
    return min(1, max(0, (DURATION_MS - elapsed_ms) / (DURATION_MS - FADE_MS)))


def secret_pose_at(elapsed_ms):
    """Sample the approved twelve-beat wave by elapsed playback time."""
    beat = secret_beat_at(elapsed_ms)
    return beat[0] if beat is not None else None


def secret_beat_at(elapsed_ms):
    if not 0 <= elapsed_ms < SECRET_DURATION_MS:
        return None
    for index, (tag, duration) in enumerate(SECRET_WAVE):
        if elapsed_ms < duration:
            next_tag = SECRET_WAVE[index + 1][0] if index + 1 < len(SECRET_WAVE) else None
            return tag, elapsed_ms, duration, next_tag
        elapsed_ms -= duration


def frame_at(clip, progress):
    position = progress * sum(duration for _, duration in clip)
    for index, duration in clip:
        if position < duration:
            return index
        position -= duration
    return clip[-1][0]


def load_art(sprite_tags=SPRITE_TAGS, artwork=STARTUP_ROOM, crop_center=(.55, .64), *, title_scrim=True, assets=None):
    Image = load_pillow()
    from PIL import ImageOps

    assets = MiniAssets(ASSETS) if assets is None else assets
    if assets.anchor != ANCHOR or assets.native_size != FRAME_SIZE:
        raise ValueError("The Mini Maeve startup art needs the approved sprite anchor")
    clips = {name: tuple((index, assets.duration(index)) for index in assets.tags[name]) for name in sprite_tags}
    sprites = {index: assets.frames[index] for index in {index for clip in clips.values() for index, _ in clip}}
    with Image.open(artwork) as original:
        room = ImageOps.fit(original.convert("RGB"), FULL_SIZE, Image.Resampling.LANCZOS, centering=crop_center)
    if title_scrim:
        shade = Image.linear_gradient("L").transpose(Image.Transpose.ROTATE_90).resize(FULL_SIZE)
        shade = shade.point(lambda opacity: round(236 - 198 * min(1, opacity / 190)))
        room.paste("#0e0713", (0, 0), shade)
    return room, sprites, clips


class _MiniIntro:
    def __init__(self, root, family, display_family, on_done):
        self.root = root
        self.display_family = display_family
        self.on_done = on_done
        self.assets = MiniAssets(ASSETS)
        self.polished = bool(getattr(self.assets, "samples24", {}) or getattr(self.assets, "transitions24", {}))
        self.room, self.sprites, self.clips = load_art(
            self.tags, self.artwork, self.crop_center, title_scrim=bool(self.title_text), assets=self.assets,
        )
        warm_motion_assets(self.assets)
        self.photos = OrderedDict()
        self.background_photo = None
        self.cropped_photo = None
        self.frame_size = None
        self.frame_key = None
        self.timer = None
        self.finished = False
        self.surface = self.make_surface()
        self.canvas = tk.Canvas(self.surface, bg=WINDOW, highlightthickness=0, cursor="hand2", takefocus=True)
        self.canvas.place(relwidth=1, relheight=1)
        self.border = self.canvas.create_rectangle(0, 0, 0, 0, outline=BORDER)
        self.picture = self.canvas.create_image(0, 0, anchor="nw")
        self.sprite = self.canvas.create_image(0, 0, anchor="nw", state="hidden")
        self.crescent = self.canvas.create_text(0, 0, anchor="nw", text="☾" if self.title_text else "", fill="#edb891")
        self.title = self.canvas.create_text(0, 0, anchor="nw", text=self.title_text, fill="#fef1f7")
        self.hint = self.canvas.create_text(0, 0, text="Click, Enter, or Esc to skip", fill=MUTED, font=(family, 10))
        for sequence in ("<Button-1>", "<Escape>", "<Return>"):
            self.canvas.bind(sequence, self.dismiss)
        self.canvas.bind("<Configure>", self.layout)
        self.canvas.focus_set()
        self.started = perf_counter()
        # Schedule playback after the caller stores the intro for the completion callback.
        self.timer = root.after_idle(self.tick)

    def make_surface(self):
        return self.root

    def release_surface(self):
        self.canvas.destroy()

    def start(self, reduced_motion):
        """Respect an appearance update while the intro is already running."""
        if reduced_motion:
            self.dismiss()

    def photo(self, index, size):
        from PIL import Image, ImageTk

        key = index, size
        if key not in self.photos:
            image = self.room if index is None else self.sprite_source(index)
            if image.size != size:
                image = image.resize(size, Image.Resampling.LANCZOS)
            self.photos[key] = ImageTk.PhotoImage(image, master=self.canvas)
            if len(self.photos) > 32:
                self.photos.popitem(last=False)
        self.photos.move_to_end(key)
        return self.photos[key]

    def sprite_source(self, index):
        return self.sprites[index] if index in self.sprites else self.assets.frames[index]

    def clipped_sprite(self, index, tile, cut):
        from PIL import Image, ImageTk

        with self.sprite_source(index).resize((tile, tile), Image.Resampling.LANCZOS) as scaled:
            with scaled.crop((cut, 0, tile, tile)) as visible:
                self.cropped_photo = ImageTk.PhotoImage(visible, master=self.canvas)
        return self.cropped_photo

    def layout(self, _event=None):
        if not self.finished:
            elapsed = perf_counter() - self.started
            self.draw((presentation_elapsed(elapsed) if self.polished else elapsed) * 1000)

    def draw(self, elapsed_ms):
        view_width, view_height = self.root.winfo_width(), self.root.winfo_height()
        width, height = clip_size(view_width, view_height)
        size = width, height
        x = round((view_width - width) / 2)
        y = round((view_height - height) / 2) - 12
        if self.frame_size != size:
            self.frame_size = size
            self.background_photo = self.photo(None, size)
            self.canvas.itemconfigure(self.picture, image=self.background_photo)
            self.canvas.itemconfigure(self.crescent, font=("Segoe UI Symbol", -round(width * .042)))
            self.canvas.itemconfigure(self.title, font=(self.display_family, -round(width * .073)))
        self.canvas.coords(self.border, x - 1, y - 1, x + width + 1, y + height + 1)
        self.canvas.coords(self.picture, x, y)
        self.canvas.coords(self.crescent, x + round(width * .06), y + round(height * .19))
        self.canvas.coords(self.title, x + round(width * .06), y + round(height * .34))
        self.canvas.coords(self.hint, x + width // 2, y + height + 23)
        index, boot_x = self.sample(elapsed_ms)
        tile = round(width * self.sprite_scale)
        left = x + round(width * boot_x) - round(tile * ANCHOR[0] / FRAME_SIZE)
        cut = max(0, x - left)
        if index is None or cut >= tile:
            self.canvas.itemconfigure(self.sprite, state="hidden")
            self.frame_key = None
            self.cropped_photo = None
            return

        key = (index, tile, cut) if cut else (index, tile)
        if key != self.frame_key:
            picture = self.clipped_sprite(index, tile, cut) if cut else self.photo(index, (tile, tile))
            self.canvas.itemconfigure(self.sprite, state="normal", image=picture)
            self.frame_key = key
            if not cut:
                self.cropped_photo = None
        top = y + round(height * self.stage_floor) - round(tile * ANCHOR[1] / FRAME_SIZE)
        self.canvas.coords(self.sprite, left + cut, top)

    def tick(self):
        self.timer = None
        elapsed = (perf_counter() - self.started) * 1000
        if elapsed >= self.duration_ms:
            self.dismiss()
            return
        self.draw(presentation_elapsed(elapsed / 1000) * 1000 if self.polished else elapsed)
        if not self.finished:
            elapsed = (perf_counter() - self.started) * 1000
            remaining = self.duration_ms - elapsed
            delay = (presentation_delay(elapsed / 1000, remaining / 1000) if self.polished
                     else max(1, min(16, round(remaining))))
            self.timer = self.root.after(delay, self.tick)

    def wave_cel(self, elapsed_ms):
        beat = secret_beat_at(elapsed_ms)
        if beat is None:
            return None
        tag, elapsed, duration, next_tag = beat
        index = timed_motion_sample(self.assets, tag, elapsed / 1000, duration / 1000, next_tag=next_tag)
        return frame_at(self.clips[tag], elapsed / duration) if index is None else index

    def dismiss(self, _event=None):
        if self.finished:
            return "break"
        self.finished = True
        if self.timer is not None:
            self.root.after_cancel(self.timer)
            self.timer = None
        self.release_surface()
        self.photos.clear()
        self.cropped_photo = None
        self.sprites.clear()
        self.room.close()
        self.on_done()
        return "break"


class MiniStartupIntro(_MiniIntro):
    """Play once and fade the owned overlay away from the real application."""

    artwork = STARTUP_ROOM
    crop_center = (.55, .64)
    tags = SPRITE_TAGS
    title_text = "Maeve"
    sprite_scale = SPRITE_SCALE
    stage_floor = STAGE_FLOOR
    duration_ms = DURATION_MS

    def __init__(self, root, family, display_family, on_done):
        self.opacity = 1.0
        super().__init__(root, family, display_family, on_done)
        self.owner_bindings = [
            (name, root.bind(name, action, add=True)) for name, action in (
                ("<Configure>", self.place_surface), ("<Unmap>", self.owner_hidden),
                ("<Escape>", self.dismiss), ("<Return>", self.dismiss),
            )
        ]
        self.place_surface()
        self.surface.deiconify()
        self.surface.lift(root)
        self.canvas.focus_set()

    def make_surface(self):
        surface = tk.Toplevel(self.root)
        surface.withdraw()
        surface.overrideredirect(True)
        surface.transient(self.root)
        return surface

    def place_surface(self, event=None):
        if event is not None and event.widget is not self.root:
            return
        width, height = self.root.winfo_width(), self.root.winfo_height()
        x, y = self.root.winfo_rootx(), self.root.winfo_rooty()
        self.surface.geometry(f"{width}x{height}+{x}+{y}")

    def owner_hidden(self, event):
        if event.widget is self.root:
            self.dismiss()

    def release_surface(self):
        for name, binding in self.owner_bindings:
            self.root.unbind(name, binding)
        self.surface.destroy()

    def draw(self, elapsed_ms):
        super().draw(elapsed_ms)
        opacity = startup_opacity(elapsed_ms)
        if opacity != self.opacity:
            try:
                self.surface.attributes("-alpha", opacity)
            except tk.TclError:
                self.dismiss()
            self.opacity = opacity

    def sample(self, elapsed_ms):
        tag, progress, x = pose_at(elapsed_ms)
        if tag is None:
            return None, x
        if WAVE_MS <= elapsed_ms < FADE_MS:
            return self.wave_cel(elapsed_ms - WAVE_MS), x
        if tag == "idle":
            start = IDLE_MS if elapsed_ms < WAVE_MS else FADE_MS
            index, _ = motion_sample(self.assets, tag, (elapsed_ms - start) / 1000, loop=True)
        else:
            if tag == "start_right":
                start, end, next_tag = START_MS, WALK_MS, "walk_right"
            elif tag == "walk_right":
                start, end, next_tag = WALK_MS, STOP_MS, "stop_right"
            else:
                start, end, next_tag = STOP_MS, IDLE_MS, "idle"
            index = timed_motion_sample(self.assets, tag, (elapsed_ms - start) / 1000, (end - start) / 1000,
                                        next_tag=next_tag, progress=progress)
        return (frame_at(self.clips[tag], progress) if index is None else index), x


class MiniSecretIntro(_MiniIntro):
    """Greet the owner when Private Maeve finishes opening."""

    artwork = SECRET_ROOM
    crop_center = (.5, .61)
    tags = SECRET_TAGS
    title_text = ""
    sprite_scale = 1 / 3
    stage_floor = .87
    duration_ms = SECRET_DURATION_MS

    def sample(self, elapsed_ms):
        return self.wave_cel(elapsed_ms), .72
