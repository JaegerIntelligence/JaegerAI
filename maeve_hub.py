"""A standalone Windows dashboard that opens the existing Maeve app."""
import jaeger_brand as _jaeger_brand; _jaeger_brand.install()  # JaegerAI: her name and colors

from datetime import datetime
import os
from pathlib import Path
from queue import Empty, SimpleQueue
import subprocess
from threading import Thread
from time import perf_counter
import tkinter as tk
from tkinter import font, ttk

from maeve_chat_room import RoomIllustration
from maeve_experiments import Experiment, enabled, record_startup_when_idle
from maeve_hub_archives import ArchivesPage
from maeve_hub_code_review import CodeReviewPage
from maeve_hub_console import PAGE_QUIPS, PALETTE, PRIVATE_STRIP, configure_widgets, dark_window_frame, paint_hero_light
from maeve_hub_controller import ControllerInput
from maeve_hub_fullscreen import ConsoleHome, activate, controls, foreground, spatial_focus
from maeve_hub_games import GamesPage
from maeve_hub_news import NewsPage
from maeve_hub_offline import OfflinePage
from maeve_hub_performance import HomeMeters, Monitor, PerformancePage
from maeve_hub_portraits import fit_portrait as fit_full_portrait, resize_portrait
from maeve_hub_random_photo import FEATURE_PORTRAITS, RandomPhoto
from maeve_hub_settings import SettingsPage
from maeve_hub_sounds import HubSounds
from maeve_hub_startup import set_startup_enabled, startup_enabled
from maeve_hub_updates import UpdatesPage
from maeve_hub_companion import (
    ARCHIVES_POSES, ROOM_INTERACTIONS, RoomCompanion, code_review_pose, offline_room_pose,
    room_profile_preferences, settings_save_pose, updates_check_pose,
)
from maeve_mini_intro import LAUNCHED_FROM_HUB, MiniStartupIntro


ROOT = Path(__file__).resolve().parent
MAEVE_LAUNCHER = ROOT / "Start-Maeve.cmd"
ICON = ROOT / "assets/maeve-hub-sweater.ico"
HOME_PORTRAITS = {
    "professional": ROOT / "assets/workspace-art/professional-conversation.png",
    "personal": ROOT / "assets/hub-art/personal-home.png",
}
SCENE_ART = ROOT / "assets" / "living-room"
SCENE_NAMES = {
    "news": "Newsroom", "updates": "The workshop", "performance": "Monitoring station",
    "settings": "Control room", "code": "Code review desk", "offline": "Offline reading room",
    "games": "Game room",
}
SCENE_SIDE_WIDTH = 960
HOME_FEATURES = (
    ("news", "News"), ("updates", "Updates"), ("performance", "Performance"),
    ("settings", "Settings"), ("archives", "The Archives"), ("code", "Code Review"), ("offline", "Offline"),
    ("games", "Games"),
)
CONSOLE_FEATURES = (("games", "Games"), ("maeve", "Open Maeve"), *HOME_FEATURES[:-1],
                    ("random", "Random Maeve"))
BACKGROUND, SURFACE, BORDER, INK, MUTED, ACCENT, BUTTON_INK, PINK = (
    PALETTE[key] for key in ("background", "surface", "border", "ink", "muted", "accent", "button_ink", "pink")
)


