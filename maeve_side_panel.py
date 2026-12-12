"""Regular Maeve's side panel: her live core (it reacts to what she is doing) and a small
Maeve Music player. It sits where Maeve's room used to be; View > Maeve's room brings the room back."""
import jaeger_brand as _jaeger_brand; _jaeger_brand.install()  # JaegerAI: her name and colors

import math
import sqlite3
import sys
import threading
import time
import tkinter as tk
from contextlib import closing
from pathlib import Path

from maeve_soft import SoftButton, frame_points, glow_line
from maeve_welcome import CORE_DELAY_MS, CoreSprite

MOODS = {  # mood: (frames advanced per tick, glow (unused since the rings), caption)
    "idle": (1, 0, "Online"),
    "thinking": (2, 1, "Thinking…"),
    "listening": (1, 1, "Listening…"),
    "speaking": (2, 1, "Speaking…"),
}
COVER_SIDE = 64
POLL_MS = 1000
LYRIC_POLL_MS = 200  # while synced lyrics are following a song
LYRIC_HEIGHT = 74
# Core reactions (colors from tools/render_maeve_core.py so the rings match the core's own neon).
BG_RGB = (21, 10, 23)
HOT_RGB = (255, 111, 216)
ROSE_RGB = (255, 156, 230)
LILAC_RGB = (190, 120, 255)
WHITE_RGB = (255, 240, 250)
ERROR_RGB = (255, 60, 80)
EVENT_SECONDS = {"flare": 0.8, "error": 1.3, "ripple": 1.6}
FX_RINGS = 6
# What the chat's Mini Maeve moments mean for the core.
ACTIVITY_EVENTS = {"celebrate": "flare", "error": "error", "smile": "ripple"}


