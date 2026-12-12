"""Local playback for Maeve's launch film and companion poses."""
import jaeger_brand as _jaeger_brand; _jaeger_brand.install()  # JaegerAI: her name and colors

import ctypes
from math import ceil
from pathlib import Path
import sys
from time import monotonic, perf_counter
import tkinter as tk
from zipfile import BadZipFile, ZipFile

from maeve_art import BORDER, MUTED, RAIL, TEXT, WINDOW, crescent


ART = Path(__file__).resolve().parent / "assets" / "launch"
FILM = ART / "maeve-launch.zip"
FILM_3D = ART / "maeve-launch-3d.zip"
DESK_WAVE = ART / "maeve-desk-wave.zip"
COMPANION = ART / "companion.zip"
WAVE_STRIP = ART / "companion-wave.zip"
BECKON_STRIP = ART / "companion-beckoning.zip"
STATE_STRIPS = ART / "companion-idle-thinking.zip"
BECKON_STRIP_60 = ART / "companion-beckoning-60.zip"
STATE_STRIPS_60 = ART / "companion-idle-thinking-60.zip"
FPS, FRAMES = 24, 48
INTRO_TIMER_MS = 1
IDLE = (("idle", 2.6), ("idle-soft", .7), ("blink", .12), ("idle-soft", .6))
THINKING = (("think", 1.65), ("think-blink", .12), ("think", .85))
THINK_ENTER = .22
WAVE = (("wave-lift", .13), ("wave-in", .18), ("wave-out", .18),
        ("wave-in", .18), ("wave-out", .18), ("wave-lift", .15))
WAVE_DURATION = sum(duration for _, duration in WAVE)
IDLE_DURATION = sum(duration for _, duration in IDLE)
THINK_DURATION = sum(duration for _, duration in THINKING)


def pose_at(sequence, elapsed):
    for name, duration in sequence:
        if elapsed < duration:
            return name
        elapsed -= duration
    return sequence[-1][0]


class FrameStrip:
    def __init__(self, parent, frames):
        self.parent = parent
        self.frames = frames
        self.images = {0: tk.PhotoImage(master=parent, data=frames[0], format="png")}

    def __len__(self):
        return len(self.frames)

    def __getitem__(self, index):
        if index not in self.images:
            self.images[index] = tk.PhotoImage(master=self.parent, data=self.frames[index], format="png")
        return self.images[index]


class PanelMotion:
    """Switch between clips at their shared neutral pose."""

    def __init__(self, clips):
        self.clips = clips
        self.reset()

    def reset(self):
        self.phase = "idle"
        self.position = 0.0
        self.transition = None

    def step(self, requested, elapsed, hold_at_neutral=False):
        frames, fps = self.clips[self.phase]
        end = len(frames)-1
        if requested == self.phase and not hold_at_neutral:
            self.transition = None
            self.position = (self.position+elapsed*fps) % end
            return frames[round(self.position)], False

        if self.transition is None:
            boundary = 0 if self.position <= end/2 else end
            rate = max(fps, abs(self.position-boundary)/.30)
            self.transition = boundary, rate
        boundary, rate = self.transition
        if abs(boundary-self.position) <= elapsed*rate:
            self.phase = requested
            self.position = 0.0
            self.transition = None
            return self.clips[requested][0][0], True
        self.position += elapsed*rate if boundary == end else -elapsed*rate
        return frames[round(self.position)], False


