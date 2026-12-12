"""Play approved Mini Maeve interactions inside illustrated Hub rooms."""
import jaeger_brand as _jaeger_brand; _jaeger_brand.install()  # JaegerAI: her name and colors

from collections import OrderedDict
from contextlib import closing
from dataclasses import dataclass
from hashlib import sha256
from math import ceil
import os
from pathlib import Path
from queue import Empty, SimpleQueue
import sqlite3
from threading import Thread
from time import monotonic
import tkinter as tk

from maeve_chat_room import ROOM_ART, ROOM_CROP_CENTER
from maeve_hub_archives_chat import ArchivesActivity
from maeve_mini_assets import MiniAssets, rasterize_atlas
from maeve_mini_companion import presentation_delay, presentation_elapsed, timed_motion_sample, warm_motion_assets
from maeve_mini_intro import SECRET_WAVE
from maeve_mini_settings import DEFAULTS, load


ROOM_DIRECTORY = ROOM_ART.parent / "mini-maeve"


@dataclass(frozen=True)
class RoomInteraction:
    artwork: Path
    revision: str
    tile_origin: tuple[int, int]
    visible_bounds: tuple[int, int, int, int]
    idle: str
    beats: tuple[tuple[str, int], ...]
    chair_mask: Path | None = None
    source_size: tuple[int, int] = (900, 1350)
    tile_size: int = 674
    activity_clips: tuple[str, ...] = ()
    entry_beats: tuple[tuple[str, int], ...] = ()
    crop_center: tuple[float, float] = ROOM_CROP_CENTER
    autonomous_actions: bool = True


ROOM_INTERACTIONS = {
    "home": RoomInteraction(
        artwork=ROOM_DIRECTORY / "hub-home.webp",
        revision="e879f713fc099c586bb2c87db9e8469bcef3f2e6f03f096242e779aabcdab199",
        tile_origin=(372, 504),
        visible_bounds=(180, 32, 360, 468),
        idle="idle",
        beats=SECRET_WAVE,
        tile_size=360,
        autonomous_actions=False,
    ),
    "news": RoomInteraction(
        artwork=ROOM_DIRECTORY / "hub-news.webp",
        chair_mask=ROOM_DIRECTORY / "hub-news-chair-mask.png",
        revision="3b64a51073c9d02226c2e7fbf2fcf1a7cf41aec5f3cc65aae4478c1572247198",
        tile_origin=(147, 500),
        visible_bounds=(142, 120, 319, 468),
        idle="news_read",
        beats=(("news_turn", 160),),
    ),
    "games": RoomInteraction(
        artwork=ROOM_DIRECTORY / "hub-games.webp",
        chair_mask=ROOM_DIRECTORY / "hub-games-chair-mask.png",
        revision="4edbdef883203d8a41a911887db0ebb5633c6a9210d6639f1e99cc34ffb6226c",
        tile_origin=(79, 393),
        visible_bounds=(138, 120, 300, 468),
        idle="games_ready",
        beats=(
            ("games_ready", 680), ("games_press", 140), ("games_ready", 240),
            ("games_focus", 380), ("games_press", 125), ("games_react", 580), ("games_ready", 530),
        ),
    ),
    "updates": RoomInteraction(
        artwork=ROOM_DIRECTORY / "hub-updates.webp",
        revision="8653d1773a86b7bf07e3059c4e6d4f04f6c0dc05d7c2fbf0e65179bd2bdc99e7",
        tile_origin=(46, 460),
        visible_bounds=(129, 117, 308, 468),
        idle="updates_ready",
        beats=(),
        tile_size=604,
        activity_clips=("updates_run_check", "updates_review", "updates_note_result"),
    ),
    "performance": RoomInteraction(
        artwork=ROOM_DIRECTORY / "hub-performance-station.webp",
        revision="dc0b34095f1f3202644248651ea0c4f6c63886e4207c7bd0183d33f9a2c3978c",
        tile_origin=(18, 515),
        visible_bounds=(129, 117, 308, 468),
        idle="performance_standby",
        beats=(),
        tile_size=604,
        entry_beats=(
            ("performance_standby", 650), ("performance_look_up", 510),
            ("performance_scan", 640), ("performance_settle", 160),
        ),
    ),
    "settings": RoomInteraction(
        artwork=ROOM_DIRECTORY / "hub-settings.webp",
        revision="75cf798a1668ce8f1785e03c0f511a6a61bf8c5d3980de2f32940d4d05436029",
        tile_origin=(0, 462),
        visible_bounds=(180, 32, 390, 468),
        idle="idle",
        beats=(),
        tile_size=630,
        activity_clips=("settings_reach", "settings_press", "settings_release"),
    ),
    "code": RoomInteraction(
        artwork=ROOM_DIRECTORY / "hub-code.webp",
        revision="b16d05acca58d9a5bb9f6e61b6b4daf908d309f7393782ef691df3fe5f948769",
        tile_origin=(46, 594),
        visible_bounds=(155, 99, 330, 468),
        idle="code_review_standby",
        beats=(),
        tile_size=596,
        activity_clips=("code_review_turn", "code_review_scan", "code_review_settle"),
        crop_center=(.47, .47),
    ),
    "offline": RoomInteraction(
        artwork=ROOM_DIRECTORY / "hub-offline.webp",
        revision="57ef5986cbeaac4882c6bc2fd4d57ed00622589d9b8c65ee92debe99f184173b",
        tile_origin=(55, 533),
        visible_bounds=(129, 117, 308, 468),
        idle="updates_ready",
        beats=(),
        tile_size=624,
        activity_clips=("updates_run_check", "updates_review", "updates_note_result",
                        "archives_browse", "archives_turn"),
    ),
    "archives": RoomInteraction(
        artwork=ROOM_DIRECTORY / "archives-library.webp",
        revision="5ec816a98f239cd1bf92f439e3e0c4ae57aa0f935ef33328803a6de42fdc4383",
        tile_origin=(53, 660),
        visible_bounds=(131, 119, 307, 468),
        idle="archives_browse",
        beats=(("archives_turn", 560),),
        source_size=(960, 1440),
        tile_size=624,
        activity_clips=("archives_look_up", "archives_check"),
    ),
}

