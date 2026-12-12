"""Profile preferences and activity mapping for the optional 2D companion."""
import jaeger_brand as _jaeger_brand; _jaeger_brand.install()  # JaegerAI: her name and colors

import json
import math
import tkinter as tk
from tkinter import ttk


DEFAULTS = {
    "enabled": True, "scale": 1.0, "opacity": 1.0, "autonomy": True,
    "speed": 1.0, "frequency": 1.0, "climb": True, "gestures": True,
    "bubbles": True, "voice": True, "sound": False, "reduced_motion": False,
    "pause_fullscreen": True, "position": None,
}
RANGES = {"scale": (0.5, 4), "opacity": (0.35, 1), "speed": (0.5, 2), "frequency": (0.5, 2)}
KEY = "mini_maeve"
STATUS_TAG = {
    "Maeve is thinking…": "think",
    "Maeve is making a photo…": "type",
    "Maeve is making a video…": "type",
    "Making the user's opening frame…": "type",
    "Reading the reference locally…": "read",
    "Searching The Archives…": "read",
    "Maeve is reading The Archives…": "read",
    "Inspecting the folder…": "read",
    "Moving the approved files…": "type",
    "Checking Windows Update for drivers…": "wait",
    "Checking installed drivers…": "read",
    "Waiting for Windows approval or driver installation…": "wait",
}
VOICE_TAG = {"listening": "listen", "processing": "think", "speaking": "speak"}


def number(value, bounds, default):
    if type(value) in (int, float) and math.isfinite(value):
        return max(bounds[0], min(bounds[1], value))
    return default


def validated(settings):
    result = DEFAULTS.copy()
    if not isinstance(settings, dict):
        return result
    for key, default in DEFAULTS.items():
        value = settings.get(key)
        if key in RANGES:
            result[key] = number(value, RANGES[key], default)
        elif isinstance(default, bool) and isinstance(value, bool):
            result[key] = value
    position = settings.get("position")
    if isinstance(position, (list, tuple)) and len(position) == 2:
        result["position"] = tuple(number(value, (0, 1), 0.5) for value in position)
    return result


def load(db):
    row = db.execute("SELECT value FROM settings WHERE name = ?", (KEY,)).fetchone()
    try:
        return validated(json.loads(row[0])) if row else DEFAULTS.copy()
    except (ValueError, TypeError):
        return DEFAULTS.copy()


def save(db, values):
    with db:
        db.execute("INSERT INTO settings (name, value) VALUES (?, ?) "
                   "ON CONFLICT(name) DO UPDATE SET value = excluded.value", (KEY, json.dumps(validated(values))))


def status_tag(message, workspace):
    if message == "Maeve is thinking…" and workspace == "coding":
        return "type"
    return STATUS_TAG.get(message)


class MiniSettingsPanel(tk.Toplevel):
    def __init__(self, parent, settings, save, preview):
        super().__init__(parent)
        self.title("Mini Maeve settings")
        self.transient(parent)
        self.resizable(False, False)
        self.bind("<Escape>", lambda _: self.destroy())
        body = ttk.Frame(self, padding=16)
        body.grid(sticky="nsew")
        self.variables = {}
        checks = (
            ("enabled", "Show Mini Maeve"), ("autonomy", "Move and choose idle activities"),
            ("climb", "Allow bench climbing"), ("gestures", "React to clicks and hovering"),
            ("bubbles", "Show companion messages"), ("voice", "React to existing voice activity"),
            ("sound", "Play interaction sounds"), ("reduced_motion", "Use still poses"),
            ("pause_fullscreen", "Pause in fullscreen"),
        )
        for row, (key, label) in enumerate(checks):
            var = self.variables[key] = tk.BooleanVar(self, settings[key])
            ttk.Checkbutton(body, text=label, variable=var).grid(row=row, column=0, columnspan=2, sticky="w", pady=2)
        sliders = (("scale", "Display scale"), ("opacity", "Opacity"), ("speed", "Playback speed"),
                   ("frequency", "Ambient activity frequency"))
        for row, (key, label) in enumerate(sliders, len(checks)):
            ttk.Label(body, text=label).grid(row=row, column=0, sticky="w", padx=(0, 12), pady=4)
            var = self.variables[key] = tk.DoubleVar(self, settings[key])
            low, high = RANGES[key]
            ttk.Spinbox(body, from_=low, to=high, increment=0.1, format="%.2f", textvariable=var,
                        width=7).grid(row=row, column=1, sticky="e")
        buttons = ttk.Frame(body)
        buttons.grid(row=len(checks) + len(sliders), column=0, columnspan=2, pady=(12, 0), sticky="ew")
        ttk.Button(buttons, text="Animation preview", command=preview).pack(side="left")
        ttk.Button(buttons, text="Apply", command=lambda: self.apply(settings, save)).pack(side="right")

    def apply(self, settings, save):
        values = dict(settings)
        for key, var in self.variables.items():
            try:
                values[key] = var.get()
            except tk.TclError:
                var.set(settings[key])
                self.bell()
                return
        save(validated(values))
        self.destroy()
