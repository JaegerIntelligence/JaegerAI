"""A keyboard-accessible, scrollable shelf of local game covers."""
import jaeger_brand as _jaeger_brand; _jaeger_brand.install()  # JaegerAI: her name and colors

import os
from pathlib import Path
import re
import sys
import tkinter as tk
from tkinter import ttk


PALETTES = {
    "Steam": ("#192a41", "#8dc2fb"),
    "Xbox": ("#163329", "#93e5ae"),
    "Epic": ("#2b263d", "#d0badc"),
    "Manual": ("#3c2440", "#eeafd3"),
}

# Use the already bundled decoder for Steam's JPEG covers.
_pillow_path = Path(__file__).resolve().parent / "ai-toolkit/.venv/Lib/site-packages"
if _pillow_path.is_dir():
    sys.path.append(str(_pillow_path))
try:
    from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps, ImageTk
except ImportError:
    Image = None


def game_key(game):
    return game.platform, game.id


class GameShelf:
    def __init__(self, parent, *, palette, family, select, focus_actions):
        self.colors = palette
        self.family = family
        self.select = select
        self.focus_actions = focus_actions
        self.games = ()
        self.covers = {}
        self.buttons = {}
        self.images = {}
        self.selected = None
        self.geometry = (1, 148, 168)
        self.frame = tk.Frame(parent, bg=palette["background"])
        self.canvas = tk.Canvas(self.frame, bg=palette["background"], height=1, width=1, highlightthickness=0,
                                borderwidth=0, yscrollincrement=26, takefocus=False)
        scrollbar = ttk.Scrollbar(self.frame, orient="vertical", command=self.canvas.yview, takefocus=False)
        scrollbar.pack(side="right", fill="y", padx=(6, 0))
        self.canvas.configure(yscrollcommand=scrollbar.set)
        self.canvas.pack(side="left", fill="both", expand=True)
        self.content = tk.Frame(self.canvas, bg=palette["background"])
        self.window = self.canvas.create_window(0, 0, window=self.content, anchor="nw")
        self.content.bind("<Configure>", lambda _event: self.sync_scroll())
        self.canvas.bind("<Configure>", self.resize)
        self.wheel_tag = f"HubGameWheel:{self.canvas}"
        self.canvas.bind_class(self.wheel_tag, "<MouseWheel>", self.scroll)
        for widget in (self.canvas, self.content, scrollbar):
            self.bind_wheel(widget)

    def bind_wheel(self, widget):
        widget.bindtags((self.wheel_tag, *widget.bindtags()))

    def scroll(self, event):
        direction = -1 if event.delta > 0 else 1
        self.canvas.yview_scroll(direction * max(1, abs(event.delta) // 120) * 3, "units")
        return "break"

    def sync_scroll(self):
        self.canvas.configure(scrollregion=self.canvas.bbox(self.window) or (0, 0, 0, 0))

    def resize(self, event):
        width = event.width
        self.canvas.itemconfigure(self.window, width=width)
        columns = max(1, min(6, (width + 10) // 156))
        tile_width = max(80, min(192, (width - (columns - 1) * 10) // columns))
        tile_width -= tile_width % 4
        art_height = min(tile_width * 5 // 4, max(84, (event.height - 76) // 4 * 4))
        layout = (columns, tile_width, art_height)
        if layout != self.geometry:
            self.geometry = layout
            self.build_tiles()

    def show(self, items, covers):
        if covers is not self.covers:
            self.images.clear()
            self.covers = covers
        self.games = items
        self.build_tiles()
        self.canvas.yview_moveto(0)

    def build_tiles(self):
        focus = self.frame.focus_get()
        focused = next((key for key, tile in self.buttons.items() if tile == focus), None)
        for child in self.content.winfo_children():
            child.destroy()
        self.buttons.clear()
        columns, width, art_height = self.geometry
        for index, game in enumerate(self.games):
            key = game_key(game)
            card = tk.Frame(self.content, bg=self.colors["surface"], width=width, height=art_height + 68)
            row, column = divmod(index, columns)
            card.grid(row=row, column=column, padx=(0, 10 if column < columns - 1 else 0), pady=(0, 10))
            card.pack_propagate(False)
            image = self.art(game, width - 12, art_height)
            title = game.title if len(game.title) <= 64 else game.title[:61].rstrip() + "…"
            caption = f"{title}\n{game.platform}" if image else f"{self.initials(game)}\n\n{title}\n{game.platform}"
            tile = tk.Button(card, text=caption, image=image or "", compound="top", wraplength=width - 12,
                             bg=self.colors["surface"], fg=self.colors["ink"], activebackground=self.colors["hover"],
                             activeforeground=self.colors["ink"], borderwidth=0, highlightthickness=2,
                             highlightcolor=self.colors["pink"], highlightbackground=self.colors["border"],
                             relief="flat", padx=3, pady=3, font=(self.family, 9, "bold"), cursor="hand2",
                             takefocus=True, command=lambda key=key: self.select(key))
            tile.pack(fill="both", expand=True)
            tile.bind("<Return>", lambda _event, tile=tile: tile.invoke() or "break")
            tile.bind("<FocusIn>", lambda _event, card=card: self.reveal(card))
            tile.bind("<Tab>", self.tab_to_actions)
            for name, step in (("Left", -1), ("Right", 1), ("Up", -columns), ("Down", columns)):
                tile.bind(f"<{name}>", lambda _event, start=index, step=step: self.move_focus(start, step))
            self.bind_wheel(card)
            self.bind_wheel(tile)
            self.buttons[key] = tile
        self.highlight(self.selected)
        if tile := self.buttons.get(focused):
            tile.focus_set()

    def highlight(self, selected):
        self.selected = selected
        for key, tile in self.buttons.items():
            active = key == selected
            tile.configure(bg=self.colors["hover" if active else "surface"],
                           highlightbackground=self.colors["accent" if active else "border"])

    def tab_to_actions(self, _event):
        if self.selected is not None and self.focus_actions():
            return "break"
        return None

    def move_focus(self, index, step):
        destination = index + step
        if 0 <= destination < len(self.games):
            self.buttons[game_key(self.games[destination])].focus_set()
        return "break"

    def reveal(self, card):
        region = self.canvas.bbox(self.window)
        if not region:
            return
        top = card.winfo_y()
        current = self.canvas.canvasy(0)
        height = self.canvas.winfo_height()
        bottom = top + min(card.winfo_height(), height)
        if top < current:
            self.canvas.yview_moveto(max(0, top - 13) / max(1, region[3]))
        elif bottom > current + height:
            self.canvas.yview_moveto(max(0, bottom - height + 13) / max(1, region[3]))

    @staticmethod
    def initials(game):
        words = re.findall(r"[^\W_]+", game.title)
        return "".join(word[0] for word in words[:3]).upper() or "…"

    def art(self, game, width, height):
        key = (*game_key(game), width, height)
        if key not in self.images:
            # Limit retained resize variants when dragging the window edges.
            if len(self.images) >= max(64, len(self.games) * 2):
                self.images = {entry: image for entry, image in self.images.items() if entry[2:] == (width, height)}
            cover = self.covers.get(game_key(game))
            self.images[key] = self.make_art(game, cover, width, height)
        return self.images[key]

    def make_art(self, game, cover, width, height):
        if Image is None:
            if cover:
                try:
                    raw = tk.PhotoImage(master=self.canvas, file=cover)
                    divisor = max(1, (raw.width() + width - 1) // width, (raw.height() + height - 1) // height)
                    return raw.subsample(divisor)
                except tk.TclError:
                    pass
            return None
        dark, light = PALETTES.get(game.platform, PALETTES["Manual"])
        art = Image.new("RGB", (width, height), dark)
        if cover is not None:
            try:
                with Image.open(cover, formats=("JPEG", "PNG", "WEBP")) as source:
                    if source.width * source.height <= 12_000_000:
                        if source.width / source.height < width / height:
                            backdrop = ImageOps.fit(source.convert("RGB"), (width, height))
                            blurred = backdrop.filter(ImageFilter.GaussianBlur(max(9, width // 11)))
                            art = Image.blend(art, blurred, 0.42)
                        thumbnail = ImageOps.contain(source.convert("RGBA"), (width, height), Image.Resampling.LANCZOS)
                        art.paste(thumbnail, ((width - thumbnail.width) // 2, (height - thumbnail.height) // 2), thumbnail)
                        return ImageTk.PhotoImage(art, master=self.canvas)
            except (OSError, ValueError, Image.DecompressionBombError):
                pass
        painter = ImageDraw.Draw(art)
        margin = max(6, width // 11)
        painter.rectangle((margin, margin, width - margin - 1, height - margin - 1), outline=light, width=1)
        try:
            font_path = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "Fonts/segoeuib.ttf"
            face = ImageFont.truetype(str(font_path), width // 3)
        except OSError:
            face = ImageFont.load_default()
        painter.text((width // 2, height // 2), self.initials(game), font=face, fill=light, anchor="mm")
        return ImageTk.PhotoImage(art, master=self.canvas)