ARCHIVES_POSES = {
    ArchivesActivity.LOOK_UP: ("archives_look_up", None),
    ArchivesActivity.SEARCHING: ("archives_check", None),
    ArchivesActivity.READING: ("archives_turn", "archives_check"),
}


def updates_check_pose(started_at, finished_at, *, speed, now=None, succeeded=True):
    """Map a real check to a tap and review, with a short note on success."""
    if started_at is None:
        return None
    if now is None:
        now = monotonic()
    tap_end = started_at + .420 / speed
    if now < tap_end:
        return "updates_run_check", None
    if finished_at is None:
        return "updates_review", None
    if not succeeded:
        return None

    review_end = max(tap_end, finished_at) + .690 / speed
    if now < review_end:
        return "updates_review", None
    if now < review_end + .740 / speed:
        return "updates_note_result", None
    return None


def settings_save_pose(save, *, speed, now=None):
    """Hold reach until the save resolves and press only after a verified save."""
    if save is None:
        return None
    if now is None:
        now = monotonic()
    if save.finished_at is None:
        return "settings_reach", None
    result_start = max(save.started_at + .420 / speed, save.finished_at)
    elapsed = now - result_start
    if elapsed < 0:
        return "settings_reach", None
    press_duration = .460 / speed if save.saved else 0
    if elapsed < press_duration:
        return "settings_press", None
    if elapsed < press_duration + .330 / speed:
        return "settings_release", None
    return None


def code_review_pose(draft, *, speed, now=None):
    """Hold the turn while drafting, then scan only a displayed diff."""
    if draft is None:
        return None
    if now is None:
        now = monotonic()
    turn_end = draft.started_at + .650 / speed
    if draft.finished_at is None or now < turn_end:
        return "code_review_turn", None
    scan_end = max(turn_end, draft.finished_at) + (1 / speed if draft.diff_ready else 0)
    if now < scan_end:
        return "code_review_scan", None
    if now < scan_end + .290 / speed:
        return "code_review_settle", None
    return None


def offline_room_pose(section, check, page_turned_at, *, speed, now=None):
    if section == "bible":
        if now is None:
            now = monotonic()
        if page_turned_at is not None and now < page_turned_at + .560 / speed:
            return "archives_turn", None
        return None
    if check is not None:
        return updates_check_pose(check.started_at, check.finished_at, speed=speed, now=now,
                                  succeeded=check.succeeded)
    return None


def room_entry_pose(beats, elapsed_ms):
    """Select an opening pose from the time since the room was mounted."""
    for clip, duration in beats:
        if elapsed_ms < duration:
            return clip
        elapsed_ms -= duration
    return None


