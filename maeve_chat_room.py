"""Responsive static artwork for Maeve's illustrated workspaces."""
import jaeger_brand as _jaeger_brand; _jaeger_brand.install()  # JaegerAI: her name and colors

from pathlib import Path
import tkinter as tk

from maeve_experiments import Experiment, enabled
from maeve_hub_photo_reference import decode_reference


ROOM_ART = Path(__file__).resolve().parent / "assets/living-room/maeves-room.webp"
MINI_ROOM_ART = ROOM_ART.with_name("mini-maeve-room.webp")
MINI_ROOM_SIZE = (578, 946)
MINI_ROOM_ZOOM = 1.4
MINI_ROOM_MIN_CROP_WIDTH = 385
MINI_ROOM_BENCH_BOOT = (508, 812)
MINI_ROOM_ACTOR_SIZE = 256
# Sprite pivots that put the planted boot on the floor or the bench cushion.
MINI_ROOM_CLIMB_PIVOTS = ((414, 836), (453, 811), (453, 811), (479, 762))
ROOM_CROP_CENTER = (0.55, 0.47)
ROOM_PALETTE = {
    "surface": "#1d1728", "input": "#291e36", "border": "#62476f",
    "ink": "#fbf1fa", "muted": "#d0bed9", "accent": "#edb4e3",
}


def artwork_candidates(artwork, themed_artwork=None):
    if artwork == ROOM_ART or artwork.parent != ROOM_ART.parent or not enabled(Experiment.MINI_MAEVE):
        return (artwork,)
    name = ROOM_ART.name if artwork == MINI_ROOM_ART else artwork.name
    themed = ROOM_ART.parent / "mini-maeve" / name
    return (themed_artwork, themed, artwork) if themed_artwork is not None else (themed, artwork)


def mini_room_layout(source_size, viewport):
    """Frame the floor and bench together, leaving room for the walking path."""
    width, height = viewport
    source_width, source_height = source_size
    scale = max(width / source_width, height / source_height)
    portrait = width <= height
    if portrait:
        scale = max(scale, min(scale * MINI_ROOM_ZOOM, width / MINI_ROOM_MIN_CROP_WIDTH))
    scaled_width, scaled_height = source_width * scale, source_height * scale
    x = (scaled_width - width) / 2
    if portrait:
        # Keep the bench to the right without pushing its seated silhouette off canvas.
        bench_x = MINI_ROOM_BENCH_BOOT[0] * scale
        x = max(0.0, min(scaled_width - width, bench_x - width * 0.875))
    floor = 418 / 473 * scaled_height
    y = min(scaled_height - height, max(0, floor - 418 / 473 * height))
    box = x / scale, y / scale, min(source_width, (x + width) / scale), min(source_height, (y + height) / scale)
    return box, (round(floor - y), round(87 / 289 * scaled_width - x), round(207 / 289 * scaled_width - x))


def mini_room_bench(source_size, viewport):
    """Project the approved bench's boot contact into the room's visible crop."""
    (left, top, right, bottom), _ = mini_room_layout(source_size, viewport)
    width, height = viewport
    x_scale = width / (right - left)
    y_scale = height / (bottom - top)
    bench_x, bench_y = MINI_ROOM_BENCH_BOOT
    return round((bench_x - left) * x_scale), round((bench_y - top) * y_scale), round(MINI_ROOM_ACTOR_SIZE * y_scale)


def mini_room_climb(source_size, viewport):
    """Project the registered climb contacts through the same crop as the room."""
    (left, top, right, bottom), _ = mini_room_layout(source_size, viewport)
    width, height = viewport
    x_scale, y_scale = width / (right - left), height / (bottom - top)
    size = round(MINI_ROOM_ACTOR_SIZE * y_scale)
    return tuple((round((x - left) * x_scale), round((y - top) * y_scale), size)
                 for x, y in MINI_ROOM_CLIMB_PIVOTS)


