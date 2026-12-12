"""Smoothly resized pictures for the chat window (portraits and photos), sized to the space they have."""
import jaeger_brand as _jaeger_brand; _jaeger_brand.install()  # JaegerAI: her name and colors

from pathlib import Path
import sys
import tkinter as tk

_PILLOW = str(Path(__file__).resolve().parent / "ai-toolkit/.venv/Lib/site-packages")


def _pillow():
    if _PILLOW not in sys.path:
        sys.path.append(_PILLOW)
    from PIL import Image, ImageTk

    return Image, ImageTk


def fitted(path, max_width, max_height, master, *, upscale=True):
    """Return a PhotoImage of path that fits inside max_width x max_height, or None if it can't be read."""
    max_width, max_height = max(1, int(max_width)), max(1, int(max_height))
    try:
        Image, ImageTk = _pillow()
        with Image.open(path) as source:
            source.load()
            scale = min(max_width / source.width, max_height / source.height)
            if not upscale:
                scale = min(scale, 1.0)
            size = (max(1, round(source.width * scale)), max(1, round(source.height * scale)))
            picture = source.convert("RGBA") if source.mode not in ("RGB", "RGBA") else source
            return ImageTk.PhotoImage(picture.resize(size, Image.Resampling.LANCZOS), master=master)
    except (ImportError, OSError, ValueError):
        pass
    try:
        picture = tk.PhotoImage(master=master, file=str(path))
    except tk.TclError:
        return None
    divisor = max(1, -(-max(picture.width() / max_width, picture.height() / max_height) // 1))
    return picture.subsample(int(divisor)) if divisor > 1 else picture
