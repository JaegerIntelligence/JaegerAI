"""Interactive Mini Maeve layer for an unobstructed Tk canvas."""
import jaeger_brand as _jaeger_brand; _jaeger_brand.install()  # JaegerAI: her name and colors

from collections import OrderedDict
from dataclasses import dataclass
from math import ceil, floor, isfinite
from random import Random
import sys
from threading import Thread
from time import monotonic
import tkinter as tk


MARGIN = 8
DISPLAY_SIZE = 128
DEFAULT_POSITION = (0.67, 1.0)
AMBIENT = ("blink", "look_up", "look_down", "wave", "read", "drink", "plush", "stretch", "game")
FOREGROUND_REACTIONS = ("celebrate", "error", "wake", "wave")
DIRECTIONAL_WALKS = ("walk_left", "walk_right")
JUMP_POSES = ("jump_prepare", "jump", "land")
JUMP_MAX_DISTANCE = 110
JUMP_MIN_AIRTIME = .44
JUMP_MAX_AIRTIME = .55
CLIMB_POSES = ("climb", "climb_top", "descend")
BENCH_POSES = ("bench_down", "bench_rest", "bench_up", "idle", "start_left", "stop_right")
BENCH_APPROACH = .9
NAP_POSES = ("doze", "sleep", "wake")
NAP_IDLE_SECONDS = 70
PRESENTATION_FPS = 24


def presentation_elapsed(elapsed):
    return floor(max(0, elapsed) * PRESENTATION_FPS + 1e-8) / PRESENTATION_FPS


def warm_motion_assets(assets):
    warm = getattr(assets, "warm_motion", None)
    if warm is None or not getattr(assets, "samples24", {}):
        return

    def decode():
        try:
            warm()
        except (OSError, ValueError):
            return

    Thread(target=decode, name="Mini Maeve animation art", daemon=True).start()


def presentation_delay(elapsed, remaining=float("inf")):
    next_frame = presentation_elapsed(elapsed) + 1 / PRESENTATION_FPS
    return max(1, ceil(min(remaining, next_frame - elapsed) * 1000))


def motion_sample(assets, tag, elapsed, *, progress=None, loop=False):
    samples = getattr(assets, "samples24", {}).get(tag)
    if not samples:
        return None, None
    if loop:
        duration = sum(assets.duration(index) for index in assets.tags[tag]) / 1000
        elapsed %= duration
    offset = (floor(max(0, elapsed) * PRESENTATION_FPS + 1e-8) if progress is None
              else floor(max(0, progress) * len(samples)))
    offset = min(len(samples) - 1, offset)
    return samples[offset], offset