class LiveCore(CoreSprite):
    """The start-screen core, alive with Maeve's state: it spins faster and a halo breathes around it while
    she thinks, rings ripple out while she speaks (and once when a reply lands), it flares when a picture or
    video finishes and flickers red on an error. Effects are a few canvas rings plus, only for the short
    flare and error moments, an adjusted frame; the cached frames are the plain ones. Reduced motion keeps
    it still and shows the state as a steady ring instead."""

    def __init__(self, master, mood, still, frames=None):
        if frames:  # share the start screen's decoded frames instead of reading them twice
            self.master, self.sources = master, list(frames)
            self.cache, self.size, self.index, self.canvas, self.item, self.job = {}, 0, 0, None, None, None
        else:
            super().__init__(master)
        self.mood, self.still = mood, still
        self.events = {}  # kind: start time (monotonic) for flare / error / ripple
        self.rings = []
        self.fx_shown = False

    # ----- events from the chat -----
    def react(self, kind):
        """kind: "flare" (picture/video finished), "error", or "ripple" (a reply arrived)."""
        if kind in EVENT_SECONDS:
            self.events[kind] = time.monotonic()
            if self.job is not None and self.canvas is not None:  # show it now, not on the next slow tick
                try:
                    self.master.after_cancel(self.job)
                except tk.TclError:
                    pass
                self.job = None
                self.tick()

    def active(self, kind, now):
        start = self.events.get(kind)
        if start is None:
            return None
        age = (now - start) / EVENT_SECONDS[kind]
        if age >= 1:
            del self.events[kind]
            return None
        return age

    # ----- drawing -----
    def attach(self, canvas, item, size):
        # Rings sit above the frame image; resize() redraws the canvas, so make them again each time.
        self.rings = [canvas.create_oval(0, 0, 0, 0, outline="", width=2, state="hidden") for _ in range(FX_RINGS)]
        self.fx_shown = False
        super().attach(canvas, item, size)

    def adjusted(self, index, flare, error):
        """A one-off frame for the flare / error moments (not cached: they last about a second)."""
        from PIL import Image, ImageEnhance, ImageTk
        source = self.sources[index].resize((self.size, self.size), Image.Resampling.BILINEAR)
        if flare is not None:
            source = ImageEnhance.Brightness(source).enhance(1 + 0.7 * (1 - flare) ** 2)
        if error is not None:
            dim = 0.45 if int(error * 14) % 2 else 0.8  # a few quick flickers
            red = Image.new("RGB", source.size, ERROR_RGB)
            source = Image.blend(ImageEnhance.Brightness(source).enhance(dim), red, 0.15)
        return ImageTk.PhotoImage(source, master=self.master)

    def ring(self, slot, radius, color, width=2):
        c = self.canvas_center
        self.canvas.coords(self.rings[slot], c - radius, c - radius, c + radius, c + radius)
        self.canvas.itemconfigure(self.rings[slot], outline=hex_color(color), width=max(1, round(width)),
                                  state="normal")

    def draw_fx(self, mood, still, now):
        """Places the rings for this moment. Returns True if any effect is showing."""
        side = self.size
        used = 0
        breathe = 0.5 + 0.5 * math.sin(now * 2 * math.pi / 1.1)
        error = self.active("error", now)
        flare = self.active("flare", now)
        ripple = self.active("ripple", now)
        # Halo: breathes while thinking, sits softly while listening, flickers red on an error.
        if error is not None:
            on = 1.0 if still else (1.0 if int(error * 14) % 2 == 0 else 0.35)
            self.ring(used, side * 0.31, mix(BG_RGB, ERROR_RGB, on * (1 - error * 0.6)), 3)
            used += 1
        elif mood == "thinking":
            level = 0.75 if still else 0.35 + 0.55 * breathe
            grow = 0 if still else 0.025 * breathe
            self.ring(used, side * (0.29 + grow), mix(BG_RGB, HOT_RGB, level), 2 + (0 if still else breathe))
            used += 1
            if not still:
                self.ring(used, side * (0.33 + grow * 1.6), mix(BG_RGB, LILAC_RGB, level * 0.5), 1)
                used += 1
        elif mood == "listening":
            level = 0.6 if still else 0.45 + 0.2 * breathe
            self.ring(used, side * 0.30, mix(BG_RGB, LILAC_RGB, level), 2)
            used += 1
        # Ripples: steady while she speaks aloud, one short burst when a written reply lands.
        if not still and (mood == "speaking" or ripple is not None):
            fade_out = 1.0 if mood == "speaking" else 1 - ripple
            for wave in range(3):
                phase = (now / 1.4 + wave / 3) % 1
                strength = (1 - phase) * fade_out
                if strength < 0.05:
                    continue
                self.ring(used, side * (0.27 + 0.21 * phase), mix(BG_RGB, ROSE_RGB, strength), 1 + 2 * (1 - phase))
                used += 1
        elif still and mood == "speaking":
            self.ring(used, side * 0.30, mix(BG_RGB, ROSE_RGB, 0.7), 2)
            used += 1
        # Flare: a bright burst ring when a picture or video finishes.
        if flare is not None:
            reach = 0.32 if still else 0.26 + 0.24 * (1 - (1 - flare) ** 2)
            self.ring(used, side * reach, mix(BG_RGB, WHITE_RGB, 1 - flare), 1 + 5 * (1 - flare))
            used += 1
        for slot in range(used, len(self.rings)):
            self.canvas.itemconfigure(self.rings[slot], state="hidden")
        return used > 0, flare, error

    def tick(self):
        self.job = None
        try:
            if not self.canvas.winfo_exists():
                return
            if self.canvas.winfo_ismapped():
                mood = self.mood()
                step, _ = MOODS.get(mood, MOODS["idle"])[:2]
                still = self.still()
                now = time.monotonic()
                self.canvas_center = float(self.canvas.cget("width")) / 2
                busy = bool(self.events) or mood != "idle"
                if busy or self.fx_shown:
                    self.fx_shown, flare, error = self.draw_fx(mood, still, now)
                else:
                    flare = error = None
                if flare is not None or error is not None:
                    self.flash = self.adjusted(self.index, flare, error)  # keep a reference while shown
                    self.canvas.itemconfigure(self.item, image=self.flash)
                else:
                    self.flash = None
                    self.canvas.itemconfigure(self.item, image=self.frame(self.index))
                if not still:
                    self.index = (self.index + step) % len(self.sources)
                delay = CORE_DELAY_MS if not still or self.events else 250
            else:
                delay = 400
        except tk.TclError:
            return
        self.job = self.master.after(delay, self.tick)


