"""Windows desktop chat for the local Maeve backend."""
import jaeger_brand as _jaeger_brand; _jaeger_brand.install()  # JaegerAI: her name and colors

from contextlib import ExitStack, closing
from datetime import datetime
import os
from pathlib import Path
from queue import Empty, Queue
import dataclasses
import re
import sqlite3
import subprocess
import time
from threading import Event, Thread
import tkinter as tk
from tkinter import filedialog, font, messagebox, simpledialog, ttk
from types import SimpleNamespace
import webbrowser
import jaeger_tutorials as _jaeger_tutorials

from maeve_appearance import image_root_for, portrait_for
from maeve_art import ICON
from maeve_attachments import (IMAGE_EXTENSIONS, MAX_ATTACHMENTS, SUPPORTED_EXTENSIONS, check_any_path, check_file,
                               needs_tools)
from maeve_bible import APPLICATION_URL, TRANSLATION, esv_key, parse_reference, read_esv, validate_key
from maeve_chat_room import MINI_ROOM_ART, ROOM_ART, ROOM_PALETTE, RoomIllustration
from maeve_driver_actions import (inspect_drivers, install_driver, list_driver_updates,
                                  open_driver_update_settings)
from maeve_esv_credentials import load_key, remove_key, save_key
from maeve_experiments import Experiment, enabled
from maeve_file_drop import WindowsFileDrop
from maeve_spelling import SpellCheckedText
import maeve_notify
from maeve_qol import (ChatSearch, DraftStore, DragOut, PictureGallery, SnippetStore, WindowState, copy_picture,
                       fits_on_screen, mark_turn, model_status, picture_favorites, set_picture_favorite,
                       show_in_folder, strip_attached)
from maeve_folder_actions import apply_organization, inspect_folder, plan_organization
from maeve_mini_assets import AssetServer, MiniAssets, rasterize_atlas
from maeve_mini_companion import DISPLAY_SIZE, MiniCompanion
from maeve_side_panel import SidePanel
from maeve_quick import (STATE_COLORS, CommandPalette, GlobalHotkey, HealthCard, HoverActions, PinStore, PinStrip,
                         run_health_checks, summarize_health, summon_window)
from maeve_mini_intro import LAUNCHED_FROM_HUB, MiniSecretIntro, MiniStartupIntro
import maeve_mini_settings as mini_settings
import maeve_selfdev
import sys
from maeve_motion import CompanionView, DeskIntro
from maeve_voice_panel import VoicePanel, VoiceSettings
from maeve_windows_intent import parse_windows_request
from maeve_pictures import fitted
from maeve_viewer import SERVICE as VIEWER
from maeve_soft import Emblem, RoundedBox, SoftButton, mix
from maeve_welcome import WelcomePage
from tools import maeve_voice_playback, maeve_voice_session
from tools.maeve_stt import VoiceRecognizer
from tools.maeve_voice_profiles import VOICE_PROFILES, audition_path
from tools.maeve_voice_stream_audio import StreamingSpeech


# Neon line-art theme after the user's reference: near-black plum with glowing pink frames.
# Order: window, rail, surface, input, border, heading, text, muted, accent.
COLORS = {
    "professional": ("#150a17", "#1c0d1f", "#1a0b1c", "#2a1230", "#a3389c",
                     "#ff9ce6", "#fdeefa", "#d9b0d4", "#ff6fd8"),
    "personal": ("#170a14", "#200c1b", "#1d0a18", "#30102a", "#b63c88",
                 "#ffb3d9", "#fff0f6", "#e3b5cb", "#ff76c4"),
}
PLACEHOLDER = "Message Maeve…"
CONTEXT_LIMIT = 8000


class MemoryPanel:
    def __init__(self, chat):
        WINDOW, RAIL, SURFACE, INPUT, BORDER, GOLD, TEXT, MUTED, ACCENT = chat.colors
        self.chat = chat
        self.rows = []
        self.enabled = True
        self.window = tk.Toplevel(chat.root, bg=WINDOW)
        self.window.title("Maeve · Memory")
        self.window.transient(chat.root)
        self.window.geometry("540x420")
        self.window.minsize(430, 350)
        chat.bind_switch(self.window)
        body = tk.Frame(self.window, bg=WINDOW, padx=17, pady=14)
        body.pack(fill="both", expand=True)
        header = tk.Frame(body, bg=WINDOW)
        header.pack(fill="x", pady=(0, 10))
        tk.Label(header, text="Saved memories", bg=WINDOW, fg=GOLD,
                 font=(chat.display_family, 17)).pack(side="left")
        self.toggle = chat.button(header, "Automatic: on", lambda: chat.submit("memory_toggle", not self.enabled))
        self.toggle.pack(side="right")

        footer = tk.Frame(body, bg=WINDOW)
        footer.pack(side="bottom", fill="x", pady=(9, 0))
        self.status = tk.StringVar(master=self.window)
        tk.Label(footer, textvariable=self.status, bg=WINDOW, fg=MUTED,
                 font=(chat.family, 9)).pack(side="left")
        self.remove = chat.button(footer, "Remove", lambda: self.change("memory_remove"))
        self.remove.pack(side="right")
        self.save = chat.button(footer, "Save edit", lambda: self.change("memory_edit"), primary=True)
        self.save.pack(side="right", padx=(0, 8))
        self.editor = tk.Text(body, height=3, wrap="word", bg=INPUT, fg=TEXT, insertbackground=TEXT,
                              font=(chat.family, 11), relief="flat", padx=9, pady=7,
                              highlightthickness=1, highlightbackground=BORDER, highlightcolor=ACCENT)
        self.editor.pack(side="bottom", fill="x", pady=(8, 0))
        listing = tk.Frame(body, bg=SURFACE)
        listing.pack(fill="both", expand=True)
        scroll = ttk.Scrollbar(listing, orient="vertical", style="Maeve.Vertical.TScrollbar")
        scroll.pack(side="right", fill="y")
        self.listing = tk.Listbox(listing, bg=SURFACE, fg=TEXT, font=(chat.family, 11), relief="flat",
                                  highlightthickness=1, highlightbackground=BORDER, highlightcolor=ACCENT,
                                  selectbackground=BORDER, selectforeground=TEXT, exportselection=False,
                                  yscrollcommand=scroll.set)
        self.listing.pack(fill="both", expand=True)
        scroll.configure(command=self.listing.yview)
        self.listing.bind("<<ListboxSelect>>", self.show_selected)
        self.window.grab_set()

    def selected(self):
        selected = self.listing.curselection()
        return self.rows[selected[0]] if selected and self.rows else None

    def populate(self, rows, enabled, notice):
        previous = self.selected()
        self.rows = rows
        self.enabled = enabled
        self.listing.configure(state="normal")
        self.listing.delete(0, "end")
        for index, (memory_id, text, source) in enumerate(rows):
            self.listing.insert("end", f"{source.title()} · {' '.join(text.split())}")
            if previous and memory_id == previous[0]:
                self.listing.selection_set(index)
        self.toggle.configure(text="Automatic: on" if enabled else "Automatic: off")
        self.status.set(notice or ("Select a memory to edit." if rows else "No saved memories yet."))
        self.show_selected()

    def show_selected(self, event=None):
        row = self.selected()
        self.editor.configure(state="normal")
        self.editor.delete("1.0", "end")
        if row:
            self.editor.insert("1.0", row[1])
        self.set_busy(self.chat.busy)

    def change(self, action):
        row = self.selected()
        if row:
            self.chat.submit(action, (row[0], self.editor.get("1.0", "end-1c")))

    def set_busy(self, busy):
        available = "disabled" if busy else "normal"
        self.toggle.configure(state=available)
        self.listing.configure(state=available)
        selected = available if self.selected() else "disabled"
        for control in (self.editor, self.save, self.remove):
            control.configure(state=selected)


class ProfessionalPortrait:
    def __init__(self, parent, family, colors):
        window, rail, _, _, border, _, text, muted, _ = colors
        self.panel = tk.Frame(parent, width=228, bg=rail, highlightbackground=border, highlightthickness=1)
        self.panel.pack_propagate(False)
        self.phase = "idle"
        self.reduced_motion = True
        self.status = tk.StringVar(master=self.panel)
        try:
            self.portrait = tk.PhotoImage(master=self.panel, file=str(portrait_for("professional")))
            tk.Label(self.panel, image=self.portrait, bg=window).pack(padx=7, pady=(8, 0))
        except (OSError, tk.TclError):
            pass
        tk.Label(self.panel, text="Maeve", bg=rail, fg=text, font=(family, 13, "bold")).pack(pady=(9, 2))
        tk.Label(self.panel, textvariable=self.status, bg=rail, fg=muted, font=(family, 9)).pack(pady=(0, 8))

    def show(self):
        self.status.set("Working…" if self.phase == "thinking" else "Local assistant")

    def hide(self):
        pass


SEND_HINT = "Enter to send · Shift+Enter for a new line"
WAKE_QUIET_SECONDS = 45  # after "Hey Maeve", this long without speech returns her to waiting for the wake phrase