def timed_motion_sample(assets, tag, elapsed, duration=None, *, next_tag=None, previous_tag=None,
                        progress=None, loop=False):
    transitions = getattr(assets, "transitions24", {})
    entry = transitions.get(f"{previous_tag}>{tag}", ()) if previous_tag and previous_tag != tag else ()
    exit = transitions.get(f"{tag}>{next_tag}", ()) if next_tag and next_tag != tag else ()
    offset = floor(max(0, elapsed) * PRESENTATION_FPS + 1e-8)
    entry_count, exit_count = len(entry), len(exit)
    if duration is not None and isfinite(duration):
        slots = max(1, ceil(duration * PRESENTATION_FPS - 1e-8))
        entry_count = min(entry_count, (slots - 1) // 2 if exit else slots - 1)
        exit_count = min(exit_count, slots - entry_count - 1)
        if offset < entry_count:
            return entry[offset * len(entry) // entry_count]
        if exit_count and offset >= slots - exit_count:
            return exit[min(len(exit) - 1, (offset - slots + exit_count) * len(exit) // exit_count)]
    elif offset < entry_count:
        return entry[offset]
    return motion_sample(assets, tag, elapsed, progress=progress, loop=loop)[0]


def windows_fullscreen():
    if sys.platform != "win32":
        return False
    from ctypes import Structure, byref, c_int, sizeof, windll
    from ctypes.wintypes import DWORD, HMONITOR, HWND, POINT, RECT, UINT

    state = c_int()
    if windll.shell32.SHQueryUserNotificationState(byref(state)) != 0:
        return False
    if state.value in (3, 4):
        return True
    if state.value != 2:
        return False

    # The shell's busy state can outlive a fullscreen window. Check its geometry.
    class MonitorInfo(Structure):
        _fields_ = [("size", DWORD), ("monitor", RECT), ("work", RECT), ("flags", DWORD)]

    user = windll.user32
    user.GetForegroundWindow.restype = HWND
    user.MonitorFromWindow.argtypes = HWND, UINT
    user.MonitorFromWindow.restype = HMONITOR
    window = user.GetForegroundWindow()
    if not window:
        return False
    client, origin = RECT(), POINT()
    monitor = user.MonitorFromWindow(window, 2)
    info = MonitorInfo(size=sizeof(MonitorInfo))
    if not (user.GetClientRect(HWND(window), byref(client)) and user.ClientToScreen(HWND(window), byref(origin))
            and user.GetMonitorInfoW(HMONITOR(monitor), byref(info))):
        return False
    actual = origin.x, origin.y, origin.x + client.right, origin.y + client.bottom
    display = info.monitor.left, info.monitor.top, info.monitor.right, info.monitor.bottom
    return all(abs(a - b) <= 2 for a, b in zip(actual, display))


@dataclass
class Route:
    clip: str
    origin: tuple[float, float]
    destination: tuple[float, float]
    started: float
    seconds: float
    opening: str | None = None
    closing: str | None = None
    closing_seconds: float = 0.0
    opening_seconds: float = 0.0
    jump_height: float = 0.0

    def phase(self, now):
        if now < self.started:
            return self.opening
        if now < self.started + self.seconds:
            return self.clip
        if now < self.started + self.seconds + self.closing_seconds:
            return self.closing
        return None

    def progress_at(self, now):
        return min(1.0, max(0.0, (now - self.started) / self.seconds))

    def lift_at(self, now, size):
        progress = self.progress_at(now)
        height = min(28, max(14, self.jump_height * size)) if self.jump_height else 0
        return 4 * height * progress * (1 - progress)

    def sample(self, now, y_range):
        progress = self.progress_at(now)
        if progress == 1:
            return self.destination
        x, y = (
            start + (end - start) * progress
            for start, end in zip(self.origin, self.destination)
        )
        if self.clip == "jump" and not self.jump_height and y_range:
            height = min(0.8, 34 / y_range)
            y = max(0.0, y - 4 * height * progress * (1 - progress))
        return x, y


@dataclass(frozen=True)
class BenchSequence:
    started: float
    beats: tuple
    nap: bool = False
    departure: tuple = ()
    climbing: bool = False

    def beat_at(self, now):
        elapsed = max(0.0, now - self.started)
        for index, (clip, seconds, start, end) in enumerate(self.beats):
            if elapsed < seconds:
                next_clip = self.beats[index + 1][0] if index + 1 < len(self.beats) else None
                return clip, elapsed, seconds, start, end, next_clip
            elapsed -= seconds
        return None

    def sample(self, now):
        beat = self.beat_at(now)
        if beat:
            clip, elapsed, seconds, start, end, _ = beat
            return clip, start + (end - start) * elapsed / seconds
        return None, 0.0


class MiniCompanion:
    """Place animated, alpha-hit-tested sprite frames over one safe canvas."""

    def __init__(self, parent, assets, get_settings, save_setting, preview=lambda: None, chat=lambda: None):
        self.parent = parent
        self.assets = assets
        self.get_settings = get_settings
        self.save_setting = save_setting
        self.preview = preview
        self.chat = chat
        self.host = None
        self.item = None
        self.bubble = ()
        self.menu = None
        self.bindings = []
        self.timer = None
        self.closed = False
        self.cache = OrderedDict()
        self.frame_key = None
        self.frame_rect = None
        self.frame_mask = None
        self.point = DEFAULT_POSITION
        self.saved_point = None
        self.bounds = None
        self.origin = (MARGIN, MARGIN)
        self.floor_path = None
        self.bench_path = None
        self.climb_path = None
        self.climb_targets = None
        self.bench_target = None
        self.bench = None
        self.bench_progress = 0.0
        self.bench_bounds = self._visible_bounds(BENCH_POSES)
        self.nap_bounds = self._visible_bounds((*BENCH_POSES, *NAP_POSES))
        self.walk_bounds = self._visible_bounds(DIRECTIONAL_WALKS)
        self.jump_bounds = self._visible_bounds(JUMP_POSES)
        climb_frames = self.assets.tags.get("climb", ())
        self.climb_bounds = tuple(self._frame_bounds(index) for index in climb_frames) if (
            len(climb_frames) == 4 and len(self.assets.tags.get("descend", ())) == 4
            and "climb_top" in self.assets.tags) else ()
        self.size = 0
        self.flipped = False
        self.activity = "idle"
        self.clip = None
        self.clip_started = 0.0
        self.clip_previous = None
        self.frame = 0
        self.deadline = 0.0
        self.reaction = None
        self.route = None
        self.press = None
        self.hover = False
        self.random = Random()
        self.idle_deadline = monotonic() + 8
        self.last_input = monotonic()
        self.settings = {}
        self.bottom_inset = 0
        self.cursor = ""
        self.fullscreen = False
        self.fullscreen_check = 0.0
        self.motion_warming = False

    def _visible_bounds(self, tags):
        if not all(tag in self.assets.tags for tag in tags):
            return None
        indices = {index for tag in tags for index in self.assets.tags[tag]}
        boxes = [self._frame_bounds(index) for index in indices]
        return tuple(choose(box[edge] for box in boxes) for edge, choose in enumerate((min, min, max, max)))

    def _frame_bounds(self, index):
        alpha = self.assets.frames[index].getchannel("A")
        return alpha.point(lambda value: 255 if value >= 24 else 0).getbbox()

    def attach(self, host, *, bottom_inset=0, floor_path=None, bench_path=None, climb_path=None):
        if self.closed:
            return
        if self.host is host:
            if (self.bottom_inset, self.floor_path, self.bench_path, self.climb_path) != (
                    bottom_inset, floor_path, bench_path, climb_path):
                self.bottom_inset = bottom_inset
                self.floor_path = floor_path
                self.bench_path = bench_path
                self.climb_path = climb_path
                self._layout()
            return
        self.detach()
        self.host = host
        self.bottom_inset = bottom_inset
        self.floor_path = floor_path
        self.bench_path = bench_path
        self.climb_path = climb_path
        self.cursor = host.cget("cursor")
        self.item = host.create_image(0, 0, anchor="nw", state="hidden")
        self.bindings = [
            (sequence, host.bind(sequence, handler, add=True))
            for sequence, handler in (
                ("<Configure>", self._layout), ("<Map>", self._layout), ("<Unmap>", self._hide),
                ("<Destroy>", self._host_destroyed), ("<Motion>", self._motion), ("<Leave>", self._leave),
                ("<ButtonPress-1>", self._press), ("<B1-Motion>", self._drag),
                ("<ButtonRelease-1>", self._release), ("<Button-3>", self._menu),
            )
        ]
        self.refresh_settings()

    def detach(self):
        self._hide()
        if self.host is not None:
            try:
                if self.menu is not None:
                    self.menu.destroy()
                for sequence, binding in self.bindings:
                    self.host.unbind(sequence, binding)
                self.host.delete(self.item)
            except tk.TclError:
                pass
        self.host, self.item = None, None
        self.menu = None
        self.bindings.clear()
        self.bounds = None
        self.floor_path = None
        self.bench_path = self.bench_target = None
        self.climb_path = self.climb_targets = None
        self.point = self.saved_point or DEFAULT_POSITION
        self.clip = None
        self.timer = None

    def close(self):
        self.detach()
        self.closed = True

    def set_activity(self, tag):
        if tag == self.activity:
            return
        self.activity = tag
        if self.bench:
            self.last_input = monotonic()
            if tag != "idle":
                self.wake_up()
            return
        self._cancel_route()
        self.note_input()
        if tag != "idle" and self.clip not in FOREGROUND_REACTIONS:
            self.reaction = None
            self._clear_bubble()
        if self.reaction is None:
            self._set_clip(self._activity_clip(), self.last_input)
        self._redraw()

    def note_input(self):
        now = monotonic()
        waking = self.clip in ("sleep", "lounge", "sleepy") and now - self.last_input > 60
        self.last_input = now
        if waking:
            self.notify("wake")

    def notify(self, tag):
        if self.wake_up():
            return
        if tag in self.assets.tags and self.host is not None and self._enabled():
            self._react(tag)

    def refresh_settings(self):
        was_autonomous = self.settings.get("autonomy", True)
        values = self.get_settings()
        self.settings = values if isinstance(values, dict) else vars(values)
        if not self.motion_warming and self._enabled() and not self.settings.get("reduced_motion", False):
            warm_motion_assets(self.assets)
            self.motion_warming = True
        saved = self.settings.get("position")
        if saved != self.saved_point:
            self.saved_point = saved
            self.point = saved or DEFAULT_POSITION
            self._cancel_route()
            self._cancel_bench()
        if ((was_autonomous and not self.settings.get("autonomy", True)) or self.settings.get("reduced_motion", False)
                or (self.route and self.route.clip in ("climb", "descend") and not self.settings.get("climb", True))):
            self._cancel_route()
        if self.settings.get("reduced_motion", False):
            self.reaction = None
            self._cancel_bench()
            self._clear_bubble()
        if self.reaction is None and self.route is None and self.bench is None:
            self._set_clip(self._activity_clip(), monotonic())
        self._layout()

    def reset_position(self):
        self._cancel_route()
        self._cancel_bench()
        self.point = DEFAULT_POSITION
        self.saved_point = None
        self.save_setting("position", None)
        self._redraw()

    def _cancel_bench(self):
        if self.bench and self.bench.nap:
            now = monotonic()
            self.last_input = now
            self._set_clip(self._activity_clip(), now)
        self.bench = None

    def _cancel_route(self):
        if self.route and self.route.jump_height:
            self.flipped = False
            self._set_clip(self._activity_clip(), monotonic())
        self.route = None

    def _enabled(self):
        return not self.closed and self.settings.get("enabled", False)

    def _mounted(self):
        return self.host is not None and self._enabled() and self.bounds is not None and self.host.winfo_viewable()

    def _activity_clip(self):
        if self.settings.get("reduced_motion", False):
            return "idle"
        if self.activity == "speak" and not self.settings.get("voice", True):
            return "idle"
        return self.activity

    def _layout(self, _event=None):
        if self.host is None or not self._enabled() or not self.host.winfo_viewable():
            self._hide()
            return
        view_width, view_height = self.host.winfo_width(), self.host.winfo_height()
        width = view_width - 2 * MARGIN
        height = view_height - 2 * MARGIN - self.bottom_inset
        default_size = DISPLAY_SIZE
        if self.floor_path:
            floor, start, end = self.floor_path(view_width, view_height)
            ax, ay = (coordinate / self.assets.native_size for coordinate in self.assets.anchor)
            fit = min(width, int((floor - MARGIN) / ay), int((view_height - floor) / (1 - ay)))
            if self.bench_path and view_width <= view_height:
                # The same projection keeps standing and seated poses at room scale.
                default_size = self.bench_path(view_width, view_height)[2]
        else:
            fit = min(width, height)
        if fit < 56:
            self.bounds = None
            self._hide()
            return
        preferred = round(default_size * self.settings.get("scale", 1))
        size = min(fit, preferred)
        if size != self.size:
            self.size = size
            self.cache.clear()
        if self.floor_path:
            left = min(width - size + MARGIN, max(MARGIN, start - round(ax * size)))
            right = max(left, min(width - size + MARGIN, end - round(ax * size)))
            self.origin = left, floor - round(ay * size)
            self.bounds = right - left, 0
        else:
            self.origin = MARGIN, MARGIN
            self.bounds = width - size, height - size
        if self.route and self.route.jump_height and not self._jump_fits(self.route):
            self._cancel_route()
        self.bench_target = self._bench_fit(view_width, view_height, nap=bool(self.bench and self.bench.nap))
        self.climb_targets = self._climb_fit(view_width, view_height)
        if self.bench and not (self.climb_targets if self.bench.climbing else self.bench_target):
            self._cancel_bench()
            self.bench_target = self._bench_fit(view_width, view_height)
            self._set_clip(self._activity_clip(), monotonic(), restart=True)
        self._redraw()

    def _climb_fit(self, width, height):
        if (width > height or not self.climb_path or not self.climb_bounds
                or not self.walk_bounds or not self.settings.get("climb", True)):
            return None
        targets = self.climb_path(width, height)
        if (all(self._within_room(position, bounds, width, height)
                for position, bounds in zip(targets, self.climb_bounds))
                and self._within_room(targets[0], self.walk_bounds, width, height)):
            return targets
        return None

    def _climb_position(self, phase=None):
        if phase is not None and self.clip in ("climb", "descend"):
            first = min(len(self.climb_targets) - 2, floor(phase))
            fraction = phase - first
            return tuple(round(start + (end - start) * fraction)
                         for start, end in zip(self.climb_targets[first], self.climb_targets[first + 1]))
        if self.clip == "climb":
            return self.climb_targets[self.frame]
        if self.clip == "descend":
            return self.climb_targets[-1 - self.frame]
        if self.clip == "climb_top":
            return self.climb_targets[-1]
        return self._bench_position(self.bench_progress, self.climb_targets[0])

    def _bench_fit(self, width, height, *, nap=False):
        bounds = self.nap_bounds if nap else self.bench_bounds
        if not self.bench_path or not bounds or not self.walk_bounds:
            return None
        target = self.bench_path(width, height)
        entry = self._bench_entry(target)
        if self._within_room(target, bounds, width, height) and self._within_room(
                self._bench_position(entry, target), self.walk_bounds, width, height):
            return target
        return None

    def _bench_entry(self, target):
        origin = self._bench_position(0, target)[0]
        travel = max(1, target[0] - origin)
        return max(0, min(BENCH_APPROACH, 1 - 18 * target[2] / (DISPLAY_SIZE * travel)))

    def _within_room(self, position, bounds, width, height):
        x, y, size = position
        ax, ay = self.assets.anchor
        scale = size / self.assets.native_size
        left, top, right, bottom = bounds
        return (x + (left - ax) * scale >= 0 and y + (top - ay) * scale >= 0
                and x + (right - ax) * scale <= width and y + (bottom - ay) * scale <= height)

    def _bench_position(self, progress, target):
        x, y = (origin + round(value * extent)
                for origin, value, extent in zip(self.origin, self.point, self.bounds))
        ax, ay = (round(value * self.size / self.assets.native_size) for value in self.assets.anchor)
        depth = max(0, progress * 2 - 1)
        return (round(x + ax + (target[0] - x - ax) * progress),
                round(y + ay + (target[1] - y - ay) * depth),
                round(self.size + (target[2] - self.size) * depth))

    def _host_destroyed(self, event):
        if event.widget is self.host:
            self.detach()

    def _cancel_timer(self):
        if self.timer is not None:
            self.parent.after_cancel(self.timer)
            self.timer = None

    def _hide(self, _event=None):
        self._cancel_timer()
        self._cancel_route()
        self.press = self.reaction = None
        self._cancel_bench()
        self.clip = None
        if self.host is not None:
            try:
                if self.menu is not None:
                    self.menu.unpost()
                self._leave()
                self._clear_bubble()
                self.host.itemconfigure(self.item, state="hidden", image="")
            except tk.TclError:
                pass
        self.cache.clear()
        self.frame_key = self.frame_rect = self.frame_mask = None

    def _set_clip(self, clip, now, *, restart=False):
        clip = clip if clip in self.assets.tags else "idle"
        if clip == self.clip and not restart:
            return
        self.clip_previous = self.clip if self.clip != clip else None
        self.clip = clip
        self.clip_started = now
        self.frame = 0
        self.deadline = now + self._frame_seconds()
        self._prescale(clip)

    def _prescale(self, clip):
        prescale = getattr(self.assets, "prescale", None)
        if prescale is None or not self.size or self.closed:
            return
        indices = getattr(self.assets, "samples24", {}).get(clip) or self.assets.tags.get(clip, ())
        if len(indices) > 1:
            request = tuple(indices), self.size, self.flipped, self.settings.get("opacity", 1.0)
            Thread(target=prescale, args=request, name="Mini Maeve frames", daemon=True).start()

    def _frame_seconds(self):
        index = self.assets.tags[self.clip][self.frame]
        return self.assets.duration(index) / (self.settings.get("speed", 1.0) * 1000)

    def _in_fullscreen(self, now):
        if not self.settings.get("pause_fullscreen", True):
            return False
        if now >= self.fullscreen_check:
            self.fullscreen = bool(self.parent.attributes("-fullscreen")) or windows_fullscreen()
            self.fullscreen_check = now + .6
        return self.fullscreen

    def _redraw(self):
        self._cancel_timer()
        self._tick()

    def _tick(self):
        self.timer = None
        if not self._mounted():
            return
        now = monotonic()
        draw_at = now
        sample = sample_offset = None
        deadline24 = None
        paused = self.settings.get("reduced_motion", False)
        if self._in_fullscreen(now):
            if self.frame_key is not None:
                self._hide()
            self.timer = self.parent.after(600, self._tick)
            return
        if self.clip is None or paused:
            self._set_clip(self._activity_clip(), now)
        if not paused:
            phase_elapsed = None
            phase_length = float("inf")
            next_clip = previous_clip = None
            normalize = False
            if self.bench:
                beat = self.bench.beat_at(now)
                if beat is None:
                    self.bench = None
                    self.idle_deadline = max(self.idle_deadline, now + 2)
                    self._set_clip(self._activity_clip(), now, restart=True)
                    self.clip_previous = None
                else:
                    phase, phase_elapsed, phase_length, start, end, next_clip = beat
                    self._set_clip(phase, now)
                    if next_clip is None and isfinite(phase_length):
                        next_clip = self._activity_clip()
                    presentation = (presentation_elapsed(phase_elapsed)
                                    if getattr(self.assets, "samples24", {}).get(phase) else phase_elapsed)
                    self.bench_progress = start + (end - start) * presentation / phase_length
            if self.reaction is not None and now >= self.reaction:
                self.reaction = None
                self._clear_bubble()
                self._set_clip(self._activity_clip(), now)
                self.clip_previous = None
            if self.route is not None:
                route = self.route
                phase = route.phase(now)
                if phase is not None:
                    self._set_clip(phase, now)
                    if phase == route.opening:
                        phase_elapsed = now - (route.started - route.opening_seconds)
                        phase_length = route.opening_seconds
                        next_clip, previous_clip = route.clip, self.clip_previous
                    elif phase == route.clip:
                        phase_elapsed, phase_length = now - route.started, route.seconds
                        next_clip = route.closing or self._activity_clip()
                    else:
                        phase_elapsed = now - (route.started + route.seconds)
                        phase_length = route.closing_seconds
                        next_clip = self._activity_clip()
                    if getattr(self.assets, "samples24", {}).get(phase):
                        draw_at = now - phase_elapsed + presentation_elapsed(phase_elapsed)
                    self.point = route.sample(draw_at, self.bounds[1])
                    if route.jump_height:
                        self.frame = self._jump_frame(route, phase, draw_at)
                        normalize = True
                else:
                    self.point = route.destination
                    directional = self.route.clip in DIRECTIONAL_WALKS
                    jumped = bool(self.route.jump_height)
                    arrival = {"jump": "land", "climb": "sit", "descend": "land"}.get(self.route.clip)
                    self.route = None
                    if directional or jumped or not self._react(
                            arrival or self.random.choice(("turn", "peek", "lean")), redraw=False):
                        self.flipped = False
                        self._set_clip(self._activity_clip(), now, restart=True)
                        self.clip_previous = None
                    if directional or jumped:
                        self.idle_deadline = max(self.idle_deadline, now + (.55 if jumped else .27))
            if (self.activity == "idle" and self.reaction is None and self.route is None and self.bench is None
                    and self.press is None and not self.hover and now >= self.idle_deadline):
                self._ambient(now)
            if now >= self.deadline and not (self.route and self.route.jump_height):
                frames = self.assets.tags[self.clip]
                self.frame = (self.frame + 1) % len(frames)
                interval = self._frame_seconds()
                if self.clip in ("idle", "sleep") and now - self.last_input > 20:
                    interval = max(.2, interval)
                self.deadline = now + interval
            if getattr(self.assets, "samples24", {}).get(self.clip):
                elapsed = max(0, now - self.clip_started) if phase_elapsed is None else max(0, phase_elapsed)
                displayed = presentation_elapsed(elapsed)
                loop = (self.clip in (*DIRECTIONAL_WALKS, "idle", "sleep", "bench_rest")
                        or (self.bench is None and self.route is None and self.reaction is None))
                speed = self.settings.get("speed", 1.0)
                progress = displayed / phase_length if normalize and phase_length > 0 else None
                sample, sample_offset = motion_sample(
                    self.assets, self.clip, displayed * speed, progress=progress, loop=loop,
                )
                if phase_elapsed is None:
                    previous_clip = self.clip_previous
                    if self.reaction:
                        phase_length = self.reaction - self.clip_started
                        next_clip = self._activity_clip()
                if previous_clip or next_clip:
                    sample = timed_motion_sample(
                        self.assets, self.clip, displayed * speed, phase_length * speed,
                        previous_tag=previous_clip, next_tag=next_clip, progress=progress, loop=loop,
                    )
                remaining = min(phase_length - elapsed, (self.reaction - now) if self.reaction else float("inf"))
                deadline24 = presentation_delay(elapsed, remaining)
        self._draw(draw_at, sample, sample_offset)
        if paused:
            if self.settings.get("pause_fullscreen", True):
                self.timer = self.parent.after(600, self._tick)
            return
        if deadline24 is not None:
            remaining = max(1, deadline24 - floor((monotonic() - now) * 1000))
            self.timer = self.parent.after(remaining, self._tick)
            return
        if self.route and self.route.jump_height:
            deadline = now + 1 / 60
        elif self.route or (self.bench and self.clip in DIRECTIONAL_WALKS):
            deadline = min(self.deadline, now + 1 / 60)
        else:
            deadline = min(self.deadline, self.reaction) if self.reaction else self.deadline
            if self.bench and self.clip != "sleep":
                deadline = min(deadline, now + .025)
        self.timer = self.parent.after(max(1, round((deadline - now) * 1000)), self._tick)

    def _draw(self, now, sample=None, sample_offset=None):
        from PIL import ImageTk

        x, y = (origin + round(value * extent)
                for origin, value, extent in zip(self.origin, self.point, self.bounds))
        size = self.size
        if self.route and self.route.jump_height:
            y -= round(self.route.lift_at(now, size))
        if self.bench:
            phases = getattr(self.assets, "climb_phases24", {}).get(self.clip, ())
            phase = phases[sample_offset] if sample_offset is not None and sample_offset < len(phases) else None
            ax, ay, size = (self._climb_position(phase) if self.bench.climbing
                            else self._bench_position(self.bench_progress, self.bench_target))
            x, y = (ax - round(self.assets.anchor[0] * size / self.assets.native_size),
                    ay - round(self.assets.anchor[1] * size / self.assets.native_size))
        index = self.assets.tags[self.clip][self.frame] if sample is None else sample
        frame_request = (index, size, self.flipped, self.settings.get("opacity", 1.0))
        key = (getattr(self.assets, "mode", None), *frame_request)
        cached = self.cache.get(key)
        if cached is None:
            source = self.assets.frame(*frame_request)
            alpha = source.getchannel("A")
            bounds = alpha.point(lambda value: 255 if value > 24 else 0).getbbox()
        else:
            photo, alpha, bounds = cached
        if sample is not None and bounds is not None:
            left, top, right, bottom = bounds
            if (x + left < 0 or y + top < 0
                    or x + right > self.host.winfo_width() or y + bottom > self.host.winfo_height()):
                self._draw(now)
                return
        if cached is None:
            photo = ImageTk.PhotoImage(source, master=self.host)
            self.cache[key] = photo, alpha, bounds
            if len(self.cache) > max(1, min(120, 6_000_000 // (size * size))):
                self.cache.popitem(last=False)
        if key != self.frame_key or cached is None:
            self.frame_mask = alpha
            self.cache.move_to_end(key)
            self.host.itemconfigure(self.item, state="normal", image=photo)
            self.host.tag_raise(self.item)
            self.frame_key = key
        self.host.coords(self.item, x, y)
        self.frame_rect = x, y, size

    def _react(self, clip, *, redraw=True):
        if self.bench or clip not in self.assets.tags or self.settings.get("reduced_motion", False):
            return False
        self._cancel_route()
        now = monotonic()
        self._set_clip(clip, now, restart=True)
        length = sum(self.assets.duration(frame) for frame in self.assets.tags[clip]) / 1000
        self.reaction = now + max(0.22, length / self.settings.get("speed", 1.0))
        if redraw:
            self._redraw()
        return True

    def _ambient(self, now):
        frequency = self.settings.get("frequency", 1.0)
        self.idle_deadline = now + self.random.uniform(6, 11) / frequency
        if not self.settings.get("autonomy", True):
            return
        if now - self.last_input > NAP_IDLE_SECONDS and self.nap_on_bench(redraw=False):
            return
        if self.has_directional_walk():
            self._start_directional_walk(now)
            return
        if now - self.last_input > NAP_IDLE_SECONDS:
            self._set_clip("sleep", now)
            return
        if self.random.random() < .6 and self._start_route(now):
            return
        self._react(self.random.choice(AMBIENT), redraw=False)

    def has_directional_walk(self):
        return all(tag in self.assets.tags for tag in DIRECTIONAL_WALKS)

    def walk_across(self):
        if self.bench or not self._mounted() or self.activity != "idle" or self.settings.get("reduced_motion", False):
            return
        now = monotonic()
        turn_to = None
        if self.route is not None:
            movement = self.route.phase(now)
            if movement not in DIRECTIONAL_WALKS:
                return
            self.point = self.route.sample(now, self.bounds[1])
            turn_to = "right" if movement == "walk_left" else "left"
        if self._start_directional_walk(now, turn_to=turn_to):
            self._redraw()

    def _available_bench_target(self, *, nap=False):
        if not self._can_start_bench_activity():
            return None
        return self._bench_fit(self.host.winfo_width(), self.host.winfo_height(), nap=nap)

    def _jump_fits(self, route):
        if not self.floor_path or not self.jump_bounds:
            return False
        travel = self.bounds[0] * abs(route.destination[0] - route.origin[0])
        minimum = min(44, max(28, self.size * 31 / DISPLAY_SIZE))
        if not minimum - 1e-6 <= travel <= JUMP_MAX_DISTANCE + 1e-6:
            return False

        left, top, right, bottom = self.jump_bounds
        native = self.assets.native_size
        bounds = ((native - right, top, native - left, bottom)
                  if route.destination[0] < route.origin[0] else self.jump_bounds)
        ax, ay = (round(value * self.size / native) for value in self.assets.anchor)
        floor = self.origin[1] + ay
        lift = round(route.lift_at(route.started + route.seconds / 2, self.size))
        width, height = self.host.winfo_width(), self.host.winfo_height()
        if width > height:
            return False
        return all(
            self._within_room((self.origin[0] + round(point[0] * self.bounds[0]) + ax, y, self.size),
                              bounds, width, height)
            for point in (route.origin, route.destination) for y in (floor, floor - lift)
        )

    def _plan_jump(self, now):
        if not self.floor_path or not self.jump_bounds or self.press or not self._can_start_bench_activity():
            return None
        runway = self.bounds[0]
        if runway <= 0:
            return None
        x, y = self.point
        desired = min(JUMP_MAX_DISTANCE, 88 * self.size / DISPLAY_SIZE)
        speed = self.settings.get("speed", 1.0)
        opening = self._clip_seconds("jump_prepare")
        flight = min(JUMP_MAX_AIRTIME / speed, max(JUMP_MIN_AIRTIME / speed, self._clip_seconds("jump")))
        closing = self._clip_seconds("land")
        opportunities = ((1, (1 - x) * runway), (-1, x * runway))
        for direction, available in sorted(opportunities, key=lambda item: item[1], reverse=True):
            distance = min(desired, available)
            destination = (min(1.0, max(0.0, x + direction * distance / runway)), y)
            rise = min(20 / DISPLAY_SIZE, .38 * distance / self.size)
            route = Route("jump", self.point, destination, now + opening, flight, "jump_prepare", "land", closing,
                          opening_seconds=opening, jump_height=rise)
            if self._jump_fits(route):
                return route
        return None

    def _jump_frame(self, route, phase, now):
        if phase == route.opening:
            fraction = 1 + (now - route.started) / route.opening_seconds
        elif phase == route.clip:
            fraction = route.progress_at(now)
        else:
            fraction = (now - route.started - route.seconds) / route.closing_seconds
        timings = tuple(self.assets.duration(index) for index in self.assets.tags[phase])
        elapsed = max(0, fraction) * sum(timings)
        for offset, timing in enumerate(timings):
            elapsed -= timing
            if elapsed < 0:
                return offset
        return len(timings) - 1

    def jump_across(self):
        now = monotonic()
        route = self._plan_jump(now)
        if route is None:
            return False
        self.route = route
        self.last_input = now
        self.flipped = route.destination[0] < route.origin[0]
        self._clear_bubble()
        self._redraw()
        return True

    def _can_start_bench_activity(self):
        return (not self.bench and self._mounted() and self.activity == "idle"
                and not self.route and not self.reaction and not self.settings.get("reduced_motion", False))

    def climb_bench(self):
        if not self.climb_targets or not self._can_start_bench_activity():
            return False
        target = self.climb_targets[0]
        origin, _, _ = self._bench_position(0, target)
        speed = self.settings.get("speed", 1.0)
        travel = abs(target[0] - origin) * DISPLAY_SIZE / (100 * self.size * speed)
        approach = (
            ("start_right", self._clip_seconds("start_right"), 0, 0),
            ("walk_right", travel, 0, 1),
            ("stop_right", self._clip_seconds("stop_right"), 1, 1),
        ) if travel > .08 else ()
        climb = tuple((clip, self._clip_seconds(clip), 1, 1) for clip in CLIMB_POSES)
        departure = (
            ("start_left", self._clip_seconds("start_left"), 1, 1),
            ("walk_left", travel, 1, 0),
            ("stop_left", self._clip_seconds("stop_left"), 0, 0),
        ) if approach else ()
        self.last_input = monotonic()
        self.flipped = False
        self.bench = BenchSequence(self.last_input, approach + climb + departure, climbing=True)
        self._redraw()
        return True

    def nap_on_bench(self, *, redraw=True):
        return self.use_bench(nap=True, redraw=redraw)

    def use_bench(self, *, nap=False, redraw=True):
        target = self._available_bench_target(nap=nap)
        if target is None:
            return False
        self.bench_target = target
        origin, _, _ = self._bench_position(0, self.bench_target)
        speed = self.settings.get("speed", 1.0)
        travel = max(.3, abs(self.bench_target[0] - origin) * DISPLAY_SIZE / (100 * self.size * speed))
        a = self._bench_entry(self.bench_target)
        approach = (
            ("start_right", self._clip_seconds("start_right"), 0, 0),
            ("walk_right", travel, 0, a),
            ("stop_right", self._clip_seconds("stop_right"), a, 1),
            ("bench_down", self._clip_seconds("bench_down"), 1, 1),
        )
        departure = (
            ("bench_up", self._clip_seconds("bench_up"), 1, 1),
            ("start_left", self._clip_seconds("start_left"), 1, a),
            ("walk_left", travel, a, 0),
            ("stop_left", self._clip_seconds("stop_left"), 0, 0),
        )
        self.flipped = False
        now = monotonic()
        if nap:
            rest = (("doze", self._clip_seconds("doze"), 1, 1), ("sleep", float("inf"), 1, 1))
            self.bench = BenchSequence(now, (*approach, *rest), nap=True, departure=departure)
        else:
            self.bench = BenchSequence(now, (*approach, ("bench_rest", 1.7 / speed, 1, 1), *departure))
        if redraw:
            self._redraw()
        return True

    def wake_up(self):
        bench = self.bench
        if not bench or not bench.departure or not self._mounted():
            return False
        now = monotonic()
        phase, _ = bench.sample(now)
        if phase in ("doze", "sleep"):
            wake = ("wake", self._clip_seconds("wake"), 1, 1)
            self.bench = BenchSequence(now, (wake, *bench.departure), nap=True)
        else:
            # Finish the walking or seating pose already in progress before turning back.
            self.bench = BenchSequence(bench.started, (*bench.beats[:-2], *bench.departure), nap=True)
        self.last_input = now
        self._redraw()
        return True

    def _start_directional_walk(self, now, *, turn_to=None):
        if not self.has_directional_walk() or self.bounds[0] < 24:
            return False
        x, y = self.point
        direction = turn_to or ("right" if x <= 0.5 else "left")
        edge = 1.0 if direction == "right" else 0.0
        clip = f"walk_{direction}"
        opening = f"turn_to_{direction}" if turn_to else f"start_{direction}"
        closing = f"stop_{direction}"
        opening_seconds = self._clip_seconds(opening)
        closing_seconds = self._clip_seconds(closing)
        speed = 100 * self.size / DISPLAY_SIZE * self.settings.get("speed", 1.0)
        seconds = max(.25, abs(edge - x) * self.bounds[0] / speed)
        self.flipped = False
        self.reaction = None
        self._clear_bubble()
        self._set_clip(opening if opening_seconds else clip, now, restart=True)
        self.route = Route(clip, self.point, (edge, y), now + opening_seconds, seconds,
                           opening, closing, closing_seconds, opening_seconds)
        return True

    def _clip_seconds(self, tag):
        return sum(self.assets.duration(index) for index in self.assets.tags.get(tag, ())) / (
            self.settings.get("speed", 1.0) * 1000)

    def _start_route(self, now):
        x, y = self.point
        width, height = self.bounds
        can_climb = self.settings.get("climb", True) and height >= 36
        if y < .95 and can_climb:
            clip, destination = "descend", (x, 1.0)
        elif can_climb and (x < .12 or x > .88) and self.random.random() < .5:
            clip, destination = "climb", (x, max(0.1, 1 - (self.size * .75) / height))
        elif width >= 38:
            clip = self.random.choice(("walk", "walk", "run", "jump") if height >= 24 else ("walk", "run"))
            destination = ((.1 if x > .5 else .9), y)
            if clip == "jump":
                direction = 1 if destination[0] > x else -1
                destination = (x + direction * min(abs(x - destination[0]), 62 / width), y)
        else:
            return False
        if clip not in self.assets.tags:
            return False
        dx = (destination[0] - x) * width
        travel = max(abs(dx), abs(destination[1] - y) * height)
        pixels_per_second = {"walk": 62, "run": 143, "jump": 110, "climb": 56, "descend": 73}[clip]
        duration = max(.25, travel / pixels_per_second / self.settings.get("speed", 1.0))
        if dx:
            self.flipped = dx < 0
        self._set_clip(clip, now, restart=True)
        self.route = Route(clip, self.point, destination, now, duration)
        return True

    def _hit(self, event):
        if self.frame_rect is None:
            return False
        x, y, size = self.frame_rect
        local = event.x - x, event.y - y
        return all(0 <= value < size for value in local) and self.frame_mask.getpixel(local) > 24

    def _motion(self, event):
        hover = self._hit(event)
        if hover == self.hover:
            return
        self.hover = hover
        self.host.configure(cursor="hand2" if hover else self.cursor)
        napping = self.bench and self.bench.nap
        jumping = self.route and self.route.jump_height
        if hover and self.press is None and not napping and not jumping and self.settings.get("gestures", True):
            self.note_input()
            if self.activity == "idle" and self.clip != "wake":
                self._react("curious")

    def _leave(self, _event=None):
        if self.hover:
            self.hover = False
            self.host.configure(cursor=self.cursor)

    def _press(self, event):
        if not self._hit(event):
            return None
        if self.bench:
            self.wake_up()
            return "break"
        x, y, _ = self.frame_rect
        self.press = (event.x, event.y, event.x - x, event.y - y)
        self._cancel_route()
        self.reaction = None
        self._clear_bubble()
        self.note_input()
        self._set_clip(self._activity_clip(), self.last_input)
        return "break"

    def _drag(self, event):
        if self.press is None or self.bounds is None:
            return None
        start_x, start_y, offset_x, offset_y = self.press
        if abs(event.x - start_x) <= 4 and abs(event.y - start_y) <= 4:
            return "break"
        self.point = tuple(
            min(1.0, max(0.0, (coordinate - offset - origin) / extent)) if extent else current
            for coordinate, offset, origin, extent, current in zip(
                (event.x, event.y), (offset_x, offset_y), self.origin, self.bounds, self.point)
        )
        self._redraw()
        return "break"

    def _release(self, event):
        if self.press is None:
            return None
        x, y, _, _ = self.press
        self.press = None
        if abs(event.x - x) > 4 or abs(event.y - y) > 4:
            self.saved_point = self.point
            self.save_setting("position", self.point)
        elif self.settings.get("gestures", True):
            if not self._react("wave") and self.settings.get("bubbles", False):
                self.reaction = monotonic() + 1
                self._redraw()
            if self.settings.get("bubbles", False):
                self._say_hello()
            if self.settings.get("sound", False):
                self.parent.bell()
        return "break"

    def _say_hello(self):
        self._clear_bubble()
        if self.frame_rect is None or self.reaction is None:
            return
        x, y, size = self.frame_rect
        center = min(self.host.winfo_width() - 28, max(28, x + size // 2))
        top = min(self.host.winfo_height() - 24, max(6, y - 20))
        rect = self.host.create_rectangle(center - 24, top, center + 24, top + 20,
                                          outline="#674760", fill="#24192c")
        text = self.host.create_text(center, top + 10, text="Hi!", fill="#f5def0", font=("Segoe UI", 9))
        self.bubble = rect, text

    def _clear_bubble(self):
        if self.bubble:
            self.host.delete(*self.bubble)
            self.bubble = ()

    def _menu(self, event):
        if not self._hit(event):
            return None
        if self.menu is None:
            self.menu = tk.Menu(self.host, tearoff=False)
        menu = self.menu
        menu.delete(0, "end")
        autonomous = self.settings.get("autonomy", True)
        menu.add_command(label="Pause movement" if autonomous else "Resume movement",
                         command=lambda: self.save_setting("autonomy", not autonomous))
        if self.has_directional_walk():
            reversing = self.route and self.route.phase(monotonic()) in DIRECTIONAL_WALKS
            menu.add_command(label="Turn around" if reversing else "Walk across", command=self.walk_across,
                             state="disabled" if self.bench else "normal")
        if self.floor_path and self.jump_bounds:
            can_jump = self._plan_jump(monotonic()) is not None
            menu.add_command(label="Jump across", command=self.jump_across, state="normal" if can_jump else "disabled")
        if self.bench_path and self.bench_bounds:
            can_sit = self._available_bench_target() is not None
            menu.add_command(label="Sit on bench", command=self.use_bench, state="normal" if can_sit else "disabled")
        if self.climb_path and self.climb_bounds:
            can_climb = self.climb_targets and self._can_start_bench_activity()
            menu.add_command(label="Climb onto bench", command=self.climb_bench,
                             state="normal" if can_climb else "disabled")
        if self.bench_path and self.nap_bounds:
            if self.bench and self.bench.departure:
                menu.add_command(label="Wake up", command=self.wake_up)
            else:
                can_nap = self._available_bench_target(nap=True) is not None
                menu.add_command(label="Nap on bench", command=self.nap_on_bench,
                                 state="normal" if can_nap else "disabled")
        if "wave" in self.assets.tags:
            menu.add_command(label="Wave", command=lambda: self.notify("wave"))
        menu.add_command(label="Focus chat", command=self.chat)
        menu.add_command(label="Reset position", command=self.reset_position)
        menu.add_command(label="Animation preview…", command=self.preview)
        menu.add_separator()
        menu.add_command(label="Hide Mini Maeve", command=lambda: self.save_setting("enabled", False))
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()
        return "break"