class RoomIllustration(tk.Canvas):
    @classmethod
    def load(cls, parent, display_family, *, artwork=ROOM_ART, title="Maeve’s room", themed_artwork=None):
        mini_room = artwork == MINI_ROOM_ART
        for path in artwork_candidates(artwork, themed_artwork):
            try:
                source = decode_reference(path, formats=("WEBP",), max_pixels=4_000_000)
            except (OSError, ValueError, RuntimeError):
                continue
            if mini_room and source.size != MINI_ROOM_SIZE:
                from PIL import Image, ImageOps

                with source:
                    source = ImageOps.fit(source, MINI_ROOM_SIZE, Image.Resampling.LANCZOS, centering=ROOM_CROP_CENTER)
            return cls(parent, source, display_family, title, mini_room=mini_room, artwork=path)
        return None

    def __init__(self, parent, source, display_family, title, *, mini_room=False, artwork=None):
        super().__init__(parent, width=1, height=1, bg=ROOM_PALETTE["surface"], borderwidth=0,
                         highlightthickness=0, takefocus=False)
        self.source = source
        self.artwork = artwork
        self.mini_room = mini_room
        self.crop_center = ROOM_CROP_CENTER
        self.display_family = display_family
        self.side = None
        self.title_at_top = False
        self.photo = None
        self.redraw_job = None
        self.render_size = None
        self.art = self.create_image(0, 0, anchor="nw")
        self.title = self.create_text(0, 0, anchor="sw", text=title, fill="#fff1fa")
        self.bind("<Configure>", self.schedule_redraw)
        self.bind("<Destroy>", self.release)

    def arrange(self, width, height, before, *, side_at=740, min_height=270, gap=0, share=0.45):
        if height < min_height or width < 2 or before.winfo_manager() != "pack":
            self.pack_forget()
            return
        side = width >= side_at
        # Show the whole room: as wide as its proportions allow at this height, up to under half the panel.
        size = max(220, min(round(height * 0.61), round(width * share))) if side else min(146, height // 4)
        axis = "width" if side else "height"
        if int(self.cget(axis)) != size:
            self.configure(**{axis: size})
        expected_side = "right" if side else "top"
        if self.winfo_manager() != "pack" or self.side != side:
            self.pack_forget()
            self.pack(side=expected_side, fill="y" if side else "x", before=before,
                      padx=(gap, 0) if side else 0, pady=0 if side else (0, gap))
            self.side = side

    def schedule_redraw(self, _event=None):
        if self.redraw_job is not None:
            self.after_cancel(self.redraw_job)
        self.redraw_job = self.after(35, self.redraw)

    def companion_path(self, width, height):
        return mini_room_layout(self.source.size, (width, height))[1]

    def companion_bench(self, width, height):
        return mini_room_bench(self.source.size, (width, height))

    def companion_climb(self, width, height):
        return mini_room_climb(self.source.size, (width, height))

    def redraw(self):
        from PIL import Image, ImageOps, ImageTk

        self.redraw_job = None
        width, height = self.winfo_width(), self.winfo_height()
        if min(width, height) < 2 or (width, height) == self.render_size:
            return
        if self.mini_room:
            box, _ = mini_room_layout(self.source.size, (width, height))
            frame = self.source.resize((width, height), Image.Resampling.LANCZOS, box=box)
        else:
            frame = ImageOps.fit(self.source, (width, height), Image.Resampling.LANCZOS, centering=self.crop_center)
        title_visible = not self.mini_room or self.side
        title_at_top = self.side and self.title_at_top
        with frame:
            if title_visible and self.itemcget(self.title, "text"):
                fade_height = min(height, 157 if self.side else 85)
                fade = Image.linear_gradient("L").resize((width, fade_height)).point(lambda value: value * 0.88)
                if title_at_top:
                    frame.paste("#140d20", (0, 0, width, fade_height), ImageOps.flip(fade))
                else:
                    frame.paste("#140d20", (0, height - fade_height, width, height), fade)
            self.photo = ImageTk.PhotoImage(frame, master=self)
        self.itemconfigure(self.art, image=self.photo)
        self.itemconfigure(self.title, font=(self.display_family, 25 if self.side else 19),
                           anchor="nw" if title_at_top else "sw",
                           state="normal" if title_visible else "hidden")
        top = 19 if title_at_top else height - (19 if self.side else 10)
        self.coords(self.title, 21, top)
        self.render_size = (width, height)

    def release(self, _event):
        if self.redraw_job is not None:
            self.after_cancel(self.redraw_job)
        self.source.close()