class DeskIntro:
    def __init__(self, root, family, on_done):
        self.root = root
        self.on_done = on_done
        self.archive = None
        self.end_timer_period = None
        self.frame = None
        self.frame_key = None
        self.fps = FPS
        self.frame_names = tuple(f"{index:02}.png" for index in range(FRAMES))
        self.canvas = tk.Canvas(root, bg=WINDOW, highlightthickness=0, cursor="hand2", takefocus=True)
        self.canvas.place(relwidth=1, relheight=1)
        self.border = self.canvas.create_rectangle(0, 0, 0, 0, outline=BORDER)
        self.picture = self.canvas.create_image(0, 0)
        self.hint = self.canvas.create_text(0, 0, text="Click or Esc to skip", fill=MUTED, font=(family, 10))
        self.canvas.bind("<Button-1>", self.dismiss)
        self.canvas.bind("<Escape>", self.dismiss)
        self.canvas.bind("<Return>", self.dismiss)
        self.canvas.bind("<Configure>", self.layout)
        self.canvas.focus_set()
        self.timer = root.after(900, self.dismiss)

    def start(self, reduced_motion):
        if reduced_motion:
            self.dismiss()
            return
        if self.archive is not None:
            return
        self.root.after_cancel(self.timer)
        self.timer = None
        for path in (DESK_WAVE, FILM_3D, FILM):
            archive = None
            try:
                archive = ZipFile(path)
                if path != FILM:
                    fps = int(archive.read("fps.txt"))
                    names = tuple(sorted(name for name in archive.namelist() if name.endswith(".png")))
                    if not 1 <= fps <= 60 or not names:
                        raise ValueError("Invalid launch clip")
                    self.fps, self.frame_names = fps, names
            except (OSError, KeyError, ValueError, BadZipFile):
                if archive is not None:
                    archive.close()
                continue
            self.archive = archive
            break
        else:
            self.dismiss()
            return
        if self.fps == 60 and sys.platform == "win32":
            # Request finer Windows timer scheduling only while the film plays.
            try:
                timers = ctypes.WinDLL("winmm.dll")
                if timers.timeBeginPeriod(INTRO_TIMER_MS) == 0:
                    self.end_timer_period = timers.timeEndPeriod
            except OSError:
                pass
        self.started = perf_counter()
        self.tick()

    def layout(self, event=None):
        width, height = self.canvas.winfo_width(), self.canvas.winfo_height()
        x, y = width / 2, height / 2 - 12
        self.canvas.coords(self.picture, x, y)
        if self.frame is not None:
            half_w, half_h = self.frame.width() / 2, self.frame.height() / 2
            self.canvas.coords(self.border, x-half_w-1, y-half_h-1, x+half_w+1, y+half_h+1)
            self.canvas.coords(self.hint, x, y+half_h+23)
        else:
            self.canvas.coords(self.hint, x, y+55)

    def tick(self):
        self.timer = None
        elapsed = perf_counter() - self.started
        index = int(elapsed * self.fps)
        if index >= len(self.frame_names):
            self.dismiss()
            return
        size = 1 if self.canvas.winfo_width() >= 820 and self.canvas.winfo_height() >= 590 else 2
        key = (index, size)
        if key != self.frame_key:
            try:
                image = tk.PhotoImage(master=self.canvas, data=self.archive.read(self.frame_names[index]), format="png")
            except (KeyError, OSError, BadZipFile, tk.TclError):
                self.dismiss()
                return
            self.frame = image if size == 1 else image.subsample(2)
            self.frame_key = key
            self.canvas.itemconfigure(self.picture, image=self.frame)
            self.layout()
        next_frame = self.started + (index + 1) / self.fps
        self.timer = self.root.after(max(1, ceil((next_frame - perf_counter()) * 1000)), self.tick)

    def dismiss(self, event=None):
        if self.timer is not None:
            self.root.after_cancel(self.timer)
            self.timer = None
        if self.archive is not None:
            self.archive.close()
            self.archive = None
        if self.end_timer_period is not None:
            self.end_timer_period(INTRO_TIMER_MS)
            self.end_timer_period = None
        self.canvas.destroy()
        self.on_done()
        return "break"