class ChatWindow:
    def __init__(self, root, database, backend, *, personal_database=None):
        self.root = root
        self.backend = backend
        self.databases = {
            "professional": backend.profile_database("professional", database),
            "personal": backend.profile_database("personal", personal_database),
        }
        self.profile = "professional"
        self.profile_shortcut_held = False
        self.windows_review = None
        self.pending_windows_prompt = None
        self.colors = COLORS[self.profile]
        self.workspace = "home"
        self.showing_tools = False
        self.chat_opened = False
        self.context = {}
        self.attachments = ()
        self.attachment_workspace = None
        self.attachment_notice = ""
        self.pending_drop_reference = None
        self.pending_prompt = None
        self.last_reference = None  # (chat id, recreate job) for ↻ Try again
        self.jobs = Queue()
        self.events = Queue()
        self.images = []
        self.compact = False
        self.conversation_id = None
        self.conversations = []
        self.history_day = datetime.now().date()
        self.history_open = {"pinned": True, "today": True, "older": True, "hidden": False}
        self.conversation_hidden = False
        self.busy = False
        self.closing = False
        self.failed = False
        self.voice_on = False
        self.preset = "warm"
        self.recognizer = VoiceRecognizer()
        self.voice_device = ""
        self.voice_endpoint_ms = maeve_voice_session.DEFAULT_ENDPOINT_MS
        self.voice_output = ""
        self.voice_volume = 100
        self.voice_headphones = False
        self.voice_preview = False
        self.voice_panel = None
        self.voice_settings_panel = None
        self.voice_mode = None
        self.voice_pending = None
        self.voice_phase = "idle"
        self.voice_warmup = None
        self.audition_cancel = Event()
        self.voice_interrupt = Event()
        self.voice_manual_interrupt = Event()
        self.voice_mute = Event()
        self.memory_panel = None
        self.reader = None
        self.esv_setup = None
        self.cancel_requested = Event()
        self.thinking = False
        self.companion_enabled = tk.BooleanVar(master=root)
        self.reduced_motion = tk.BooleanVar(master=root)
        # Maeve's room (and Mini Maeve inside it) is per profile: off for regular Maeve for now,
        # still on for Private Maeve. View > Maeve's room brings it back.
        self.room_enabled = tk.BooleanVar(master=root, value=self.room_default(self.profile))
        # Where the room was, regular Maeve shows her live core and a Maeve Music player (View menu toggle).
        self.side_panel_enabled = tk.BooleanVar(master=root, value=True)
        self.intro = None
        self.mini_available = enabled(Experiment.MINI_MAEVE)
        self.mini_startup_pending = self.mini_available and os.environ.get(LAUNCHED_FROM_HUB) != "1"
        self.mini_secret_pending = False
        self.core_launch_pending = True  # regular Maeve's core power-up, once per launch
        self.mini_values = mini_settings.DEFAULTS.copy()
        self.mini_enabled = tk.BooleanVar(master=root)
        self.mini = None
        self.mini_preview_server = None
        self.mini_panel = None
        self.mini_typing_timer = None
        self.sent_messages = []  # what the user sent in this chat, oldest first, for the Up arrow
        self.recall = None
        self.draft_store = DraftStore(self.databases[self.profile])
        self.draft_key = None
        self.draft_restore_pending = False
        self.pending_search = None
        self.chat_search = None
        self.job_started = None
        self.job_action = None
        self.job_result = None
        self.attachment_paths = {}
        self.editing_last = False
        self.last_reply_text = ""
        self.partial_text = ""
        self.gallery = None
        self.message_serial = 0
        self.time_tip = None
        self.reply_marks = {}
        self.snippets = SnippetStore(self.databases[self.profile])
        self.snippet_popup = None
        self.pin_store = PinStore(self.databases[self.profile])
        self.message_info = {}  # "msg-N" transcript tag -> {role, text, turn} for hover actions and pins
        self.last_message_tag = {}
        self.palette = None
        self.health_card = None
        self.health = None  # (state, summary) from the last health check
        self.hotkey = None
        self.window_state = WindowState(Path(self.databases["professional"]).parent)
        # Maeve always opens on a new chat (The user, Dec 7); old chats stay in the list.
        self.restore_chat = None
        self.reply_length = tk.StringVar(master=root, value=self.window_state.get("reply_length") or "normal")
        # "Hey Maeve" from the moment she opens (a window preference, like the reply length)
        self.wake_on_start = tk.BooleanVar(master=root, value=bool(self.window_state.get("wake_on_start")))
        self.wake_started = False
        backend.REPLY_LENGTH["value"] = self.reply_length.get()
        # The art style for new pictures, picked from the Style menu beside "+" (a window preference)
        self.picture_style = tk.StringVar(master=root, value=self.window_state.get("picture_style") or "")
        backend.PICTURE_STYLE["value"] = self.picture_style.get()
        self.drag = DragOut(root, lambda path: self.open_attachment(path, "picture"))
        self.loaded = {}

        root.title("Maeve")
        try:
            root.iconbitmap(default=str(ICON))
        except tk.TclError:
            pass
        screen_w, screen_h = root.winfo_screenwidth(), root.winfo_screenheight()
        width = max(1160, min(1760, round(screen_w * 0.64)))
        height = max(780, min(1180, round(screen_h * 0.8)))
        root.geometry(f"{width}x{height}+{max(0, (screen_w - width) // 2)}+{max(0, (screen_h - height) // 2 - 20)}")
        saved = WindowState(Path(self.databases["professional"]).parent)
        if placed := fits_on_screen(saved.get("geometry"), screen_w, screen_h):
            root.geometry(placed)
        if saved.get("zoomed"):
            root.after(50, lambda: root.state("zoomed"))
        root.minsize(560, 460)

        families = font.families(root)
        self.family = "Inter" if "Inter" in families else "Segoe UI"
        self.display_family = "Cormorant Garamond" if "Cormorant Garamond" in families else "Georgia"
        self.rebuild()
        self.set_busy(True)
        self.bind_switch(root)
        root.bind("<Configure>", self.resize_layout)
        root.protocol("WM_DELETE_WINDOW", self.close)
        self.file_drop = WindowsFileDrop(root, self.receive_files)
        try:
            self.notifier = maeve_notify.Notifier(root, ICON, self.bring_forward)
        except OSError as error:
            print(f"Notifications are off: {error}", file=sys.stderr)
            self.notifier = None
        root.bind("<Control-f>", self.open_chat_search)
        root.bind("<Control-F>", self.open_chat_search)
        self.bind_shortcuts(root)
        root.after(1500, self.keep_draft)
        # Ctrl+Alt+M from any app brings Maeve forward (only while she's open; the window setting can turn it off).
        if self.window_state.get("summon_hotkey", True):
            self.start_hotkey()
        root.after(8000, self.background_health_check)
        Thread(target=self.watch_models, name="Maeve model status", daemon=True).start()

        self.worker = Thread(target=self.run_jobs, name="Maeve conversation")
        self.worker.start()
        root.after(40, self.poll)
        # Scheduled jobs (custom/schedules.json) run while the window is open, but only with the user's real
        # databases, never in test launches that use copies.
        real = {name: backend.profile_database(name) for name in self.databases}
        if all(Path(path).resolve() == real[name] for name, path in self.databases.items()):
            import maeve_schedules

            maeve_schedules.start_in_app(lambda job, text: self.events.put((
                "notice", f"Your scheduled job “{job['name']}” finished. Its result is a new chat in your chat list.")))
            try:  # wallpaper rotation (favorites), when the user has turned it on
                import maeve_wallpaper

                maeve_wallpaper.start_in_app(lambda text: self.events.put(("status", f"New wallpaper. {text}")))
            except Exception:
                pass
        # Save folders (maeve_outputs): a chosen drive that's missing, or a finished move, shows in chat and as a toast.
        import maeve_outputs

        def output_notice(text):
            self.events.put(("notice", text))
            if self.notifier is not None:
                try:
                    self.notifier.notify("Maeve's save folders", text[:250])
                except OSError:
                    pass

        maeve_outputs.on_notice(output_notice)
        root.after(15000, self.check_history_day)

    def theme_title_bar(self):
        """Match the Windows title bar to the theme (Windows 11; ignored elsewhere)."""
        try:
            import ctypes

            hwnd = ctypes.windll.user32.GetParent(self.root.winfo_id()) or self.root.winfo_id()
            window, *_rest, accent = self.colors

            def colorref(color):
                r, g, b = (value // 257 for value in self.root.winfo_rgb(color))
                return ctypes.c_int(r | g << 8 | b << 16)

            for attribute, value in ((20, ctypes.c_int(1)), (35, colorref(window)),
                                     (36, colorref("#ffd6f3")), (34, colorref(mix(self.root, window, accent, 0.6)))):
                ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, attribute, ctypes.byref(value), ctypes.sizeof(value))
        except (AttributeError, OSError, tk.TclError):
            pass

    def rebuild(self):
        self.colors = COLORS[self.profile]
        self.root.configure(bg=self.colors[0])
        self.compact = self.root.winfo_width() < 820 if self.root.winfo_width() > 1 else False
        self.shell = tk.Frame(self.root, bg=self.colors[0])
        self.shell.pack(fill="both", expand=True)
        self.build_layout()
        self.root.after(60, self.theme_title_bar)
        self.root.after(30000, self.watch_music)  # Maeve Music notices new albums in the background
        if self.profile == "personal":
            self.companion = CompanionView(self.shell, self.family, self.display_family)
        else:
            self.companion = ProfessionalPortrait(self.shell, self.family, self.colors)
        self.render_workspace()

    def build_layout(self):
        WINDOW, RAIL, SURFACE, INPUT, BORDER, GOLD, TEXT, MUTED, ACCENT = self.colors
        self.shell.columnconfigure(1, weight=1)
        self.shell.rowconfigure(1, weight=1)
        # One conversation with Maeve: no workspace tabs. Old chats from the retired tabs still open from History.
        self.nav_buttons = {}
        self.nav_status = tk.StringVar(master=self.shell)

        self.rail_width = 250
        self.rail = RoundedBox(self.shell, fill=RAIL, border=BORDER, accent=ACCENT, radius=26, inset=9,
                               width=self.rail_width, double=True)
        self.rail.grid(row=1, column=0, sticky="ns", padx=(16, 0), pady=16)
        rail = self.rail.inner
        self.new_chat = self.button(rail, "+  New chat", lambda: self.submit("open"), primary=True)
        self.new_chat.pack(fill="x", padx=14, pady=(14, 14))
        tk.Label(rail, text="Chats", bg=RAIL, fg=GOLD, anchor="w",
                 font=(self.display_family, 13, "bold")).pack(fill="x", padx=17, pady=(0, 6))
        history_panel = tk.Frame(rail, bg=RAIL)
        history_panel.pack(fill="both", expand=True, padx=13, pady=(0, 13))
        history_scroll = ttk.Scrollbar(history_panel, orient="vertical", style="Maeve.Vertical.TScrollbar")
        history_scroll.pack(side="right", fill="y")
        self.history = ttk.Treeview(
            history_panel, style="Maeve.Treeview", show="tree", selectmode="browse",
            yscrollcommand=history_scroll.set,
        )
        self.history.pack(fill="both", expand=True)
        self.history.tag_configure("group", foreground=GOLD, font=(self.family, 10, "bold"))
        history_scroll.config(command=self.history.yview)
        self.history.bind("<<TreeviewSelect>>", self.select_conversation)
        self.history.bind("<Button-1>", self.toggle_history_group)
        self.history.tag_configure("hover", background=mix(self.root, RAIL, ACCENT, 0.12))
        self.history.bind("<Motion>", self.hover_history)
        self.history.bind("<Leave>", lambda _e: self.hover_history(None))
        self.history.bind("<Button-3>", self.history_menu)
        self.bind_shortcuts(self.history)
        rail_tools = tk.Frame(rail, bg=RAIL)
        rail_tools.pack(side="bottom", fill="x", padx=14, pady=(0, 14), before=history_panel)
        self.memory_button = self.button(rail_tools, "Memory", self.open_memory, pad=9)
        self.memory_button.pack(side="left", fill="x", expand=True)
        self.customize_button = self.button(rail_tools, "Customize", self.open_customize, pad=9)
        self.customize_button.pack(side="left", fill="x", expand=True, padx=(6, 0))
        chat_tools = tk.Frame(rail, bg=RAIL)
        chat_tools.pack(side="bottom", fill="x", padx=14, pady=(0, 8), before=history_panel)
        self.hide_chat = self.button(chat_tools, "Hide chat", self.change_visibility)
        self.hide_chat.pack(side="left", fill="x", expand=True)
        self.delete_chat_button = self.button(chat_tools, "Delete chat", lambda: self.delete_chat(self.conversation_id))
        self.delete_chat_button.pack(side="left", fill="x", expand=True, padx=(6, 0))
        workspace = tk.Frame(self.shell, bg=WINDOW)
        workspace.grid(row=1, column=1, sticky="nsew", padx=16, pady=(10, 16))

        header = tk.Frame(workspace, bg=WINDOW, pady=4)
        header.pack(fill="x", pady=(0, 6))
        self.avatar = None
        try:
            self.avatar = fitted(portrait_for(self.profile), 48, 62, header)
            tk.Label(header, image=self.avatar, bg=WINDOW, borderwidth=0, highlightthickness=1,
                     highlightbackground=ACCENT).pack(side="left", padx=(0, 11))
        except (OSError, tk.TclError):
            pass
        identity = tk.Frame(header, bg=WINDOW)
        identity.pack(side="left")
        self.page_title = tk.Label(identity, text="Maeve", bg=WINDOW, fg=TEXT, anchor="w",
                                   font=(self.display_family, 24 if self.profile == "personal" else 21))
        self.page_title.pack(anchor="w")
        self.emblem = Emblem(header, color=ACCENT, height=66)
        self.presence = tk.StringVar(master=header, value="Online")
        presence = tk.Frame(identity, bg=WINDOW)
        presence.pack(anchor="w")
        self.presence_dot = tk.Label(presence, text="●", bg=WINDOW, fg="#8fd19e", font=(self.family, 8))
        self.presence_dot.pack(side="left")
        self.presence_label = tk.Label(presence, textvariable=self.presence, bg=WINDOW, fg=MUTED,
                                       font=(self.family, 9))
        self.presence_label.pack(side="left", padx=(3, 0))
        # Her "Online" status doubles as the health check button: click it to see models, GPU and tools.
        for widget in (self.presence_dot, self.presence_label):
            widget.configure(cursor="hand2")
            widget.bind("<Button-1>", lambda _e: self.open_health())
            widget.bind("<Enter>", lambda _e: self.presence_label.configure(fg=ACCENT))
            widget.bind("<Leave>", lambda _e: self.presence_label.configure(fg=MUTED))
        if self.health:
            self.show_health_summary(*self.health)
        tk.Label(presence, textvariable=self.nav_status, bg=WINDOW, fg=MUTED,
                 font=(self.family, 9)).pack(side="left", padx=(10, 0))
        self.model_line = tk.StringVar(master=self.root, value=self.describe_models())
        tk.Label(identity, textvariable=self.model_line, bg=WINDOW, fg=MUTED, anchor="w", justify="left",
                 wraplength=330, font=(self.family, 8)).pack(anchor="w")
        self.voice = self.button(header, "Read aloud: off", self.toggle_voice)
        self.voice.pack(side="right")
        self.voice_options = self.button(header, "Voice ▾", None, pad=11)
        voice_menu = tk.Menu(self.voice_options, tearoff=False, bg=RAIL, fg=TEXT,
                             activebackground=INPUT, activeforeground=TEXT)
        voice_menu.add_command(label="Start Voice", command=lambda: self.start_voice("active"))
        voice_menu.add_command(label='Arm “Hey Maeve”', command=lambda: self.start_voice("wake"))
        voice_menu.add_checkbutton(label='Listen for “Hey Maeve” whenever Maeve is open', variable=self.wake_on_start,
                                   command=self.toggle_wake_on_start, selectcolor=TEXT)
        voice_menu.add_separator()
        voice_menu.add_command(label="Audition voices…", command=self.open_voice_panel)
        voice_menu.add_command(label="Microphone and pauses…", command=self.open_voice_settings)
        self.voice_options.configure(menu=voice_menu)
        self.voice_options.pack(side="right", padx=(0, 6))
        self.stop_voice_button = self.button(header, "Stop Voice", self.stop_voice)
        self.voice_mic_button = self.button(header, "Mute mic", self.toggle_voice_mic, pad=8)
        self.start_voice_button = self.button(header, "Start Voice", lambda: self.start_voice("active"), pad=8)
        self.start_voice_button.pack(side="right", padx=(0, 6))
        self.history_button = self.button(header, "History", self.toggle_history)
        self.tools_button = self.button(header, "Tools", self.toggle_tools, pad=9)
        self.view_button = self.button(header, "View ▾", None, pad=11)
        self.view_button.pack(side="right", padx=(0, 8))
        self.gallery_button = self.button(header, "Gallery", self.open_gallery, pad=9, icon="gallery")
        self.gallery_button.pack(side="right", padx=(0, 6))
        self.studio_button = self.button(header, "Studio", self.open_studio, pad=9, icon="studio")
        self.studio_button.pack(side="right", padx=(0, 6))
        self.music_button = self.button(header, "Music", self.open_music, pad=9, icon="music")
        self.music_button.pack(side="right", padx=(0, 6))
        self.tales_button = self.button(header, "Tales", self.open_tales, pad=9, icon="tales")
        self.tales_button.pack(side="right", padx=(0, 6))
        self.books_button = self.button(header, "Books", self.open_books, pad=9, icon="books")
        self.books_button.pack(side="right", padx=(0, 6))
        menu = tk.Menu(self.view_button, tearoff=False, bg=RAIL, fg=TEXT, activebackground=INPUT,
                       activeforeground=TEXT, selectcolor=ACCENT)
        menu.add_checkbutton(label="Companion panel", variable=self.companion_enabled,
                             command=lambda: self.submit("appearance", ("companion_panel", self.companion_enabled.get())))
        menu.add_checkbutton(label="Reduced motion", variable=self.reduced_motion,
                             command=lambda: self.submit("appearance", ("reduced_motion", self.reduced_motion.get())))
        menu.add_checkbutton(label="Core and music panel", variable=self.side_panel_enabled,
                             command=lambda: self.submit("appearance", ("side_panel", self.side_panel_enabled.get())))
        menu.add_separator()
        menu.add_command(label="Command palette…   Ctrl+K", command=self.open_palette)
        menu.add_command(label="Health check…", command=self.open_health)
        self.hotkey_enabled = tk.BooleanVar(master=self.root, value=bool(self.window_state.get("summon_hotkey", True)))
        menu.add_checkbutton(label=f"Summon Maeve from anywhere ({GlobalHotkey.LABEL})", variable=self.hotkey_enabled,
                             command=self.toggle_hotkey)
        menu.add_separator()
        menu.add_command(label="Make her yours…", command=lambda: _jaeger_tutorials.open_make_her_yours(self.root))
        menu.add_command(label="Tutorials…   F1", command=lambda: _jaeger_tutorials.open_tutorials(self.root))
        menu.add_command(label="Add or remove features…", command=lambda: _jaeger_tutorials.open_features(self.root))
        menu.add_command(label="Check for updates…", command=lambda: _jaeger_tutorials.check_updates(self.root))
        if self.mini_available:
            menu.add_separator()
            menu.add_checkbutton(label="Show Mini Maeve", variable=self.mini_enabled,
                                 command=lambda: self.save_mini_setting("enabled", self.mini_enabled.get()))
            menu.add_command(label="Mini Maeve settings…", command=self.open_mini_settings)
            menu.add_command(label="Mini Maeve animation preview…", command=self.open_mini_preview)
            menu.add_command(label="Reset Mini Maeve position", command=self.reset_mini_position)
        self.view_button.configure(menu=menu)

        self.body_box = RoundedBox(workspace, fill=SURFACE, border=BORDER, accent=ACCENT, radius=30, inset=12, double=True)
        self.body_box.pack(fill="both", expand=True)
        body = self.body_box.inner
        self.body = body
        style = ttk.Style(self.root)
        style.theme_use("clam")
        style.layout("Maeve.Vertical.TScrollbar", [
            ("Vertical.Scrollbar.trough", {"sticky": "ns", "children": [
                ("Vertical.Scrollbar.thumb", {"expand": "1", "sticky": "nswe"}),
            ]}),
        ])
        thumb = mix(self.root, RAIL, BORDER, 0.55)
        style.configure("Maeve.Vertical.TScrollbar", background=thumb, troughcolor=RAIL,
                        bordercolor=RAIL, lightcolor=thumb, darkcolor=thumb, width=8)
        style.map("Maeve.Vertical.TScrollbar", background=[("active", ACCENT)])
        style.configure("Maeve.Treeview", background=RAIL, fieldbackground=RAIL, foreground=TEXT,
                        borderwidth=0, bordercolor=RAIL, focuscolor=GOLD,
                        lightcolor=RAIL, darkcolor=RAIL, rowheight=28, font=(self.family, 10))
        style.map("Maeve.Treeview", background=[("selected", INPUT)], foreground=[("selected", ACCENT)])
        self.transcript_panel = tk.Frame(body, bg=SURFACE)
        self.transcript_panel.pack(fill="both", expand=True)
        self.living_room = None
        if enabled(Experiment.LIVING_ROOM):
            art = MINI_ROOM_ART if self.mini_available else ROOM_ART
            self.living_room = RoomIllustration.load(body, self.display_family, artwork=art)
            if self.living_room is None and self.mini_available:
                self.living_room = RoomIllustration.load(body, self.display_family)
        if self.living_room is not None:
            body.bind("<Configure>", self.layout_room, add=True)
        self.mini_canvas = None
        if self.mini_available:
            self.mini_canvas = tk.Canvas(body, bg=SURFACE, width=1, height=1,
                                         borderwidth=0, highlightthickness=0, takefocus=False)
            body.bind("<Configure>", self.layout_mini, add=True)
        self.room_banner = None
        if self.profile == "personal" and self.living_room is None:
            self.room_banner = tk.Canvas(self.transcript_panel, height=114, bg=WINDOW, highlightthickness=0)
            try:
                self.room_banner.photo = tk.PhotoImage(
                    master=self.room_banner, file=str(self.backend.ROOT / "assets/maeve-personal-hero.png")
                )
                image = self.room_banner.create_image(0, -20, image=self.room_banner.photo, anchor="ne")
                self.room_banner.bind("<Configure>", lambda event: event.widget.coords(image, event.width, -20))
            except (OSError, tk.TclError):
                self.room_banner.destroy()
                self.room_banner = None
        scroll = ttk.Scrollbar(self.transcript_panel, orient="vertical", style="Maeve.Vertical.TScrollbar")
        scroll.pack(side="right", fill="y", padx=(0, 5), pady=8)
        self.transcript = tk.Text(
            self.transcript_panel, wrap="word", state="disabled", bg=SURFACE, fg=TEXT,
            font=(self.family, 13), relief="flat", borderwidth=0, highlightthickness=0,
            padx=22, pady=17, selectbackground=mix(self.root, SURFACE, ACCENT, 0.45), yscrollcommand=scroll.set,
        )
        self.transcript.pack(fill="both", expand=True)
        scroll.config(command=self.transcript.yview)
        self.transcript.bind("<Configure>", self.center_column, add=True)
        self.transcript.bind("<Button-3>", self.transcript_menu)
        self.transcript.bind("<Control-f>", self.open_chat_search)
        self.bind_shortcuts(self.transcript)
        self.transcript.tag_configure("Maeve", foreground=GOLD, font=(self.display_family, 13, "bold"))
        self.transcript.tag_configure("You", foreground=ACCENT, font=(self.family, 10, "bold"), justify="right")
        self.transcript.tag_configure("notice", foreground=MUTED, spacing3=14, justify="center")
        self.transcript.tag_configure("maeve-message", spacing1=4, spacing2=3, spacing3=17, rmargin=38)
        self.transcript.tag_configure("user-message", spacing1=6, spacing2=3, spacing3=2, background=INPUT,
                                      lmargin1=38, lmargin2=38, justify="right")
        self.transcript.tag_configure("photo", spacing3=17)
        self.transcript.tag_configure("video-link", foreground=GOLD, underline=True, spacing3=17)
        self.transcript.tag_configure("code", font=("Consolas", 11), background=INPUT,
                                      lmargin1=14, lmargin2=14, spacing1=3, spacing3=4)
        self.transcript.tag_configure("activity", font=("Consolas", 10), foreground=MUTED, background=INPUT,
                                      lmargin1=14, lmargin2=30, rmargin=38, spacing1=1, spacing3=1)
        self.transcript.tag_configure("activity-head", font=(self.family, 10, "bold"), foreground=ACCENT,
                                      lmargin1=14, spacing1=6, spacing3=2)
        self.transcript.tag_bind("activity-head", "<Enter>", lambda _e: self.transcript.configure(cursor="hand2"))
        self.transcript.tag_bind("activity-head", "<Leave>", lambda _e: self.transcript.configure(cursor="xterm"))
        self.transcript.tag_configure("copy-link", font=(self.family, 10), foreground=MUTED, spacing1=2, spacing3=12)
        # A quiet strip under your messages where the hover icons and time sit (never over the text).
        self.transcript.tag_configure("meta-gap", font=(self.family, 9), spacing1=2, spacing3=10)
        # Her reply icons stay invisible (text color = background) until the pointer is over that reply.
        self.transcript.tag_configure("links-hidden", foreground=SURFACE)
        self.transcript.tag_bind("copy-link", "<Enter>", lambda _e: self.transcript.configure(cursor="hand2"))
        self.transcript.tag_bind("copy-link", "<Leave>", lambda _e: self.transcript.configure(cursor="xterm"))
        self.transcript.tag_bind("retry-link", "<Button-1>", lambda _e: self.try_again())
        self.transcript.tag_configure("code-kw", foreground="#c9a7ff")
        self.transcript.tag_configure("code-str", foreground="#a8e0a0")
        self.transcript.tag_configure("code-com", foreground="#8f8a99")
        self.transcript.tag_configure("md-line", spacing1=2, spacing2=3, spacing3=5, rmargin=38)
        self.transcript.tag_configure("md-bullet", lmargin1=12, lmargin2=28)
        self.transcript.tag_configure("md-bold", font=(self.family, 13, "bold"))
        self.transcript.tag_configure("md-heading", font=(self.family, 14, "bold"), spacing1=8)
        self.transcript.tag_configure("md-code", font=("Consolas", 11), background=INPUT)
        self.transcript.tag_configure("md-gap", font=(self.family, 6), spacing3=6)
        self.transcript.tag_configure("search-hit", background=mix(self.root, SURFACE, GOLD, 0.35))
        self.transcript.tag_configure("search-current", background=GOLD, foreground=WINDOW)
        self.transcript.tag_configure("pin-flash", background=mix(self.root, SURFACE, ACCENT, 0.28))
        self.hover_actions = HoverActions(self)
        self.pin_strip = PinStrip(self, self.transcript_panel)
        self.palette = None
        welcome_colors = {}
        self.pages = WelcomePage(body, family=self.family, display_family=self.display_family,
                                 prefill=self.prefill_message, send=self.workspace_send, profile=self.profile,
                                 colors={"surface": welcome_colors.get("surface", SURFACE),
                                         "card": welcome_colors.get("input", INPUT),
                                         "border": welcome_colors.get("border", BORDER),
                                         "ink": welcome_colors.get("ink", TEXT),
                                         "muted": welcome_colors.get("muted", MUTED),
                                         "accent": welcome_colors.get("accent", GOLD)})
        self.side_panel = None
        if self.profile == "professional":
            self.side_panel = SidePanel(body, family=self.family, display_family=self.display_family,
                                        colors=self.pages.colors, mood=self.core_mood,
                                        still=self.reduced_motion.get, open_music=self.open_music,
                                        frames=getattr(self.pages.core, "sources", None))
            self.side_panel.pack_propagate(False)
            body.bind("<Configure>", lambda _event: self.layout_side_panel(), add=True)

        footer = tk.Frame(workspace, bg=WINDOW)
        self.footer = footer
        footer.pack(side="bottom", fill="x", pady=(10, 0), before=self.body_box)
        self.context_bar = tk.Frame(footer, bg=WINDOW)
        self.context_label = tk.Label(self.context_bar, bg=WINDOW, fg=GOLD, anchor="w", font=(self.family, 9))
        self.context_label.pack(side="left", fill="x", expand=True)
        self.composer_box = RoundedBox(footer, fill=INPUT, border=BORDER, accent=ACCENT, radius=20, inset=8, fit_height=True,
                                       brackets=False)
        self.composer_box.pack(fill="x")
        self.composer = tk.Text(
            self.composer_box.inner, height=2, wrap="word", undo=True, bg=INPUT, fg=TEXT, insertbackground=TEXT,
            font=(self.family, 12), padx=11, pady=7, relief="flat", borderwidth=0, highlightthickness=0,
        )
        self.composer.pack(fill="x")
        self.spelling = SpellCheckedText(self.composer, menu_options={
            "bg": RAIL, "fg": TEXT, "activebackground": INPUT, "activeforeground": TEXT,
            "disabledforeground": MUTED})
        self.composer.bind("<FocusIn>", lambda _e: self.composer_box.glow(self.focus_glow), add=True)
        self.composer.bind("<FocusOut>", lambda _e: self.composer_box.glow(None), add=True)
        self.composer_box.bind("<Button-1>", lambda _e: self.composer.focus_set())
        self.attachment_bar = tk.Frame(footer, bg=WINDOW)
        self.attachment_label = tk.Label(self.attachment_bar, bg=WINDOW, fg=GOLD, anchor="w",
                                        justify="left", font=(self.family, 9))
        self.attachment_label.pack(side="left", fill="x", expand=True)
        self.remove_files_button = self.button(self.attachment_bar, "Clear files", self.clear_attachments, pad=6)
        self.remove_files_button.pack(side="right")
        self.reference_file_menu = self.button(self.attachment_bar, "Use photo ▾", None, pad=9)
        # Generate prompt (Dec 10, the user asked): detailed director's / photographer's notes for the picture.
        self.prompt_file_button = self.button(self.attachment_bar, "✦ Generate prompt", self.prompt_for_dropped, pad=9)
        reference_actions = tk.Menu(self.reference_file_menu, tearoff=False)
        reference_actions.add_command(label="Recreate with Maeve…", command=self.use_dropped_reference)
        reference_actions.add_command(label="Recreate and animate…",
                                      command=lambda: self.use_dropped_reference(video=True))
        self.reference_file_menu.configure(menu=reference_actions)
        self.attachment_bar.bind("<Configure>", lambda event: self.attachment_label.configure(
            wraplength=max(120, event.width - 330)))
        self.composer.bind("<Return>", self.send_key)
        self.composer.bind("<Up>", self.recall_previous)
        self.composer.bind("<Down>", self.recall_next)
        self.composer.bind("<Control-f>", self.open_chat_search)
        self.composer.bind("<Control-F>", self.open_chat_search)
        self.composer.bind("<Configure>", lambda _e: self.fit_composer(), add=True)
        self.composer.bind("<KeyRelease>", self.watch_snippet_typing, add=True)
        self.composer.bind("<Tab>", self.snippet_key)
        self.composer.bind("<FocusOut>", lambda _e: self.root.after(150, self.close_snippet_popup), add=True)
        self.bind_shortcuts(self.composer)
        self.composer.bind("<<Paste>>", self.paste_picture, add=True)
        self.placeholder = tk.Label(self.composer, text=PLACEHOLDER, bg=INPUT, fg=MUTED,
                                    font=(self.family, 12), cursor="xterm", borderwidth=0, padx=0, pady=0)
        self.placeholder.bind("<Button-1>", lambda _: self.composer.focus_set())
        self.composer.bind("<<Modified>>", self.update_placeholder)
        self.update_placeholder()
        controls = tk.Frame(footer, bg=WINDOW)
        controls.pack(fill="x", pady=(8, 0))
        self.video_button = SoftButton(controls, text="+", bg=INPUT, fg=TEXT, accent=ACCENT, disabled_fg="#927b89",
                                       font=(self.family, 15, "bold"), padx=14, pady=3, radius=16)
        self.video_button.pack(side="left", padx=(0, 10))
        more = tk.Menu(self.video_button, tearoff=False, bg=RAIL, fg=TEXT, activebackground=INPUT,
                       activeforeground=TEXT, font=(self.family, 10))
        more.add_command(label="Attach files…", command=self.choose_attachments)
        more.add_command(label="Her pictures…   Ctrl+G", command=self.open_gallery)
        self.snippet_menu = tk.Menu(more, tearoff=False, bg=RAIL, fg=TEXT, activebackground=INPUT,
                                    activeforeground=TEXT, postcommand=self.fill_snippet_menu)
        more.add_cascade(label="Snippets   //name", menu=self.snippet_menu)
        more.add_command(label="Add code for context…", command=self.choose_snippet)
        more.add_separator()
        more.add_command(label="Animate my latest photo", command=lambda: self.workspace_send("/video"))
        more.add_command(label="Animate my latest photo (fast)", command=lambda: self.workspace_send("/video fast"))
        more.add_command(label="Animate an image…", command=self.choose_video_image)
        if self.profile == "personal":
            more.add_command(label="Recreate a reference photo…", command=self.choose_maeve_reference)
            more.add_command(label="Recreate and animate a reference…",
                             command=lambda: self.choose_maeve_reference(video=True))
        more.add_separator()
        more.add_command(label="Read a Bible passage…", command=self.ask_passage)
        more.add_command(label="ESV setup…", command=self.setup_esv)
        more.add_command(label="Ask The Archives", command=self.prefill_archives)
        more.add_separator()
        more.add_command(label="Organize a folder…", command=lambda: self.workspace_send("/organize"))
        more.add_command(label="Check for driver updates", command=lambda: self.workspace_send("/drivers updates"))
        more.add_command(label="Sync memories and skills…", command=self.sync_memories)
        self.video_button.configure(menu=more)
        self.style_button = self.button(controls, self.style_label(), None, pad=9)
        self.style_menu = tk.Menu(self.style_button, tearoff=False, bg=RAIL, fg=TEXT, activebackground=INPUT,
                                  activeforeground=TEXT, selectcolor=ACCENT, font=(self.family, 10),
                                  postcommand=self.fill_style_menu)
        self.style_button.configure(menu=self.style_menu)
        self.style_button.pack(side="left", padx=(0, 10))
        self.status = tk.StringVar(value="Loading conversation…")
        tk.Label(controls, textvariable=self.status, bg=WINDOW, fg=MUTED,
                 font=(self.family, 10), anchor="w").pack(side="left", fill="x", expand=True)
        self.word_count = tk.StringVar(value="")
        self.word_count_label = tk.Label(controls, textvariable=self.word_count, bg=WINDOW, fg=MUTED,
                                         font=(self.family, 9))
        self.voice_transcript_label = tk.Label(footer, bg=WINDOW, fg=MUTED, anchor="w", justify="left",
                                               font=(self.family, 9))
        footer.bind("<Configure>", lambda event: self.voice_transcript_label.configure(
            wraplength=max(150, event.width - 12)))
        self.send_button = self.button(controls, "Send", self.send, primary=True, pad=10)
        self.send_button.pack(side="right")
        self.word_count_label.pack(side="right", padx=(0, 10))
        self.length_button = self.button(controls, self.length_label(), None, pad=8)
        length_menu = tk.Menu(self.length_button, tearoff=False, bg=RAIL, fg=TEXT, activebackground=INPUT,
                              activeforeground=TEXT, selectcolor=ACCENT)
        for value, label in (("short", "Short answers"), ("normal", "Normal answers"), ("detailed", "Detailed answers")):
            length_menu.add_radiobutton(label=label, value=value, variable=self.reply_length,
                                        command=self.change_length)
        self.length_button.configure(menu=length_menu)
        self.length_button.pack(side="right", padx=(0, 8), before=self.word_count_label)
        self.attach_button = self.button(controls, "Attach…", self.choose_attachments, pad=8)
        self.listen_button = self.button(controls, "🎙 Talk", lambda: self.submit("listen"), pad=10)
        self.listen_button.pack(side="right", padx=(0, 8))
        self.archives_button = self.button(controls, "The Archives", self.prefill_archives, pad=9)
        self.cancel_button = self.button(controls, "Cancel", self.cancel_reply, pad=9)
        self.interrupt_button = self.button(controls, "Interrupt", self.interrupt_voice, pad=9)
        self.snippet_button = self.button(controls, "Open code…", self.choose_snippet, pad=9)
        self.clear_context = self.button(self.context_bar, "Clear", self.drop_context, pad=6)
        self.clear_context.pack(side="right")

    def render_workspace(self):
        self.pages.show(self.workspace)
        self.apply_workspace_colors()
        self.page_title.configure(text="Maeve")
        self.nav_status.set("")
        if self.voice_mode is None:
            for control in (self.voice, self.voice_options, self.start_voice_button, self.view_button,
                            self.gallery_button, self.studio_button, self.music_button, self.tales_button,
                            self.books_button):
                control.pack_forget()
            self.voice.pack(side="right")
            self.voice_options.pack(side="right", padx=(0, 6))
            self.start_voice_button.pack(side="right", padx=(0, 6))
            self.view_button.pack(side="right", padx=(0, 6))
            self.gallery_button.pack(side="right", padx=(0, 6))
            self.studio_button.pack(side="right", padx=(0, 6))
            self.music_button.pack(side="right", padx=(0, 6))
            self.tales_button.pack(side="right", padx=(0, 6))
            self.books_button.pack(side="right", padx=(0, 6))
        self.emblem.pack_forget()
        self.emblem.pack(side="left", fill="x", expand=True, padx=12)
        self.footer.pack(side="bottom", fill="x", pady=(10, 0), before=self.body_box)
        if not self.compact:
            self.rail.grid()
        self.voice_transcript_label.pack_forget()
        self.history_button.pack_forget()
        if self.compact:
            self.history_button.pack(side="right", padx=(0, 6), after=self.view_button)
        self.update_context()
        self.update_attachments()
        self.display_content()
        self.layout_companion()

    def apply_workspace_colors(self):
        window, _, surface, field, border, gold, text, muted, accent = self.colors
        self.body.configure(bg=surface)
        self.body_box.set_colors(surface, border, accent=accent)
        self.composer_box.set_colors(field, border, accent=accent)
        self.focus_glow = accent
        self.transcript_panel.configure(bg=surface)
        self.transcript.configure(bg=surface, fg=text)
        self.composer.configure(bg=field, fg=text, insertbackground=text)
        self.placeholder.configure(bg=field, fg=muted)
        self.send_button.configure(bg=accent, fg=window, highlightbackground=border, highlightcolor=accent)
        self.transcript.tag_configure("Maeve", foreground=gold)
        self.transcript.tag_configure("You", foreground=accent)
        self.transcript.tag_configure("notice", foreground=muted)
        self.transcript.tag_configure("code", background=field)
        self.transcript.tag_configure("activity", foreground=muted, background=field)
        self.transcript.tag_configure("md-code", background=field)
        self.transcript.tag_configure("user-message", background=field)
        self.transcript.tag_configure("activity-head", foreground=accent)
        self.transcript.tag_configure("copy-link", foreground=muted)
        self.transcript.tag_configure("links-hidden", foreground=surface)
        self.transcript.tag_configure("md-heading", foreground=gold)
        self.transcript.tag_configure("video-link", foreground=gold)

    def display_content(self):
        empty = self.transcript.compare("end-1c", "==", "1.0")
        show_pages = self.workspace == "home" or self.showing_tools or empty
        if show_pages:
            self.transcript_panel.pack_forget()
            self.pages.frame.pack(fill="both", expand=True)
        else:
            self.pages.frame.pack_forget()
            self.transcript_panel.pack(fill="both", expand=True)
            self.transcript.see("end")
        self.layout_room()
        self.layout_mini()
        if self.room_banner:
            if not show_pages and not self.compact:
                self.room_banner.pack(side="top", fill="x", before=self.transcript)
            else:
                self.room_banner.pack_forget()
        self.tools_button.configure(text="Chat" if self.showing_tools and not empty else "Tools",
                                    state="disabled" if empty or self.busy else "normal")

    def center_column(self, event):
        # Keep lines a comfortable length on wide windows by centering the conversation.
        pad = max(22, (event.width - 960) // 2)
        if int(self.transcript.cget("padx")) != pad:
            self.transcript.configure(padx=pad)
        size = self.photo_box()
        if getattr(self, "photo_size", None) != size:
            if getattr(self, "photo_job", None):
                self.root.after_cancel(self.photo_job)
            self.photo_job = self.root.after(250, self.rescale_photos)

    def photo_box(self):
        """How big a photo in the chat may be: most of the column, but never taller than the view."""
        width = self.transcript.winfo_width() - 2 * int(self.transcript.cget("padx"))
        height = self.transcript.winfo_height()
        return max(180, min(width * 0.7, 720)) // 20 * 20, max(180, min(height * 0.72, 720)) // 20 * 20

    def rescale_photos(self):
        self.photo_job = None
        self.photo_size = size = self.photo_box()
        for index, (name, path) in enumerate(getattr(self, "photo_sources", [])):
            picture = fitted(path, *size, self.root, upscale=False)
            if picture is None:
                continue
            try:
                self.transcript.image_configure(name, image=picture)
            except tk.TclError:
                continue
            for slot, (image_name, _full, small) in enumerate(self.images):
                if image_name == name:
                    self.images[slot] = (name, picture, small)

    @staticmethod
    def room_default(profile):
        return profile == "personal"

    def core_mood(self):
        if self.voice_phase in ("speaking", "listening"):
            return self.voice_phase
        return "thinking" if self.busy and not self.closing else "idle"

    def layout_side_panel(self):
        panel = getattr(self, "side_panel", None)
        if panel is None or not panel.winfo_exists():
            return
        width = self.body.winfo_width()
        # The start screen already shows her core front and center, so the panel waits for a chat.
        on_start = bool(self.pages.frame.winfo_manager())
        if self.room_enabled.get() or not self.side_panel_enabled.get() or width < 740 or on_start:
            if panel.winfo_manager():
                panel.pack_forget()
            return
        panel.configure(width=max(260, min(380, width * 3 // 10)))
        content = self.pages.frame if self.pages.frame.winfo_manager() else self.transcript_panel
        if not panel.winfo_manager():
            panel.pack(side="right", fill="y", before=content)
        else:
            slaves = self.body.pack_slaves()
            if content in slaves and slaves.index(panel) > slaves.index(content):
                panel.pack_configure(before=content)

    def layout_room(self, _event=None):
        self.layout_side_panel()
        if self.living_room is None:
            return
        if not self.room_enabled.get():
            if self.living_room.winfo_manager():
                self.living_room.pack_forget()
            return
        welcome = bool(self.pages.frame.winfo_manager())
        content = self.pages.frame if welcome else self.transcript_panel
        # The room is a centerpiece on a new chat and steps back once you're talking.
        self.living_room.arrange(self.body.winfo_width(), self.body.winfo_height(), content,
                                 share=0.45 if welcome else 0.34)

    def layout_mini(self, _event=None):
        if not self.mini_available:
            return
        canvas = self.mini_canvas
        visible = (self.mini_values["enabled"] and self.room_enabled.get() and self.workspace != "home"
                   and not self.intro and not self.closing)
        if not visible:
            canvas.pack_forget()
            if self.mini:
                self.mini.detach()
            return
        if self.mini is None:
            try:
                assets = MiniAssets()
            except (OSError, ValueError, KeyError, ImportError) as error:
                self.mini_available = False
                self.mini_enabled.set(False)
                self.nav_status.set(f"Mini Maeve unavailable: {error}")
                return
            self.mini = MiniCompanion(self.root, assets, self.mini_preferences, self.save_mini_setting,
                                      self.open_mini_preview, self.focus_mini_chat)
        if self.living_room and self.living_room.winfo_manager():
            canvas.pack_forget()
            if self.living_room.mini_room:
                self.mini.attach(self.living_room, floor_path=self.living_room.companion_path,
                                 bench_path=self.living_room.companion_bench,
                                 climb_path=self.living_room.companion_climb)
            else:
                inset = 36 if self.living_room.side else 24
                self.mini.attach(self.living_room, bottom_inset=inset)
            return
        width, height = self.body.winfo_width(), self.body.winfo_height()
        content = self.pages.frame if self.pages.frame.winfo_manager() else self.transcript_panel
        side = width >= 510
        side_name, fill = ("right", "y") if side else ("top", "x")
        scale = self.mini_values["scale"]
        if side:
            canvas.configure(bg=self.body.cget("bg"), width=min(width * 2 // 5, round(DISPLAY_SIZE * scale) + 38))
        else:
            canvas.configure(bg=self.body.cget("bg"), height=min(max(80, height // 2), round(DISPLAY_SIZE * scale) + 18))
        if canvas.winfo_manager() != "pack" or canvas.pack_info()["side"] != side_name:
            canvas.pack_forget()
            canvas.pack(side=side_name, fill=fill, before=content)
        elif self.body.pack_slaves().index(canvas) > self.body.pack_slaves().index(content):
            canvas.pack_configure(before=content)
        self.mini.attach(canvas)

    def render_mini_atlas(self):
        self.events.put(("mini_raster", rasterize_atlas()))

    def mini_preferences(self):
        return self.mini_values | {"reduced_motion": self.reduced_motion.get() or self.mini_values["reduced_motion"]}

    def save_mini_setting(self, name, value):
        self.apply_mini_settings(self.mini_values | {name: value})

    def apply_mini_settings(self, values, *, persist=True):
        self.mini_values = mini_settings.validated(values)
        self.mini_enabled.set(self.mini_values["enabled"])
        if isinstance(self.intro, (MiniStartupIntro, MiniSecretIntro)):
            self.intro.start(self.mini_preferences()["reduced_motion"])
        if persist and not self.closing and not self.failed:
            self.jobs.put(("mini_settings", self.mini_values))
        self.layout_mini()
        if self.mini:
            self.mini.refresh_settings()

    def open_mini_settings(self):
        if self.mini_panel is not None and self.mini_panel.winfo_exists():
            self.mini_panel.lift()
        else:
            self.mini_panel = mini_settings.MiniSettingsPanel(
                self.root, self.mini_values, self.apply_mini_settings, self.open_mini_preview)

    def open_mini_preview(self):
        try:
            if self.mini_preview_server is None:
                self.mini_preview_server = AssetServer()
            opened = webbrowser.open(self.mini_preview_server.url + "preview.html")
            if not opened:
                self.nav_status.set("Could not open the Mini Maeve animation preview")
        except OSError as error:
            self.nav_status.set(f"Mini Maeve preview unavailable: {error}")

    def reset_mini_position(self):
        if self.mini:
            self.mini.reset_position()
        else:
            self.save_mini_setting("position", None)

    def focus_mini_chat(self):
        if self.workspace != "home" and not self.busy:
            self.composer.focus_set()

    def mini_activity(self, activity, *, transient=False):
        if self.mini_typing_timer is not None:
            self.root.after_cancel(self.mini_typing_timer)
            self.mini_typing_timer = None
        panel = getattr(self, "side_panel", None)
        if transient and panel is not None:
            try:
                panel.react(activity)  # the core flares, ripples or flickers with her moments
            except tk.TclError:
                pass
        if self.mini:
            if transient:
                self.mini.notify(activity)
            else:
                self.mini.set_activity(activity)

    def clear_mini_typing(self):
        self.mini_typing_timer = None
        if self.mini and not self.busy:
            self.mini.set_activity("idle")

    def toggle_tools(self):
        self.showing_tools = not self.showing_tools
        self.display_content()

    def show_workspace(self, workspace):
        if self.busy or self.closing or self.workspace == workspace:
            return False
        return self.submit("workspace", workspace)

    def switch_profile(self, event=None):
        return "break"  # JaegerAI has one profile
        if self.busy or self.closing or self.failed or self.windows_review or self.root.grab_current():
            return "break"
        if event is not None and self.profile_shortcut_held:
            return "break"
        if event is not None:
            self.profile_shortcut_held = True
        target = "professional" if self.profile == "personal" else "personal"
        self.submit("profile", target)
        return "break"

    def release_profile_shortcut(self, _event):
        self.profile_shortcut_held = False

    def clear_profile_shortcut_if_unfocused(self):
        if self.root.focus_get() is None:
            self.profile_shortcut_held = False

    def bind_switch(self, window):
        for key in ("m", "M"):
            window.bind(f"<Control-Alt-Shift-KeyPress-{key}>", self.switch_profile)
            window.bind(f"<KeyRelease-{key}>", self.release_profile_shortcut, add=True)
        window.bind("<FocusOut>", lambda _event: self.root.after_idle(self.clear_profile_shortcut_if_unfocused),
                    add=True)

    def change_profile(self, profile):
        entering_secret = profile == "personal" and self.profile != "personal"
        self.remember_window()
        self.keep_draft(repeat=False)
        self.snippets = SnippetStore(self.databases[profile])
        self.close_snippet_popup()
        self.restore_chat = None  # switching to the other Maeve also starts on a new chat
        self.reply_marks = {}
        self.draft_store = DraftStore(self.databases[profile])
        self.pin_store = PinStore(self.databases[profile])  # each Maeve keeps her own pins
        self.message_info = {}
        self.last_message_tag = {}
        if self.health_card is not None and self.health_card.exists():
            self.health_card.window.destroy()
        self.health_card = None
        self.draft_key = None
        self.draft_restore_pending = False
        self.sent_messages = []
        if self.chat_search is not None and self.chat_search.window.winfo_exists():
            self.chat_search.close()
        self.chat_search = None
        if self.gallery is not None and self.gallery.window.winfo_exists():
            self.gallery.close()  # each Maeve has her own gallery
        self.gallery = None
        if self.mini:
            self.mini.detach()
            self.mini_activity("idle")
        if self.mini_panel is not None and self.mini_panel.winfo_exists():
            self.mini_panel.destroy()
        self.mini_values = mini_settings.DEFAULTS.copy()
        self.room_enabled.set(self.room_default(profile))
        self.companion.hide()
        if self.intro:
            self.intro.dismiss()
        if self.memory_panel and self.memory_panel.window.winfo_exists():
            self.memory_panel.window.destroy()
        self.memory_panel = None
        self.close_voice_panels()
        self.close_reader()
        self.shell.destroy()
        self.profile = profile
        if (music := sys.modules.get("maeve_music")) is not None:
            music.SERVICE.set_profile(profile)
        self.workspace = "home"
        self.chat_opened = False
        self.conversation_id = None
        self.conversations = []
        self.history_open = {"pinned": True, "today": True, "older": True, "hidden": False}
        self.context.clear()
        self.attachments = ()
        self.attachment_workspace = None
        self.attachment_notice = ""
        self.pending_drop_reference = None
        self.images.clear()
        self.showing_tools = False
        self.rebuild()
        self.set_busy(True)
        self.mini_secret_pending = self.mini_available and entering_secret
        if entering_secret and not self.mini_available:
            self.intro = DeskIntro(self.root, self.family, self.finish_intro)

    def prefill_message(self, message):
        if self.busy:
            return
        if not self.composer.get("1.0", "end-1c").strip():
            self.composer.insert("1.0", message)
        self.composer.mark_set("insert", "end-1c")
        self.composer.focus_set()

    def prefill_archives(self):
        if self.busy:
            return
        text = self.composer.get("1.0", "end-1c").strip()
        if text.casefold() == "/archives":
            if not self.composer.get("end-2c", "end-1c").isspace():
                self.composer.insert("end-1c", " ")
        elif text.startswith("/") and not text.casefold().startswith("/archives "):
            self.status.set("Clear the current command to ask The Archives.")
            return
        elif not text.casefold().startswith("/archives "):
            self.composer.insert("1.0", "/archives ")
        self.composer.mark_set("insert", "end-1c")
        self.composer.focus_set()
        self.status.set("Type a question for your indexed files.")

    def update_context(self):
        selected = self.context.get(self.workspace)
        if selected:
            self.context_label.configure(text=selected[0])
            self.context_bar.pack(fill="x", pady=(0, 4), before=self.composer_box)
        else:
            self.context_bar.pack_forget()

    def drop_context(self):
        self.context.pop(self.workspace, None)
        self.update_context()

    def choose_snippet(self):
        source = filedialog.askopenfilename(
            parent=self.root, title="Open a code snippet",
            filetypes=[("Code and text", ("*.py", "*.js", "*.ts", "*.tsx", "*.html", "*.css", "*.json",
                                         "*.ps1", "*.cmd", "*.md", "*.txt", "*.log", "*.sql", "*.yaml", "*.yml")),
                       ("All files", "*")],
        )
        if not source:
            return
        source = Path(source)
        try:
            with source.open("rb") as stream:
                data = stream.read(4 * CONTEXT_LIMIT + 1)
            snippet = data.decode("utf-8-sig")
            if not snippet.strip() or "\x00" in snippet:
                raise ValueError("Choose a nonempty UTF-8 text file.")
            if len(snippet) > CONTEXT_LIMIT - 180 or len(data) > 4 * CONTEXT_LIMIT:
                raise ValueError("Choose a snippet under 7,820 characters or paste the relevant section.")
        except (OSError, ValueError) as error:
            self.status.set(f"Could not attach code. {error}")
            return
        name = source.name
        self.context[self.workspace] = (f"Code attached · {name}", f"File excerpt from {name}\n\n{snippet}")
        self.update_context()
        self.composer.focus_set()

    def close_reader(self):
        if self.esv_setup:
            self.esv_setup.destroy()
            self.esv_setup = None
        if self.reader and self.reader.winfo_exists():
            self.reader.destroy()
        self.reader = None

    def setup_esv(self, passage=None):
        if self.esv_setup:
            self.esv_setup.lift()
            return
        parent = self.reader or self.root
        window, _, _, field, border, gold, text, muted, accent = self.colors
        self.esv_setup = dialog = tk.Toplevel(parent, bg=window)
        dialog.title("Connect Crossway ESV")
        dialog.transient(parent)
        dialog.resizable(False, False)
        body = tk.Frame(dialog, bg=window, padx=18, pady=16)
        body.pack(fill="both", expand=True)
        tk.Label(body, text="Read the ESV in Maeve", bg=window, fg=gold,
                 font=(self.display_family, 20)).pack(anchor="w")
        tk.Label(body, text="Create an API application with Crossway, then enter its key here. "
                            "Windows protects the saved key for your account.",
                 bg=window, fg=muted, font=(self.family, 10), wraplength=380,
                 justify="left").pack(anchor="w", pady=(5, 12))
        key_entry = tk.Entry(body, show="•", bg=field, fg=text, insertbackground=text,
                             width=44, font=(self.family, 11), relief="flat",
                             highlightthickness=1, highlightbackground=border, highlightcolor=accent)
        tk.Label(body, text="Crossway API key", bg=window, fg=text, font=(self.family, 10)).pack(anchor="w")
        key_entry.pack(fill="x", ipady=6)
        feedback = tk.StringVar(master=dialog)
        tk.Label(body, textvariable=feedback, bg=window, fg=muted, font=(self.family, 9),
                 wraplength=380, justify="left", anchor="w").pack(fill="x", pady=(6, 8))
        controls = tk.Frame(body, bg=window)
        controls.pack(fill="x")

        def close():
            key_entry.configure(state="normal")
            key_entry.delete(0, "end")
            self.esv_setup = None
            dialog.destroy()

        def get_key():
            try:
                opened = webbrowser.open(APPLICATION_URL, new=2)
            except (OSError, webbrowser.Error):
                opened = False
            if not opened:
                feedback.set(APPLICATION_URL)

        def forget():
            try:
                remove_key()
            except OSError as error:
                feedback.set(str(error))
                return
            forget_button.configure(state="disabled")
            feedback.set("Saved key removed." if not esv_key() else "Saved key removed. This launch still has an environment key.")
            if passage is not None:
                close()
                self.show_passage(passage)

        def verified(_, error):
            if self.esv_setup is not dialog:
                return
            if not error:
                try:
                    save_key(candidate)
                except (OSError, ValueError) as failure:
                    error = str(failure)
            if error:
                feedback.set(error)
                key_entry.configure(state="normal")
                key_entry.focus_set()
                save_button.configure(state="normal")
                forget_button.configure(state="normal" if stored else "disabled")
                return
            close()
            if passage is not None:
                self.show_passage(passage)
            else:
                self.status.set("ESV connected. Ask Maeve to read a passage, or use + then Read a Bible passage.")

        def connect(_event=None):
            nonlocal candidate
            if save_button.cget("state") == "disabled":
                return "break"
            candidate = key_entry.get().strip()
            try:
                validate_key(candidate)
            except ValueError as error:
                feedback.set(str(error))
                return "break"
            key_entry.delete(0, "end")
            key_entry.configure(state="disabled")
            save_button.configure(state="disabled")
            forget_button.configure(state="disabled")
            feedback.set("Checking the key with Crossway…")
            self.fetch_esv(parse_reference("Psalm 23:1"), candidate, verified)
            return "break"

        candidate = ""
        try:
            stored = load_key() is not None
        except OSError as error:
            stored = True
            feedback.set(str(error))
        else:
            if stored or esv_key():
                feedback.set("An ESV key is already configured. Enter a new key to replace it.")
        self.button(controls, "Get API key", get_key, pad=9).pack(side="left")
        forget_button = self.button(controls, "Forget saved key", forget, pad=9)
        forget_button.configure(state="normal" if stored else "disabled")
        forget_button.pack(side="left", padx=5)
        save_button = self.button(controls, "Connect", connect, primary=True, pad=9)
        save_button.pack(side="right")
        self.button(controls, "Cancel", close, pad=9).pack(side="right", padx=5)
        dialog.protocol("WM_DELETE_WINDOW", close)
        dialog.bind("<Escape>", lambda _event: close())
        key_entry.bind("<Return>", connect)
        dialog.wait_visibility()
        dialog.grab_set()
        key_entry.focus_set()

    def fetch_esv(self, passage, key, callback):
        def fetch():
            try:
                result = read_esv(passage, key)
            except ValueError as error:
                self.events.put(("bible_lookup", (callback, "", str(error))))
            else:
                self.events.put(("bible_lookup", (callback, result, "")))

        Thread(target=fetch, name="ESV passage lookup", daemon=True).start()

    def ask_passage(self):
        if self.busy:
            return
        reference = simpledialog.askstring("Read a Bible passage", "Passage (for example John 3:16-21)",
                                           parent=self.root)
        if reference and (error := self.lookup_bible(reference.strip())):
            self.status.set(error)

    def lookup_bible(self, reference):
        try:
            passage = parse_reference(reference)
        except ValueError as error:
            return str(error)
        self.show_passage(passage)

    def show_passage(self, passage):
        self.close_reader()
        window, rail, surface, _, border, gold, text, muted, _ = self.colors
        key, key_error = None, ""
        if not passage.exceeds_inline_limit:
            try:
                key = load_key() or esv_key()
            except OSError as error:
                key_error = str(error)
                key = esv_key()
        official_text = ""
        self.reader = reader = tk.Toplevel(self.root, bg=window)
        reader.title(f"{passage.reference} · ESV")
        reader.geometry("620x515")
        reader.minsize(400, 315)
        reader.transient(self.root)
        reader.protocol("WM_DELETE_WINDOW", self.close_reader)
        self.bind_switch(reader)
        header = tk.Frame(reader, bg=rail, padx=18, pady=11)
        header.pack(fill="x")
        tk.Label(header, text=passage.reference, fg=gold, bg=rail,
                 font=(self.display_family, 23)).pack(anchor="w")
        tk.Label(header, text=f"{TRANSLATION}  ·  Crossway", fg=muted,
                 bg=rail, font=(self.family, 10)).pack(anchor="w")
        instructions = tk.StringVar(
            master=reader,
            value="Loading the ESV passage…" if key else "Connect Crossway once to read here in Maeve.",
        )
        if passage.exceeds_inline_limit:
            instructions.set("Choose a shorter verse range to read in Maeve, or open this selection on ESV.org.")
        elif key_error and not key:
            instructions.set(f"{key_error} Open ESV setup to reconnect.")
        heading = tk.Label(reader, textvariable=instructions, bg=window, fg=muted,
                           justify="left", anchor="w", font=(self.family, 10))
        heading.pack(fill="x", padx=15, pady=(10, 4))
        heading.bind("<Configure>", lambda event: event.widget.configure(wraplength=max(160, event.width - 3)))
        footer = tk.Frame(reader, bg=window, padx=12, pady=9)
        footer.pack(side="bottom", fill="x")

        def study():
            if self.busy:
                return
            excerpt = official_text or reader_text.get("1.0", "end-1c").strip()
            if not excerpt:
                notice.set("Open ESV.org and paste the excerpt you want to study.")
                return
            source = "Crossway ESV API" if official_text else "user-supplied excerpt marked ESV"
            context = f"{passage.reference} (ESV, {source})\n\n{excerpt}"
            if len(context) > CONTEXT_LIMIT:
                notice.set("Choose a shorter verse range to attach to the chat.")
                return
            self.context[self.workspace] = (f"ESV passage attached · {passage.reference}", context)
            self.update_context()
            self.close_reader()
            self.prefill_message(f"Help me study {passage.reference} (ESV) in context.")

        def open_esv():
            try:
                opened = webbrowser.open(passage.url, new=2)
            except (OSError, webbrowser.Error):
                opened = False
            if not opened:
                notice.set(f"Open this address in your browser: {passage.url}")

        notice = tk.StringVar(master=reader)
        feedback = tk.Label(footer, textvariable=notice, bg=window, fg=muted, anchor="w",
                            justify="left", font=(self.family, 9))
        feedback.pack(fill="x")
        feedback.bind("<Configure>", lambda event: event.widget.configure(wraplength=max(160, event.width - 3)))
        study_button = self.button(footer, "Study in chat", study, primary=True)
        study_button.pack(side="right")
        self.button(footer, "Close", self.close_reader).pack(side="right", padx=(0, 6))
        self.button(footer, "Open on ESV.org", open_esv).pack(side="left")
        if not passage.exceeds_inline_limit:
            self.button(footer, "ESV setup", lambda: self.setup_esv(passage), pad=9).pack(side="left", padx=5)
        scroll = ttk.Scrollbar(reader, orient="vertical", style="Maeve.Vertical.TScrollbar")
        scroll.pack(side="right", fill="y")
        reader_text = tk.Text(reader, height=8, wrap="word", bg=surface, fg=text, relief="flat",
                              padx=18, pady=13, font=(self.family, 12), highlightthickness=1,
                              highlightbackground=border, yscrollcommand=scroll.set)
        scroll.configure(command=reader_text.yview)
        reader_text.pack(fill="both", expand=True)
        reader.bind("<Escape>", lambda _event: self.close_reader())
        reader_text.focus_set()
        if key:
            reader_text.configure(state="disabled")
            study_button.configure(state="disabled")

            def show_result(text_result, error):
                nonlocal official_text
                if self.reader is not reader:
                    return
                study_button.configure(state="normal")
                reader_text.configure(state="normal")
                if error:
                    instructions.set(f"{error} You can read on ESV.org and paste an excerpt here.")
                    return
                official_text = text_result
                instructions.set("Read the passage or attach it to a study chat.")
                reader_text.insert("1.0", official_text)
                reader_text.configure(state="disabled")

            self.fetch_esv(passage, key, show_result)

    def play_startup_intro(self):
        mini_pending, self.mini_startup_pending = self.mini_startup_pending, False
        core_pending, self.core_launch_pending = self.core_launch_pending, False
        if not (mini_pending or core_pending):
            return
        if (self.closing or self.failed or self.profile != "professional"
                or self.intro or self.mini_preferences()["reduced_motion"]):
            return
        if mini_pending and self.room_enabled.get():
            try:
                self.intro = MiniStartupIntro(self.root, self.family, self.display_family, self.finish_intro)
                return
            except (OSError, ValueError, KeyError, TypeError, ImportError):
                # An optional intro must never block Home if its assets are unavailable.
                pass
        # Regular Maeve opens with her core powering up and gliding into the start screen.
        try:
            from maeve_core_launch import CoreLaunchIntro
            self.intro = CoreLaunchIntro(self.root, self.family, self.pages, self.finish_intro)
        except (OSError, ValueError, ImportError, tk.TclError):
            self.intro = None

    def play_secret_intro(self):
        if not self.mini_secret_pending:
            return
        self.mini_secret_pending = False
        if (self.closing or self.failed or self.profile != "personal"
                or self.intro or self.mini_preferences()["reduced_motion"]):
            return
        try:
            self.intro = MiniSecretIntro(self.root, self.family, self.display_family, self.finish_intro)
        except (OSError, ValueError, KeyError, TypeError, ImportError):
            self.intro = DeskIntro(self.root, self.family, self.finish_intro)
            self.intro.start(False)

    def finish_intro(self):
        self.intro = None
        self.layout_mini()
        if not self.closing and not self.failed:
            self.composer.focus_set()

    def resize_layout(self, event):
        if event.widget is not self.root or not hasattr(self, "companion"):
            return
        rail_width = max(230, min(310, round(event.width * 0.19)))
        if rail_width != self.rail_width:
            self.rail_width = rail_width
            self.rail.configure(width=rail_width)
        compact = event.width < 820 or event.height < 560
        if compact != self.compact:
            at_end = self.transcript.yview()[1] >= 0.99
            self.compact = compact
            if compact:
                self.rail.grid_remove()
                self.history_button.pack(side="right", padx=(0, 6), after=self.view_button)
            else:
                self.rail.place_forget()
                self.rail.grid()
                self.history_button.pack_forget()
            for name, full, small in self.images:
                self.transcript.image_configure(name, image=small if compact else full)
            if at_end:
                self.root.after_idle(self.transcript.see, "end")
            self.display_content()
        self.layout_companion()

    def layout_companion(self):
        panel = self.companion.panel
        manager = panel.winfo_manager()
        if not self.companion_enabled.get():
            if manager == "grid":
                panel.grid_remove()
            elif manager == "place":
                panel.place_forget()
            self.companion.hide()
        elif self.root.winfo_width() >= 1060:
            if manager != "grid":
                panel.place_forget()
                panel.grid(row=1, column=2, sticky="ns", padx=(0, 16), pady=(8, 16))
            self.companion.show()
        elif self.root.winfo_height() >= 540:
            if manager != "place":
                panel.grid_remove()
                panel.place(relx=1, x=-15, y=105, width=242, height=357, anchor="ne")
                panel.lift()
            self.companion.show()
        else:
            if manager == "grid":
                panel.grid_remove()
            elif manager == "place":
                panel.place_forget()
            self.companion.hide()

    def set_thinking(self, thinking):
        self.thinking = thinking
        if thinking:
            self.presence.set("Working on it…")
            self.presence_dot.configure(fg="#f0c674")
        elif self.health:
            self.show_health_summary(*self.health)
        else:
            self.presence.set("Online")
            self.presence_dot.configure(fg="#8fd19e")
        self.companion.phase = "thinking" if thinking else "idle"
        if isinstance(self.companion, ProfessionalPortrait) and self.companion.panel.winfo_manager():
            self.companion.show()
        if (not self.voice_mode and (thinking or self.voice_phase in ("listening", "processing", "speaking"))):
            self.cancel_button.pack(side="right", padx=(0, 8), before=self.send_button)
        else:
            self.cancel_button.pack_forget()

    def cancel_reply(self):
        if self.thinking or self.voice_phase in ("listening", "processing", "speaking"):
            self.cancel_requested.set()
            self.voice_phase = "idle"
            self.mini_activity("idle")
            self.set_thinking(False)
            self.status.set("Canceling…")

    def toggle_history(self):
        if self.rail.winfo_manager() == "place":
            self.rail.place_forget()
            self.composer.focus_set()
        else:
            self.rail.place(x=16, y=87, relheight=1, height=-100, width=self.rail_width)
            self.rail.lift()
            self.history.focus_set()

    def select_conversation(self, event):
        selected = self.history.selection()
        if not self.busy and selected and selected[0].startswith("chat-"):
            conversation_id = int(selected[0].removeprefix("chat-"))
            if conversation_id != self.conversation_id:
                self.submit("open", conversation_id)

    def toggle_history_group(self, event):
        group = self.history.identify_row(event.y)
        if group in self.history_open:
            self.history.focus_set()
            self.history.focus(group)
            self.history.item(group, open=not self.history.item(group, "open"))
            return "break"

    def check_history_day(self):
        if self.history_day != datetime.now().date():
            self.refresh_conversations(self.conversations, self.conversation_id)
        self.root.after(15000, self.check_history_day)

    def refresh_conversations(self, conversations, conversation_id):
        self.conversations = conversations
        self.conversation_id = conversation_id
        self.history_day = datetime.now().date()
        groups = self.history.get_children()
        for group in groups:
            self.history_open[group] = self.history.item(group, "open")
        self.history.delete(*groups)
        self.conversation_hidden = False
        self.pinned_chats = {row[0] for row in conversations if len(row) > 4 and row[4] and not row[3]}
        for key, label in (("pinned", "Pinned"), ("today", "Today"), ("older", "Older"), ("hidden", "Hidden")):
            if (key == "hidden" and not any(row[3] for row in conversations)) or (
                    key == "pinned" and not self.pinned_chats):
                continue
            self.history.insert("", "end", iid=key, text=label, open=self.history_open[key], tags=("group",))
        for chat_id, title, last_active, hidden, *rest in conversations:
            today = last_active is not None and datetime.fromtimestamp(last_active).date() == self.history_day
            group = "hidden" if hidden else "pinned" if chat_id in self.pinned_chats else "today" if today else "older"
            item = f"chat-{chat_id}"
            self.history.insert(group, "end", iid=item, text=("📌 " if group == "pinned" else "") + title)
            if chat_id == conversation_id:
                self.conversation_hidden = bool(hidden)
                self.history.selection_set(item)
                if self.history.item(group, "open"):
                    self.history.see(item)
        self.hide_chat.configure(text="Restore chat" if self.conversation_hidden else "Hide chat")
        self.set_busy(self.busy)
        self.switch_draft(conversation_id)

    def change_visibility(self):
        if self.conversation_id is not None:
            self.submit("visibility", not self.conversation_hidden)

    def show_conversation(self, rows):
        if self.draft_key is not None and self.workspace_of_key(self.draft_key) != "home":
            self.draft_store.put(self.draft_key, self.composer.get("1.0", "end-1c"))
        self.draft_restore_pending = True
        self.sent_messages = [strip_attached(user) for user, _reply in rows if user and user.strip()]
        self.recall = None
        self.attachment_paths = {}
        self.transcript.configure(state="normal")
        self.transcript.delete("1.0", "end")
        self.transcript.configure(state="disabled")
        self.partial_active = False
        self.kept_partials = []
        self.images.clear()
        self.photo_sources = []
        self.composer.delete("1.0", "end")
        self.showing_tools = False
        if self.compact:
            self.rail.place_forget()
        self.editing_last = False
        self.message_info = {}
        self.last_message_tag = {}
        self.hover_actions.hide()
        self.newest_links = None
        self.links_shown = None
        for user, reply in rows:
            self.append("You", user, refresh=False, when=reply.created, turn=reply)
            self.append("Maeve", reply.text, reply.image, reply.video, refresh=False, when=reply.created, turn=reply)
        self.display_content()
        self.pin_strip.refresh()

    def update_placeholder(self, event=None):
        if self.composer.compare("end-1c", "==", "1.0"):
            self.placeholder.place(x=15, y=11, bordermode="outside")
        else:
            self.placeholder.place_forget()
        self.fit_composer()
        if self.composer.edit_modified():
            self.composer.edit_modified(False)
            if (event and self.mini and self.mini_values["enabled"] and not self.busy
                    and self.composer.focus_get() is self.composer):
                self.mini_activity("type")
                self.mini_typing_timer = self.root.after(900, self.clear_mini_typing)

    # ---- Drafts: unsent text is kept per chat, and across restarts (DraftStore saves it next to the database).

    @staticmethod
    def workspace_of_key(key):
        return key.split(":", 1)[0]

    def switch_draft(self, conversation_id):
        """Called when the chat list says which chat is open: bring back that chat's draft."""
        if self.workspace == "home":
            self.draft_key, self.draft_restore_pending = None, False
            return
        key = DraftStore.key(self.workspace, conversation_id)
        if self.draft_restore_pending:
            self.draft_restore_pending = False
            self.draft_key = key
            draft = self.draft_store.get(key)
            if draft and not self.composer.get("1.0", "end-1c").strip():
                self.composer.insert("1.0", draft)
                self.composer.mark_set("insert", "end-1c")
                self.composer.edit_reset()
        elif key != self.draft_key:
            # A new chat just got saved (its first message went out): what's typed now belongs to it.
            if self.draft_key is not None:
                self.draft_store.put(self.draft_key, "")
            self.draft_key = key
            self.draft_store.put(key, self.composer.get("1.0", "end-1c"))

    def keep_draft(self, repeat=True):
        try:
            if (self.draft_key is not None and not self.draft_restore_pending and self.workspace != "home"
                    and not self.failed):
                self.draft_store.put(self.draft_key, self.composer.get("1.0", "end-1c"))
        except tk.TclError:
            pass  # the layout is being rebuilt
        if repeat and not self.closing:
            self.root.after(1500, self.keep_draft)

    # ---- Up and Down arrows bring back what the user sent in this chat.

    def show_recalled(self, index):
        self.recall = index
        self.composer.delete("1.0", "end")
        self.composer.insert("1.0", self.sent_messages[index])
        self.composer.mark_set("insert", "end-1c")
        self.composer.see("insert")

    def recall_previous(self, _event=None):
        if self.snippet_popup is not None:
            return self.move_snippet(-1)
        if not self.sent_messages:
            return None
        text = self.composer.get("1.0", "end-1c")
        if self.recall is not None and (self.recall >= len(self.sent_messages)
                                        or text != self.sent_messages[self.recall]):
            self.recall = None  # edited: the arrows move the cursor again
        if self.recall is None:
            if text.strip():
                return None
            self.show_recalled(len(self.sent_messages) - 1)
            return "break"
        if self.composer.compare("insert display linestart", ">", "1.0"):
            return None  # move up inside a long message first
        if self.recall > 0:
            self.show_recalled(self.recall - 1)
        return "break"

    def recall_next(self, _event=None):
        if self.snippet_popup is not None:
            return self.move_snippet(1)
        if self.recall is None:
            return None
        text = self.composer.get("1.0", "end-1c")
        if self.recall >= len(self.sent_messages) or text != self.sent_messages[self.recall]:
            self.recall = None
            return None
        if self.composer.compare("insert display lineend", "<", "end-1c"):
            return None
        if self.recall < len(self.sent_messages) - 1:
            self.show_recalled(self.recall + 1)
        else:
            self.recall = None
            self.composer.delete("1.0", "end")
        return "break"

    # ---- Ctrl+F searches every chat in this profile.

    def open_chat_search(self, _event=None):
        if self.failed or self.closing:
            return "break"
        selected = ""
        try:
            if self.transcript.tag_ranges("sel"):
                selected = " ".join(self.transcript.get("sel.first", "sel.last").split())
        except tk.TclError:
            pass
        selected = selected if 2 <= len(selected) <= 60 else None
        if self.chat_search is None or not self.chat_search.window.winfo_exists():
            self.chat_search = ChatSearch(self)
            if selected:
                self.chat_search.focus(selected)
        else:
            self.chat_search.focus(selected)
        return "break"

    def open_search_result(self, result, term):
        """Open a chat from the search window and highlight what was found. Returns a message if it can't."""
        if result.conversation_id == self.conversation_id and self.workspace != "home":
            self.highlight_search(term, result.index)
            return None
        if self.busy or self.closing:
            return "Maeve is busy. Open it when she's finished."
        if self.workspace == "home":
            return "Open the chat page first, then pick the result again."
        self.pending_search = (term, result.index)
        if not self.submit("open", result.conversation_id):
            self.pending_search = None
            return "Couldn't open that chat right now."
        return None

    def highlight_search(self, term, index=0):
        view = self.transcript
        view.tag_remove("search-hit", "1.0", "end")
        view.tag_remove("search-current", "1.0", "end")
        if not term:
            return
        hits, start, length = [], "1.0", tk.IntVar(master=self.root)
        while True:
            found = view.search(term, start, stopindex="end", nocase=True, count=length)
            if not found or not length.get():
                break
            end = f"{found}+{length.get()}c"
            view.tag_add("search-hit", found, end)
            hits.append((found, end))
            start = end
        if not hits:
            self.status.set(f"“{term}” is in this chat, but in a part that isn't shown.")
            return
        headers = view.tag_ranges("You")
        anchor = str(headers[2 * index]) if 2 * index < len(headers) else "1.0"
        target = next((hit for hit in hits if view.compare(hit[0], ">=", anchor)), hits[0])
        view.tag_add("search-current", *target)
        view.tag_raise("search-hit")
        view.tag_raise("search-current")
        view.see(target[0])
        self.status.set(f"{len(hits)} match{'es' * (len(hits) != 1)} for “{term}” in this chat.")

    # ---- A notification when a long job finishes while Maeve's window is out of sight.

    NOTIFY_AFTER_SECONDS = 20
    QUIET_ACTIONS = {"workspace", "profile", "open", "visibility", "chat_delete", "chat_hide", "memory_list", "memory_toggle", "memory_edit",
                     "memory_remove", "appearance", "voice_settings", "voice_select", "voice_audition", "voice_loop"}

    def notify_if_away(self):
        started, action, result = self.job_started, self.job_action, self.job_result
        self.job_started = self.job_result = None
        if (started is None or self.notifier is None or action in self.QUIET_ACTIONS
                or self.cancel_requested.is_set()
                or time.monotonic() - started < self.NOTIFY_AFTER_SECONDS
                or not maeve_notify.out_of_sight(self.root)):
            return
        if result is None:
            message = "She finished what you asked. Click to see."
        elif result.video:
            message = "Your video is ready. Click to see it."
        elif result.image:
            message = "Your picture is ready. Click to see it."
        elif self.profile == "personal":
            message = "She replied. Click to read it."  # keep the private profile's words off the screen
        else:
            text = re.sub(r"\n\n\[Tools used: .*\]\s*$", "", result.text, flags=re.S)
            text = re.sub(r"[*`#>]+", "", " ".join(text.split()))
            message = text[:180] + ("…" if len(text) > 180 else "")
        try:
            self.notifier.notify("Maeve finished", message or "She replied.")
            maeve_notify.flash(self.root)
        except OSError as error:
            print(f"Could not show a notification: {error}", file=sys.stderr)

    def bring_forward(self):
        if self.closing:
            return
        if self.root.state() in ("iconic", "withdrawn"):
            self.root.deiconify()
        self.root.lift()
        self.root.focus_force()
        self.transcript.see("end")
        if self.workspace != "home":
            self.composer.focus_set()

    # ---- Right-click in the chat: Copy, and actions for pictures.

    def transcript_menu(self, event):
        view = self.transcript
        index = view.index(f"@{event.x},{event.y}")
        attachment = next((self.attachment_paths[tag] for tag in view.tag_names(index)
                           if tag in self.attachment_paths), None)
        if attachment:
            self.picture_menu(event.x_root, event.y_root, *attachment)
            return "break"
        menu = tk.Menu(view, **self.menu_options())
        selected = bool(view.tag_ranges("sel"))
        menu.add_command(label="Copy", state="normal" if selected else "disabled",
                         command=lambda: self.copy_plain(view.get("sel.first", "sel.last"), "Copied."))
        menu.add_command(label="Select all", command=lambda: view.tag_add("sel", "1.0", "end-1c"))
        ready = "normal" if self.file_actions_available() and self.workspace != "home" else "disabled"
        mine = self.my_message_at(index)
        tags = view.tag_names(index)
        if mine is not None:
            text, last = mine
            menu.add_separator()
            menu.add_command(label="Edit and resend" if last else "Edit and send again", state=ready,
                             command=lambda: self.edit_message(text, last))
        elif self.last_reply_text and any(tag in tags for tag in ("maeve-message", "md-line", "code", "Maeve")):
            menu.add_separator()
            menu.add_command(label="Try again", state=ready, command=self.try_again)
        menu.add_separator()
        menu.add_command(label="Search your chats…   Ctrl+F", command=self.open_chat_search)
        menu.add_command(label="Her pictures…   Ctrl+G", command=self.open_gallery)
        if self.conversation_id is not None:
            menu.add_command(label="Export this chat…   Ctrl+E",
                             command=lambda: self.export_chat(self.conversation_id))
        self.popup(menu, event.x_root, event.y_root)
        return "break"

    def menu_options(self):
        WINDOW, RAIL, SURFACE, INPUT, BORDER, GOLD, TEXT, MUTED, ACCENT = self.colors
        return {"tearoff": False, "bg": RAIL, "fg": TEXT, "activebackground": INPUT, "activeforeground": TEXT,
                "disabledforeground": MUTED, "font": (self.family, 10)}

    @staticmethod
    def popup(menu, x, y):
        try:
            menu.tk_popup(x, y)
        finally:
            menu.grab_release()

    def picture_menu(self, x, y, path, video=False, extra=()):
        """Open, copy, show in folder, edit or restyle one of Maeve's pictures (in the chat or the gallery)."""
        menu = tk.Menu(self.root, **self.menu_options())
        label = "video" if video else "picture"
        menu.add_command(label=f"Open {label}", command=lambda: self.open_attachment(path, label))
        if not video:
            menu.add_command(label="Copy picture", command=lambda: self.copy_picture(path))
        menu.add_command(label="Show in folder", command=lambda: self.reveal_file(path))
        menu.add_command(label="Copy file path", command=lambda: self.copy_plain(str(path), "Copied the file path."))
        if not video:
            favorite = str(Path(path).resolve()) in picture_favorites(self.databases[self.profile])
            menu.add_command(label="★ Remove from favorites" if favorite else "☆ Add to favorites",
                             command=lambda: self.favorite_picture(path, not favorite))
            wallpaper = tk.Menu(menu, **self.menu_options())
            self.wallpaper_items(wallpaper, [path])
            menu.add_cascade(label="Set as wallpaper", menu=wallpaper)
            ready = "normal" if self.file_actions_available() else "disabled"
            menu.add_separator()
            menu.add_command(label="✦ Generate prompt", state=ready, command=lambda: self.prompt_for_picture(path))
            menu.add_command(label="Edit this picture…", state=ready, command=lambda: self.picture_request(
                path, "Edit this picture: ", "Say what to change, then press Enter."))
            quick = tk.Menu(menu, **self.menu_options())
            self.quick_edit_items(quick, [path])
            menu.add_cascade(label="Quick edits", menu=quick, state=ready)
            styles = tk.Menu(menu, **self.menu_options())
            try:
                import maeve_styles

                names = [style["name"] for style in maeve_styles.all_styles() if style.get("name")]
            except (OSError, ValueError, KeyError):
                names = []
            for name in names:
                styles.add_command(label=name, command=lambda name=name: self.picture_request(
                    path, f"Redo this picture in the {name} style.",
                    "Press Enter to restyle it. Add anything else you want first."))
            if names:
                menu.add_cascade(label="Restyle in…", menu=styles, state=ready)
            else:
                menu.add_command(label="Restyle (no saved styles yet)", state="disabled")
        if extra:
            menu.add_separator()
            for text, command in extra:
                menu.add_command(label=text, command=command)
        self.popup(menu, x, y)

    # ---- Edit and resend, Try again

    def my_message_at(self, index):
        """(text, is it the newest) for the message of the user's under index, or None."""
        view = self.transcript
        if "user-message" not in view.tag_names(index) and "You" not in view.tag_names(index):
            return None
        headers = view.tag_ranges("You")
        starts = [headers[i] for i in range(0, len(headers), 2)]
        number = None
        for position, start in enumerate(starts):
            if view.compare(start, "<=", index):
                number = position
        if number is None or number >= len(self.sent_messages) or len(starts) != len(self.sent_messages):
            return None
        return self.sent_messages[number], number == len(starts) - 1

    def edit_message(self, text, last):
        if self.busy:
            return
        self.composer.delete("1.0", "end")
        self.composer.insert("1.0", text)
        self.composer.mark_set("insert", "end-1c")
        self.composer.focus_set()
        self.editing_last = bool(last) and self.conversation_id is not None
        self.status.set("Change it, then press Enter: it replaces your last message and her reply." if self.editing_last
                        else "Change it, then press Enter to send it as a new message.")

    def try_again(self):
        if not self.file_actions_available() or self.workspace == "home" or self.conversation_id is None:
            self.status.set("Finish the current action first." if self.busy else "Nothing to try again yet.")
            return
        self.submit("resend", None)

    # ---- Hover actions and pinned messages (maeve_quick)

    def register_message(self, author, text, start, turn=None):
        """Tag a message in the transcript so its hover bar and pin can find it."""
        role = "you" if author == "You" else "maeve"
        self.message_serial += 1
        tag = f"msg-{self.message_serial}"
        self.transcript.tag_add(tag, start, "end-1c")
        self.transcript.tag_lower(tag)
        turn_id = getattr(turn, "turn_id", None)
        self.message_info[tag] = {"role": role, "text": strip_attached(text) if role == "you" else text.strip(),
                                  "turn": turn_id}
        if role == "maeve" and turn_id is not None:
            # A message you just sent learns its turn when her reply arrives.
            mine = self.message_info.get(self.last_message_tag.get("you"))
            if mine is not None and mine["turn"] is None:
                mine["turn"] = turn_id
        self.last_message_tag[role] = tag

    def turn_of(self, tag):
        info = self.message_info.get(tag)
        return None if info is None else info.get("turn")

    def toggle_pin(self, turn, role, text):
        if self.conversation_id is None or turn is None:
            self.status.set("Pins work once the chat is saved: send a message first.")
            return
        pinned = self.pin_store.toggle(self.conversation_id, turn, role, text)
        self.pin_strip.refresh()
        self.status.set("Pinned to the top of this chat." if pinned else "Unpinned.")

    def unpin_all(self):
        self.pin_store.clear(self.conversation_id)
        self.pin_strip.refresh()
        self.status.set("Unpinned everything in this chat.")

    def jump_to_message(self, turn, role):
        view = self.transcript
        tag = next((tag for tag, info in self.message_info.items()
                    if info.get("turn") == turn and info.get("role") == role), None)
        ranges = view.tag_ranges(tag) if tag else ()
        if not ranges:
            self.status.set("That pinned message isn't in this chat anymore.")
            return
        view.see(ranges[-1])
        view.see(ranges[0])
        view.tag_remove("pin-flash", "1.0", "end")
        view.tag_add("pin-flash", ranges[0], ranges[-1])
        self.root.after(1400, lambda: view.winfo_exists() and view.tag_remove("pin-flash", "1.0", "end"))

    def focus_composer(self):
        try:
            if self.workspace != "home":
                self.composer.focus_set()
            else:
                self.root.focus_set()
        except tk.TclError:
            pass

    # ---- Ctrl+K command palette (maeve_quick)

    def open_palette(self, _event=None):
        if self.failed or self.closing:
            return "break"
        if self.palette is None or not self.palette.frame.winfo_exists():
            self.palette = CommandPalette(self)
        if self.palette.is_open():
            self.palette.close()
        else:
            self.close_snippet_popup()
            self.palette.open()
        return "break"

    def palette_commands(self):
        """(label, shortcut hint, action, available, extra words to match) for the command palette."""
        chatting = self.workspace != "home"
        ready = self.file_actions_available()
        saved = self.conversation_id is not None and chatting
        mine = self.message_info.get(self.last_message_tag.get("you"))
        hers = self.message_info.get(self.last_message_tag.get("maeve"))
        pinned = self.pin_store.for_chat(self.conversation_id) if saved else []
        length = self.reply_length.get()

        def set_length(value):
            self.reply_length.set(value)
            self.change_length()

        def pin_last_reply():
            if hers and hers.get("turn") is not None:
                self.toggle_pin(hers["turn"], "maeve", hers["text"])

        commands = [
            ("New chat", "Ctrl+N", lambda: self.submit("open"), ready and saved, "start fresh conversation"),
            ("Search all chats…", "Ctrl+F", self.open_chat_search, True, "find old messages history"),
            ("Edit your last message", "", lambda: mine and self.edit_message(mine["text"], True),
             ready and saved and mine is not None, "change resend fix typo"),
            ("Try again (new reply)", "", self.try_again, ready and saved and hers is not None,
             "regenerate retry redo reply"),
            ("Copy her last reply", "Ctrl+Shift+C", self.copy_last_reply, bool(self.last_reply_text), "clipboard"),
            ("Pin her last reply" if not (hers and self.pin_store.is_pinned(self.conversation_id, hers.get("turn"),
                                                                             "maeve")) else "Unpin her last reply",
             "", pin_last_reply, saved and hers is not None and hers.get("turn") is not None, "pinned top"),
            ("Go to pinned messages", f"{len(pinned)} pinned" if pinned else "",
             lambda: self.pin_strip.jump_next(), bool(pinned) and bool(self.pin_strip.pins), "pins"),
            ("Health check", "", self.open_health, True, "status models gpu doctor diagnostics ok broken"),
            ("Make her yours", "", lambda: _jaeger_tutorials.open_make_her_yours(self.root), True,
             "name personality look colors theme voice identity lora customize"),
            ("Tutorials", "F1", lambda: _jaeger_tutorials.open_tutorials(self.root), True, "help guide how learn"),
            ("Add or remove features", "", lambda: _jaeger_tutorials.open_features(self.root), True,
             "install download video pictures voice"),
            ("Check for updates", "", lambda: _jaeger_tutorials.check_updates(self.root), True, "update new version"),
            ("Her pictures (gallery)", "Ctrl+G", self.open_gallery, True, "images photos art"),
            ("Attach files…", "or drop them", self.choose_attachments, ready, "upload file document picture"),
            ("Export this chat…", "Ctrl+E", lambda: self.export_chat(self.conversation_id), saved, "save markdown"),
            ("Rename this chat…", "", lambda: self.rename_chat(self.conversation_id, self.current_chat_title()),
             saved and ready, "title"),
            ("Show or hide the chat list", "", self.toggle_history, True, "history sidebar rail"),
            ("Studio", "", self.open_studio, True, "3d models music sounds animations"),
            ("Music", "", self.open_music, True, "player songs albums"),
            ("Tales", "", self.open_tales, True, "story rpg roleplay adventure dice livetale game master comic"),
            ("Books", "", self.open_books, True, "write book light novel manga comic story isekai shonen chapters"),
            ("Start Voice", "", lambda: self.start_voice("active"), ready, "talk speak conversation"),
            ("Talk (one message)", "", lambda: self.submit("listen"), ready, "microphone dictate"),
            ("Read replies aloud: " + ("turn off" if self.voice_on else "turn on"), "", self.toggle_voice, True,
             "speech tts"),
            ("Short answers" + (" ✓" if length == "short" else ""), "", lambda: set_length("short"), True,
             "reply length brief"),
            ("Normal answers" + (" ✓" if length == "normal" else ""), "", lambda: set_length("normal"), True,
             "reply length"),
            ("Detailed answers" + (" ✓" if length == "detailed" else ""), "", lambda: set_length("detailed"), True,
             "reply length long"),
            ("Memory…", "", self.open_memory, True, "remember notes"),
            ("Customize…", "", self.open_customize, True, "settings skills instructions"),
            ("Back up Maeve now", "/backup", lambda: self.workspace_send("/backup"), ready and chatting,
             "backup save restore"),
            ("Ask The Archives", "", self.prefill_archives, chatting, "destiny lore"),
            ("Read a Bible passage…", "", self.ask_passage, True, "esv scripture verse"),
            ("Summon from anywhere: " + ("turn off" if self.hotkey_enabled.get() else "turn on"),
             GlobalHotkey.LABEL, lambda: (self.hotkey_enabled.set(not self.hotkey_enabled.get()),
                                          self.toggle_hotkey()), True, "hotkey shortcut global"),
        ]
        return commands

    def current_chat_title(self):
        return next((title for chat_id, title, *_ in self.conversations if chat_id == self.conversation_id), "")

    def palette_chats(self):
        """(id, title) of the chats in the list, pinned first, then newest; hidden chats stay out."""
        visible = [(row[0], row[1]) for row in self.conversations if not row[3]]
        pinned = getattr(self, "pinned_chats", set())
        return [row for row in visible if row[0] in pinned] + [row for row in visible if row[0] not in pinned]

    def open_search_result_with_notice(self, result, term):
        if self.workspace == "home":
            self.show_workspace("conversation")
        message = self.open_search_result(result, term)
        if message:
            self.status.set(message)

    def open_chat_search_for(self, term):
        self.open_chat_search()
        if self.chat_search is not None:
            self.chat_search.focus(term)

    # ---- Summon from anywhere, health check (maeve_quick)

    def start_hotkey(self):
        if self.hotkey is not None:
            return True
        hotkey = GlobalHotkey(lambda: self.events.put(("summon", None)))
        if hotkey.start():
            self.hotkey = hotkey
            return True
        self.hotkey_error = hotkey.error
        if hotkey.error and hotkey.error != "only on Windows":
            # Say it quietly in Maeve's own status line (never in a console window), once she's settled.
            note = (f"{GlobalHotkey.LABEL} is off: it's already taken by another app (or another open Maeve). "
                    "View menu can try again later.")
            self.root.after(6000, lambda: self.status.set(note) if not self.busy else None)
        return False

    def toggle_hotkey(self):
        wanted = bool(self.hotkey_enabled.get())
        self.window_state.update(summon_hotkey=wanted)
        if wanted:
            if self.start_hotkey():
                self.status.set(f"{GlobalHotkey.LABEL} brings Maeve forward from any app while she's open.")
            else:
                self.hotkey_enabled.set(False)
                self.window_state.update(summon_hotkey=False)
                self.status.set(f"Couldn't turn on {GlobalHotkey.LABEL}: {getattr(self, 'hotkey_error', '')}.")
        else:
            if self.hotkey is not None:
                self.hotkey.stop()
                self.hotkey = None
            self.status.set(f"{GlobalHotkey.LABEL} is off.")

    def summon(self):
        if self.failed or self.closing:
            return
        summon_window(self.root, self.focus_composer)

    def open_health(self):
        if self.health_card is not None and self.health_card.exists():
            self.health_card.window.lift()
            self.health_card.run()
            return
        self.health_card = HealthCard(self)

    def background_health_check(self):
        """A quiet check soon after start: her status turns amber or red only if something needs a look."""
        if self.closing:
            return
        database = self.databases[self.profile]

        def work():
            try:
                results = run_health_checks(self.backend, self.recognizer, database, thorough=False)
            except Exception:  # noqa: BLE001 - only a hint
                return
            self.events.put(("health", (results, False)))

        Thread(target=work, name="Maeve health check", daemon=True).start()

    def show_health_summary(self, state, summary):
        self.health = (state, summary)
        try:
            if self.thinking:
                return
            self.presence_dot.configure(fg=STATE_COLORS["ok"] if state == "ok" else STATE_COLORS[state])
            self.presence.set("Online" if state == "ok" else f"Online · {summary}")
        except (tk.TclError, AttributeError):
            pass

    # ---- Pinned and renamed chats, export

    def history_menu(self, event):
        row = self.history.identify_row(event.y)
        if not row.startswith("chat-"):
            return "break"
        conversation_id = int(row.removeprefix("chat-"))
        title = self.history.item(row, "text").removeprefix("📌 ")
        ready = "normal" if self.file_actions_available() else "disabled"
        pinned = conversation_id in getattr(self, "pinned_chats", set())
        menu = tk.Menu(self.history, **self.menu_options())
        menu.add_command(label="Open", state=ready, command=lambda: self.open_chat(conversation_id))
        menu.add_command(label="Unpin" if pinned else "Pin to the top", state=ready,
                         command=lambda: self.submit("chat_pin", (conversation_id, not pinned)))
        menu.add_command(label="Rename…", state=ready, command=lambda: self.rename_chat(conversation_id, title))
        menu.add_command(label="Export…", state=ready, command=lambda: self.export_chat(conversation_id, title))
        hidden = any(row[0] == conversation_id and row[3] for row in getattr(self, "conversations", []) or [])
        menu.add_separator()
        menu.add_command(label="Restore chat" if hidden else "Hide chat", state=ready,
                         command=lambda: self.submit("chat_hide", (conversation_id, not hidden)))
        menu.add_command(label="Delete chat…", state=ready, command=lambda: self.delete_chat(conversation_id, title))
        self.popup(menu, event.x_root, event.y_root)
        return "break"

    def delete_chat(self, conversation_id, title=None):
        """Delete a chat for good, after asking. Its pictures stay in the gallery."""
        if conversation_id is None or self.busy:
            return
        name = f"“{title}”" if title else "this chat"
        if messagebox.askyesno("Delete chat", f"Delete {name} for good?\n\nIts messages can't be brought back. "
                               "Pictures it made stay in her gallery.", icon="warning", default="no", parent=self.root):
            self.submit("chat_delete", conversation_id)

    def open_chat(self, conversation_id):
        if conversation_id == self.conversation_id and self.workspace != "home":
            return
        if self.workspace == "home":
            self.status.set("Open the chat page first.")
            return
        self.submit("open", conversation_id)

    def rename_chat(self, conversation_id, title):
        name = simpledialog.askstring("Rename chat", "New name (leave blank for the automatic one):",
                                      initialvalue=title, parent=self.root)
        if name is not None:
            self.submit("chat_rename", (conversation_id, name))

    def export_chat(self, conversation_id, title=None):
        if conversation_id is None or not self.file_actions_available():
            return
        if title is None:
            title = next((row[1] for row in self.conversations if row[0] == conversation_id), "Maeve chat")
        import maeve_export

        target = filedialog.asksaveasfilename(
            parent=self.root, title="Export chat", initialfile=maeve_export.safe_name(title),
            defaultextension=".md", filetypes=[("Markdown", "*.md"), ("PDF", "*.pdf")],
            initialdir=str(Path.home() / "Documents"))
        if target:
            self.submit("export", (conversation_id, title, Path(target)))

    # ---- Favorites and thumbs on replies, favorite pictures

    def mark_reply(self, turn_id, kind):
        marks = self.reply_marks.setdefault(turn_id, {"favorite": False, "rating": 0})
        try:
            if kind == "fav":
                marks["favorite"] = not marks["favorite"]
                mark_turn(self.databases[self.profile], turn_id, favorite=int(marks["favorite"]))
                self.status.set("Added to favorites." if marks["favorite"] else "Removed from favorites.")
            else:
                value = 1 if kind == "up" else -1
                marks["rating"] = 0 if marks["rating"] == value else value
                note = None
                if marks["rating"]:
                    note = simpledialog.askstring(
                        "Thumbs up" if value == 1 else "Thumbs down",
                        "Why? (optional, just for you; leave blank to skip)", parent=self.root)
                mark_turn(self.databases[self.profile], turn_id, rating=marks["rating"],
                          rating_note=(note or "").strip() or None)
                self.status.set("Rating saved. Ctrl+F can list your rated replies." if marks["rating"]
                                else "Rating removed.")
        except sqlite3.Error as error:
            self.status.set(f"Couldn't save that: {error}")
            return
        self.show_marks(turn_id)

    def show_marks(self, turn_id):
        marks = self.reply_marks.get(turn_id, {})
        GOLD, MUTED, ACCENT = self.colors[5], self.colors[7], self.colors[8]
        view = self.transcript
        view.tag_configure(f"fav-{turn_id}", foreground=GOLD if marks.get("favorite") else MUTED)
        view.tag_configure(f"up-{turn_id}", foreground=ACCENT if marks.get("rating") == 1 else MUTED)
        view.tag_configure(f"down-{turn_id}", foreground=ACCENT if marks.get("rating") == -1 else MUTED)
        for kind in ("fav", "up", "down"):
            view.tag_raise(f"{kind}-{turn_id}")
        view.tag_raise("links-hidden")

    def wallpaper_items(self, menu, paths):
        """Wallpaper choices for these pictures (every screen, one screen, rotation) in a right-click menu."""
        try:
            import maeve_wallpaper

            maeve_wallpaper.fill_menu(menu, tk, paths, report=lambda text: self.events.put(("status", text)),
                                      database=self.databases[self.profile], profile=self.profile,
                                      menu_options=self.menu_options(), extend=self.extend_for_screen)
        except Exception as error:  # never break the picture menu
            menu.add_command(label=f"Wallpaper unavailable ({error})", state="disabled")

    QUICK_EDITS = (("Darker", "Make it darker"), ("Brighter", "Make it brighter"), ("More contrast", "More contrast"),
                   ("More vivid", "Make it more vivid"), ("Warmer", "Make it warmer"), ("Cooler", "Make it cooler"),
                   ("Black and white", "Make it black and white"), ("Sepia", "Give it a sepia look"),
                   ("Sharpen", "Sharpen it"), ("Auto-enhance", "Auto enhance it"), None,
                   ("Rotate left", "Rotate it left"), ("Rotate right", "Rotate it right"), ("Mirror", "Mirror it"),
                   ("Crop square", "Crop it square"), None,
                   ("Remove background", "Remove the background"),
                   ("Put on white background", "Put it on a white background"), None,
                   ("Upscale 2x", "Upscale it 2x"), ("Upscale 4x", "Upscale it 4x"))

    def quick_edit_items(self, menu, paths):
        """One-click edits (maeve_photo_edit) for these pictures. Each goes through the chat like a typed request,
        and makes a new picture; the originals aren't changed."""
        for item in self.QUICK_EDITS:
            if item is None:
                menu.add_separator()
            else:
                menu.add_command(label=item[0], command=lambda text=item[1]: self.quick_edit(paths, text))
        menu.add_separator()
        menu.add_command(label="Something else…", command=lambda: self.quick_edit(paths, None))

    def quick_edit(self, paths, text):
        if not self.file_actions_available():
            self.status.set("Finish the current action first.")
            return
        self.receive_files([Path(path) for path in paths])
        if not self.attachments:
            return
        try:
            self.root.deiconify()
            self.root.lift()
        except tk.TclError:
            pass
        if text is None:
            self.composer.delete("1.0", "end")
            self.composer.insert("1.0", "Edit this picture: " if len(paths) == 1 else "Edit these pictures: ")
            self.composer.mark_set("insert", "end-1c")
            self.composer.focus_set()
            self.status.set("Say what to change (like “a bit darker and warmer”), then press Enter.")
            return
        self.composer.delete("1.0", "end")
        if self.workspace_send(text):
            self.composer.delete("1.0", "end")

    def extend_for_screen(self, path, screen):
        """Ask Maeve to extend a picture to one screen's exact shape (her resize tool), then set it."""
        self.picture_request(path, f"Make this picture {screen.width}x{screen.height} by extending the scene at the "
                                   f"edges, then set it as my wallpaper on screen {screen.number}.",
                             "Press Enter and she'll extend it to fit that screen, then set it as your wallpaper.")

    def favorite_picture(self, path, favorite):
        try:
            set_picture_favorite(self.databases[self.profile], path, favorite)
        except sqlite3.Error as error:
            self.status.set(f"Couldn't save that: {error}")
            return
        self.status.set("Added the picture to favorites." if favorite else "Removed the picture from favorites.")
        if self.gallery is not None and self.gallery.window.winfo_exists():
            self.gallery.refresh_marks(picture_favorites(self.databases[self.profile]))
            if self.gallery.only_favorites.get():
                self.gallery.show()

    # ---- Prompt snippets: the + menu, or type //name in the message box

    def fill_snippet_menu(self):
        menu = self.snippet_menu
        menu.delete(0, "end")
        for name in self.snippets.names():
            menu.add_command(label=name, command=lambda n=name: self.insert_snippet(n))
        if self.snippets.names():
            menu.add_separator()
        menu.add_command(label="Save the message box as a snippet…", command=self.save_snippet)
        remove = tk.Menu(menu, tearoff=False, bg=self.colors[1], fg=self.colors[6])
        for name in self.snippets.names():
            remove.add_command(label=name, command=lambda n=name: (self.snippets.remove(n),
                                                                   self.status.set(f"Removed the snippet “{n}”.")))
        menu.add_cascade(label="Remove a snippet", menu=remove, state="normal" if self.snippets.names() else "disabled")

    def save_snippet(self):
        text = self.composer.get("1.0", "end-1c")
        if not text.strip():
            self.status.set("Type the prompt in the message box first, then save it as a snippet.")
            return
        name = simpledialog.askstring("Save snippet", "Name it (then type //name to use it):", parent=self.root)
        if name and (saved := self.snippets.save_one(name, text)):
            self.status.set(f"Saved the snippet “{saved}”. Type //{saved} to use it.")

    def insert_snippet(self, name, replace_from=None):
        text = self.snippets.snippets.get(name)
        if text is None:
            return
        if replace_from is not None:
            self.composer.delete(replace_from, "insert")
        self.composer.insert("insert", text)
        self.composer.focus_set()
        self.close_snippet_popup()

    def snippet_typed(self):
        """(start index, what follows //) when the cursor sits right after //something, else None."""
        before = self.composer.get("insert linestart", "insert")
        found = re.search(r"(?:^|\s)//([^\s/]*)$", before)
        if not found:
            return None
        return f"insert-{len(found[1]) + 2}c", found[1]

    def watch_snippet_typing(self, event=None):
        if event is not None and event.keysym in ("Up", "Down", "Return", "Tab", "Escape"):
            return
        typed = self.snippet_typed()
        names = self.snippets.matching(typed[1]) if typed else []
        if not names:
            self.close_snippet_popup()
            return
        WINDOW, RAIL, SURFACE, INPUT, BORDER, GOLD, TEXT, MUTED, ACCENT = self.colors
        if self.snippet_popup is None:
            self.snippet_popup = tk.Listbox(self.root, bg=RAIL, fg=TEXT, selectbackground=ACCENT,
                                            selectforeground=WINDOW, font=(self.family, 10), relief="flat",
                                            highlightthickness=1, highlightbackground=BORDER, activestyle="none")
            self.snippet_popup.bind("<ButtonRelease-1>", lambda _e: self.snippet_key(None))
        popup = self.snippet_popup
        popup.delete(0, "end")
        for name in names[:8]:
            popup.insert("end", name)
        popup.selection_set(0)
        popup.configure(height=min(8, len(names)), width=max(18, max(len(name) for name in names[:8]) + 2))
        x, y, _w, h = self.composer.bbox("insert") or (10, 10, 0, 18)
        self.root.update_idletasks()
        top = self.composer.winfo_rooty() - self.root.winfo_rooty() + y - popup.winfo_reqheight() - 4
        popup.place(x=self.composer.winfo_rootx() - self.root.winfo_rootx() + x, y=max(0, top))
        popup.lift()

    def move_snippet(self, step):
        popup = self.snippet_popup
        current = popup.curselection()
        index = max(0, min(popup.size() - 1, (current[0] if current else 0) + step))
        popup.selection_clear(0, "end")
        popup.selection_set(index)
        popup.see(index)
        return "break"

    def snippet_key(self, _event):
        popup, typed = self.snippet_popup, self.snippet_typed()
        if popup is None or typed is None:
            self.close_snippet_popup()
            return None
        chosen = popup.curselection()
        if chosen:
            self.insert_snippet(popup.get(chosen[0]), replace_from=typed[0])
        return "break"

    def close_snippet_popup(self):
        if self.snippet_popup is not None:
            try:
                self.snippet_popup.destroy()
            except tk.TclError:
                pass
            self.snippet_popup = None

    # ---- Reply length, remembering the window, what's loaded

    def length_label(self):
        return {"short": "Short ▾", "detailed": "Detailed ▾"}.get(self.reply_length.get(), "Length ▾")

    def style_label(self):
        name = self.picture_style.get()
        return f"✦ {name} ▾" if name else "Style ▾"

    def fill_style_menu(self):
        """The saved art styles, read fresh each time the menu opens, so new ones show up without a restart."""
        menu = self.style_menu
        menu.delete(0, "end")
        try:
            import maeve_styles

            styles = [style for style in maeve_styles.all_styles() if style.get("name")]
        except (OSError, ValueError, KeyError):
            styles = []
        names = [style["name"] for style in styles]
        if self.picture_style.get() and self.picture_style.get() not in names:
            self.picture_style.set("")
            self.change_style()
        menu.add_radiobutton(label="No style (photo)", value="", variable=self.picture_style,
                             command=self.change_style)
        if styles:
            menu.add_separator()
        for style in styles:
            menu.add_radiobutton(label=style["name"] + ("   · LoRA" if style.get("lora") or style.get("preset") else ""),
                                 value=style["name"], variable=self.picture_style, command=self.change_style)
        menu.add_separator()
        menu.add_command(label="New style from example pictures…", command=lambda: self.prefill_message(
            "Save a new art style called NAME from the pictures in FOLDER"))

    def change_style(self):
        name = self.picture_style.get()
        self.backend.PICTURE_STYLE["value"] = name
        self.style_button.configure(text=self.style_label())
        self.status.set(f"New pictures will be in your {name} style until you change this. Say “no style” in a "
                        "message to skip it once." if name else "New pictures are back to her usual photo look.")
        self.window_state.update(picture_style=name)

    def change_length(self):
        self.backend.REPLY_LENGTH["value"] = self.reply_length.get()
        self.length_button.configure(text=self.length_label())
        self.status.set({"short": "Her answers will be short until you change this.",
                         "detailed": "Her answers will be detailed until you change this."}.get(
            self.reply_length.get(), "Her answers are back to their normal length."))
        self.window_state.update(reply_length=self.reply_length.get())

    def sync_memories(self, choose=False):
        """Merge memories and skills with the laptop copy through a shared folder; nothing else travels."""
        root = Path(__file__).resolve().parent
        note = root / "data/sync-folder.txt"
        folder = note.read_text(encoding="utf-8").strip() if note.exists() else ""
        if choose or not folder or not Path(folder).exists():
            folder = filedialog.askdirectory(
                parent=self.root, title="Pick a folder both computers can reach (USB drive or synced folder)")
            if not folder:
                return
        self.status.set("Syncing memories and skills…")

        def run():
            try:
                done = subprocess.run(
                    [sys.executable, "-X", "utf8", str(root / "tools/sync_maeve.py"), folder],
                    capture_output=True, text=True, encoding="utf-8", timeout=300,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                text = (done.stdout or done.stderr).strip() or "Sync finished."
            except (OSError, subprocess.SubprocessError) as error:
                text = f"Sync did not finish: {error}"
            self.events.put(("notice", f"Memories and skills synced with {folder}.\n{text}"))
            self.events.put(("status", "Sync finished. Run it on the laptop too so both sides match."))

        Thread(target=run, name="Maeve sync", daemon=True).start()

    def toggle_wake_on_start(self):
        on = self.wake_on_start.get()
        self.window_state.update(wake_on_start=on)
        if on and self.voice_mode is None:
            self.start_voice("wake")
        self.status.set('She listens for “Hey Maeve” whenever she is open. Stop Voice pauses it until next time.' if on
                        else '“Hey Maeve” is off at start-up. Arm it from the Voice menu when you want it.')

    def remember_window(self):
        try:
            zoomed = self.root.state() == "zoomed"
            values = {"zoomed": zoomed, "reply_length": self.reply_length.get(),
                      "rail_open": self.compact and self.rail.winfo_manager() == "place"}
            if self.root.state() == "normal":
                values["geometry"] = self.root.geometry()
            last = dict(self.window_state.get("last_chat") or {})
            if self.conversation_id is not None:
                last[self.profile] = self.conversation_id
            values["last_chat"] = last
            self.window_state.update(**values)
        except tk.TclError:
            pass

    def watch_models(self):
        """Background thread: check every 5 seconds what's loaded (never touches Tk; poll shows it)."""
        while not self.closing:
            try:
                self.events.put(("models", model_status(self.backend, self.recognizer)))
            except Exception:  # noqa: BLE001 - the status line is only a hint
                pass
            for _ in range(10):
                if self.closing:
                    return
                time.sleep(0.5)

    def describe_models(self):
        loaded = self.loaded or {}
        if not loaded:
            return "Checking what's loaded…"
        chat = {"ready": "Chat model loaded", "not loaded": "Chat model loads on your next message",
                "off": "Chat model starts on your next message"}.get(loaded.get("chat"), "")
        pictures = "making a picture now" if loaded.get("pictures") == "working" else \
            "pictures start fresh each time (about a minute)"
        voice = "voice loaded" if loaded.get("voice") == "ready" else "voice loads when you talk"
        return f"{chat} · {pictures} · {voice}"

    # ---- Gallery, growing message box, shortcuts

    def open_studio(self, _event=None):
        """Maeve Studio (maeve_studio3d) in its own window: 3D models, music and sounds, and animated characters."""
        if self.failed or self.closing:
            return "break"
        import maeve_studio3d

        try:
            maeve_studio3d.SERVICE.open_window()
        except OSError as error:
            self.nav_status.set(f"Maeve Studio couldn't open: {error}")
        return "break"

    def music_service(self):
        """Maeve Music's background service: it watches the music folders and redraws new covers when she's free."""
        import maeve_music

        service = maeve_music.SERVICE
        service.set_profile(self.profile)
        service.idle = lambda: not self.busy and not self.closing
        service.start()
        return service

    def watch_music(self):
        if self.closing or self.failed:
            return
        try:
            self.music_service()
        except OSError:
            pass

    def open_music(self, _event=None):
        """Maeve Music in its own window: the music library, player and visualizer."""
        if self.failed or self.closing:
            return "break"
        try:
            self.music_service().open_window()
        except OSError as error:
            self.nav_status.set(f"Maeve Music couldn't open: {error}")
        return "break"

    def open_tales(self, _event=None):
        """Maeve Tales (maeve_tales) in its own window: a solo story RPG Maeve narrates and illustrates."""
        if self.failed or self.closing:
            return "break"
        import maeve_tales

        try:
            maeve_tales.SERVICE.open_window()
        except OSError as error:
            self.nav_status.set(f"Maeve Tales couldn't open: {error}")
        return "break"

    def open_books(self, _event=None):
        """Maeve Books (maeve_books) in its own window: Maeve writes light novels and draws manga."""
        if self.failed or self.closing:
            return "break"
        import maeve_books

        try:
            maeve_books.SERVICE.open_window()
        except OSError as error:
            self.nav_status.set(f"Maeve Books couldn't open: {error}")
        return "break"

    def open_gallery(self, _event=None):
        if self.failed or self.closing:
            return "break"
        if self.gallery is None or not self.gallery.window.winfo_exists():
            self.gallery = PictureGallery(self)
        else:
            self.gallery.reload()
            self.gallery.window.lift()
        return "break"

    def fit_composer(self):
        """Grow the message box with what's typed (2 to 10 lines) and count words in long messages."""
        try:
            lines = self.composer.count("1.0", "end-1c", "displaylines")
            lines = (lines[0] if isinstance(lines, tuple) else lines or 0) + 1
            height = min(10, max(2, lines))
            if int(self.composer.cget("height")) != height:
                self.composer.configure(height=height)
            words = len(self.composer.get("1.0", "end-1c").split())
            self.word_count.set(f"{words} words" if words >= 25 else "")
        except (tk.TclError, AttributeError):
            pass

    def bind_shortcuts(self, widget):
        for sequence, action in (("<Control-n>", self.shortcut_new_chat), ("<Control-N>", self.shortcut_new_chat),
                                 ("<Control-Up>", lambda _e: self.step_chat(-1)),
                                 ("<Control-Down>", lambda _e: self.step_chat(1)),
                                 ("<Control-Shift-C>", self.copy_last_reply), ("<Control-Shift-c>", self.copy_last_reply),
                                 ("<Control-g>", self.open_gallery), ("<Control-G>", self.open_gallery),
                                 ("<Control-e>", lambda _e: self.export_chat(self.conversation_id) or "break"),
                                 ("<Control-k>", self.open_palette), ("<Control-K>", self.open_palette),
                                 ("<Escape>", self.shortcut_escape)):
            widget.bind(sequence, action)

    def shortcut_new_chat(self, _event=None):
        if self.workspace != "home" and not self.busy and self.conversation_id is not None:
            self.submit("open")
        return "break"

    def step_chat(self, step):
        if self.busy or self.workspace == "home":
            return "break"
        chats = [item for group in self.history.get_children("") if self.history.item(group, "open")
                 for item in self.history.get_children(group)]
        if not chats:
            return "break"
        current = f"chat-{self.conversation_id}"
        position = chats.index(current) + step if current in chats else (0 if step > 0 else len(chats) - 1)
        if 0 <= position < len(chats):
            self.open_chat(int(chats[position].removeprefix("chat-")))
        return "break"

    def copy_last_reply(self, _event=None):
        if self.last_reply_text:
            self.copy_plain(self.last_reply_text, "Copied Maeve's last reply.")
        return "break"

    def shortcut_escape(self, _event=None):
        if self.snippet_popup is not None:
            self.close_snippet_popup()
            return "break"
        if self.thinking or self.voice_phase in ("listening", "processing", "speaking"):
            self.cancel_reply()
            return "break"
        if self.editing_last:
            self.editing_last = False
            self.composer.delete("1.0", "end")
            self.status.set(SEND_HINT)
            return "break"
        return None

    def copy_plain(self, text, message):
        self.root.clipboard_clear()
        self.root.clipboard_append(text)
        self.status.set(message)

    def copy_picture(self, path):
        try:
            copy_picture(path)
        except (OSError, ValueError) as error:
            self.status.set(f"Couldn't copy the picture: {error}")
        else:
            self.status.set("Copied the picture. Paste it anywhere.")

    def reveal_file(self, path):
        try:
            show_in_folder(path)
        except OSError as error:
            self.status.set(f"Couldn't open the folder: {error}")

    def picture_request(self, path, message, hint):
        """Attach one of Maeve's pictures and start a request about it, for the user to finish and send."""
        if not self.file_actions_available():
            self.status.set("Finish the current action first.")
            return
        self.receive_files([path])
        if not self.attachments:
            return
        self.composer.delete("1.0", "end")
        self.composer.insert("1.0", message)
        self.composer.mark_set("insert", "end-1c")
        self.composer.focus_set()
        self.status.set(hint)

    def button(self, parent, label, command, primary=False, *, pad=16, icon=None):
        WINDOW, _, _, INPUT, BORDER, GOLD, TEXT, _, ACCENT = self.colors
        return SoftButton(parent, text=label, command=command, bg=ACCENT if primary else INPUT,
                          fg=WINDOW if primary else TEXT, accent=ACCENT, disabled_fg="#927b89",
                          font=(self.family, 10, "bold"), padx=pad, pady=7, radius=14, primary=primary,
                          image=self.feature_icon(icon) if icon else None)

    def feature_icon(self, name):
        """The small icon of a Maeve feature window (assets/icons/<name>/icon-N.png), sized to the button text.

        Returns None when the picture is missing, so the button just shows its text."""
        cache = self.__dict__.setdefault("_feature_icons", {})
        if name not in cache:
            line = font.Font(root=self.root, font=(self.family, 10, "bold")).metrics("linespace")
            size = max([16] + [n for n in (16, 20, 24, 32, 48) if n <= line + 3])
            path = Path(__file__).resolve().parent / "assets/icons" / name / f"icon-{size}.png"
            try:
                cache[name] = tk.PhotoImage(master=self.root, file=str(path))
            except tk.TclError:
                cache[name] = None
        return cache[name]

    def hover_history(self, event):
        row = self.history.identify_row(event.y) if event is not None else ""
        if row == getattr(self, "history_hover", ""):
            return
        previous = getattr(self, "history_hover", "")
        if previous and self.history.exists(previous):
            self.history.item(previous, tags=tuple(t for t in self.history.item(previous, "tags") if t != "hover"))
        self.history_hover = row
        if row and row.startswith("chat-"):
            self.history.item(row, tags=(*self.history.item(row, "tags"), "hover"))

    def open_3d_view(self):
        """Maeve's 3D companion view in its own window; it follows the chat and shows models she makes."""
        try:
            VIEWER.open_window()
        except OSError as error:
            self.append(None, f"Could not open the 3D view: {error}")

    def set_busy(self, busy):
        self.busy = busy
        state = "disabled" if busy or self.closing else "normal"
        for button in (self.send_button, self.listen_button, self.video_button, self.voice, self.new_chat,
                       self.memory_button, self.view_button, self.snippet_button, self.clear_context, self.archives_button,
                       self.attach_button, self.remove_files_button, self.reference_file_menu,
                       self.voice_options, self.start_voice_button, *self.nav_buttons.values()):
            button.configure(state=state)
        for panel in (self.voice_panel, self.voice_settings_panel):
            if panel is not None and panel.window.winfo_exists():
                panel.set_busy(state == "disabled")
        self.pages.set_busy(state == "disabled")
        self.tools_button.configure(state="disabled" if busy or self.transcript.compare("end-1c", "==", "1.0") else "normal")
        self.history.state(["disabled" if state == "disabled" else "!disabled"])
        self.hide_chat.configure(state=state if self.conversation_id is not None else "disabled")
        self.delete_chat_button.configure(state=state if self.conversation_id is not None else "disabled")
        if self.memory_panel and self.memory_panel.window.winfo_exists():
            self.memory_panel.set_busy(state == "disabled")

    def open_customize(self):
        from maeve_customize_panel import CustomizePanel

        panel = getattr(self, "customize_panel", None)
        if panel is None or not panel.window.winfo_exists():
            self.customize_panel = CustomizePanel(self)
        self.customize_panel.window.lift()
        self.customize_panel.window.focus_force()

    def open_memory(self):
        if not self.memory_panel or not self.memory_panel.window.winfo_exists():
            self.memory_panel = MemoryPanel(self)
        self.memory_panel.window.lift()
        self.submit("memory_list")

    def send_key(self, event):
        if self.snippet_popup is not None:
            return self.snippet_key(event)
        if event.state & 1:
            return None
        self.send()
        return "break"

    def send(self):
        if self.busy or self.closing:
            return
        line = self.composer.get("1.0", "end-1c").strip()
        if self.editing_last and line and (not line.startswith("/")
                                           or line.split()[0].casefold() in ("/image", "/agent", "/video")):
            self.editing_last = False
            if self.submit("resend", line):
                self.composer.delete("1.0", "end")
            return
        self.editing_last = False
        if not line:
            if self.attachments and self.attachment_workspace == self.workspace:
                self.workspace_send("")
            return
        if line == "/exit":
            self.composer.delete("1.0", "end")
            self.close()
        elif line.split(" ", 1)[0] == "/customize":
            self.composer.delete("1.0", "end")
            self.open_customize()
        elif line == "/listen":
            if self.submit("listen"):
                self.composer.delete("1.0", "end")
        elif self.workspace_send(line):
            self.composer.delete("1.0", "end")

    def workspace_send(self, line):
        if self.workspace == "home":
            return False
        if self.attachments and self.attachment_workspace == self.workspace and not line.startswith("/"):
            return self.submit("inspect_files", (self.attachments, line))
        context = self.context.get(self.workspace)
        context_text = context[1] if context else None
        if context_text is None and not line.startswith("/") and re.fullmatch(r"(?:[1-3] ?)?[A-Za-z][A-Za-z ]+ \d+(?::\d+(?:-\d+)?)?", line):
            try:
                passage = parse_reference(line)
            except ValueError:
                pass
            else:
                self.show_passage(passage)
                return True
        return self.submit("send", (line, context_text))

    def toggle_voice(self):
        self.workspace_send("/voice off" if self.voice_on else "/voice on")

    def open_voice_panel(self):
        if not self.voice_panel or not self.voice_panel.window.winfo_exists():
            self.voice_panel = VoicePanel(self)
        self.voice_panel.window.lift()

    def open_voice_settings(self):
        if not self.voice_settings_panel or not self.voice_settings_panel.window.winfo_exists():
            self.voice_settings_panel = VoiceSettings(self)
        self.voice_settings_panel.window.lift()

    def close_voice_panels(self):
        for panel in (self.voice_panel, self.voice_settings_panel):
            if panel is not None and panel.window.winfo_exists():
                panel.close()
        self.voice_panel = self.voice_settings_panel = None

    def stop_voice_audition(self):
        self.audition_cancel.set()

    def start_voice(self, mode):
        if self.busy or self.closing or self.failed or self.windows_review:
            return
        if self.workspace != "conversation":
            if self.submit("workspace", "conversation"):
                self.voice_pending = mode
            return
        if self.submit("voice_loop", mode):
            self.voice_mode = mode
            self.voice_mute.clear()
            self.voice_interrupt.clear()
            self.voice_manual_interrupt.clear()
            for control in (self.start_voice_button, self.voice, self.voice_options, self.view_button,
                            self.tools_button, self.history_button):
                control.pack_forget()
            self.stop_voice_button.configure(state="normal", text="Stop Voice")
            self.stop_voice_button.pack(side="right", padx=(0, 6))
            self.voice_mic_button.configure(state="normal", text="Mute mic")
            self.voice_mic_button.pack(side="right", padx=(0, 6), before=self.stop_voice_button)

    def stop_voice(self):
        if self.voice_mode is not None:
            self.cancel_requested.set()
            self.voice_interrupt.set()
            self.status.set("Stopping voice…")
            self.stop_voice_button.configure(state="disabled")
            self.voice_mic_button.configure(state="disabled")
            self.interrupt_button.pack_forget()

    def toggle_voice_mic(self):
        if self.voice_mute.is_set():
            self.voice_mute.clear()
            self.voice_mic_button.configure(text="Mute mic")
        else:
            self.voice_mute.set()
            self.voice_mic_button.configure(text="Unmute mic")

    def interrupt_voice(self):
        if self.voice_mode is not None and (self.thinking or self.voice_phase in ("processing", "speaking")):
            self.voice_manual_interrupt.set()
            self.voice_interrupt.set()
            self.interrupt_button.pack_forget()
            self.status.set("Interrupted. Getting the microphone ready…")

    def choose_windows_folder(self, request, line):
        if self.closing or self.failed or self.busy:
            return
        selected = filedialog.askdirectory(parent=self.root, title="Choose a folder", mustexist=True)
        if selected:
            self.submit("windows_folder", (request, line, selected))
        else:
            self.append(None, "Folder selection canceled.")

    def review_folder_plan(self, original, plan):
        if self.closing or self.failed or self.busy:
            return
        window, _, _, field, border, _, text, muted, _ = self.colors
        dialog = tk.Toplevel(self.root, bg=window)
        self.windows_review = dialog
        dialog.title("Review folder organization")
        dialog.transient(self.root)
        dialog.geometry("690x440")
        dialog.minsize(430, 320)
        body = tk.Frame(dialog, bg=window, padx=16, pady=16)
        body.pack(fill="both", expand=True)
        tk.Label(body, text="Review file moves", bg=window, fg=text,
                 font=(self.display_family, 20)).pack(anchor="w")
        tk.Label(body, text="Apply moves these files into subfolders of the selected folder.",
                 bg=window, fg=muted, wraplength=390, justify="left").pack(anchor="w", pady=(4, 10))
        footer = tk.Frame(body, bg=window)
        footer.pack(side="bottom", fill="x", pady=(12, 0))
        preview = tk.Text(body, wrap="word", bg=field, fg=text, font=(self.family, 11),
                          padx=10, pady=10, highlightthickness=1, highlightbackground=border)
        scrollbar = ttk.Scrollbar(body, orient="vertical", command=preview.yview)
        scrollbar.pack(side="right", fill="y")
        preview.configure(yscrollcommand=scrollbar.set)
        preview.pack(side="left", fill="both", expand=True)
        preview.insert("1.0", plan.preview())
        preview.configure(state="disabled")

        def dismiss():
            self.windows_review = None
            dialog.destroy()

        def cancel():
            dismiss()
            self.append(None, "Folder organization canceled. No files were moved.")

        def apply():
            dismiss()
            self.submit("windows_apply", (original, plan))

        self.button(footer, f"Move {len(plan.moves)} files", apply, primary=True).pack(side="right")
        cancel_button = self.button(footer, "Cancel", cancel)
        cancel_button.pack(side="right", padx=(0, 8))
        dialog.protocol("WM_DELETE_WINDOW", cancel)
        dialog.bind("<Escape>", lambda _event: cancel())
        dialog.grab_set()
        cancel_button.focus_set()

    def review_driver_updates(self, scan):
        if self.closing or self.failed or self.busy:
            return
        window, rail, _, field, border, gold, text, muted, accent = self.colors
        dialog = tk.Toplevel(self.root, bg=window)
        self.windows_review = dialog
        dialog.title("Review Windows driver updates")
        dialog.transient(self.root)
        dialog.geometry("700x570")
        dialog.minsize(480, 420)
        body = tk.Frame(dialog, bg=window, padx=16, pady=16)
        body.pack(fill="both", expand=True)
        tk.Label(body, text="Windows driver updates", bg=window, fg=text,
                 font=(self.display_family, 20)).pack(anchor="w")
        tk.Label(body, text="Review one driver at a time. Windows may ask for administrator approval.",
                 bg=window, fg=muted, wraplength=430, justify="left").pack(anchor="w", pady=(4, 10))

        listing = tk.Frame(body, bg=window)
        listing.pack(fill="x")
        candidates = tk.Listbox(listing, height=min(len(scan.updates), 4), exportselection=False, bg=rail,
                                fg=text, selectbackground=accent, selectforeground=window, font=(self.family, 11),
                                highlightthickness=1, highlightbackground=border, highlightcolor=gold)
        if len(scan.updates) > 4:
            list_scroll = ttk.Scrollbar(listing, orient="vertical", command=candidates.yview)
            list_scroll.pack(side="right", fill="y")
            candidates.configure(yscrollcommand=list_scroll.set)
        candidates.pack(side="left", fill="x", expand=True)
        for update in scan.updates:
            candidates.insert("end", update.title)
        footer = tk.Frame(body, bg=window)
        footer.pack(side="bottom", fill="x", pady=(12, 0))
        agree = tk.BooleanVar(master=dialog, value=False)
        consent = tk.Checkbutton(body, text="I accept the license terms shown for this driver.",
                                 variable=agree, bg=window, fg=text, activebackground=window,
                                 activeforeground=text, selectcolor=field, font=(self.family, 10))
        details = tk.Frame(body, bg=window)
        details.pack(fill="both", expand=True, pady=(10, 0))
        preview = tk.Text(details, wrap="word", bg=field, fg=text, font=(self.family, 11),
                          padx=10, pady=10, highlightthickness=1, highlightbackground=border)
        scrollbar = ttk.Scrollbar(details, orient="vertical", command=preview.yview)
        scrollbar.pack(side="right", fill="y")
        preview.configure(yscrollcommand=scrollbar.set)
        preview.pack(side="left", fill="both", expand=True)

        def selected_update():
            selection = candidates.curselection()
            return scan.updates[selection[0]] if selection else None

        def show_details(message):
            preview.configure(state="normal")
            preview.delete("1.0", "end")
            preview.insert("1.0", message)
            preview.configure(state="disabled")
            preview.yview_moveto(0)

        reviewed_update = None

        def refresh_install(*_):
            update = selected_update()
            enabled = update and update is reviewed_update and update.can_install and (
                update.eula_text is None or agree.get()
            )
            install.configure(state="normal" if enabled else "disabled")

        def change_selection(_event):
            nonlocal reviewed_update
            update = selected_update()
            reviewed_update = update
            agree.set(False)
            consent.pack_forget()
            if update is None:
                show_details("Select a driver to see its details.")
            else:
                lines = [update.title, f"Publisher: {update.provider or 'Unknown'}",
                         f"Device class: {update.driver_class or 'Unknown'}",
                         f"Hardware ID: {update.hardware_id or 'Unavailable'}",
                         f"Driver date: {update.driver_date or 'Unavailable'}", f"Package revision: {update.revision}",
                         "Source: Windows Update"]
                if update.download_bytes:
                    lines.append(f"Catalog download size: up to {update.download_bytes / 2**20:,.1f} MiB")
                if not update.can_install:
                    lines.extend(("", "Maeve cannot install this package. It may contain bundled updates or "
                                      "have license terms that Windows could not provide."))
                else:
                    if update.may_request_input:
                        lines.extend(("", "This driver may show a Windows installer prompt."))
                    if update.eula_text is not None:
                        lines.extend(("", "License terms", "", update.eula_text))
                        consent.pack(before=details, anchor="w", pady=(6, 0))
                show_details("\n".join(lines))
            refresh_install()

        def dismiss():
            self.windows_review = None
            dialog.destroy()

        def cancel():
            dismiss()
            self.append(None, "Driver review closed.")

        def approve():
            refresh_install()
            update = selected_update()
            if update is None or install.cget("state") == "disabled":
                return
            accept_eula = agree.get()
            dismiss()
            self.submit("windows_install_driver", (update, accept_eula))

        install = self.button(footer, "Approve installation", approve, primary=True)
        install.pack(side="right")
        cancel_button = self.button(footer, "Cancel", cancel)
        cancel_button.pack(side="right", padx=(0, 8))
        agree.trace_add("write", refresh_install)
        candidates.bind("<<ListboxSelect>>", change_selection)
        dialog.protocol("WM_DELETE_WINDOW", cancel)
        dialog.bind("<Escape>", lambda _event: cancel())
        change_selection(None)
        dialog.grab_set()
        candidates.focus_set()

    def choose_video_image(self):
        directory = image_root_for(self.profile)
        if not directory.is_dir():
            directory = self.backend.ROOT / "References" if self.profile == "personal" else Path.home()
        source = filedialog.askopenfilename(
            parent=self.root, title="Choose a photo to animate", initialdir=directory,
            filetypes=[("Images", ("*.png", "*.jpg", "*.jpeg", "*.webp"))],
        )
        if source:
            motion = simpledialog.askstring("Animate a photo", "Motion direction (optional)",
                                            parent=self.root)
            if motion is not None:
                self.submit("video", (Path(source), motion.strip()))

    def file_actions_available(self):
        return not (self.busy or self.closing or self.failed or self.windows_review or self.root.grab_current())

    def choose_attachments(self):
        if not self.file_actions_available():
            return
        sources = filedialog.askopenfilenames(
            parent=self.root, title="Attach files to Maeve",
            filetypes=[("Supported files", tuple(f"*{extension}" for extension in sorted(SUPPORTED_EXTENSIONS))),
                       ("All files", "*.*")],
        )
        if sources:
            self.receive_files(sources)

    def attachment_feedback(self, message):
        if self.workspace == "home":
            self.nav_status.set(message)
        else:
            self.append(None, message)

    def paste_picture(self, _event=None):
        """Ctrl+V with a picture (a screenshot from Win+Shift+S, a copied image) attaches it like a dropped file."""
        try:
            self.root.clipboard_get()
            return None  # there is text on the clipboard: paste it as usual
        except tk.TclError:
            pass
        folder = Path(__file__).resolve().parent / "outputs" / "pasted"
        target = folder / datetime.now().strftime("pasted-%Y%m%d-%H%M%S.png")
        script = ("Add-Type -AssemblyName System.Windows.Forms; $i = [System.Windows.Forms.Clipboard]::GetImage(); "
                  f"if ($i) {{ New-Item -ItemType Directory -Force '{folder}' | Out-Null; "
                  f"$i.Save('{target}', [System.Drawing.Imaging.ImageFormat]::Png); 'saved' }}")
        try:
            result = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-STA", "-Command", script],
                                    capture_output=True, text=True, timeout=15,
                                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except (OSError, subprocess.SubprocessError):
            return None
        if "saved" in result.stdout and target.is_file():
            self.receive_files([target])
            return "break"
        return None

    def receive_files(self, paths):
        if not self.file_actions_available():
            if not self.closing:
                self.attachment_feedback("Finish the current action and drop the files again.")
            return
        folders = [Path(source) for source in paths if Path(source).is_dir()]
        if folders:
            # A dropped folder: The user chooses what happens (work with its files, or make an art style).
            self.choose_folder_action(paths, folders[0])
            return
        self.attach_dropped(paths)

    def choose_folder_action(self, paths, folder):
        tools_on = self.backend.agent_mode() != "off"
        pictures = self.picture_count(folder)
        name = folder.name or str(folder)
        menu = tk.Menu(self.root, **self.menu_options())
        menu.add_command(label=f"“{name}”", state="disabled")
        menu.add_separator()
        menu.add_command(label="Edit or work with the files…" if tools_on else "Edit or work with the files (turn on her tools)",
                         state="normal" if tools_on else "disabled",
                         command=lambda: self.attach_dropped(paths, hint="work"))
        menu.add_command(label="Ask about this folder…", state="normal" if tools_on else "disabled",
                         command=lambda: self.attach_dropped(paths, hint="ask"))
        menu.add_command(label=f"Make an art style from its {pictures} pictures" if pictures >= 2 else
                         "Make an art style (needs 2 or more pictures)",
                         state="normal" if pictures >= 2 and len(paths) == 1 else "disabled",
                         command=lambda: self.receive_style_folder(folder))
        menu.add_separator()
        menu.add_command(label="Cancel", command=lambda: None)
        x, y = self.root.winfo_pointerxy()
        self.root.after(30, lambda: self.popup(menu, x, y))

    @staticmethod
    def picture_count(folder):
        try:
            import maeve_styles

            return len(maeve_styles.pictures_in([folder]))
        except Exception:  # noqa: BLE001 - only decides whether the art style choice is offered
            return 0

    def attach_dropped(self, paths, hint=None):
        target = "conversation" if self.workspace == "home" else self.workspace
        selected = list(self.attachments) if self.attachment_workspace == target else []
        notices = []
        tools_on = self.backend.agent_mode() != "off"
        for source in paths:
            try:
                path = check_file(source)
            except (OSError, ValueError) as error:
                # Any other file or folder: Maeve opens, changes or uses it with her tools.
                try:
                    path = check_any_path(source) if tools_on else None
                except ValueError:
                    path = None
                if path is None:
                    notices.append(str(error) if not tools_on or not Path(source).exists() else
                                   f"Couldn't use {Path(source).name}: it isn't a regular local file or folder.")
                    continue
            if path in selected:
                continue
            if len(selected) == MAX_ATTACHMENTS:
                notices.append(f"Up to {MAX_ATTACHMENTS} files can be attached at a time.")
                break
            selected.append(path)
        if not selected:
            if notices:
                self.attachment_feedback(notices[0])
            return
        self.attachments = tuple(selected)
        self.attachment_workspace = target
        self.attachment_notice = notices[0] if notices else ""
        if self.workspace == "home":
            self.show_workspace(target)
        else:
            self.update_attachments()
            self.composer.focus_set()
            self.status.set("Say what to do with the files, like “convert every .webp in it to .png”." if hint == "work"
                            else "Ask what you want to know about it." if hint == "ask"
                            else "Say what to do with it: ask, or have her edit or use it. Send alone describes it."
                            if needs_tools(self.attachments) else
                            "Ask a question, have her edit it, or Send for a summary")

    def receive_style_folder(self, folder):
        """A dropped folder of pictures: get a ready-to-send request for Maeve to make an art style from it (and
        train its style LoRA when there are enough pictures). The user can rename the style before sending."""
        import maeve_styles

        try:
            pictures = maeve_styles.pictures_in([folder])
        except OSError as error:
            self.attachment_feedback(f"Couldn't read that folder: {error}")
            return
        if len(pictures) < 2:
            self.attachment_feedback("Drop a folder with at least 2 pictures (PNG, JPEG, WebP) to make an art style.")
            return
        if self.workspace == "home":
            self.show_workspace("conversation")
        name = " ".join(folder.name.replace("_", " ").split()) or "My style"
        message = f'/agent Make an art style called "{name}" from the pictures in "{folder}"'
        if len(pictures) >= 10:
            message += " and train its style LoRA."
        else:
            message += f". (Only {len(pictures)} pictures: 10 or more are needed to train a style LoRA.)"
        self.composer.delete("1.0", "end")
        self.composer.insert("1.0", message)
        self.composer.mark_set("insert", "end-1c")
        self.composer.focus_set()
        self.status.set("Press Enter to make the style. Change its name first if you like.")

    def clear_attachments(self):
        self.attachments = ()
        self.attachment_workspace = None
        self.attachment_notice = ""
        self.update_attachments()
        if not self.busy and self.workspace != "home":
            self.status.set(SEND_HINT)

    def update_attachments(self):
        if not self.attachments or self.attachment_workspace != self.workspace:
            self.attachment_bar.pack_forget()
            self.placeholder.configure(text=PLACEHOLDER)
            return
        self.placeholder.configure(text="Ask about it, or tell her what to change or do with it…")
        names = ", ".join(path.name + ("\\" if path.is_dir() else "") for path in self.attachments)
        if len(names) > 112:
            names = names[:109] + "…"
        label = f"Attached · {names}"
        if self.attachment_notice:
            label += f"\n{self.attachment_notice}"
        self.attachment_label.configure(text=label)
        if self.profile == "personal" and len(self.attachments) == 1 and self.attachments[0].suffix.casefold() in IMAGE_EXTENSIONS:
            self.reference_file_menu.pack(side="right", padx=(0, 5))
        else:
            self.reference_file_menu.pack_forget()
        if len(self.attachments) == 1 and self.attachments[0].suffix.casefold() in IMAGE_EXTENSIONS:
            self.prompt_file_button.pack(side="right", padx=(0, 5))
        else:
            self.prompt_file_button.pack_forget()
        self.attachment_bar.pack(fill="x", pady=(0, 5), before=self.composer_box)

    def prompt_for_dropped(self):
        if (self.attachment_workspace != self.workspace or len(self.attachments) != 1
                or self.attachments[0].suffix.casefold() not in IMAGE_EXTENSIONS):
            return
        self.prompt_for_picture(self.attachments[0])

    def prompt_for_picture(self, path):
        """Generate prompt: Maeve writes detailed shot notes for a picture (dropped, or one in the chat/gallery)."""
        if not self.file_actions_available():
            self.attachment_feedback("Finish the current action first.")
            return
        if self.workspace in ("home",):
            if self.show_workspace("conversation"):
                self.pending_prompt = Path(path)
            return
        if self.submit("generate_prompt", Path(path)):
            self.composer.delete("1.0", "end")

    def use_dropped_reference(self, video=False):
        if (self.profile != "personal" or self.attachment_workspace != self.workspace
                or len(self.attachments) != 1 or not self.file_actions_available()):
            return
        source = self.attachments[0]
        if source.suffix.casefold() not in IMAGE_EXTENSIONS:
            return
        job = self.reference_directions(source, video)
        if job is None:
            return
        if self.workspace in ("conversation", "media"):
            self.submit("attachment_reference", job)
        elif self.show_workspace("conversation"):
            self.attachment_workspace = "conversation"
            self.pending_drop_reference = job

    def choose_maeve_reference(self, video=False):
        if self.profile != "personal" or self.busy or self.closing or self.failed:
            return
        source = filedialog.askopenfilename(
            parent=self.root, title="Choose an image for Maeve to recreate",
            initialdir=self.backend.ROOT / "References",
            filetypes=[("Images", ("*.png", "*.jpg", "*.jpeg", "*.webp"))],
        )
        if source and (job := self.reference_directions(Path(source), video)) is not None:
            self.submit("photo_reference", job)

    def reference_directions(self, source, video):
        """The Recreate box: an optional direction, the art style (Dec 9, the user asked) and, for a clip, motion.
        Returns (source, direction, video, motion, style name or "" for photo), or None when canceled."""
        window, rail, _, field, border, gold, text, muted, accent = self.colors
        try:
            import maeve_styles

            styles = [style["name"] for style in maeve_styles.all_styles() if style.get("name")]
        except (OSError, ValueError, KeyError):
            styles = []
        photo = "No style (photo)"
        current = self.picture_style.get()
        dialog = tk.Toplevel(self.root, bg=window)
        dialog.title("Recreate and animate" if video else "Recreate with Maeve")
        dialog.transient(self.root)
        dialog.resizable(False, False)
        body = tk.Frame(dialog, bg=window, padx=16, pady=14)
        body.pack(fill="both", expand=True)
        tk.Label(body, text=f"Recreate {source.name}", bg=window, fg=text, font=(self.display_family, 16),
                 wraplength=460, justify="left").pack(anchor="w")

        def field_label(label, hint):
            tk.Label(body, text=label, bg=window, fg=text, font=(self.family, 10, "bold")).pack(anchor="w",
                                                                                                pady=(10, 0))
            tk.Label(body, text=hint, bg=window, fg=muted, font=(self.family, 9), wraplength=460,
                     justify="left").pack(anchor="w")

        def entry():
            box = tk.Entry(body, width=58, bg=field, fg=text, insertbackground=text, relief="flat",
                           font=(self.family, 11), highlightthickness=1, highlightbackground=border,
                           highlightcolor=gold)
            box.pack(fill="x", pady=(4, 0), ipady=4)
            return box

        field_label("Style", "The look of the new picture. Starts on the style picked in the window.")
        choice = tk.StringVar(master=dialog, value=current if current in styles else photo)
        picker = tk.OptionMenu(body, choice, photo, *styles)
        picker.configure(bg=rail, fg=text, activebackground=field, activeforeground=text, relief="flat",
                         highlightthickness=1, highlightbackground=border, font=(self.family, 10), anchor="w")
        picker["menu"].configure(bg=rail, fg=text, activebackground=field, activeforeground=text,
                                 selectcolor=accent, font=(self.family, 10))
        picker.pack(fill="x", pady=(4, 0))
        field_label("Photo direction", "Leave blank to follow the reference. For two people, start with "
                                       "“Maeve on the left.” or “Maeve on the right.” to choose her position.")
        direction = entry()
        motion = None
        if video:
            field_label("Motion direction", "Optional. Leave blank for gentle, natural movement.")
            motion = entry()
        result = {}

        def accept(_event=None):
            picked = choice.get()
            result["job"] = (source, direction.get().strip(), video, motion.get().strip() if motion else "",
                             "" if picked == photo else picked)
            dialog.destroy()

        footer = tk.Frame(body, bg=window)
        footer.pack(fill="x", pady=(14, 0))
        self.button(footer, "Recreate", accept, primary=True).pack(side="right")
        self.button(footer, "Cancel", dialog.destroy).pack(side="right", padx=(0, 8))
        dialog.bind("<Return>", accept)
        dialog.bind("<Escape>", lambda _event: dialog.destroy())
        dialog.grab_set()
        direction.focus_set()
        self.root.wait_window(dialog)
        return result.get("job")

    def submit(self, action, value=None):
        if self.busy or self.closing or self.failed or self.windows_review:
            return False
        self.cancel_requested.clear()
        if action == "voice_audition":
            self.audition_cancel.clear()
        self.job_started, self.job_action, self.job_result = time.monotonic(), action, None
        self.set_busy(True)
        self.jobs.put((action, value))
        return True

    def close(self):
        self.remember_window()
        self.keep_draft(repeat=False)
        if self.notifier is not None:
            self.notifier.close()
            self.notifier = None
        self.file_drop.close()
        if self.hotkey is not None:
            self.hotkey.stop()
            self.hotkey = None
        if (studio := sys.modules.get("maeve_studio3d")) is not None:
            studio.SERVICE.close()
        if (music := sys.modules.get("maeve_music")) is not None:
            music.SERVICE.close()
        if (tales := sys.modules.get("maeve_tales")) is not None:
            tales.SERVICE.close()
        if (books := sys.modules.get("maeve_books")) is not None:
            books.SERVICE.close()
        self.mini_activity("idle")
        if self.mini:
            self.mini.close()
        if self.mini_preview_server:
            self.mini_preview_server.close()
            self.mini_preview_server = None
        if self.failed:
            self.root.destroy()
        elif not self.closing:
            self.closing = True
            self.cancel_requested.set()
            self.audition_cancel.set()
            self.voice_interrupt.set()
            self.close_voice_panels()
            if self.windows_review:
                self.windows_review.destroy()
                self.windows_review = None
            self.companion.hide()
            self.close_reader()
            if self.intro:
                self.intro.dismiss()
            self.set_busy(self.busy)
            self.status.set("Closing after the current action…")
            self.jobs.put(None)

    def append(self, author, message, image=None, video=None, *, refresh=True, when=None, turn=None):
        if refresh:
            self.showing_tools = False
        view = self.transcript
        view.configure(state="normal")
        message_start = view.index("end-1c")
        if author:
            view.insert("end", author + "\n", author)
        message_style = {"Maeve": "maeve-message", "You": "user-message"}.get(author, "notice")
        tools_used = None
        if author == "Maeve" and (found := re.search(r"\n\n\[Tools used: (.*)\]\s*$", message, re.S)):
            message, tools_used = message[:found.start()], found[1]
        links = None
        if author == "Maeve":
            self.finish_activity()
            self.insert_rich(message)
            links = self.insert_reply_links(message, turn)
            self.last_reply_text = message
        else:
            view.insert("end", message + "\n", message_style)
        if tools_used:
            view.insert("end", "Tools used: " + tools_used.replace("; ", " · ") + "\n", "activity")
            view.insert("end", "\n")
        if image:
            self.append_attachment(image)
        if video:
            self.append_attachment(video, video=True)
        if author == "You":
            view.insert("end", "\n", "meta-gap")  # room for the hover icons and time under your message
        if author in ("You", "Maeve"):
            self.register_message(author, message, message_start, turn)
            info = self.message_info.get(self.last_message_tag.get("you" if author == "You" else "maeve"))
            if info is not None:
                info["when"] = when
                info["links"] = links
        view.configure(state="disabled")
        if refresh:
            self.display_content()

    def insert_reply_links(self, message, turn=None):
        """Copy reply, favorite and thumbs (saved replies), and Try again on the newest reply only."""
        view = self.transcript
        for start, end in reversed(list(zip(*[iter(view.tag_ranges("retry-link"))] * 2))):
            view.delete(start, end)
        self.copy_count = getattr(self, "copy_count", 0) + 1
        tag = f"copy-{self.copy_count}"
        row = f"links-{self.copy_count}"
        row_start = view.index("end-1c")
        view.insert("end", "⧉", ("copy-link", tag))
        view.tag_bind(tag, "<Button-1>", lambda _event: self.copy_text(message, "Copy reply"))
        turn_id = getattr(turn, "turn_id", None)
        if turn_id is not None:
            for kind, label in (("fav", "☆"), ("up", "👍"), ("down", "👎")):
                tag = f"{kind}-{turn_id}"
                view.insert("end", "    ", "copy-link")
                view.insert("end", label, ("copy-link", tag))
                view.tag_bind(tag, "<Button-1>", lambda _e, k=kind, t=turn_id: self.mark_reply(t, k))
            self.reply_marks[turn_id] = {"favorite": bool(turn.favorite), "rating": turn.rating}
            self.show_marks(turn_id)
        view.insert("end", "    ↻", ("copy-link", "retry-link"))
        view.tag_add(row, row_start, "end-1c")
        view.insert("end", "\n", "copy-link")
        # Only the newest reply keeps its icons showing; older ones show them on hover.
        older = getattr(self, "newest_links", None)
        if older and older != getattr(self, "links_shown", None):
            ranges = view.tag_ranges(older)
            if ranges:
                view.tag_add("links-hidden", ranges[0], ranges[-1])
        view.tag_raise("links-hidden")
        self.newest_links = row
        return row

    def reveal_links(self, message_tag=None):
        """Show her reply's icon row while the pointer is over that reply (the newest reply's row always shows)."""
        view = self.transcript
        info = self.message_info.get(message_tag) or {}
        wanted = info.get("links")
        shown = getattr(self, "links_shown", None)
        if shown == wanted:
            return
        try:
            if shown and shown != getattr(self, "newest_links", None):
                ranges = view.tag_ranges(shown)
                if ranges:
                    view.tag_add("links-hidden", ranges[0], ranges[-1])
            if wanted:
                ranges = view.tag_ranges(wanted)
                if ranges:
                    view.tag_remove("links-hidden", ranges[0], ranges[-1])
        except tk.TclError:
            pass
        self.links_shown = wanted

    @staticmethod
    def format_when(when):
        """'3:39 PM' today, 'Yesterday 3:39 PM', else 'Dec 5 3:39 PM' (with the year if it isn't this year)."""
        try:
            moment = datetime.fromtimestamp(when)
        except (OSError, OverflowError, ValueError, TypeError):
            return None
        today = datetime.now().date()
        clock = moment.strftime("%I:%M %p").lstrip("0")
        if moment.date() == today:
            return clock
        if (today - moment.date()).days == 1:
            return f"Yesterday {clock}"
        day = moment.strftime("%b %d").replace(" 0", " ")
        if moment.year != today.year:
            day += f", {moment.year}"
        return f"{day} {clock}"

    def show_time(self, event, when):
        return  # replaced by the quiet time in the hover strip (maeve_quick.HoverActions)
        try:
            moment = datetime.fromtimestamp(when)
        except (OSError, OverflowError, ValueError, TypeError):
            return
        today = datetime.now().date()
        day = ("Today" if moment.date() == today else "Yesterday" if (today - moment.date()).days == 1
               else moment.strftime("%a, %b %d, %Y").replace(" 0", " "))
        text = f"{day} at {moment.strftime('%I:%M %p').lstrip('0')}"
        WINDOW, RAIL, _, INPUT, BORDER, GOLD, TEXT, MUTED, _ = self.colors
        if self.time_tip is None or not self.time_tip.winfo_exists():
            self.time_tip = tk.Label(self.transcript, bg=RAIL, fg=TEXT, font=(self.family, 9), padx=8, pady=3,
                                     highlightthickness=1, highlightbackground=BORDER)
        self.time_tip.configure(text=text)
        x = min(event.x + 14, max(0, self.transcript.winfo_width() - 190))
        self.time_tip.place(x=x, y=event.y + 18)
        self.time_tip.lift()

    def hide_time(self):
        if self.time_tip is not None and self.time_tip.winfo_exists():
            self.time_tip.place_forget()

    CODE_KEYWORDS = re.compile(
        r"\b(?:def|class|return|if|elif|else|for|while|in|not|and|or|import|from|as|with|try|except|finally|raise|"
        r"lambda|yield|async|await|None|True|False|self|function|const|let|var|new|public|private|static|void|int|"
        r"string|bool|true|false|null|foreach|param|switch|case|break|continue)\b")
    CODE_STRINGS = re.compile(r"(\"(?:[^\"\\\n]|\\.)*\"|'(?:[^'\\\n]|\\.)*')")
    CODE_COMMENTS = re.compile(r"(?m)(#.*$|//.*$)")

    def insert_rich(self, text):
        """Markdown text with fenced code blocks, which get syntax colors and a copy link."""
        view = self.transcript
        sections = re.split(r"(?ms)^\s*```[^\n]*\n(.*?)(?:^\s*```[ \t]*$|\Z)", text)
        for index, section in enumerate(sections):
            if not section or not section.strip():
                continue
            if index % 2:
                code = section.strip("\n")
                start = view.index("end-1c")
                view.insert("end", code + "\n", "code")
                for pattern, tag in ((self.CODE_KEYWORDS, "code-kw"), (self.CODE_STRINGS, "code-str"),
                                     (self.CODE_COMMENTS, "code-com")):
                    for match in pattern.finditer(code):
                        view.tag_add(tag, f"{start}+{match.start()}c", f"{start}+{match.end()}c")
                self.insert_copy_link(code, "Copy code")
            else:
                self.insert_markdown(section.strip("\n"))
        view.insert("end", "\n", "md-gap")

    def insert_copy_link(self, text, label):
        view = self.transcript
        self.copy_count = getattr(self, "copy_count", 0) + 1
        tag = f"copy-{self.copy_count}"
        view.insert("end", f"⧉ {label}\n", ("copy-link", tag))
        view.tag_bind(tag, "<Button-1>", lambda _event: self.copy_text(text, label))

    def copy_text(self, text, label):
        self.root.clipboard_clear()
        self.root.clipboard_append(text)
        self.status.set("Copied the code." if label == "Copy code" else "Copied Maeve's reply.")

    def insert_markdown(self, text):
        """Render the light Markdown the model writes: headings, bullets, **bold** and `code`."""
        view = self.transcript
        for line in re.sub(r"\n{3,}", "\n\n", text).split("\n"):
            if not line.strip():
                view.insert("end", "\n", "md-gap")
                continue
            tags = ["md-line"]
            if heading := re.match(r"^\s{0,3}#{1,6}\s+(.*)$", line):
                view.insert("end", heading[1].replace("**", "") + "\n", ("md-line", "md-heading"))
                continue
            if bullet := re.match(r"^(\s*)(?:[-*•]|\d+[.)])\s+", line):
                tags.append("md-bullet")
                marker = bullet[0].strip()
                line = ("• " if marker in "-*•" else marker + " ") + line[bullet.end():]
            for piece in re.split(r"(\*\*[^*\n]+\*\*|`[^`\n]+`)", line):
                if piece.startswith("**") and piece.endswith("**") and len(piece) > 4:
                    view.insert("end", piece[2:-2], (*tags, "md-bold"))
                elif piece.startswith("`") and piece.endswith("`") and len(piece) > 2:
                    view.insert("end", piece[1:-1], (*tags, "md-code"))
                elif piece:
                    view.insert("end", piece, tuple(tags))
            view.insert("end", "\n", tuple(tags))

    def show_partial(self, text):
        """Show a reply while Maeve is still writing it. The final reply replaces it."""
        self.partial_raw = text
        view = self.transcript
        view.configure(state="normal")
        if getattr(self, "partial_active", False):
            view.delete("maeve_partial", "end-1c")
        else:
            view.mark_set("maeve_partial", "end-1c")
            view.mark_gravity("maeve_partial", "left")
            self.partial_active = True
        view.insert("end", "Maeve\n", "Maeve")
        self.insert_rich(text)
        view.configure(state="disabled")
        if self.showing_tools or self.transcript_panel.winfo_manager() == "":
            self.showing_tools = False
            self.display_content()
        view.see("end")

    def show_activity(self, text):
        """One line per tool Maeve uses, grouped under a header that folds away when she finishes."""
        self.keep_partial()
        view = self.transcript
        view.configure(state="normal")
        group = getattr(self, "activity_group", None)
        if group is None:
            self.activity_serial = getattr(self, "activity_serial", 0) + 1
            group = self.activity_group = self.activity_serial
            self.activity_steps = 0
            view.insert("end", "▾ Working…\n", ("activity-head", f"acthead-{group}"))
            view.tag_bind(f"acthead-{group}", "<Button-1>", lambda _event, group=group: self.toggle_activity(group))
        if not text.startswith("Plan\n") and not text.startswith("✓ Saved"):
            self.activity_steps += 1
        view.insert("end", text + "\n", ("activity", f"act-{group}"))
        self.set_activity_header(group, f"▾ Working… · {self.activity_steps} step{'s' * (self.activity_steps != 1)}")
        view.configure(state="disabled")
        view.see("end")

    def set_activity_header(self, group, label):
        view = self.transcript
        ranges = view.tag_ranges(f"acthead-{group}")
        if ranges:
            state = view.cget("state")
            view.configure(state="normal")
            view.delete(ranges[0], ranges[1])
            view.insert(ranges[0], label + "\n", ("activity-head", f"acthead-{group}"))
            view.configure(state=state)

    def finish_activity(self):
        group = getattr(self, "activity_group", None)
        if group is None:
            return
        self.activity_group = None
        steps = self.activity_steps
        self.transcript.tag_configure(f"act-{group}", elide=True)
        self.set_activity_header(group, f"▸ Used tools · {steps} step{'s' * (steps != 1)} (click to show)")

    def toggle_activity(self, group):
        hidden = bool(self.transcript.tag_cget(f"act-{group}", "elide") in ("1", 1, True))
        self.transcript.tag_configure(f"act-{group}", elide=not hidden)
        label = self.transcript.get(*self.transcript.tag_ranges(f"acthead-{group}")).strip()
        body = label[1:].replace(" (click to show)", "").replace(" (click to hide)", "")
        self.set_activity_header(group, ("▾" if hidden else "▸") + body + (" (click to hide)" if hidden else " (click to show)"))

    def request_approval(self, tool, description):
        """Called on the chat worker thread. Shows a dialog on the UI thread and waits for the answer."""
        answer = Queue()
        self.events.put(("approval", (tool, description, answer)))
        while True:
            if self.cancel_requested.is_set() or self.closing:
                return False
            try:
                return answer.get(timeout=0.2)
            except Empty:
                continue

    def show_approval(self, tool, description, answer):
        WINDOW, _, SURFACE, INPUT, _, GOLD, TEXT, MUTED, ACCENT = self.colors
        window = tk.Toplevel(self.root)
        window.title("Maeve asks first")
        window.configure(bg=SURFACE)
        window.transient(self.root)
        titles = {"run_command": "Run this command?", "write_file": "Write this file?", "edit_file": "Make this edit?"}
        tk.Label(window, text=titles.get(tool, f"Allow {tool}?"), bg=SURFACE, fg=GOLD,
                 font=(self.display_family, 14, "bold")).pack(anchor="w", padx=18, pady=(16, 6))
        detail = tk.Text(window, width=86, height=min(22, max(6, description.count("\n") + 2)), wrap="word",
                         bg=INPUT, fg=TEXT, font=("Consolas", 10), relief="flat", padx=10, pady=8)
        detail.insert("1.0", description)
        detail.tag_configure("added", foreground="#9be3a8", background="#1d3324")
        detail.tag_configure("removed", foreground="#ffa3a3", background="#3a1f24")
        detail.tag_configure("hunk", foreground=ACCENT)
        for number, line in enumerate(description.split("\n"), 1):
            tag = ("hunk" if line.startswith("@@") else "added" if line.startswith("+") and not line.startswith("+++")
                   else "removed" if line.startswith("-") and not line.startswith("---") else None)
            if tag:
                detail.tag_add(tag, f"{number}.0", f"{number}.end+1c")
        detail.configure(state="disabled")
        detail.pack(fill="both", expand=True, padx=18)
        buttons = tk.Frame(window, bg=SURFACE)
        buttons.pack(fill="x", padx=18, pady=14)
        decided = []

        def choose(value):
            if not decided:
                decided.append(value)
                answer.put(value)
            window.destroy()

        window.protocol("WM_DELETE_WINDOW", lambda: choose(False))
        for label, value, color in (("Deny", False, MUTED), ("Allow all like this", "task", ACCENT),
                                    ("Allow", "once", GOLD)):
            tk.Button(buttons, text=label, command=lambda value=value: choose(value), bg=color, fg=WINDOW,
                      activebackground=color, relief="flat", padx=14, pady=5,
                      font=(self.family, 10, "bold")).pack(side="right", padx=(8, 0))
        window.bind("<Escape>", lambda _event: choose(False))
        window.update_idletasks()
        x = self.root.winfo_rootx() + max(0, (self.root.winfo_width() - window.winfo_reqwidth()) // 2)
        y = self.root.winfo_rooty() + max(0, (self.root.winfo_height() - window.winfo_reqheight()) // 3)
        window.geometry(f"+{x}+{y}")
        window.grab_set()
        window.focus_force()

    def keep_partial(self):
        """Leave what Maeve already wrote on screen (she moved on to a tool step, or the turn ended without a
        final reply). Her final reply removes it again only when it contains these same words."""
        if getattr(self, "partial_active", False):
            view = self.transcript
            self.kept_serial = getattr(self, "kept_serial", 0) + 1
            tag = f"kept-partial-{self.kept_serial}"
            view.tag_add(tag, "maeve_partial", "end-1c")
            self.kept_partials = [*getattr(self, "kept_partials", []), (tag, getattr(self, "partial_raw", ""))]
            self.partial_active = False

    def drop_kept_partials(self, final_text):
        view = self.transcript
        view.configure(state="normal")
        for tag, raw in getattr(self, "kept_partials", []):
            if raw.strip() and raw.strip() in (final_text or ""):
                ranges = view.tag_ranges(tag)
                for start, end in reversed(list(zip(ranges[0::2], ranges[1::2]))):
                    view.delete(start, end)
        view.configure(state="disabled")
        self.kept_partials = []

    def clear_partial(self):
        if getattr(self, "partial_active", False):
            view = self.transcript
            view.configure(state="normal")
            view.delete("maeve_partial", "end-1c")
            view.configure(state="disabled")
            self.partial_active = False

    def append_attachment(self, path, *, video=False):
        view = self.transcript
        label = "video" if video else "photo"
        if video and not path.is_file():
            view.insert("end", "This video is unavailable.\n", "notice")
            return
        start = view.index("end-1c")
        preview = path.with_name("poster.png") if video else path
        try:
            full = fitted(preview, *self.photo_box(), self.root, upscale=False)
            small = fitted(preview, 260, 260, self.root, upscale=False)
            if full is None or small is None:
                raise tk.TclError("unreadable picture")
            name = view.image_create("end", image=small if self.compact else full)
            self.images.append((name, full, small))
            if not hasattr(self, "photo_sources"):
                self.photo_sources = []
            self.photo_sources.append((name, preview))
            view.insert("end", "\n", () if video else "photo")
        except tk.TclError:
            if not video:
                view.insert("end", "This photo is unavailable.\n", "notice")
                return
        if video:
            view.insert("end", "▶ Play video\n", "video-link")
        tag = f"attachment-{start}"
        self.attachment_paths[tag] = (path, video)
        view.tag_add(tag, start, "end-1c" if video else f"{start}+1c")
        if video:
            view.tag_bind(tag, "<Button-1>", lambda _: self.open_attachment(path, label))
        else:
            view.tag_bind(tag, "<Button-1>", lambda event: self.drag.press(event, path))
            view.tag_bind(tag, "<B1-Motion>", self.drag.motion)
            view.tag_bind(tag, "<ButtonRelease-1>", self.drag.release)
        view.tag_bind(tag, "<Enter>", lambda _: view.configure(cursor="hand2"))
        view.tag_bind(tag, "<Leave>", lambda _: view.configure(cursor="xterm"))

    def open_attachment(self, path, label):
        try:
            os.startfile(path)
        except OSError as error:
            self.append(None, f"Could not open the {label}. {error}")

    def poll(self):
        while True:
            try:
                kind, value = self.events.get_nowait()
            except Empty:
                break
            if kind == "closed":
                self.root.destroy()
                return
            if kind == "profile":
                self.change_profile(value)
            elif kind == "workspace":
                self.close_reader()
                self.mini_activity("idle")
                self.workspace = value
                if self.attachment_workspace != value:
                    self.clear_attachments()
                self.render_workspace()
            elif kind == "mini_settings":
                self.apply_mini_settings(value, persist=False)
            elif kind == "mini_activity" and not self.closing and not self.cancel_requested.is_set():
                self.mini_activity(value, transient=True)
            elif kind == "mini_raster" and self.mini and not self.closing:
                try:
                    if self.mini.assets.install_raster(value):
                        self.mini.refresh_settings()
                except (OSError, ValueError, KeyError, TypeError):
                    pass  # Keep the native nearest-neighbor fallback if the browser returns invalid output.
            elif kind == "bible_lookup":
                callback, text_result, error = value
                callback(text_result, error)
            elif kind in ("windows_folder_picker", "windows_folder_plan", "windows_driver_review"):
                self.pending_windows_prompt = kind, value
            elif kind == "appearance":
                self.reduced_motion.set(value.get("reduced_motion") == "on")
                self.companion_enabled.set(value.get("companion_panel") == "on")
                room = value.get("maeves_room")
                self.room_enabled.set(self.room_default(self.profile) if room is None else room == "on")
                self.side_panel_enabled.set(value.get("side_panel", "on") == "on")
                if hasattr(self, "mini_canvas"):  # the window body is built
                    self.layout_room()
                    self.layout_mini()
                self.companion.reduced_motion = self.reduced_motion.get()
                self.layout_companion()
                if self.mini:
                    self.mini.refresh_settings()
                if self.intro:
                    self.intro.start(self.reduced_motion.get())
            elif kind == "conversation":
                self.drop_context()
                self.clear_attachments()
                self.show_conversation(value)
                if self.pending_search:
                    self.root.after_idle(self.highlight_search, *self.pending_search)
                    self.pending_search = None
            elif kind == "workspace_conversation":
                self.show_conversation(value)
            elif kind == "conversations":
                self.refresh_conversations(*value)
            elif kind == "memory_data":
                if self.memory_panel and self.memory_panel.window.winfo_exists():
                    self.memory_panel.populate(*value)
            elif kind == "memory_notice":
                if self.memory_panel and self.memory_panel.window.winfo_exists():
                    self.memory_panel.status.set(value)
            elif kind == "redraw":
                self.show_conversation(value)
            elif kind == "summon" and not self.closing:
                self.summon()
            elif kind == "health":
                results, thorough = value
                self.show_health_summary(*summarize_health(results))
                if thorough and self.health_card is not None and self.health_card.exists():
                    self.health_card.show(results)
            elif kind == "models":
                self.loaded = value
                self.model_line.set(self.describe_models())
            elif kind == "user":
                VIEWER.state("thinking")
                self.append("You", value, when=time.time())
                sent = strip_attached(value)
                if sent and (not self.sent_messages or self.sent_messages[-1] != sent):
                    self.sent_messages.append(sent)
                self.recall = None
                if self.mini and self.mini.activity == "idle":
                    self.mini_activity("curious", transient=True)
            elif kind == "partial" and not self.closing:
                VIEWER.state("replying")
                self.show_partial(value)
            elif kind == "activity" and not self.closing:
                VIEWER.state("working")
                self.show_activity(value)
            elif kind == "approval":
                if self.closing:
                    value[2].put(False)
                else:
                    self.show_approval(*value)
            elif kind == "reply":
                VIEWER.state("done")
                self.clear_partial()
                self.drop_kept_partials(value.text)
                self.finish_activity()
                self.set_thinking(False)
                self.append("Maeve", value.text, value.image, value.video, when=value.created or time.time(),
                            turn=value)
                self.job_result = value
                if not self.cancel_requested.is_set():
                    self.mini_activity("celebrate" if value.image or value.video else "smile", transient=True)
            elif kind == "notice":
                self.append(None, value)
            elif kind == "profile_error":
                self.mini_secret_pending = False
                self.nav_status.set(value)
            elif kind == "failed":
                self.failed = True
                if self.closing:
                    self.root.destroy()
                    return
                if self.intro:
                    self.intro.dismiss()
                self.append(None, value)
                self.nav_status.set("Chat storage unavailable")
                self.status.set("Conversation unavailable")
                self.mini_activity("error", transient=True)
            elif kind == "voice":
                self.voice_on, self.preset = value
                label = f"Read aloud · {self.preset.title()}" if self.voice_on else "Read aloud: off"
                self.voice.configure(text=label)
                if self.voice_panel and self.voice_panel.window.winfo_exists():
                    self.voice_panel.show_preset(self.preset)
            elif kind == "voice_settings":
                (self.voice_device, self.voice_endpoint_ms, self.voice_output,
                 self.voice_volume, self.voice_headphones, self.voice_preview) = value
                if self.voice_settings_panel and self.voice_settings_panel.window.winfo_exists():
                    self.voice_settings_panel.show_settings(*value)
                    self.voice_settings_panel.status.set("Settings saved.")
            elif kind == "voice_sample":
                playing, message = value
                if self.voice_panel and self.voice_panel.window.winfo_exists():
                    self.voice_panel.set_playing(playing)
                    self.voice_panel.status.set(message)
            elif kind == "voice_phase" and not self.closing and not self.cancel_requested.is_set():
                self.voice_phase, message = value
                if self.mini_values["voice"]:
                    self.mini_activity(mini_settings.VOICE_TAG.get(self.voice_phase, "idle"))
                self.status.set(message)
                self.set_thinking(False)
                if self.voice_mode and self.voice_phase in ("processing", "speaking"):
                    self.interrupt_button.pack(side="right", padx=(0, 8), before=self.send_button)
                else:
                    self.interrupt_button.pack_forget()
            elif kind == "voice_transcript" and not self.closing and not self.cancel_requested.is_set():
                self.voice_transcript_label.configure(text=f"Heard: {value[:240]}")
                if not self.voice_transcript_label.winfo_manager():
                    self.voice_transcript_label.pack(fill="x", pady=(5, 0))
            elif kind == "voice_loop_done":
                self.voice_mode = None
                self.stop_voice_button.pack_forget()
                self.voice_mic_button.pack_forget()
                self.interrupt_button.pack_forget()
                self.voice_options.pack(side="right", padx=(0, 6))
                self.start_voice_button.pack(side="right", padx=(0, 6), before=self.voice_options)
                self.render_workspace()
            elif kind == "status" and not self.closing:
                if not self.cancel_requested.is_set():
                    self.status.set(value)
                    if tag := mini_settings.status_tag(value, self.workspace):
                        self.mini_activity(tag)
                    working = value in ("Maeve is thinking…", "Maeve is making a photo…",
                                         "Reading the reference locally…", "Maeve is reading the attached files…",
                                        "Maeve is making a video…", "Searching The Archives…", "Maeve is reading The Archives…")
                    working = working or value.startswith(("Maeve is using ", "Maeve is working"))
                    self.set_thinking(working)
                    if self.voice_mode is not None and value == "Maeve is thinking…":
                        self.interrupt_button.pack(side="right", padx=(0, 8), before=self.send_button)
            elif kind == "ready" and not self.closing:
                self.keep_partial()
                self.kept_partials = []
                self.finish_activity()
                self.notify_if_away()
                if maeve_selfdev.restart_requested():
                    self.status.set("Restarting Maeve…")
                    maeve_selfdev.relaunch(sys.argv)
                    self.close()
                    continue
                self.voice_phase = "idle"
                self.mini_activity("idle")
                if not self.voice_preview:
                    self.voice_transcript_label.pack_forget()
                self.set_thinking(False)
                self.set_busy(False)
                self.status.set("Enter to send · Leave blank to summarize" if self.attachments else SEND_HINT)
                self.play_startup_intro()
                self.play_secret_intro()
                if self.pending_prompt:
                    path, self.pending_prompt = self.pending_prompt, None
                    if self.workspace != "home":
                        self.submit("generate_prompt", path)
                if self.pending_drop_reference:
                    job, self.pending_drop_reference = self.pending_drop_reference, None
                    if self.profile == "personal" and self.workspace in ("conversation", "media"):
                        self.submit("attachment_reference", job)
                    else:
                        self.attachment_workspace = self.workspace
                        self.update_attachments()
                if self.voice_pending:
                    mode, self.voice_pending = self.voice_pending, None
                    if self.workspace == "conversation":
                        self.start_voice(mode)
                elif self.wake_on_start.get() and not self.wake_started and self.voice_mode is None:
                    self.wake_started = True
                    self.start_voice("wake")
                if self.memory_panel and self.memory_panel.window.winfo_exists():
                    self.memory_panel.listing.focus_set()
                elif not self.intro and self.workspace != "home":
                    self.composer.focus_set()
                if self.workspace == "home" and not self.failed and not self.chat_opened:
                    self.chat_opened = True
                    self.submit("workspace", "conversation")
                elif self.restore_chat is not None and self.workspace != "home" and not self.busy:
                    target, self.restore_chat = self.restore_chat, None
                    if target != self.conversation_id and any(row[0] == target for row in self.conversations):
                        self.submit("open", target)
        self.root.after(40, self.poll)
        if self.pending_windows_prompt and not (self.busy or self.closing or self.failed):
            kind, value = self.pending_windows_prompt
            self.pending_windows_prompt = None
            if kind == "windows_folder_picker":
                self.choose_windows_folder(*value)
            elif kind == "windows_folder_plan":
                self.review_folder_plan(*value)
            else:
                self.review_driver_updates(value)

    def run_jobs(self):
        maeve = self.backend
        publish = self.events.put
        failures = (OSError, RuntimeError, ValueError, KeyError, sqlite3.Error, subprocess.TimeoutExpired)
        profile, workspace = "professional", "home"
        try:
            with ExitStack() as server, ExitStack() as databases:
                connections = {}

                def connection(name):
                    if name not in connections:
                        connections[name] = databases.enter_context(
                            closing(maeve.open_database(self.databases[name], profile=name)),
                        )
                    return connections[name]

                db = connection(profile)
                session = maeve.ChatSession(server, profile=profile)
                active_chats = {}
                publish(("appearance", maeve.appearance_settings(db)))
                if enabled(Experiment.MINI_MAEVE):
                    publish(("mini_settings", mini_settings.load(db)))
                publish(("voice", (maeve.voice_enabled(db), maeve.voice_preset(db))))
                publish(("voice_settings", maeve_voice_session.preferences(db)))
                publish(("ready", None))
                self.summarize_quietly(db, maeve.summarize_recent_chats)
                while (job := self.jobs.get()) is not None:
                    action, value = job
                    previous_chat = (db, session.conversation_id)
                    if action == "mini_settings":
                        try:
                            mini_settings.save(db, value)
                        except sqlite3.Error as error:
                            publish(("profile_error", f"Could not save Mini Maeve preferences: {error}"))
                        continue
                    try:
                        if action == "profile":
                            target = value
                            next_db = connection(target)
                            appearance = maeve.appearance_settings(next_db)
                            voice = (maeve.voice_enabled(next_db), maeve.voice_preset(next_db))
                            replacement = maeve.ChatSession(server, profile=target)
                            replacement.connected = session.connected
                            db, session, profile, workspace = next_db, replacement, target, "home"
                            active_chats.clear()
                            publish(("profile", profile))
                            publish(("appearance", appearance))
                            if enabled(Experiment.MINI_MAEVE):
                                publish(("mini_settings", mini_settings.load(db)))
                            publish(("voice", voice))
                            publish(("voice_settings", maeve_voice_session.preferences(db)))
                        elif action == "workspace":
                            conversations = maeve.list_conversations(db) if value != "home" else []
                            active_chats[workspace] = session.conversation_id
                            conversation_id = active_chats.get(value) if value != "home" else None
                            if conversation_id is not None and all(row[0] != conversation_id for row in conversations):
                                conversation_id = None
                            rows = list(maeve.turn_history(db, conversation_id, workspace=value)) if conversation_id is not None else []
                            replacement = maeve.ChatSession(server, profile=profile,
                                                            workspace=value if value != "home" else "conversation")
                            replacement.connected = session.connected
                            replacement.conversation_id = conversation_id
                            session, workspace = replacement, value
                            publish(("workspace", workspace))
                            if value != "home":
                                session.prewarm()
                            publish(("workspace_conversation", rows))
                            publish(("conversations", (conversations, conversation_id)))
                        elif action == "open" and (target := self.chat_workspace(db, value)) != session.workspace:
                            # Old chats from the retired tabs reopen with the guidance they were written under.
                            replacement = maeve.ChatSession(server, profile=profile, workspace=target)
                            replacement.connected = session.connected
                            session, workspace = replacement, target
                            publish(("workspace", workspace))
                            self.process_job(db, session, action, value)
                        elif workspace != "home" or action in ("voice_audition", "voice_select", "voice_settings"):
                            self.process_job(db, session, action, value)
                    except maeve.ReplyCancelled as error:
                        publish(("notice", str(error) or "Reply canceled."))
                    except failures as error:
                        kind = "profile_error" if action == "profile" else (
                            "memory_notice" if action.startswith("memory_") else "notice"
                        )
                        publish((kind, "Could not open the other workspace." if action == "profile" else str(error)))
                        if action in {"send", "listen", "video", "photo_reference", "attachment_reference",
                                      "generate_prompt",
                                       "inspect_files", "voice_loop",
                                      "windows_apply", "windows_install_driver", "windows_folder"}:
                            publish(("mini_activity", "error"))
                    finally:
                        publish(("ready", None))
                    # A chat ends when the user starts or opens another one: remember what it was about.
                    if previous_chat[1] is not None and (previous_chat[0] is not db or
                                                         previous_chat[1] != session.conversation_id):
                        self.summarize_quietly(previous_chat[0], lambda chat_db: maeve.summarize_chat(
                            chat_db, previous_chat[1]))
        except failures as error:
            publish(("failed", f"Could not open the conversation. {error}"))
        else:
            publish(("closed", None))

    @staticmethod
    def summarize_quietly(db, summarize):
        """Save chat summaries in the background of the worker; a failure never interrupts the chat."""
        try:
            summarize(db)
        except Exception:  # noqa: BLE001 - a missed summary is retried the next time the app opens
            pass

    @staticmethod
    def chat_workspace(db, conversation_id):
        if conversation_id is None:
            return "conversation"
        row = db.execute("SELECT workspace FROM conversations WHERE id = ?", (conversation_id,)).fetchone()
        return row[0] if row and row[0] else "conversation"

    def process_job(self, db, session, action, line):
        maeve = self.backend
        session.last_turn_id = None

        def publish(event):
            kind, value = event
            if kind == "reply" and isinstance(value, maeve.Reply) and value.turn_id is None and session.last_turn_id:
                value = dataclasses.replace(value, turn_id=session.last_turn_id)
            self.events.put((kind, value))

        if action == "voice_settings":
            maeve_voice_session.save_preferences(db, *line)
            publish(("voice_settings", maeve_voice_session.preferences(db)))
            return
        if action == "voice_select":
            if line not in VOICE_PROFILES:
                raise ValueError("Choose a listed voice.")
            maeve.handle_command(db, f"/voice {line}")
            maeve_voice_playback.warm(line)
            publish(("voice", (maeve.voice_enabled(db), maeve.voice_preset(db))))
            publish(("voice_sample", (False, f"Selected {VOICE_PROFILES[line][0]}.")))
            return
        if action == "voice_audition":
            self.play_audition(db, line)
            return
        if action == "voice_loop":
            try:
                self.run_voice_loop(db, session, line)
            finally:
                publish(("voice_loop_done", None))
            return
        if action in ("photo_reference", "attachment_reference"):
            source, direction, video, motion, style_name = line
            if action == "attachment_reference":
                source = check_file(source)
            user, reply = session.recreate_reference(
                db, source, direction, lambda message: publish(("status", message)), video=video, motion=motion,
                cancelled=self.cancel_requested.is_set, style_name=style_name,
            )
            # Remembered so ↻ Try again can redo the recreate (it used to go to chat, where she only said she did).
            self.last_reference = (session.conversation_id, (source, direction, video, motion, style_name))
            publish(("user", user))
            publish(("reply", reply))
            publish(("conversations", (maeve.list_conversations(db), session.conversation_id)))
            if maeve.voice_enabled(db):
                self.speak_in_chat(db, reply.text)
            return
        if action == "generate_prompt":
            source = check_file(line)
            publish(("user", f"Generate prompt\n\nAttached files\n{source.name}"))
            user, reply = session.generate_prompt(
                db, source, lambda message: publish(("status", message)), cancelled=self.cancel_requested.is_set,
                on_partial=lambda text: publish(("partial", text)))
            publish(("reply", reply))
            publish(("conversations", (maeve.list_conversations(db), session.conversation_id)))
            return
        if action == "inspect_files":
            paths, question = line
            if maeve.agent_mode() != "off" and (any(path.suffix.casefold() in IMAGE_EXTENSIONS for path in paths)
                                                or needs_tools(paths, question)):
                # Pictures go to Maeve with her tools, so she can act on a screenshot, not just describe it. So do
                # folders, other kinds of files, and asks to change or use a file ("fix the typo in this").
                names = ", ".join(path.name for path in paths)
                publish(("user", f"{question.strip() or 'Describe this picture.'}\n\nAttached files\n{names}"))
                user, reply = session.act_on_files(
                    db, paths, question, lambda message: publish(("status", message)),
                    cancelled=self.cancel_requested.is_set, on_partial=lambda text: publish(("partial", text)),
                    on_activity=lambda text: publish(("activity", text)), approve=self.request_approval,
                )
            else:
                user, reply = session.inspect_files(
                    db, paths, question, lambda message: publish(("status", message)),
                    cancelled=self.cancel_requested.is_set,
                )
                publish(("user", user))
            publish(("reply", reply))
            publish(("conversations", (maeve.list_conversations(db), session.conversation_id)))
            if maeve.voice_enabled(db):
                self.speak_in_chat(db, reply.text)
            return
        if action == "appearance":
            maeve.set_appearance(db, *line)
            publish(("appearance", maeve.appearance_settings(db)))
            return
        if action.startswith("memory_"):
            notice = ""
            if action == "memory_toggle":
                maeve.set_auto_memory(db, line)
            elif action == "memory_edit":
                notice = "Memory updated." if maeve.change_memory(db, *line) else "Memory no longer exists."
            elif action == "memory_remove":
                notice = "Memory removed." if maeve.change_memory(db, line[0]) else "Memory no longer exists."
            publish(("memory_data", (maeve.memory_items(db), maeve.auto_memory_enabled(db), notice)))
            return
        if action == "open":
            conversation_id = line
            rows = list(maeve.turn_history(db, conversation_id, workspace=session.workspace)) if conversation_id is not None else []
            session.conversation_id = conversation_id
            publish(("conversation", rows))
            publish(("conversations", (maeve.list_conversations(db), conversation_id)))
            return
        if action == "chat_pin":
            maeve.set_conversation_pinned(db, *line)
            publish(("conversations", (maeve.list_conversations(db), session.conversation_id)))
            return
        if action == "chat_delete":
            maeve.delete_conversation(db, line)
            if session.conversation_id == line:
                session.conversation_id = None
                publish(("conversation", []))
            publish(("conversations", (maeve.list_conversations(db), session.conversation_id)))
            publish(("notice", "Chat deleted."))
            return
        if action == "chat_hide":
            conversation_id, hidden = line
            maeve.set_conversation_hidden(db, conversation_id, hidden)
            if hidden and session.conversation_id == conversation_id:
                session.conversation_id = None
                publish(("conversation", []))
            publish(("conversations", (maeve.list_conversations(db), session.conversation_id)))
            return
        if action == "chat_rename":
            maeve.rename_conversation(db, *line)
            publish(("conversations", (maeve.list_conversations(db), session.conversation_id)))
            return
        if action == "export":
            import maeve_export

            conversation_id, title, target = line
            publish(("status", "Saving the chat…"))
            rows = list(maeve.turn_history(db, conversation_id))
            saved = maeve_export.export_chat(title, rows, target)
            publish(("status", f"Saved {saved.name}"))
            publish(("notice", f"Saved this chat to {saved}"))
            return
        if action == "resend":
            if session.conversation_id is None:
                raise ValueError("There's no message to send again yet.")
            last = db.execute("SELECT user FROM turns WHERE conversation_id = ? AND replaced = 0 ORDER BY id DESC "
                              "LIMIT 1", (session.conversation_id,)).fetchone()
            if last is None:
                raise ValueError("There's no message to send again yet.")
            if line is None and "\n\nAttached files\n" in last[0]:
                raise ValueError("Try again doesn't work on a message with attached files: drop the files again.")
            text = line if line is not None else last[0]
            if line is None and last[0].startswith("Recreate "):
                remembered = getattr(self, "last_reference", None)
                if not remembered or remembered[0] != session.conversation_id:
                    raise ValueError("To try a recreate again, use Recreate with Maeve on the picture again.")
                maeve.replace_last_turn(db, session.conversation_id)
                publish(("redraw", list(maeve.turn_history(db, session.conversation_id, workspace=session.workspace))))
                publish(("notice", "Your earlier picture is kept. Type /earlier to see it again."))
                return self.process_job(db, session, "photo_reference", remembered[1])
            maeve.replace_last_turn(db, session.conversation_id)
            publish(("redraw", list(maeve.turn_history(db, session.conversation_id, workspace=session.workspace))))
            publish(("notice", "Your earlier answer is kept. Type /earlier to see it again."))
            action, line = "send", (text, None)
        if action == "visibility":
            maeve.set_conversation_hidden(db, session.conversation_id, line, workspace=session.workspace)
            if line:
                session.conversation_id = None
                publish(("conversation", []))
            publish(("conversations", (maeve.list_conversations(db), session.conversation_id)))
            return
        if action == "windows_apply":
            publish(("status", "Moving the approved files…"))
            original, plan = line
            try:
                result = apply_organization(plan)
            except ValueError as error:
                result = str(error)
            self.publish_windows_result(db, session, original, result, "Folder organization")
            return
        if action == "windows_folder":
            request, original, folder = line
            self.run_windows_request(db, session, request, original, folder)
            return
        if action == "windows_install_driver":
            update, accept_eula = line
            publish(("status", "Waiting for Windows approval or driver installation…"))
            try:
                result = install_driver(update, accept_eula=accept_eula)
            except RuntimeError as error:
                result = str(error)
            self.publish_windows_result(db, session, f"Approve driver installation: {update.title}",
                                        result, "Windows drivers")
            return
        context = None
        if action == "send":
            line, context = line
        source, motion = line if action == "video" else (None, None)
        if source is not None:
            line = f"Animate {source.name}" + (f"\n{motion}" if motion else "")
        from_speech = action in ("listen", "voice_turn")
        if action == "listen":
            line = self.listen_for_voice(db, wait_seconds=10)
            if self.cancel_requested.is_set():
                return
            if not line:
                publish(("notice", "No speech recognized. Try Listen again or type your message."))
                return
        command = line.partition(" ")[0]
        if not from_speech and command.casefold() == "/archives":
            from maeve_archives_chat import SOURCE_HEADER

            question = line.partition(" ")[2].strip()
            if not question:
                publish(("notice", "Type a question after /archives to search your indexed folders."))
                return
            publish(("user", f"/archives {question}"))
            reply = session.answer_archives(db, question, lambda message: publish(("status", message)),
                                            cancelled=self.cancel_requested.is_set)
            publish(("reply", reply))
            publish(("conversations", (maeve.list_conversations(db), session.conversation_id)))
            if maeve.voice_enabled(db):
                self.speak_in_chat(db, reply.text.partition(SOURCE_HEADER)[0])
            return
        explicit_image = not from_speech and command == "/image"
        explicit_video = action == "video" or (not from_speech and command == "/video")
        request = None if explicit_image or explicit_video else parse_windows_request(line)
        if request is not None:
            self.run_windows_request(db, session, request, line, request.folder)
            return
        if not from_speech and command.casefold() == "/earlier":
            publish(("notice", maeve.earlier_answers(db, session.conversation_id)))
            return
        if not from_speech and line.startswith("/") and not (explicit_image or explicit_video
                                                             or command.casefold() == "/agent"):
            publish(("notice", maeve.handle_command(db, line)))
            if command == "/voice":
                publish(("voice", (maeve.voice_enabled(db), maeve.voice_preset(db))))
            return
        publish(("user", line))

        def status(message):
            publish(("status", message))

        def cancelled():
            return self.cancel_requested.is_set() or (action == "voice_turn" and self.voice_interrupt.is_set())

        if action == "voice_turn" and session.workspace == "conversation":
            return self.stream_voice_turn(db, session, line, status, cancelled, context)
        if explicit_video:
            reply = session.make_video(db, line, status, source=source, motion=motion,
                                       cancelled=self.cancel_requested.is_set)
        else:
            self.partial_text = ""

            def partial(text):
                self.partial_text = text
                publish(("partial", text))

            if action == "voice_turn" or maeve.voice_enabled(db):
                maeve_voice_playback.warm(maeve.voice_preset(db))  # her GPU voice loads while she thinks
            options = {"spoken": True} if action == "voice_turn" else {"on_partial": partial}
            options.update(on_activity=lambda text: publish(("activity", text)), approve=self.request_approval)
            try:
                reply = session.reply(db, line, status, explicit_image=explicit_image,
                                      cancelled=cancelled, context=context, **options)
            except maeve.ReplyCancelled:
                kept = self.partial_text.strip()
                if not kept or self.closing:
                    raise
                # Stopped partway: keep what she'd written, as a normal (shorter) reply.
                reply = maeve.Reply(kept + "\n\n(Stopped here.)")
                session.save_turn(db, line, reply, " ".join(line.split())[:60] or "Chat")
        publish(("reply", reply))
        publish(("conversations", (maeve.list_conversations(db), session.conversation_id)))
        if action == "voice_turn" or maeve.voice_enabled(db):
            return self.speak_in_chat(db, reply.text, delivery=reply.delivery)

    def stream_voice_turn(self, db, session, line, status, cancelled, context):
        publish = self.events.put
        monitor = self.voice_playback_monitor(db, self.voice_interrupt)
        _, _, output, volume, _, _ = maeve_voice_session.preferences(db)
        reply = None
        started = False
        maeve_voice_playback.warm(self.backend.voice_preset(db))
        try:
            with StreamingSpeech(self.backend.voice_preset(db), self.voice_interrupt, on_play=monitor.start,
                                 **maeve_voice_session.playback_options(output, volume)) as speech:
                try:
                    reply = session.reply(db, line, status, cancelled=cancelled, context=context,
                                          spoken=True, on_voice_sentence=speech.offer,
                                          on_activity=lambda text: publish(("activity", text)),
                                          approve=self.request_approval)
                    publish(("reply", reply))
                    publish(("conversations", (self.backend.list_conversations(db),
                                               session.conversation_id)))
                    speech.finish()
                finally:
                    started = speech.started
        except self.backend.ReplyCancelled:
            if not self.voice_interrupt.is_set():
                raise
        except (OSError, RuntimeError, ValueError):
            if reply is None:
                raise
            if started:
                publish(("notice", "Some of the spoken reply could not play. The full text is in the chat."))
        finally:
            interruption = monitor.finish()
        if reply is not None and not started and not cancelled():
            return self.speak_in_chat(db, reply.text, delivery=reply.delivery)
        return interruption

    def play_audition(self, db, preset):
        publish = self.events.put
        path = audition_path(preset)
        if path is None:
            publish(("voice_sample", (False, "This voice sample is unavailable.")))
            return
        name = VOICE_PROFILES[preset][0]
        _, _, output, volume, _, _ = maeve_voice_session.preferences(db)
        try:
            finished = maeve_voice_playback.play_wave(
                path, self.audition_cancel, on_play=lambda: publish(("voice_sample", (True, f"Playing {name}…"))),
                **maeve_voice_session.playback_options(output, volume),
            )
        except (OSError, RuntimeError, ValueError) as error:
            publish(("voice_sample", (False, str(error))))
        else:
            publish(("voice_sample", (False, f"Finished {name}." if finished else "Sample stopped.")))

    def voice_status(self, phase, message):
        self.events.put(("voice_phase", (phase, message)))

    def listen_for_voice(self, db, *, wait_seconds=None, armed=False, hands_free=False):
        device, endpoint, _, _, _, preview = maeve_voice_session.preferences(db)
        status = 'Listening for “Hey Maeve”…' if armed else "Listening… Pause when you finish."
        self.voice_status("listening", "Opening microphone…")
        stop = maeve_voice_session.VoiceStop(self.cancel_requested, self.voice_mute) if hands_free else self.cancel_requested
        line = self.recognizer.listen(
            stop, device=device, endpoint_ms=endpoint, wait_seconds=wait_seconds,
            on_ready=lambda: self.voice_status("listening", status),
            on_speech=lambda: self.voice_status("listening", "Hearing you…"),
        )
        if preview and line and not armed:
            self.events.put(("voice_transcript", line))
        return line

    def speak_in_chat(self, db, text, *, delivery="neutral"):
        if not text.strip() or self.cancel_requested.is_set():
            return ""
        self.voice_status("processing", "Preparing speech…")
        cancel = self.voice_interrupt if self.voice_mode is not None else self.cancel_requested
        _, _, output, volume, _, _ = maeve_voice_session.preferences(db)
        playback = maeve_voice_session.playback_options(output, volume)
        if delivery != "neutral":
            playback["delivery"] = delivery
        monitor = self.voice_playback_monitor(db, cancel)
        try:
            maeve_voice_playback.speak(text, self.backend.voice_preset(db), cancel, on_play=monitor.start, **playback)
        finally:
            interruption = monitor.finish()
        return interruption

    def voice_playback_monitor(self, db, cancel):
        device, endpoint, _, volume, headphones, preview = maeve_voice_session.preferences(db)
        stop_listening = Event()
        interruption = []
        monitor = None
        speech_began = Event()

        def catch_interruption():
            def interrupt():
                if not stop_listening.is_set():
                    speech_began.set()
                    cancel.set()
                    self.voice_status("listening", "Interrupted. Listening…")

            try:
                stop = maeve_voice_session.VoiceStop(stop_listening, self.voice_mute)
                line = self.recognizer.listen(stop, device=device, endpoint_ms=endpoint, on_speech=interrupt)
            except (OSError, RuntimeError, ValueError) as error:
                if not stop_listening.is_set():
                    self.events.put(("notice", f"Spoken interruption unavailable. {error}"))
            else:
                if line and not self.cancel_requested.is_set():
                    interruption.append(line)

        def playing():
            nonlocal monitor
            self.voice_status("speaking", "Maeve is speaking…")
            if self.voice_mode is not None and headphones and volume > 0 and not self.voice_mute.is_set():
                monitor = Thread(target=catch_interruption, name="Maeve headphone interruption")
                monitor.start()

        def finish():
            if monitor is not None:
                while monitor.is_alive():
                    if not speech_began.is_set() or self.cancel_requested.is_set() or self.voice_manual_interrupt.is_set():
                        stop_listening.set()
                    monitor.join(0.05)
            if interruption and preview:
                self.events.put(("voice_transcript", interruption[0]))
            return interruption[0] if interruption else ""

        return SimpleNamespace(start=playing, finish=finish)

    def run_voice_loop(self, db, session, mode):
        if self.voice_warmup is None or not self.voice_warmup.is_alive():
            # The existing client must stay open for replies while the microphone starts independently.
            if not session.connected:
                session.server.enter_context(self.backend.local_ollama())
                session.connected = True
            self.voice_warmup = Thread(target=self.warm_voice_in_background, name="Maeve voice warm-up", daemon=True)
            self.voice_warmup.start()
            maeve_voice_playback.warm(self.backend.voice_preset(db))
        armed = waking = mode == "wake"
        pending = ""
        while not self.cancel_requested.is_set():
            self.voice_interrupt.clear()
            self.voice_manual_interrupt.clear()
            if self.voice_mute.is_set():
                self.voice_status("idle", "Microphone muted.")
                while self.voice_mute.is_set() and not self.cancel_requested.wait(0.08):
                    pass
                continue
            # After "Hey Maeve", a quiet spell puts her back to waiting for the wake phrase.
            quiet = WAKE_QUIET_SECONDS if waking and not armed and not pending else None
            line = pending or self.listen_for_voice(db, armed=armed, hands_free=True, wait_seconds=quiet)
            pending = ""
            if self.cancel_requested.is_set():
                break
            if quiet and not line and not self.voice_mute.is_set():
                armed = True
                continue
            if armed:
                message = maeve_voice_session.wake_message(line)
                if message is None:
                    continue
                line, armed = message, False
            if line:
                if self.voice_warmup.is_alive():
                    self.voice_status("processing", "Starting the local chat model…")
                while self.voice_warmup.is_alive() and not self.cancel_requested.is_set() and not self.voice_interrupt.is_set():
                    self.voice_warmup.join(0.12)
                if self.voice_interrupt.is_set() and not self.cancel_requested.is_set():
                    self.voice_interrupt.clear()
                    self.voice_manual_interrupt.clear()
                    continue
                if self.cancel_requested.is_set():
                    break
                if parse_windows_request(line) is not None:
                    self.process_job(db, session, "voice_turn", line)
                    break
                try:
                    pending = self.process_job(db, session, "voice_turn", line) or ""
                except self.backend.ReplyCancelled:
                    if not self.cancel_requested.is_set():
                        self.events.put(("notice", "Reply interrupted."))

    def warm_voice_in_background(self):
        try:
            self.backend.warm_voice_model()
        except (OSError, RuntimeError, ValueError):
            # The real reply retains its normal error handling and can load directly.
            return

    def publish_windows_result(self, db, session, request, result, title):
        reply = self.backend.Reply(result)
        session.save_turn(db, request, reply, title)
        self.events.put(("user", request))
        self.events.put(("reply", reply))
        self.events.put(("conversations", (
            self.backend.list_conversations(db), session.conversation_id,
        )))

    def run_windows_request(self, db, session, request, line, folder):
        publish = self.events.put
        if request.action in ("inspect_folder", "organize_folder"):
            if not folder:
                publish(("windows_folder_picker", (request, line)))
                return
            publish(("status", "Inspecting the folder…"))
            try:
                if request.action == "organize_folder":
                    plan = plan_organization(folder)
                    if plan.moves:
                        publish(("windows_folder_plan", (line, plan)))
                        return
                    result = plan.preview()
                else:
                    result = inspect_folder(folder)
            except ValueError as error:
                result = str(error)
            self.publish_windows_result(db, session, line, result, "Folder tools")
            return
        if request.action == "driver_usage":
            publish(("notice", "Use /drivers, /drivers updates, or /drivers settings."))
            return
        if request.action == "open_driver_settings":
            result = open_driver_update_settings()
        elif request.action == "driver_updates":
            publish(("status", "Checking Windows Update for drivers…"))
            try:
                scan = list_driver_updates()
            except RuntimeError as error:
                result = str(error)
            else:
                result = scan.summary()
                if scan.updates:
                    if any(update.can_install for update in scan.updates):
                        result += "\n\nSelect a driver to review and approve its installation."
                    publish(("windows_driver_review", scan))
        else:
            publish(("status", "Checking installed drivers…"))
            result = inspect_drivers()
        self.publish_windows_result(db, session, line, result, "Windows drivers")


def run(database, backend, *, personal_database=None):
    maeve_notify.set_app_name()
    root = tk.Tk()
    ChatWindow(root, database, backend, personal_database=personal_database)
    _jaeger_tutorials.attach(root)
    root.mainloop()