def mix(low, high, amount):
    amount = max(0.0, min(1.0, amount))
    return tuple(round(a + (b - a) * amount) for a, b in zip(low, high))


def hex_color(rgb):
    return "#%02x%02x%02x" % rgb


class SidePanel(tk.Frame):
    def __init__(self, parent, *, family, display_family, colors, mood, still, open_music, frames=None):
        super().__init__(parent, bg=colors["surface"])
        self.colors, self.mood, self.open_music = colors, mood, open_music
        self.family = family
        c = colors
        self.core = LiveCore(self, mood, still, frames)
        self.top = tk.Frame(self, bg=c["surface"])
        center = tk.Frame(self.top, bg=c["surface"])
        center.place(relx=0.5, rely=0.5, anchor="center")
        self.picture = tk.Canvas(center, bg=c["surface"], highlightthickness=0, borderwidth=0, width=1, height=1)
        self.picture.pack(side="top", pady=(0, 6))
        self.caption = tk.StringVar(master=self, value="Online")
        tk.Label(center, textvariable=self.caption, bg=c["surface"], fg=c["muted"],
                 font=(family, 10)).pack(side="top")
        self.side = 0

        # Now playing
        card = tk.Frame(self, bg=c["card"], highlightthickness=1, highlightbackground=c["border"])
        card.pack(side="bottom", fill="x", padx=14, pady=(8, 16))
        tk.Label(card, text="NOW PLAYING", bg=c["card"], fg=c["accent"],
                 font=(family, 8, "bold")).pack(anchor="w", padx=10, pady=(8, 4))
        row = tk.Frame(card, bg=c["card"])
        row.pack(fill="x", padx=10)
        self.cover = tk.Canvas(row, width=COVER_SIDE, height=COVER_SIDE, bg=c["surface"],
                               highlightthickness=0, borderwidth=0)
        self.cover.pack(side="left")
        self.cover.create_text(COVER_SIDE / 2, COVER_SIDE / 2, text="♪", fill=c["muted"], font=(family, 20),
                               tags="note")
        self.cover_item = self.cover.create_image(COVER_SIDE / 2, COVER_SIDE / 2)
        self.cover_picture = None
        words = tk.Frame(row, bg=c["card"])
        words.pack(side="left", fill="x", expand=True, padx=(10, 0))
        self.title = tk.StringVar(master=self, value="Nothing playing")
        self.artist = tk.StringVar(master=self, value="Ask Maeve to play something")
        self.title_label = tk.Label(words, textvariable=self.title, bg=c["card"], fg=c["ink"], anchor="w",
                                    font=(family, 11, "bold"))
        self.title_label.pack(fill="x")
        tk.Label(words, textvariable=self.artist, bg=c["card"], fg=c["muted"], anchor="w",
                 font=(family, 9)).pack(fill="x")
        # The line being sung now, and the next one (synced lyrics); click to open them in Maeve Music.
        self.lyric_box = tk.Frame(card, bg=c["card"], height=LYRIC_HEIGHT, cursor="hand2")
        self.lyric_box.pack_propagate(False)
        self.lyric_now = tk.StringVar(master=self, value="")
        self.lyric_next = tk.StringVar(master=self, value="")
        self.lyric_now_label = tk.Label(self.lyric_box, textvariable=self.lyric_now, bg=c["card"], fg=c["ink"],
                                        anchor="w", justify="left", font=(family, 10, "bold"), wraplength=220)
        self.lyric_now_label.pack(fill="x")
        self.lyric_next_label = tk.Label(self.lyric_box, textvariable=self.lyric_next, bg=c["card"], fg=c["muted"],
                                         anchor="w", justify="left", font=(family, 9))
        self.lyric_next_label.pack(fill="x")
        for widget in (self.lyric_box, self.lyric_now_label, self.lyric_next_label):
            widget.bind("<Button-1>", lambda _event: self.control("lyrics"))
        self.lyrics = None  # {"synced": [...], "plain": ...} for self.track
        self.lyric_index = None
        self.lyrics_wanted = None
        self.lyrics_ready = None  # (track, lyrics) from the lookup thread, picked up by poll
        self.lyrics_shown = False
        controls = tk.Frame(card, bg=c["card"])
        controls.pack(pady=(8, 10))
        self.controls = controls
        style = dict(bg=c["surface"], fg=c["ink"], accent=c["accent"], disabled_fg=c["muted"],
                     font=(family, 12), padx=10, pady=4, radius=10)
        self.previous = SoftButton(controls, text="⏮", command=lambda: self.control("previous"), **style)
        self.play = SoftButton(controls, text="▶", command=self.toggle, **style)
        self.next = SoftButton(controls, text="⏭", command=lambda: self.control("next"), **style)
        self.music_button = SoftButton(controls, text="Music", command=self.open_music,
                                **(style | {"font": (family, 10)}))
        for button in (self.previous, self.play, self.next, self.music_button):
            button.pack(side="left", padx=3)
        self.top.pack(side="top", fill="both", expand=True)  # after the card, so the card keeps its room
        self.playing = False
        self.track = None
        self.bind("<Configure>", self.resize, add=True)
        self.poll()

    # ----- core -----
    def react(self, activity):
        """Called with Mini Maeve's one-off moments (celebrate, error, smile...)."""
        kind = ACTIVITY_EVENTS.get(activity)
        if kind and self.core.sources:
            self.core.react(kind)

    def resize(self, event):
        self.panel_size = (event.width, event.height)
        self.lyric_now_label.configure(wraplength=max(120, event.width - 60))
        reserve = 260 + (LYRIC_HEIGHT + 6 if self.lyrics_shown else 0)
        side = max(120, min(event.width - 40, event.height - reserve, 360))
        if abs(side - self.side) < 8 or not self.core.sources:
            return
        self.side = side
        canvas, c = self.picture, self.colors
        canvas.delete("all")
        pad = 8
        width = side + 2 * pad
        canvas.configure(width=width, height=width)
        points = frame_points(3, 3, width - 3, width - 3, 10)
        canvas.create_polygon(points, fill=c["card"], outline="")
        item = canvas.create_image(width / 2, width / 2)
        glow_line(canvas, points, c["accent"], c["surface"], width=1, closed=True, strength=0.9)
        self.core.attach(canvas, item, side)

    # ----- music -----
    @staticmethod
    def music():
        return sys.modules.get("maeve_music")

    def control(self, action):
        music = self.music()
        if music is None:
            self.open_music()
            return
        music.control(action)

    def toggle(self):
        self.control("pause" if self.playing else "resume")

    def poll(self):
        try:
            if not self.winfo_exists():
                return
            self.caption.set(MOODS.get(self.mood(), MOODS["idle"])[2])
            music = self.music()
            state = {}
            if music is not None and music.SERVICE.window_open():
                state = dict(music.SERVICE.state or {})
            self.show_track(state)
            self.follow_lyrics(state)
        except tk.TclError:
            return
        synced = bool(self.lyrics and self.lyrics.get("synced"))
        self.after(LYRIC_POLL_MS if synced and self.playing else POLL_MS, self.poll)

    def show_track(self, state):
        track = state.get("track")
        self.playing = bool(track and state.get("playing"))
        self.play.configure(text="⏸" if self.playing else "▶")
        if track == self.track:
            return
        self.track = track
        if not track:
            self.lyrics, self.lyrics_wanted = None, None
            self.show_lyric_box(False)
            self.title.set("Nothing playing")
            self.artist.set("Ask Maeve to play something")
            self.set_cover(None)
            return
        self.title.set(self.short(state.get("title") or "Unknown song"))
        self.artist.set(self.short(state.get("artist") or ""))
        self.set_cover(self.cover_path(track))
        self.find_lyrics(track)

    # ----- lyrics -----
    def find_lyrics(self, track):
        self.lyrics, self.lyric_index, self.lyrics_wanted = None, None, track
        self.show_lyric_box(False)
        music = self.music()
        if music is None or not hasattr(music, "track_lyrics"):
            return

        def look():
            try:
                with closing(music.connect()) as db:
                    found = music.track_lyrics(db, track)
            except Exception:  # noqa: BLE001  (no lyrics is fine)
                found = None
            self.lyrics_ready = (track, found)  # Tk is only touched from poll, on the main thread

        threading.Thread(target=look, daemon=True, name="maeve-side-lyrics").start()

    def follow_lyrics(self, state):
        ready, self.lyrics_ready = self.lyrics_ready, None
        if ready is not None and ready[0] == self.track == self.lyrics_wanted:
            self.lyrics = ready[1] or None
            if self.lyrics and self.lyrics.get("synced"):
                self.show_lyric_box(True)
            elif self.lyrics and (self.lyrics.get("plain") or self.lyrics.get("instrumental")):
                self.lyric_now.set("♫ Instrumental" if not self.lyrics.get("plain") else "♫ Lyrics")
                self.lyric_next.set("" if not self.lyrics.get("plain") else "Not timed: click to read them in Music")
                self.show_lyric_box(True)
        lines = (self.lyrics or {}).get("synced") or []
        if not lines or not self.track:
            return
        position = float(state.get("position") or 0)
        if state.get("playing") and state.get("at"):
            position += time.monotonic() - state["at"]
        import maeve_lyrics

        index = maeve_lyrics.line_at(lines, position + 0.2)
        if index == self.lyric_index:
            return
        self.lyric_index = index
        now = lines[index][1] if index >= 0 else ""
        upcoming = lines[index + 1][1] if index + 1 < len(lines) else ""
        self.lyric_now.set(self.short(now, 96) if now else ("♪" if index >= 0 else "♪ …"))
        self.lyric_next.set(self.short(upcoming, 44) if upcoming else "")

    def show_lyric_box(self, show):
        if show == self.lyrics_shown:
            return
        self.lyrics_shown = show
        if show:
            self.lyric_box.pack(fill="x", padx=10, pady=(8, 0), before=self.controls)
        else:
            self.lyric_box.pack_forget()
            self.lyric_now.set("")
            self.lyric_next.set("")
        size = getattr(self, "panel_size", None)
        if size:  # give the core a little less (or more) room
            self.side = 0
            self.resize(type("Size", (), {"width": size[0], "height": size[1]})())

    @staticmethod
    def short(text, limit=28):
        text = str(text)
        return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"

    def cover_path(self, track):
        music = self.music()
        if music is None:
            return None
        try:
            with closing(music.connect()) as db:
                row = db.execute("""SELECT a.id, a.art, a.maeve_cover FROM tracks t JOIN albums a ON a.id = t.album_id
                                    WHERE t.id = ?""", (track,)).fetchone()
        except (sqlite3.Error, OSError):
            return None
        if row is None:
            return None
        album, art, maeve_cover = row[0], row[1], row[2]
        choices = []
        if maeve_cover:
            choices.append(Path(music.COVERS) / str(album) / maeve_cover)
        if art:
            choices.append(Path(music.ART) / art)
        return next((path for path in choices if path.is_file()), None)

    def set_cover(self, path):
        self.cover_picture = None
        if path is not None:
            try:
                from PIL import Image, ImageOps, ImageTk
                with Image.open(path) as image:
                    image = ImageOps.fit(image.convert("RGB"), (COVER_SIDE, COVER_SIDE), Image.Resampling.LANCZOS)
                self.cover_picture = ImageTk.PhotoImage(image, master=self)
            except (ImportError, OSError, ValueError):
                self.cover_picture = None
        self.cover.itemconfigure(self.cover_item, image=self.cover_picture or "")
        self.cover.itemconfigure("note", state="hidden" if self.cover_picture else "normal")