class CompanionView:
    def __init__(self, parent, family, display_family):
        self.panel = tk.Frame(parent, width=242, bg=RAIL, highlightbackground=BORDER, highlightthickness=1)
        self.panel.pack_propagate(False)
        tk.Label(self.panel, text="Maeve", bg=RAIL, fg=TEXT, font=(display_family, 23)).pack(pady=(17, 1))
        self.art_label = tk.Label(self.panel, bg=RAIL, fg=MUTED, font=(family, 9))
        self.canvas = tk.Canvas(self.panel, width=208, height=220, bg=WINDOW, highlightbackground=BORDER,
                                highlightthickness=1, cursor="hand2", takefocus=True)
        self.canvas.pack(pady=(8, 0))
        self.canvas.bind("<Button-1>", self.wave)
        self.canvas.bind("<Return>", self.wave)
        self.status = tk.StringVar(master=self.panel)
        tk.Label(self.panel, textvariable=self.status, bg=RAIL, fg=MUTED, font=(family, 10)).pack(pady=(10, 0))
        self.images = {}
        self.item = self.canvas.create_image(104, 110)
        self.shown_image = None
        self.phase = "idle"
        self.shown_phase = None
        self.phase_started = 0.0
        self.wave_started = None
        self.wave_frames = ()
        self.wave_fps = 0
        self.motion = None
        self.motion_clock = None
        self.pending_wave = False
        self.rig_art = False
        self.reduced_motion = False
        self.timer = None

    def load_clip(self, archive, prefix=""):
        names = sorted(name for name in archive.namelist() if name.startswith(prefix) and name.endswith(".png"))
        fps = int(archive.read(f"{prefix}fps.txt"))
        if len(names) < 2 or not 1 <= fps <= 60:
            raise ValueError("Invalid companion clip")
        frames = FrameStrip(self.panel, tuple(archive.read(name) for name in names))
        return frames, fps

    def load_art(self):
        if self.images:
            return
        try:
            with ZipFile(COMPANION) as archive:
                poses = {"think-enter", *(name for sequence in (IDLE, THINKING, WAVE) for name, _ in sequence)}
                self.images = {
                    name: tk.PhotoImage(master=self.panel, data=archive.read(f"{name}.png"), format="png")
                    for name in poses
                }
            self.rig_art = True
            for path in (STATE_STRIPS_60, STATE_STRIPS):
                try:
                    with ZipFile(path) as archive:
                        self.motion = PanelMotion({phase: self.load_clip(archive, f"{phase}/")
                                                   for phase in ("idle", "thinking")})
                        break
                except (OSError, KeyError, ValueError, BadZipFile, tk.TclError):
                    continue
            for path in (BECKON_STRIP_60, BECKON_STRIP, WAVE_STRIP):
                try:
                    with ZipFile(path) as archive:
                        self.wave_frames, self.wave_fps = self.load_clip(archive)
                        break
                except (OSError, KeyError, ValueError, BadZipFile, tk.TclError):
                    continue
            return
        except (OSError, KeyError, BadZipFile, tk.TclError):
            self.art_label.configure(text="Illustrated stand-in")
            self.art_label.pack(before=self.canvas)
        try:
            for pose in ("desk", "look", "blink", "wave", "wave-tilt"):
                path = ART / ("wrist/wrist-03.png" if pose == "wave-tilt" else f"{pose}.png")
                source = tk.PhotoImage(master=self.panel, file=str(path))
                crop = tk.PhotoImage(master=self.panel)
                crop.tk.call(str(crop), "copy", str(source), "-from", 276, 20, 692, 460, "-subsample", 2, 2)
                self.images[pose] = crop
        except tk.TclError:
            self.images.clear()
            crescent(self.canvas, 75, 76, 52, WINDOW)

    def show(self):
        self.load_art()
        if self.timer is None:
            self.tick()

    def hide(self):
        if self.timer is not None:
            self.panel.after_cancel(self.timer)
            self.timer = None
        self.wave_started = None
        self.shown_phase = None
        self.pending_wave = False
        self.motion_clock = None
        if self.motion:
            self.motion.reset()

    def wave(self, event=None):
        now = monotonic()
        if self.motion and self.wave_frames and not self.reduced_motion:
            if self.wave_started is None or now-self.wave_started >= len(self.wave_frames)/self.wave_fps:
                self.pending_wave = True
        else:
            self.wave_started = now
        return "break"

    def tick(self):
        now = monotonic()
        delta = min(.10, now-self.motion_clock) if self.motion_clock is not None else 0.
        self.motion_clock = now
        if self.shown_phase != self.phase:
            self.shown_phase = self.phase
            self.phase_started = now
        wave_elapsed = now - self.wave_started if self.wave_started is not None else float("inf")
        animate_wave = bool(self.wave_frames) and not self.reduced_motion
        wave_duration = len(self.wave_frames)/self.wave_fps if animate_wave else WAVE_DURATION
        waving = wave_elapsed < wave_duration
        thinking = self.phase == "thinking"
        motion_enabled = self.motion is not None and not self.reduced_motion
        if self.motion and not motion_enabled:
            self.motion.reset()
            self.pending_wave = False
        if self.images:
            if self.rig_art:
                pose = "think" if thinking else "idle"
                if not self.reduced_motion:
                    elapsed = now - self.phase_started
                    if waving:
                        pose = pose_at(WAVE, now - self.wave_started)
                    elif thinking:
                        pose = ("think-enter" if elapsed < THINK_ENTER else
                                pose_at(THINKING, (elapsed - THINK_ENTER) % THINK_DURATION))
                    else:
                        pose = pose_at(IDLE, elapsed % IDLE_DURATION)
            else:
                pose = "look"
                if not self.reduced_motion:
                    if waving:
                        pose = "wave" if now % 0.32 < 0.16 else "wave-tilt"
                    elif thinking:
                        pose = "desk" if now % 1.6 < 1.42 else "blink"
                    elif now % 5 < 0.16:
                        pose = "blink"
            image = self.images[pose]
            if motion_enabled and not waving:
                image, neutral = self.motion.step(self.phase, delta, self.pending_wave)
                if self.pending_wave and neutral:
                    self.pending_wave = False
                    self.wave_started = now
                    waving, wave_elapsed = True, 0.
            if waving and animate_wave:
                image = self.wave_frames[int(wave_elapsed*self.wave_fps)]
            if image is not self.shown_image:
                self.canvas.itemconfigure(self.item, image=image)
                self.shown_image = image
            label = "Thinking…" if thinking else "Hi there." if waving else "Click to wave"
            if self.status.get() != label:
                self.status.set(label)
        rate = self.wave_fps if waving and animate_wave else self.motion.clips[self.motion.phase][1] if motion_enabled else 0
        self.timer = self.panel.after(15 if rate > 30 else 30 if rate else 85, self.tick)