def room_placement(room, width, height):
    """Match the panel's cover crop and project the approved sprite into it."""
    if min(width, height) <= 1:
        return None
    room_width, room_height = room.source_size
    scale = max(width / room_width, height / room_height)
    cropped_width = min(room_width, width / scale)
    cropped_height = min(room_height, height / scale)
    left = (room_width - cropped_width) * room.crop_center[0]
    top = (room_height - cropped_height) * room.crop_center[1]
    x = round((room.tile_origin[0] - left) * scale)
    y = round((room.tile_origin[1] - top) * scale)
    size = round(room.tile_size * scale)
    sprite_scale = size / 512
    sx1, sy1, sx2, sy2 = room.visible_bounds
    if (x + sx1 * sprite_scale < 1 or y + sy1 * sprite_scale < 1
            or x + sx2 * sprite_scale > width - 1 or y + sy2 * sprite_scale > height - 1):
        return None
    return (left, top, left + cropped_width, top + cropped_height), (x, y, size)


def room_profile_preferences(profile):
    if directory := os.environ.get("MAEVE_PREVIEW_PROFILE_DIR"):
        database = Path(directory) / f"{profile}.sqlite3"
    else:
        folder = Path(__file__).resolve().parent / "data"
        database = folder / ("maeve-professional.sqlite3" if profile == "professional" else "maeve.sqlite3")
    try:
        with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True, timeout=.25)) as connection:
            settings = load(connection)
            motion = connection.execute("SELECT value FROM settings WHERE name = 'reduced_motion'").fetchone()
    except (OSError, sqlite3.Error):
        return DEFAULTS.copy()
    return settings | {"reduced_motion": settings["reduced_motion"] or motion == ("on",)}


