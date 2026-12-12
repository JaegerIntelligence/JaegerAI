"""Fullscreen Home and controller navigation for Maeve Hub."""
import jaeger_brand as _jaeger_brand; _jaeger_brand.install()  # JaegerAI: her name and colors

import ctypes
from math import ceil
import os
import tkinter as tk
from tkinter import ttk

from maeve_hub_games_shelf import Image, ImageOps, ImageTk


class ConsoleHome:
    def __init__(self, parent, *, palette, family, features, action, artwork, move, ready):
        self.colors = palette
        self.family = family
        self.features = features
        self.artwork = artwork
        self.move = move
        self.profile = "professional"
        self.cards = {}
        self.images = {}
        self.size = None
        self.frame = tk.Frame(parent, bg=palette["background"])
        tk.Label(self.frame, text="Console Mode", bg=palette["background"], fg=palette["ink"],
                 font=(family, 25, "bold"), anchor="w").pack(fill="x", pady=(0, 12))
        self.grid = tk.Frame(self.frame, bg=palette["background"])
        self.grid.pack(fill="both", expand=True)
        for key, title in features:
            card = tk.Frame(self.grid, bg=palette["surface"])
            card.pack_propagate(False)
            tile = tk.Button(card, text=title, command=lambda key=key: action(key), compound="top",
                             bg=palette["surface"], fg=palette["ink"], activebackground=palette["hover"],
                             activeforeground=palette["ink"], borderwidth=0, relief="flat", takefocus=True,
                             highlightthickness=3, highlightbackground=palette["border"],
                             highlightcolor=palette["pink"], font=(family, 14, "bold"),
                             padx=4, pady=6, cursor="hand2")
            tile.pack(fill="both", expand=True)
            tile.bind("<Return>", lambda _event, tile=tile: tile.invoke() or "break")
            tile.bind("<FocusIn>", lambda _event, tile=tile: tile.configure(bg=palette["hover"]))
            tile.bind("<FocusOut>", lambda _event, tile=tile: tile.configure(bg=palette["surface"]))
            for direction in ("Up", "Down", "Left", "Right"):
                tile.bind(f"<{direction}>", lambda _event, direction=direction: self.move(direction.casefold()))
            self.cards[key] = (card, tile)
        self.grid.bind("<Configure>", self.fit)
        self.first().bind("<Map>", lambda _event: self.frame.after_idle(ready), add=True)

    def first(self):
        return next(iter(self.cards.values()))[1]

    def set_profile(self, profile):
        if profile != self.profile:
            self.profile = profile
            self.images.clear()
            if self.size:
                _, width, height = self.size
                self.set_images(width, height)

    def fit(self, event):
        if min(event.width, event.height) < 80:
            return
        count = len(self.features)
        columns = min(count, max(3, min(5, event.width // 225)))
        if event.height < 425:
            columns = min(count, max(columns, min(5, event.width // 145)))
        rows = ceil(count / columns)
        width = max(120, min(480, (event.width - 10 * (columns - 1)) // columns))
        height = max(76, min(480, (event.height - 10 * (rows - 1)) // rows))
        width, height = width // 4 * 4, height // 4 * 4
        layout = (columns, width, height)
        old_size = self.size
        self.size = layout
        left = max(0, (event.width - columns * width - (columns - 1) * 10) // 2)
        top = max(0, (event.height - rows * height - (rows - 1) * 10) // 4)
        for index, (card, _) in enumerate(self.cards.values()):
            row, column = divmod(index, columns)
            card.place(x=left + column * (width + 10), y=top + row * (height + 10), width=width, height=height)
        if old_size != layout:
            self.set_images(width, height)

    def set_images(self, width, height):
        self.images.clear()
        for key, (_, button) in self.cards.items():
            path = self.artwork(self.profile, key)
            image = sized_art(button, path, width - 16, height - 51)
            self.images[key] = image
            button.configure(image=image or "")


def sized_art(master, path, width, height):
    """Fit the whole portrait within the allocated tile using local image support."""
    if path is None or min(width, height) < 20:
        return None
    try:
        if Image is not None:
            with Image.open(path, formats=("PNG", "JPEG", "WEBP")) as source:
                sample = ImageOps.contain(source.convert("RGB"), (width, height), Image.Resampling.LANCZOS)
                return ImageTk.PhotoImage(sample, master=master)
        source = tk.PhotoImage(master=master, file=path)
        factor = max(1, ceil(max(source.width() / width, source.height() / height)))
        return source.subsample(factor)
    except (OSError, ValueError, tk.TclError):
        return None


def foreground(widget):
    if os.name != "nt" or not widget.winfo_ismapped():
        return False
    user = ctypes.windll.user32
    user.GetForegroundWindow.restype = ctypes.c_void_p
    user.GetAncestor.argtypes = (ctypes.c_void_p, ctypes.c_uint)
    user.GetAncestor.restype = ctypes.c_void_p
    return user.GetForegroundWindow() == user.GetAncestor(widget.winfo_id(), 2)


def available(widget):
    return widget.winfo_ismapped() and str(widget.cget("state")) != "disabled"


def controls(container):
    for child in container.winfo_children():
        if not child.winfo_ismapped() or isinstance(child, tk.Toplevel):
            continue
        if isinstance(child, (tk.Button, tk.Checkbutton, tk.Listbox, tk.Entry, tk.Text,
                              ttk.Button, ttk.Checkbutton, ttk.Combobox, ttk.Treeview)) and available(child):
            yield child
        yield from controls(child)


def spatial_focus(current, candidates, direction):
    """Move to a visible actionable control in the requested direction."""
    if not candidates:
        return False
    if current not in candidates:
        candidates[0].focus_set()
        return True

    def center(widget):
        return (widget.winfo_rootx() + widget.winfo_width() / 2,
                widget.winfo_rooty() + widget.winfo_height() / 2)

    x, y = center(current)
    best, score = None, float("inf")
    for target in candidates:
        tx, ty = center(target)
        dx, dy = tx - x, ty - y
        if direction in ("up", "down"):
            primary, across = (dy if direction == "down" else -dy), abs(dx)
        else:
            primary, across = (dx if direction == "right" else -dx), abs(dy)
        if primary <= 4:
            continue
        distance = primary + across * (2 if across <= primary else 3.5)
        if distance < score:
            best, score = target, distance
    if best is None:
        return False
    best.focus_set()
    return True


def activate(widget):
    if isinstance(widget, (tk.Button, tk.Checkbutton, ttk.Button, ttk.Checkbutton)) and available(widget):
        widget.invoke()
        return True
    if isinstance(widget, ttk.Combobox) and available(widget):
        values = widget.cget("values")
        if values:
            widget.current((widget.current() + 1) % len(values))
            widget.event_generate("<<ComboboxSelected>>")
            return True
    if isinstance(widget, (ttk.Treeview, tk.Listbox)) and available(widget):
        widget.event_generate("<Return>")
        return True
    return False