class HubWindow:
    def __init__(self, root):
        self.root = root
        self.maeve = None
        self.intro = None
        self.mini_startup_pending = enabled(Experiment.MINI_MAEVE)
        self.profile = "professional"
        self.profile_key_down = False
        self.closing = False
        self.events = SimpleQueue()
        self.startup_registered = None
        self.photos = {}
        self.console_active = False
        self.focus_initial_game = False
        self.controller = ControllerInput()
        self.controller_foreground = False
        self.sounds = HubSounds()
        self.start_at_signin = tk.BooleanVar(master=root)
        self.startup_status = tk.StringVar(master=root)
        self.launch_status = tk.StringVar(master=root)
        self.today = tk.StringVar(master=root)
        self.quip = tk.StringVar(master=root)
        self.visits = dict.fromkeys(PAGE_QUIPS, 0)
        self.scenes_enabled = enabled(Experiment.HUB_SCENES)
        has_rooms = self.scenes_enabled or enabled(Experiment.ARCHIVES_LIBRARY)
        self.room_companion = RoomCompanion(root) if has_rooms and enabled(Experiment.MINI_MAEVE) else None
        self.scene_panels = {}
        self.scene_panel = None
        self.console_environment = None

        root.title("Maeve Hub")
        root.configure(bg=BACKGROUND)
        root.minsize(640, 480)
        width, height = 1050, 625
        left = max(0, (root.winfo_screenwidth() - width) // 2)
        top = max(0, (root.winfo_screenheight() - height) // 2)
        root.geometry(f"{width}x{height}+{left}+{top}")
        try:
            root.iconbitmap(default=str(ICON))
        except tk.TclError:
            pass
        root.bind("<Map>", self.apply_window_chrome, add=True)
        if self.mini_startup_pending:
            root.bind("<Map>", self.schedule_startup_intro, add=True)
        families = font.families(root)
        self.family = next((name for name in ("Inter", "Segoe UI Variable", "Segoe UI") if name in families),
                           "TkDefaultFont")
        self.display = self.family
        self.scene_title_font = "Cormorant Garamond" if "Cormorant Garamond" in families else "Georgia"
        self.mono = "Cascadia Mono" if "Cascadia Mono" in families else "Consolas"
        self.monitor = Monitor()
        configure_widgets(root)
        self.build()
        root.bind("<Escape>", self.escape_console, add=True)
        for direction in ("Up", "Down", "Left", "Right"):
            root.bind(f"<{direction}>", lambda event, key=direction.casefold(): self.console_key(event, key), add=True)
        for key in ("m", "M"):
            root.bind(f"<Control-Alt-Shift-{key}>", self.switch_profile, add=True)
            root.bind(f"<KeyRelease-{key}>", self.release_profile_shortcut, add=True)
        root.bind("<FocusOut>", self.reset_profile_shortcut_when_unfocused, add=True)
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.bind("<Destroy>", self.destroyed, add=True)
        root.after(60, self.poll)
        root.after(60, self.poll_controller)
        root.after(200, lambda: self.sounds.play("boot"))
        self.update_date()
        self.read_startup()
        self.news.start()
        root.after(2500, self.autostart_phone)

    def apply_window_chrome(self, event):
        if event.widget is self.root:
            dark_window_frame(self.root)

    def schedule_startup_intro(self, event):
        if event.widget is self.root and self.mini_startup_pending:
            self.root.after_idle(self.play_startup_intro)

    def play_startup_intro(self):
        if not self.mini_startup_pending:
            return
        self.mini_startup_pending = False
        if (self.closing or self.profile != "professional" or self.page != "home"
                or self.console_active or room_profile_preferences(self.profile)["reduced_motion"]):
            return
        try:
            self.intro = MiniStartupIntro(self.root, self.family, self.scene_title_font, self.finish_startup_intro)
        except (OSError, ValueError, KeyError, TypeError, ImportError):
            # Optional presentation should never leave the Hub unavailable.
            return

    def finish_startup_intro(self):
        self.intro = None
        if not self.closing and self.page == "home" and not self.console_active:
            self.open_button.focus_set()

    def build(self):
        main = tk.Frame(self.root, bg=BACKGROUND, padx=24, pady=12)
        self.main = main
        main.pack(fill="both", expand=True)
        self.scene_host = tk.Frame(main, bg=BACKGROUND) if self.scenes_enabled else None
        if self.scene_host is not None:
            self.scene_host.bind("<Configure>", self.layout_scene)
        feature_parent = self.scene_host if self.scene_host is not None else main
        header = tk.Frame(main, bg=BACKGROUND)
        header.pack(fill="x")
        mark = tk.Canvas(header, width=18, height=26, bg=BACKGROUND, highlightthickness=0, takefocus=False)
        mark.pack(side="left", padx=(0, 6))
        mark.create_polygon(1, 19, 9, 7, 17, 19, fill="", outline=PINK, width=1)
        mark.create_line(4, 17, 9, 22, 14, 17, fill=ACCENT, width=1)
        tk.Label(header, text="Maeve Hub", bg=BACKGROUND, fg=INK,
                 font=(self.family, 14, "bold")).pack(side="left")
        self.updates = UpdatesPage(feature_parent, palette=PALETTE, family=self.family, display=self.display)
        self.performance = PerformancePage(feature_parent, palette=PALETTE, family=self.family, display=self.display)
        self.settings = SettingsPage(feature_parent, palette=PALETTE, family=self.family, display=self.display,
                                     button=self.updates.button)
        self.news = NewsPage(feature_parent, palette=PALETTE, family=self.family, display=self.display,
                             button=self.updates.button, go_to_news=lambda: self.show_page("news"))
        self.code_review = CodeReviewPage(feature_parent, palette=PALETTE, family=self.family, display=self.display,
                                          button=self.updates.button)
        self.archives = ArchivesPage(main, palette=PALETTE, family=self.family, display=self.display,
                                     button=self.updates.button)
        self.offline = OfflinePage(feature_parent, palette=PALETTE, family=self.family, display=self.display,
                                   button=self.updates.button)
        self.games = GamesPage(feature_parent, palette=PALETTE, family=self.family, display=self.display,
                               button=self.updates.button)
        self.back_button = self.updates.button(header, "‹ Back to Home", lambda: self.show_page("home"))
        self.back_button.configure(pady=5)
        header.configure(height=self.back_button.winfo_reqheight())
        header.pack_propagate(False)
        date = tk.Label(header, textvariable=self.today, bg=BACKGROUND, fg=MUTED, font=(self.family, 10))
        date.pack(side="right", expand=True, anchor="e")
        self.sound_button = self.updates.button(header, self.sound_label(), self.toggle_sounds)
        self.sound_button.configure(pady=4)
        self.sound_button.pack(side="right", padx=(10, 0))
        if self.scenes_enabled:
            self.scene_portrait_button = self.updates.button(header, "View portrait", lambda: self.enlarge(self.page))
            self.scene_portrait_button.configure(pady=4)
            self.scene_portrait_button.pack(side="right", padx=(10, 0))
        self.exit_console_button = self.updates.button(header, "Exit Console Mode", self.exit_console)
        self.exit_console_button.configure(pady=4)
        strip = self.quip_strip = tk.Frame(main, bg=SURFACE, padx=8, highlightbackground=BORDER,
                                           highlightthickness=1)
        strip.pack(fill="x", pady=(7, 10))
        indicator = self.quip_indicator = tk.Canvas(strip, bg=SURFACE, height=17, width=16, highlightthickness=0,
                                                    takefocus=False)
        indicator.pack(side="left", padx=(0, 1))
        self.quip_halo = indicator.create_oval(3, 4, 13, 14, fill="#473151", width=0)
        self.quip_dot = indicator.create_oval(5, 6, 11, 12, fill=PINK, width=0)
        self.quip_name = tk.Label(strip, text="Maeve", bg=SURFACE, fg=PINK, font=(self.mono, 10, "bold"), pady=3)
        self.quip_name.pack(side="left", padx=(2, 8))
        self.quip_label = tk.Label(strip, textvariable=self.quip, bg=SURFACE, fg=INK,
                                   font=(self.family, 10), anchor="w", pady=3)
        self.quip_label.pack(side="left", fill="x", expand=True)
        self.home = tk.Frame(main, bg=BACKGROUND)
        self.random_photo = RandomPhoto(self.root, palette=PALETTE, family=self.family, button=self.updates.button)
        self.console_home = ConsoleHome(main, palette=PALETTE, family=self.family, features=CONSOLE_FEATURES,
                                        action=self.console_action, artwork=self.portrait_path, move=self.move_console,
                                        ready=self.focus_console_home)
        self.console_hints = tk.Label(main, bg=BACKGROUND, fg=MUTED, font=(self.family, 11), anchor="w", pady=7)
        self.features = {page: getattr(self, "code_review" if page == "code" else page) for page, _ in HOME_FEATURES}
        self.pages = {"home": self.home, **{page: feature.frame for page, feature in self.features.items()}}
        self.build_home(self.home)
        for page, feature in self.features.items():
            portrait = feature.portrait
            portrait.configure(cursor="hand2")
            portrait.bind("<Button-1>", lambda _event, page=page: self.enlarge(page), add=True)
        self.image.configure(cursor="hand2")
        self.image.bind("<Button-1>", lambda _event: self.enlarge("home"), add=True)
        self.show_page("home")

    def build_home(self, container):
        self.home_meters = HomeMeters(container, palette=PALETTE, family=self.family)
        self.home_meters.frame.pack(fill="x", pady=(0, 9))
        hero = self.hero = tk.Canvas(container, bg=SURFACE, highlightthickness=1, highlightbackground=BORDER,
                                     height=140, takefocus=False)
        self.hero_bar = hero.create_line(0, 0, 0, 0, width=2, fill=PINK)
        self.hero_title = hero.create_text(0, 0, text="Maeve", fill=INK, anchor="nw")
        self.hero_message = hero.create_text(0, 0, text="Conversation, coding, imagery, and Bible study.",
                                             fill=MUTED, anchor="nw", font=(self.family, 11))
        self.open_button = tk.Button(
            hero, text="Open Maeve", command=self.open_maeve, bg=ACCENT, fg=BUTTON_INK,
            activebackground="#e4c9ff", activeforeground=BUTTON_INK, disabledforeground="#57456a",
            font=(self.family, 11, "bold"), relief="flat", borderwidth=0,
            highlightbackground=SURFACE, highlightcolor=INK, highlightthickness=2,
            padx=19, pady=7, cursor="hand2", takefocus=True,
        )
        self.open_button.bind("<Return>", lambda _event: self.open_button.invoke())
        self.hero_action = hero.create_window(0, 0, window=self.open_button, anchor="nw")
        self.hero_status = hero.create_text(0, 0, text="", fill=MUTED, anchor="nw", font=(self.family, 9))
        self.launch_status.trace_add("write", lambda *_: hero.itemconfigure(self.hero_status,
                                                                            text=self.launch_status.get()))
        self.image = tk.Canvas(hero, bg=SURFACE, bd=0, highlightthickness=0, takefocus=False)
        self.portrait = self.image.create_image(0, 0, anchor="center")
        self.photo_frame = hero.create_window(0, 0, window=self.image, anchor="nw", state="hidden")
        self.photo_edge = hero.create_line(0, 0, 0, 0, fill="#644879", state="hidden")
        self.home_environment = None
        if self.scenes_enabled:
            self.home_environment = RoomIllustration.load(
                hero, self.scene_title_font, artwork=SCENE_ART / "hub-home.webp", title="",
            )
        hero.bind("<Configure>", lambda event: self.fit_portrait(event.width, event.height))

        startup = tk.Frame(container, bg=SURFACE, padx=12, pady=5, highlightthickness=1, highlightbackground=BORDER)
        startup.pack(fill="x", side="bottom", pady=(8, 0))
        self.console_button = self.updates.button(startup, "Console Mode", self.enter_console)
        self.console_button.configure(pady=3)
        self.console_button.pack(side="right")
        self.random_button = self.updates.button(startup, "Random Maeve", self.open_random_photo)
        self.random_button.configure(pady=3)
        self.random_button.pack(side="right", padx=(10, 6))
        # Maeve on your phone: starts her private phone server and opens its PC page (QR code, PIN, Tailscale).
        self.phone_button = self.updates.button(startup, "Phone", self.open_phone)
        self.phone_button.configure(pady=3)
        self.phone_button.pack(side="right", padx=(0, 6))
        self.news.home_briefing(container).pack(fill="x", side="bottom", pady=(8, 0))
        features = tk.Frame(container, bg=BACKGROUND)
        features.pack(fill="x", side="bottom", pady=(6, 0))
        hero.pack(fill="both", expand=True)
        self.feature_buttons = {}
        for column, (name, label) in enumerate(HOME_FEATURES):
            button = self.updates.button(features, label, lambda name=name: self.show_page(name))
            button.configure(padx=3, pady=6, activebackground=PALETTE["hover"], activeforeground=INK)
            button.bind("<Enter>", lambda _event, button=button: button.configure(bg=PALETTE["hover"]))
            button.bind("<Leave>", lambda _event, button=button: button.configure(bg=SURFACE))
            features.columnconfigure(column, weight=1)
            button.grid(row=0, column=column, sticky="ew", padx=(0, 5 if column < len(HOME_FEATURES) - 1 else 0))
            self.feature_buttons[name] = button

        feature_width = sum(button.winfo_reqwidth() for button in self.feature_buttons.values())
        feature_width += 5 * (len(self.feature_buttons) - 1)

        def fit_features(event):
            size = 9 if event.width < feature_width else 10
            for button in self.feature_buttons.values():
                button.configure(font=(self.family, size, "bold"))

        features.bind("<Configure>", fit_features)

        self.startup_switch = tk.Checkbutton(
            startup, text="Open Maeve Hub at Windows sign-in", variable=self.start_at_signin,
            command=self.toggle_startup, bg=SURFACE, fg=INK, activebackground=SURFACE,
            activeforeground=INK, selectcolor=BACKGROUND, disabledforeground=MUTED,
            font=(self.family, 10, "bold"), highlightbackground=SURFACE, highlightcolor=ACCENT,
            highlightthickness=1, state="disabled",
        )
        self.startup_switch.pack(side="left")
        startup_message = tk.Label(startup, textvariable=self.startup_status, bg=SURFACE, fg=MUTED,
                                   font=(self.family, 9), anchor="w", justify="left")
        startup_message.pack(side="left", fill="x", expand=True, padx=(10, 0))
        def fit_startup(event):
            if event.width < 780 and startup_message.winfo_manager():
                startup_message.pack_forget()
            elif event.width >= 780 and not startup_message.winfo_manager():
                startup_message.pack(side="left", fill="x", expand=True, padx=(10, 0))

        startup.bind("<Configure>", fit_startup)

    def sound_label(self):
        return "Sound on" if self.sounds.enabled else "Sound off"

    def toggle_sounds(self):
        enabled = not self.sounds.enabled
        if not self.sounds.set_enabled(enabled):
            self.quip.set("Sound changed for this session. The preference couldn’t be saved.")
        self.sound_button.configure(text=self.sound_label())
        if enabled:
            self.sounds.play("select")

    def portrait_path(self, profile, page):
        if page == "offline":
            page = f"offline_{self.offline.section}"
        if page in ("maeve", "random"):
            page = "home"
        return FEATURE_PORTRAITS[profile].get(page)

    def enlarge(self, page):
        if path := self.portrait_path(self.profile, page):
            self.sounds.play("select")
            self.random_photo.show(self.profile, path)

    def open_random_photo(self):
        self.sounds.play("select")
        self.random_photo.open(self.profile)

    def console_action(self, key):
        if key == "maeve":
            self.open_maeve()
        elif key == "random":
            self.open_random_photo()
        else:
            self.show_page(key)

    def enter_console(self):
        if self.console_active or self.page != "home" or self.root.grab_current():
            return
        self.console_active = True
        self.windowed_fullscreen = bool(self.root.attributes("-fullscreen"))
        self.root.attributes("-fullscreen", True)
        self.exit_console_button.pack(side="right", padx=(10, 0))
        self.console_hints.pack(side="bottom", fill="x")
        self.update_console_hints()
        self.home.pack_forget()
        self.console_home.frame.pack(fill="both", expand=True)
        if self.scenes_enabled and self.console_environment is None:
            self.console_environment = RoomIllustration.load(
                self.console_home.frame, self.scene_title_font, artwork=SCENE_ART / "hub-home.webp", title="",
            )
            if self.console_environment is not None:
                self.console_home.frame.bind("<Configure>", self.layout_console_scene, add=True)
        self.layout_console_scene()
        self.mount_home_companion()
        self.root.after(80, self.focus_console_home)
        self.sounds.play("menu")

    def layout_console_scene(self, _event=None):
        if self.console_environment is not None:
            frame = self.console_home.frame
            width, height = frame.winfo_width(), frame.winfo_height()
            self.console_environment.arrange(
                width, height, self.console_home.grid,
                side_at=1100, min_height=340 if width >= 1100 else 560, gap=14,
            )

    def focus_console_home(self):
        if self.console_active and self.page == "home" and not self.root.grab_current():
            focused = self.root.focus_get()
            if any(focused is tile for _, tile in self.console_home.cards.values()):
                return
            if foreground(self.root):
                self.console_home.first().focus_force()
            else:
                self.console_home.first().focus_set()

    def exit_console(self):
        if not self.console_active:
            return
        if self.page != "home":
            self.show_page("home")
            if self.page != "home":
                return
        self.console_active = False
        self.console_home.frame.pack_forget()
        self.console_hints.pack_forget()
        self.exit_console_button.pack_forget()
        self.root.attributes("-fullscreen", self.windowed_fullscreen)
        self.home.pack(fill="both", expand=True)
        self.mount_home_companion()
        self.console_button.focus_set()
        self.sounds.play("back")

    def escape_console(self, _event=None):
        if not self.console_active or self.root.grab_current():
            return None
        self.console_input("back")
        return "break"

    def update_console_hints(self):
        action = "Next option" if isinstance(self.root.focus_get(), ttk.Combobox) else "Select"
        text = f"D-pad / stick  Move     ·     A  {action}     ·     B  Back" if self.controller.connected else (
            "Arrow keys  Move     ·     Enter  Select     ·     Esc  Back")
        if self.console_hints.cget("text") != text:
            self.console_hints.configure(text=text)

    def poll_controller(self):
        if self.closing:
            return
        grab = self.root.grab_current()
        gallery = self.random_photo.window
        scope = gallery if self.console_active and gallery is not None and grab is gallery else self.root
        active = foreground(scope) and (grab is None or scope is gallery)
        if active != self.controller_foreground:
            self.controller.reset()
            self.controller_foreground = active
        if active:
            for event in self.controller.poll():
                self.console_input(event)
            if self.console_active:
                self.update_console_hints()
        self.root.after(45 if active else 180, self.poll_controller)

    def move_console(self, direction):
        current = self.root.focus_get()
        gallery = self.random_photo.window
        if gallery is not None:
            surface = gallery
        else:
            surface = self.console_home.frame if self.page == "home" else self.pages[self.page]
        candidates = list(controls(surface))
        if self.page == "games" and current in self.games.tile_buttons.values():
            # Existing tile bindings handle moving across rows, even outside the viewport.
            key = next(key for key, tile in self.games.tile_buttons.items() if tile is current)
            keys = tuple(self.games.tile_buttons)
            index = keys.index(key)
            columns = self.games.game_shelf.geometry[0]
            step = {"left": -1, "right": 1, "up": -columns, "down": columns}[direction]
            if 0 <= index + step < len(keys):
                self.games.tile_buttons[keys[index + step]].focus_set()
                self.sounds.play("move")
                return "break"
            candidates = [item for item in candidates if item not in self.games.tile_buttons.values()]
            candidates.insert(0, current)
        if spatial_focus(current, candidates, direction):
            self.sounds.play("move")
        return "break"

    def console_key(self, event, direction):
        if not self.console_active or self.root.grab_current():
            return None
        if not isinstance(event.widget, (tk.Entry, tk.Text, tk.Listbox, ttk.Combobox, ttk.Treeview)):
            return self.move_console(direction)
        return None

    def console_input(self, event):
        if event == "guide":
            if self.page == "home" and not self.console_active:
                self.enter_console()
            return
        if not self.console_active:
            return
        if event == "back":
            if self.random_photo.window is not None:
                self.random_photo.close()
                self.sounds.play("back")
            elif self.page == "games" and (game := self.games.selected_game()) is not None:
                key = (game.platform, game.id)
                self.games.choose(None)
                if tile := self.games.tile_buttons.get(key):
                    tile.focus_set()
                self.sounds.play("back")
            elif self.page != "home":
                self.show_page("home")
            else:
                self.exit_console()
        elif event == "accept":
            focused = self.root.focus_get()
            game_tile = self.page == "games" and focused in self.games.tile_buttons.values()
            if activate(focused):
                if game_tile:
                    self.games.focus_play()
                self.sounds.play("select")
        elif event in ("up", "down", "left", "right"):
            focused = self.root.focus_get()
            if event in ("up", "down") and isinstance(focused, (ttk.Treeview, tk.Listbox)):
                focused.event_generate(f"<{event.title()}>")
                self.sounds.play("move")
            else:
                self.move_console(event)

    def switch_profile(self, event=None):
        if self.closing or self.settings.preview or self.root.grab_current():
            return "break"
        if event is not None:
            if self.profile_key_down:
                return "break"
            self.profile_key_down = True
        self.set_profile("professional" if self.profile == "personal" else "personal")
        return "break"

    def release_profile_shortcut(self, _event=None):
        self.profile_key_down = False

    def reset_profile_shortcut_when_unfocused(self, _event):
        if self.profile_key_down:
            self.root.after_idle(self.clear_profile_shortcut_if_unfocused)

    def clear_profile_shortcut_if_unfocused(self):
        focused = self.root.focus_get()
        if focused is None or focused.winfo_toplevel() != self.root:
            self.release_profile_shortcut()

    def set_profile(self, profile):
        self.random_photo.close()
        self.news.set_profile(profile)
        self.updates.set_profile(profile)
        self.performance.set_profile(profile)
        self.settings.set_profile(profile)
        self.archives.set_profile(profile)
        self.code_review.set_profile(profile)
        self.offline.set_profile(profile)
        self.games.set_profile(profile)
        self.console_home.set_profile(profile)
        self.profile = profile
        if self.room_companion is not None:
            self.room_companion.set_profile(profile)
        private = profile == "personal"
        surface, border, halo, accent = PRIVATE_STRIP if private else (SURFACE, BORDER, "#473151", PINK)
        self.quip_strip.configure(bg=surface, highlightbackground=border)
        self.quip_indicator.configure(bg=surface)
        self.quip_indicator.itemconfigure(self.quip_halo, fill=halo)
        self.quip_indicator.itemconfigure(self.quip_dot, fill=accent)
        self.quip_name.configure(bg=surface, fg=accent)
        self.quip_label.configure(bg=surface)
        self.quip.set("You made it. I saved you a seat." if private else PAGE_QUIPS[self.page][0])
        self.fit_portrait(self.hero.winfo_width(), self.hero.winfo_height())

    def show_page(self, page):
        if self.settings.preview:
            return
        previous = getattr(self, "page", None)
        if previous == "code" and page != "code":
            if self.code_review.busy in ("unlock", "apply") or self.code_review.prompt_open:
                return
            self.code_review.lock()
        self.page = page
        if page != previous:
            quips = PAGE_QUIPS[page]
            self.quip.set(quips[self.visits[page] % len(quips)])
            self.visits[page] += 1
        self.monitor.set_processes(page == "performance")
        if page != previous:
            self.focus_initial_game = self.console_active and page == "games"
            if previous is not None:
                if previous == "settings":
                    self.settings.leave()
                if previous == "offline":
                    self.offline.leave()
                if self.room_companion is not None and previous in ROOM_INTERACTIONS:
                    self.room_companion.detach()
                surface = self.console_home.frame if self.console_active and previous == "home" else self.pages[previous]
                surface.pack_forget()
                if self.scene_panel is not None:
                    self.scene_panel.pack_forget()
                    self.scene_panel = None
                if self.scene_host is not None and previous in SCENE_NAMES:
                    self.scene_host.pack_forget()
                self.sounds.play("back" if page == "home" else "menu")
            self.mount_page(page)
            if page == "home":
                self.back_button.pack_forget()
                if self.console_active:
                    self.console_home.cards.get(previous, (None, self.console_home.first()))[1].focus_set()
                else:
                    self.feature_buttons.get(previous, self.open_button).focus_set()
                    self.hero.after_idle(lambda: self.fit_portrait(self.hero.winfo_width(), self.hero.winfo_height()))
            else:
                self.back_button.pack(side="left", padx=(14, 0))
                self.back_button.focus_set()
        if page == "updates":
            self.updates.open()
        elif page == "settings":
            self.settings.open()
        elif page == "archives":
            self.archives.open()
        elif page == "offline":
            self.offline.open()
        elif page == "games":
            self.games.open()
            if self.focus_initial_game:
                self.root.after_idle(self.focus_game_shelf)
        elif page in ("home", "news"):
            self.news.open()

    def mount_page(self, page):
        surface = self.console_home.frame if self.console_active and page == "home" else self.pages[page]
        if self.scene_host is not None and page in SCENE_NAMES:
            if page not in self.scene_panels:
                self.scene_panels[page] = RoomIllustration.load(
                    self.scene_host, self.scene_title_font, artwork=SCENE_ART / f"hub-{page}.webp",
                    title=SCENE_NAMES[page],
                    themed_artwork=ROOM_INTERACTIONS["performance"].artwork if page == "performance" else None,
                )
            self.scene_panel = self.scene_panels[page]
            if page in ("updates", "performance", "settings", "code", "offline") and self.scene_panel is not None:
                self.scene_panel.title_at_top = self.scene_panel.artwork == ROOM_INTERACTIONS[page].artwork
                if page == "code" and self.scene_panel.title_at_top:
                    self.scene_panel.itemconfigure(self.scene_panel.title, text="Code Review")
                elif page == "offline" and self.scene_panel.title_at_top:
                    self.scene_panel.itemconfigure(self.scene_panel.title, text="Offline study")
            if page in self.features:
                self.features[page].illustrated = self.scene_panel is not None
            self.scene_host.pack(fill="both", expand=True)
            surface.pack(fill="both", expand=True)
            self.layout_scene()
            if self.room_companion is not None and page in ROOM_INTERACTIONS:
                self.room_companion.attach(page, self.scene_panel, self.profile)
            return
        surface.pack(fill="both", expand=True)
        if page == "archives" and self.room_companion is not None:
            self.room_companion.attach(page, self.archives.illustration, self.profile)
            self.room_companion.set_activity(ARCHIVES_POSES.get(self.archives.activity))
        if page == "home":
            if self.console_active:
                self.layout_console_scene()
            self.mount_home_companion()

    def mount_home_companion(self):
        if self.room_companion is not None:
            canvas = self.console_environment if self.console_active else self.home_environment
            self.room_companion.attach("home", canvas, self.profile)

    def layout_scene(self, _event=None):
        if self.scene_panel is None:
            return
        width, height = self.scene_host.winfo_width(), self.scene_host.winfo_height()
        self.scene_panel.arrange(
            width, height, self.pages[self.page], side_at=SCENE_SIDE_WIDTH,
            min_height=270 if width >= SCENE_SIDE_WIDTH else 415, gap=14,
        )

    def close(self):
        if self.settings.preview:
            self.settings.finish_preview(False)
            return
        if self.settings.busy:
            self.show_page("settings")
            return
        if self.updates.installing:
            self.show_page("updates")
            self.updates.install_status.set("An update is running. Leave the Hub open to see its result.")
            return
        if self.code_review.busy or self.code_review.prompt_open:
            self.show_page("code")
            return
        if self.random_photo.busy:
            self.quip.set("Maeve is rendering a photo. Leave the Hub open until it finishes.")
            self.sounds.play("error")
            return
        if self.intro is not None:
            self.closing = True
            self.intro.dismiss()
        self.root.destroy()

    def destroyed(self, event):
        if event.widget is self.root:
            self.closing = True
            if self.room_companion is not None:
                self.room_companion.detach()
            self.controller.close()
            self.monitor.close()
            self.archives.cancel.set()
            if self.archives.chat.pending is not None:
                self.archives.chat.pending.set()

    def fit_portrait(self, width, height):
        if width <= 1 or height <= 1:
            return
        private = self.profile == "personal"
        surface, border, _, accent = PRIVATE_STRIP if private else (SURFACE, BORDER, None, PINK)
        self.hero.configure(bg=surface, highlightbackground=border)
        self.hero.itemconfigure(self.hero_bar, fill=accent)
        self.open_button.configure(highlightbackground=surface)
        paint_hero_light(self.hero, width, height, private=private)
        compact = height < 148
        pad = 15 if compact else 28
        y = max(7, (height - (78 if compact else 145)) // 2)
        self.hero.coords(self.hero_bar, pad, y, pad + 31, y)
        self.hero.coords(self.hero_title, pad, y + 4)
        self.hero.itemconfigure(self.hero_title, font=(self.display, 22 if compact else 39, "bold"))
        self.open_button.configure(pady=3 if compact else 7)
        action_y = y + (41 if compact else 100)
        self.hero.coords(self.hero_action, pad, action_y)
        self.hero.coords(self.hero_message, pad + 2, y + 66)
        self.hero.itemconfigure(self.hero_message, width=max(210, width // 2 - pad),
                                state="hidden" if compact else "normal")
        if compact:
            status_x = pad + self.open_button.winfo_reqwidth() + 10
            self.hero.coords(self.hero_status, status_x, action_y + 2)
            self.hero.itemconfigure(self.hero_status, width=max(125, width // 2 - status_x))
        else:
            self.hero.coords(self.hero_status, pad, action_y + 47)
            self.hero.itemconfigure(self.hero_status, width=max(160, width // 2 - pad))
        inset = 7 if compact else 12
        photo_height = max(1, height - inset * 2)
        photo_width = min(width // 2, max(round(height * 1.75), 168))
        if self.home_environment is not None:
            self.home_environment.place(x=width - photo_width - inset, y=inset, width=photo_width,
                                        height=photo_height)
            return
        profile = self.profile
        raw = self.home_photo(profile)
        if raw is None and private:
            profile = "professional"
            raw = self.home_photo(profile)
        if raw is None or width <= 380:
            self.hero.itemconfigure(self.photo_frame, state="hidden")
            self.hero.itemconfigure(self.photo_edge, state="hidden")
            self.image.itemconfigure(self.portrait, image="")
            return

        if profile == "personal":
            photo = fit_full_portrait(self.root, self.photos, (profile,), raw, width // 2, photo_height)
            photo_width, photo_height = photo.width(), photo.height()
            photo_y = photo_height // 2
        else:
            divisor = max(1, min(raw.width() // photo_width, raw.height() // photo_height))
            resized_width = (raw.width() + divisor - 1) // divisor
            resized_height = (raw.height() + divisor - 1) // divisor
            photo = resize_portrait(self.root, self.photos, (profile,), raw, resized_width, resized_height)
            photo_y = round(photo_height * .36 + photo.height() * .23)
        x = width - photo_width - inset
        y = (height - photo_height) // 2
        self.image.itemconfigure(self.portrait, image=photo)
        self.image.coords(self.portrait, photo_width // 2, photo_y)
        self.hero.coords(self.photo_frame, x, y)
        self.hero.itemconfigure(self.photo_frame, width=photo_width, height=photo_height, state="normal")
        self.hero.coords(self.photo_edge, x - 1, y, x - 1, y + photo_height)
        self.hero.itemconfigure(self.photo_edge, fill=border if private else "#644879", state="normal")

    def home_photo(self, profile):
        key = (profile, 1)
        if key not in self.photos:
            try:
                self.photos[key] = tk.PhotoImage(master=self.root, file=HOME_PORTRAITS[profile])
            except tk.TclError:
                self.photos[key] = None
        return self.photos[key]

    def update_date(self):
        today = datetime.now()
        self.today.set(today.strftime("%A, %B ") + str(today.day))
        self.root.after(60_000, self.update_date)

    def open_maeve(self):
        if self.maeve is not None and self.maeve.poll() is None:
            return
        if not MAEVE_LAUNCHER.is_file():
            self.launch_status.set("Start-Maeve.cmd is missing from this installation.")
            return
        command = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/cmd.exe"
        try:
            self.maeve = subprocess.Popen([str(command), "/d", "/c", MAEVE_LAUNCHER.name], cwd=ROOT,
                                          env=os.environ | {LAUNCHED_FROM_HUB: "1"},
                                          creationflags=subprocess.CREATE_NO_WINDOW)
        except OSError:
            self.launch_status.set("Could not open Maeve. Try the existing Maeve shortcut.")
            return
        self.launch_status.set("Opened Maeve in a separate window.")
        self.open_button.configure(state="disabled", text="Maeve is open")

    def launch_phone(self, open_page):
        """Start maeve_phone.py (one copy only; it checks) with this Hub's windowless Python."""
        import sys

        arguments = [sys.executable, "-X", "utf8", "-B", str(ROOT / "maeve_phone.py")] + (["--open"] if open_page else [])
        try:
            subprocess.Popen(arguments, cwd=ROOT, creationflags=subprocess.CREATE_NO_WINDOW)
        except OSError:
            self.launch_status.set("Couldn't start phone access. Try Start-MaevePhone.cmd.")
            return
        if open_page:
            self.launch_status.set("Opening Maeve's phone page in your browser…")

    def open_phone(self):
        self.launch_phone(open_page=True)

    def autostart_phone(self):
        try:
            import maeve_phone

            wanted = maeve_phone.Settings().get("autostart")
        except Exception:  # noqa: BLE001 - phone access is optional; the Hub carries on without it
            return
        if wanted:
            self.launch_phone(open_page=False)

    def read_startup(self, desired=None):
        message = "Checking Windows startup…" if desired is None else "Updating Windows startup…"
        self.startup_status.set(message)
        self.startup_switch.configure(state="disabled")

        def work():
            try:
                if desired is not None:
                    set_startup_enabled(desired)
                self.events.put((startup_enabled(), None))
            except (OSError, RuntimeError) as error:
                self.events.put((None, str(error)))

        Thread(target=work, name="Maeve Hub startup", daemon=True).start()

    def toggle_startup(self):
        self.read_startup(self.start_at_signin.get())

    def poll(self):
        self.updates.poll()
        self.settings.poll()
        self.news.poll()
        self.code_review.poll()
        self.archives.poll()
        self.offline.poll()
        if self.room_companion is not None:
            if self.page == "archives":
                self.room_companion.set_activity(ARCHIVES_POSES.get(self.archives.activity))
            elif self.page == "updates":
                self.room_companion.set_activity(updates_check_pose(
                    self.updates.check_started_at, self.updates.check_finished_at,
                    speed=self.room_companion.settings["speed"],
                ))
            elif self.page == "settings":
                self.room_companion.set_activity(settings_save_pose(
                    self.settings.save_activity, speed=self.room_companion.settings["speed"],
                ))
            elif self.page == "code":
                self.room_companion.set_activity(code_review_pose(
                    self.code_review.draft_activity, speed=self.room_companion.settings["speed"],
                ))
            elif self.page == "offline":
                self.room_companion.set_activity(offline_room_pose(
                    self.offline.section, self.offline.readiness_activity, self.offline.page_turned_at,
                    speed=self.room_companion.settings["speed"],
                ), idle="archives_browse" if self.offline.section == "bible" else None)
            self.room_companion.poll()
        self.games.poll()
        if self.focus_initial_game:
            self.focus_game_shelf()
        if self.page in ("home", "news"):
            self.news.open()
        try:
            sample = self.monitor.pending.get_nowait()
        except Empty:
            pass
        else:
            self.home_meters.render(sample)
            if self.page == "performance":
                self.performance.render(sample)
        try:
            enabled, error = self.events.get_nowait()
        except Empty:
            pass
        else:
            if enabled is not None:
                self.startup_registered = enabled
            self.start_at_signin.set(bool(self.startup_registered))
            self.startup_switch.configure(state="normal")
            self.startup_status.set(
                error or ("Opens at Windows sign-in." if enabled else "Opens when you launch it.")
            )
        if self.maeve is not None and (code := self.maeve.poll()) is not None:
            self.maeve = None
            self.open_button.configure(text="Open Maeve", state="normal")
            self.launch_status.set("" if code == 0 else f"Maeve closed with exit code {code}.")
        self.root.after(100, self.poll)

    def focus_game_shelf(self):
        if self.console_active and self.page == "games" and self.games.tile_buttons:
            first = next(iter(self.games.tile_buttons.values()))
            if first.winfo_ismapped():
                self.focus_initial_game = False
                if self.root.focus_get() in (None, self.root, self.back_button):
                    first.focus_set()


def main():
    started_at = perf_counter()
    try:
        import maeve_activity
        import maeve_tray

        maeve_activity.register_app("hub")
        maeve_tray.ensure_running()  # Maeve's icon in the notification area
    except Exception:  # noqa: BLE001 - the Hub runs fine without it
        pass
    root = tk.Tk()
    HubWindow(root)
    record_startup_when_idle(root, ROOT, "hub", started_at)
    root.mainloop()


if __name__ == "__main__":
    main()