class RoomCompanion:
    def __init__(self, window):
        self.window = window
        self.canvas = None
        self.room = None
        self.item = None
        self.bindings = []
        self.timer = None
        self.paint_timer = None
        self.settings = DEFAULTS.copy()
        self.assets = None
        self.motion_warming = False
        self.foregrounds = {}
        self.placement = None
        self.clip = None
        self.mask = None
        self.screens = OrderedDict()
        self.frame_index = None
        self.raster = SimpleQueue()
        self.visible_foreground = None
        self.activity = None
        self.activity_idle = None
        self.activity_started = 0
        self.activity_from = None
        self.rest_started = 0
        self.entered_at = None

    def attach(self, page, canvas, profile):
        self.detach()
        room = ROOM_INTERACTIONS[page]
        if canvas is None or canvas.artwork != room.artwork or canvas.source.size != room.source_size:
            return
        canvas.crop_center = room.crop_center
        self.room, self.canvas = room, canvas
        self.rest_started = monotonic()
        self.entered_at = monotonic() if room.entry_beats else None
        self.item = canvas.create_image(0, 0, anchor="nw", state="hidden")
        self.bindings = [(name, canvas.bind(name, action, add=True)) for name, action in (
            ("<Configure>", self.layout), ("<Map>", self.layout), ("<Unmap>", self.hide),
            ("<Destroy>", self.detach), ("<Button-1>", self.click), ("<Motion>", self.hover),
            ("<Leave>", self.leave),
        )]
        self.set_profile(profile)

    def set_profile(self, profile):
        if self.canvas is not None:
            self.settings = room_profile_preferences(profile)
            self.placement = None
            self.layout()

    def set_activity(self, poses, *, idle=None):
        if self.room is not None and (poses != self.activity or idle != self.activity_idle):
            self.activity_from = self.clip
            self.activity = poses
            self.activity_idle = idle
            self.activity_started = monotonic()
            self.idle()

    def prepare(self):
        from PIL import Image

        room = self.room
        if room not in self.foregrounds:
            if sha256(room.artwork.read_bytes()).hexdigest() != room.revision:
                return False
            foreground = None
            if room.chair_mask is not None:
                with Image.open(room.chair_mask) as mask:
                    if mask.size != room.source_size or mask.mode != "L":
                        return False
                    foreground = mask.copy()
            self.foregrounds[room] = foreground
        if self.assets is None:
            assets = MiniAssets()
            if assets.native_size != 512 or assets.anchor != (256, 468):
                return False
            self.assets = assets
        if not self.motion_warming and not self.settings["reduced_motion"]:
            warm_motion_assets(self.assets)
            self.motion_warming = True
        clips = {room.idle, *room.activity_clips, *(clip for clip, _ in room.beats + room.entry_beats)}
        return clips <= self.assets.tags.keys()

    def poll(self):
        if self.entered_at is not None and not self.polished():
            elapsed_ms = (monotonic() - self.entered_at) * 1000 * self.settings["speed"]
            clip = room_entry_pose(self.room.entry_beats, elapsed_ms)
            if clip is None:
                self.entered_at = None
            self.set_activity((clip, None) if clip else None)
        try:
            raster = self.raster.get_nowait()
        except Empty:
            return
        try:
            if self.assets.install_raster(raster) and self.placement:
                self.screens.clear()
                self.draw(self.clip, self.frame_index)
        except (OSError, ValueError, KeyError, TypeError, tk.TclError):
            pass

    def layout(self, _event=None):
        canvas = self.canvas
        if canvas is None or not canvas.winfo_viewable() or (
                self.settings["pause_fullscreen"] and self.window.attributes("-fullscreen")):
            self.hide()
            return
        width, height = canvas.winfo_width(), canvas.winfo_height()
        placement = room_placement(self.room, width, height)
        if placement is None:
            self.hide()
            return
        if self.placement == placement:
            return
        try:
            from PIL import Image, ImageOps

            if not self.prepare():
                self.hide()
                return
            crop, (x, y, size) = placement
            foreground = self.foregrounds[self.room]
            if foreground is not None:
                foreground = foreground.resize((width, height), Image.Resampling.LANCZOS, box=crop)
                foreground = ImageOps.invert(foreground.crop((x, y, x + size, y + size)))
            self.visible_foreground = foreground
        except (OSError, ValueError, KeyError, ImportError):
            self.hide()
            return
        self.placement = placement
        self.screens.clear()
        self.idle()

    def draw(self, clip, index=None):
        from PIL import ImageChops, ImageTk

        self.clip = clip
        canvas = self.canvas
        _, (x, y, size) = self.placement
        first = self.assets.tags[clip][0]
        index = first if index is None else index
        if index not in self.screens:
            sprite = self.assets.frame(index, size, False, self.settings["opacity"])
            alpha = sprite.getchannel("A")
            if index != first:
                bounds = alpha.point(lambda value: 255 if value > 24 else 0).getbbox()
                if bounds is not None:
                    left, top, right, bottom = bounds
                    if (x + left < 0 or y + top < 0
                            or x + right > canvas.winfo_width() or y + bottom > canvas.winfo_height()):
                        self.draw(clip, first)
                        return
            if self.visible_foreground is not None:
                alpha = ImageChops.multiply(alpha, self.visible_foreground)
                sprite = sprite.copy()
                sprite.putalpha(alpha)
            self.screens[index] = ImageTk.PhotoImage(sprite, master=canvas), alpha
            if len(self.screens) > max(1, min(120, 6_000_000 // (size * size))):
                self.screens.popitem(last=False)
        self.screens.move_to_end(index)
        photo, self.mask = self.screens[index]
        self.frame_index = index
        canvas.coords(self.item, x, y)
        canvas.itemconfigure(self.item, image=photo, state="normal")
        canvas.tag_raise(self.item, canvas.art)

    def cancel_timer(self):
        if self.timer:
            self.window.after_cancel(self.timer)
            self.timer = None

    def cancel_paint(self):
        if self.paint_timer is not None:
            self.window.after_cancel(self.paint_timer)
            self.paint_timer = None

    def polished(self):
        return bool(getattr(self.assets, "samples24", {}) or getattr(self.assets, "transitions24", {}))

    def animate(self, clip, started, duration=None, next_tag=None, previous_tag=None, *, loop=False):
        self.cancel_paint()
        if self.placement is None:
            return
        speed = self.settings["speed"]
        elapsed = max(0, monotonic() - started)
        displayed = presentation_elapsed(elapsed) * speed
        index = timed_motion_sample(self.assets, clip, displayed, duration, next_tag=next_tag,
                                    previous_tag=previous_tag, loop=loop)
        base = self.assets.tags[clip]
        if index is None:
            durations = tuple(self.assets.duration(cell) for cell in base)
            position = displayed * 1000
            if loop:
                position %= sum(durations)
            index = base[-1]
            for cell, milliseconds in zip(base, durations):
                if position < milliseconds:
                    index = cell
                    break
                position -= milliseconds
        if self.clip != clip or self.frame_index != index or index not in self.screens:
            self.draw(clip, index)
        samples = getattr(self.assets, "samples24", {}).get(clip, base)
        transitions = getattr(self.assets, "transitions24", {})
        links = (*transitions.get(f"{previous_tag}>{clip}", ()), *transitions.get(f"{clip}>{next_tag}", ()))
        elapsed = max(0, monotonic() - started)
        if len(set(samples).union(links)) > 1 and (duration is None or elapsed < duration / speed):
            delay = presentation_delay(elapsed)
            self.paint_timer = self.window.after(
                delay, lambda: self.animate(clip, started, duration, next_tag, previous_tag, loop=loop),
            )

    def idle(self):
        self.cancel_timer()
        self.cancel_paint()
        if self.placement is None:
            return
        rest = self.activity_idle or self.room.idle
        if self.settings["reduced_motion"]:
            self.draw(rest)
            return
        if self.entered_at is not None and self.polished():
            self.play_beat(self.room.entry_beats, self.entered_at, True)
            return
        if self.activity is not None:
            clip, hold = self.activity
            if hold is not None:
                duration = sum(self.assets.duration(cell) for cell in self.assets.tags[clip]) / 1000
                end = self.activity_started + duration / self.settings["speed"]
                remaining = ceil((end - monotonic()) * 1000)
                if remaining > 0:
                    self.timer = self.window.after(remaining, self.idle)
                    self.animate(clip, self.activity_started, duration, hold, self.activity_from)
                else:
                    self.animate(hold, end, loop=True)
            else:
                self.animate(clip, self.activity_started, previous_tag=self.activity_from, loop=True)
            return
        returning = self.activity_from if self.activity_started else None
        started = self.activity_started if returning else self.rest_started
        self.animate(rest, started, previous_tag=returning, loop=True)
        if self.room.beats and self.room.autonomous_actions and self.settings["autonomy"]:
            self.timer = self.window.after(round(8000 / self.settings["frequency"]), self.perform_action)

    def perform_action(self):
        self.cancel_timer()
        self.cancel_paint()
        if self.placement is None or self.settings["reduced_motion"]:
            return
        if self.window.grab_current() is not None:
            self.idle()
            return
        self.play_beat(self.room.beats, previous_tag=self.clip)

    def play_beat(self, beats, started=None, entry=False, previous_tag=None):
        speed = self.settings["speed"]
        now = monotonic()
        started = now if started is None else started
        while beats:
            clip, duration = beats[0]
            end = started + duration / (speed * 1000)
            if now < end:
                next_tag = beats[1][0] if len(beats) > 1 else self.activity_idle or self.room.idle
                self.animate(clip, started, duration / 1000, next_tag, previous_tag)
                self.timer = self.window.after(max(1, ceil((end - monotonic()) * 1000)),
                                               self.play_beat, beats[1:], end, entry)
                return
            beats, started = beats[1:], end
            previous_tag = None
        if entry:
            self.entered_at = None
        self.rest_started = now
        if self.placement is not None:
            self.idle()

    def hit(self, event):
        if self.placement is None or self.mask is None:
            return False
        _, (x, y, size) = self.placement
        i, j = event.x - x, event.y - y
        return 0 <= i < size and 0 <= j < size and self.mask.getpixel((i, j)) > 24

    def clickable(self, event):
        return bool(self.room and self.room.beats and self.activity is None and self.settings["gestures"]
                    and not self.settings["reduced_motion"] and self.hit(event))

    def click(self, event):
        if self.clickable(event):
            self.perform_action()
            return "break"

    def hover(self, event):
        self.canvas.configure(cursor="hand2" if self.clickable(event) else "")

    def leave(self, _event=None):
        self.canvas.configure(cursor="")

    def hide(self, _event=None):
        self.cancel_timer()
        self.cancel_paint()
        self.placement = self.mask = self.visible_foreground = None
        if self.canvas is not None:
            self.canvas.itemconfigure(self.item, image="", state="hidden")
            self.leave()
        self.screens.clear()

    def detach(self, _event=None):
        if self.canvas is None:
            return
        try:
            self.hide()
            for name, binding in self.bindings:
                self.canvas.unbind(name, binding)
            self.canvas.delete(self.item)
        except tk.TclError:
            pass
        finally:
            self.room = self.canvas = self.item = self.clip = self.activity = self.entered_at = None
            self.activity_idle = None
            self.activity_from = self.frame_index = None
            self.activity_started = 0
            self.bindings.clear()
            self.screens.clear()
