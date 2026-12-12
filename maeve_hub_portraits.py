"""Size desktop feature portraits while reserving room for their controls."""
import jaeger_brand as _jaeger_brand; _jaeger_brand.install()  # JaegerAI: her name and colors

from math import ceil
import tkinter as tk

from maeve_hub_games_shelf import Image, ImageTk


def portrait_budget(width, content_width, compact_width):
    """Allocate the portrait up to 42% of a roomy page."""
    if width < 820:
        return compact_width
    return min(600, round(width * 0.42), max(compact_width, width - content_width - 16))


def fit_portrait(master, cache, key, source, width, height):
    """Fit the full image and retain one resized image per portrait."""
    width, height = max(1, width), max(1, height)
    # Quantizing the limiting dimension avoids resampling for every pixel while dragging.
    if width * source.height() <= height * source.width():
        width = max(1, min(width // 8 * 8, source.width()))
        height = max(1, min(height, round(width * source.height() / source.width())))
    else:
        height = max(1, min(height // 8 * 8, source.height()))
        width = max(1, min(width, round(height * source.width() / source.height())))
    return resize_portrait(master, cache, key, source, width, height)


def resize_portrait(master, cache, key, source, width, height):
    """Resample the original portrait and replace its previous cached size."""
    if (width, height) == (source.width(), source.height()):
        return source
    entry = (*key, (width, height))
    if entry not in cache:
        if Image is not None:
            try:
                resized = ImageTk.getimage(source).resize((width, height), Image.Resampling.LANCZOS)
                result = ImageTk.PhotoImage(resized, master=master)
            except (OSError, ValueError, tk.TclError):
                result = None
        else:
            result = None
        if result is None:
            factor = max(1, ceil(max(source.width() / width, source.height() / height)))
            result = source.subsample(factor)
        for oldest in tuple(cache):
            if oldest[:-1] == key and oldest[-1] != 1:
                del cache[oldest]
        cache[entry] = result
    return cache[entry]
