"""The Hub's shared console palette, lighting, and native window chrome."""
import jaeger_brand as _jaeger_brand; _jaeger_brand.install()  # JaegerAI: her name and colors

import ctypes
from ctypes import wintypes
from functools import lru_cache
import os
from tkinter import ttk

from maeve_hub_games_shelf import Image, ImageTk


PALETTE = {
    "background": "#0d0b13",
    "surface": "#171220",
    "border": "#392b4b",
    "ink": "#f5f0fa",
    "muted": "#beb0cc",
    "accent": "#c7a8fb",
    "button_ink": "#1d122b",
    "disabled": "#8f829e",
    "hover": "#251a34",
    "pink": "#eca8d1",
}

PRIVATE_STRIP = ("#251222", "#713055", "#68254f", "#ff9ada")

PAGE_QUIPS = {
    "home": ("Welcome back. Make yourself at home.", "Back at base. What’s next?"),
    "news": ("I saved the headlines for you.", "Let’s see what’s new out there."),
    "updates": ("Let’s see what’s new under the hood.", "A little maintenance goes a long way."),
    "performance": ("Even the GPU gets a pulse check.", "Let’s check how your PC is holding up."),
    "settings": ("Make it yours, one setting at a time.", "Little tweaks make all the difference."),
    "code": ("Let’s see the diff before we touch a thing.", "Fresh eyes for a fresh patch."),
    "archives": ("Let’s see what’s on your shelves.", "I’ll help you find that one file."),
    "offline": ("Let’s see what’s ready on this PC.", "Everything on this page is right here with us."),
    "games": ("What are we playing tonight?", "Your next game is right here."),
}


def configure_widgets(root):
    c = PALETTE
    style = ttk.Style(root)
    style.theme_use("clam")
    style.configure("TScrollbar", background="#38294b", troughcolor=c["background"], bordercolor=c["background"],
                    arrowcolor=c["muted"], lightcolor="#38294b", darkcolor="#38294b")
    style.map("TScrollbar", background=[("pressed", c["accent"]), ("active", "#665084")])
    style.configure("Treeview", bordercolor=c["border"], lightcolor=c["border"], darkcolor=c["border"],
                    focuscolor=c["accent"])
    style.configure("Treeview.Heading", bordercolor=c["border"], lightcolor=c["border"], darkcolor=c["border"])
    style.map("Treeview.Heading", background=[("active", c["hover"])])
    style.configure("TCombobox", background=c["hover"], fieldbackground=c["surface"], foreground=c["ink"],
                    selectbackground=c["accent"], selectforeground=c["button_ink"], arrowcolor=c["muted"],
                    bordercolor=c["border"], lightcolor=c["border"], darkcolor=c["border"], padding=4)
    style.map("TCombobox", fieldbackground=[("readonly", c["surface"]), ("disabled", c["surface"])],
              foreground=[("disabled", c["disabled"])],
              bordercolor=[("focus", c["accent"])])
    root.option_add("*TCombobox*Listbox.background", c["surface"])
    root.option_add("*TCombobox*Listbox.foreground", c["ink"])
    root.option_add("*TCombobox*Listbox.selectBackground", c["accent"])
    root.option_add("*TCombobox*Listbox.selectForeground", c["button_ink"])


def dark_window_frame(window):
    if os.name != "nt":
        return
    user32 = ctypes.windll.user32

    class HighContrast(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.UINT), ("dwFlags", wintypes.DWORD), ("scheme", wintypes.LPWSTR)]

    contrast = HighContrast(ctypes.sizeof(HighContrast))
    if user32.SystemParametersInfoW(0x0042, contrast.cbSize, ctypes.byref(contrast), 0) and contrast.dwFlags & 1:
        return
    get_ancestor = user32.GetAncestor
    get_ancestor.argtypes = (wintypes.HWND, wintypes.UINT)
    get_ancestor.restype = wintypes.HWND
    set_attribute = ctypes.windll.dwmapi.DwmSetWindowAttribute
    set_attribute.argtypes = (wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD)
    set_attribute.restype = ctypes.c_long
    hwnd = get_ancestor(window.winfo_id(), 2)  # GA_ROOT finds Tk's native frame.
    dark = wintypes.BOOL(True)
    if hwnd:
        set_attribute(hwnd, 20, ctypes.byref(dark), ctypes.sizeof(dark))
        for attribute, color in ((34, PALETTE["border"]), (35, PALETTE["background"]), (36, PALETTE["ink"])):
            red, green, blue = bytes.fromhex(color[1:])
            value = wintypes.DWORD(red | green << 8 | blue << 16)
            set_attribute(hwnd, attribute, ctypes.byref(value), ctypes.sizeof(value))


@lru_cache(maxsize=2)
def hero_light_channels(private):
    base = (25, 11, 23) if private else (17, 13, 26)
    pink_light = (67, 14, 40) if private else (28, 8, 18)
    colors = []
    for row in range(24):
        y = row / 23
        for column in range(64):
            x = column / 63
            purple = max(0, 1 - ((x - 0.33) / 0.68)**2 - ((y - 0.02) / 0.96)**2)
            pink = max(0, 1 - ((x - 0.96) / 0.40)**2 - ((y - 0.84) / 0.75)**2)
            colors.append(tuple(base[i] + tint * purple + pink_light[i] * pink
                                for i, tint in enumerate((20, 8, 28))))
    channels = tuple(Image.new("F", (64, 24)) for _ in base)
    for channel, values in zip(channels, zip(*colors)):
        channel.putdata(values)
    return channels


def paint_hero_light(canvas, width, height, *, private=False):
    if Image is None:
        return
    key = (width, height, private)
    previous = getattr(canvas, "_hero_lighting", None)
    if previous is not None and previous[0] == key:
        return

    # Interpolate in float so the color is quantized only when it reaches the display.
    layers = [channel.resize((width, height), Image.Resampling.BICUBIC).convert("L")
              for channel in hero_light_channels(private)]
    photo = ImageTk.PhotoImage(Image.merge("RGB", layers), master=canvas)
    if previous is None:
        item = canvas.create_image(0, 0, image=photo, anchor="nw", tags="lighting")
        canvas.tag_lower(item)
    else:
        item = previous[1]
        canvas.itemconfigure(item, image=photo)
    canvas._hero_lighting = (key, item, photo)
