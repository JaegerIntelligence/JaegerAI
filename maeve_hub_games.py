"""Installed game library and explicit launch controls for Maeve Hub."""
import jaeger_brand as _jaeger_brand; _jaeger_brand.install()  # JaegerAI: her name and colors

import os
from pathlib import Path
from queue import Empty, SimpleQueue
from threading import Thread
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk

import maeve_hub_games_data as games
from maeve_hub_portraits import fit_portrait as resize_portrait, portrait_budget
from maeve_hub_games_shelf import GameShelf, game_key


GAMES_ART = Path(__file__).resolve().parent / "assets/hub-art"
GAMES_PORTRAITS = {profile: GAMES_ART / f"{profile}-games.png" for profile in ("professional", "personal")}
PLATFORMS = ("All platforms", "Steam", "Xbox", "Epic", "Manual")


class GamesPage:
    def __init__(self, parent, *, palette, family, display, button):
        c = palette
        self.colors = c
        self.profile = "professional"
        self.portraits = {}
        self.illustrated = False
        self.library = ()
        self.covers = {}
        self.selected = None
        self.loaded = False
        self.busy = False
        self.events = SimpleQueue()
        self.frame = tk.Frame(parent, bg=c["background"])
        self.frame.columnconfigure(0, weight=1)
        self.frame.rowconfigure(2, weight=1)
        self.search = tk.StringVar(master=self.frame)
        self.filter = tk.StringVar(master=self.frame, value=PLATFORMS[0])
        self.count = tk.StringVar(master=self.frame)
        self.status = tk.StringVar(master=self.frame)

        header = tk.Frame(self.frame, bg=c["background"])
        header.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 7))
        tk.Label(header, text="Installed Games", bg=c["background"], fg=c["ink"],
                 font=(display, 26)).pack(side="left")
        self.add_button = button(header, "Add game…", self.add_game)
        self.add_button.pack(side="right")
        self.refresh_button = button(header, "Scan again", self.refresh)
        self.refresh_button.pack(side="right", padx=(0, 7))

        filters = tk.Frame(self.frame, bg=c["background"])
        filters.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(0, 9))
        tk.Label(filters, text="Find a game", bg=c["background"], fg=c["muted"],
                 font=(family, 10)).pack(side="left", padx=(0, 8))
        self.search_entry = tk.Entry(filters, textvariable=self.search, width=8, bg=c["surface"], fg=c["ink"],
                                     insertbackground=c["ink"], selectbackground=c["border"], relief="flat",
                                     highlightthickness=1, highlightbackground=c["border"],
                                     highlightcolor=c["accent"], font=(family, 11))
        self.search_entry.pack(side="left", fill="x", expand=True, ipady=4)
        self.platform_picker = ttk.Combobox(filters, textvariable=self.filter, values=PLATFORMS,
                                             state="readonly", width=13, takefocus=True)
        self.platform_picker.pack(side="left", padx=(8, 0))
        tk.Label(filters, textvariable=self.count, bg=c["background"], fg=c["muted"],
                 font=(family, 9), anchor="e").pack(side="right", padx=(10, 0))

        self.game_shelf = GameShelf(self.frame, palette=c, family=family, select=self.choose, focus_actions=self.focus_play)
        self.shelf = self.game_shelf.canvas
        self.tile_buttons = self.game_shelf.buttons
        self.list_box = self.game_shelf.frame
        self.list_box.grid(row=2, column=0, columnspan=2, sticky="nsew")

        footer = tk.Frame(self.frame, bg=c["background"])
        footer.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(8, 0))
        self.launch_panel = tk.Frame(footer, bg=c["surface"], highlightthickness=1,
                                     highlightbackground=c["border"], padx=8, pady=5)
        self.game_title = tk.StringVar(master=self.frame)
        self.game_platform = tk.StringVar(master=self.frame)
        self.play_button = button(self.launch_panel, "Play", self.play, primary=True)
        self.play_button.pack(side="right")
        self.folder_button = button(self.launch_panel, "Open folder", self.open_folder)
        self.folder_button.pack(side="right", padx=(6, 6))
        self.remove_button = button(self.launch_panel, "Remove entry", self.remove_game)
        details = tk.Frame(self.launch_panel, bg=c["surface"], width=1)
        details.pack(side="left", fill="x", expand=True)
        name = tk.Label(details, textvariable=self.game_title, bg=c["surface"], fg=c["ink"],
                        font=(family, 11, "bold"), anchor="w", justify="left")
        name.pack(fill="x")
        details.bind("<Configure>", lambda event: name.configure(wraplength=max(100, event.width)))
        tk.Label(details, textvariable=self.game_platform, bg=c["surface"], fg=c["muted"],
                 font=(family, 9), anchor="w").pack(fill="x")
        notice = tk.Label(footer, textvariable=self.status, bg=c["background"], fg=c["muted"],
                          font=(family, 9), anchor="w", justify="left")
        notice.pack(side="bottom", fill="x", pady=(4, 0))
        notice.bind("<Configure>", lambda event: notice.configure(wraplength=max(100, event.width)))
        self.portrait = tk.Label(self.frame, bg=c["surface"], borderwidth=0, highlightthickness=1,
                                 highlightbackground=c["border"])
        self.frame.bind("<Configure>", lambda event: self.fit_portrait(event.width, event.height))
        self.list_box.bind("<Configure>", lambda _event: self.fit_portrait(self.frame.winfo_width(),
                                                                           self.frame.winfo_height()))
        self.search.trace_add("write", lambda *_: self.filter_library())
        self.filter.trace_add("write", lambda *_: self.filter_library())
        self.render()

    def open(self):
        if not self.loaded:
            self.refresh()
        self.frame.after_idle(lambda: self.fit_portrait(self.frame.winfo_width(), self.frame.winfo_height()))

    def set_profile(self, profile):
        if profile != self.profile:
            self.profile = profile
            self.fit_portrait(self.frame.winfo_width(), self.frame.winfo_height())

    def fit_portrait(self, width, height):
        if self.illustrated or width <= 1 or height <= 1:
            return
        key = (self.profile, 1)
        if key not in self.portraits:
            try:
                self.portraits[key] = tk.PhotoImage(master=self.frame, file=GAMES_PORTRAITS[self.profile])
            except tk.TclError:
                self.portraits[key] = None
        image = self.portraits[key]
        if image is None:
            self.portrait.grid_remove()
            self.list_box.grid_configure(columnspan=2)
            return
        target = portrait_budget(width, 530, min(width * 30 // 100, 172))
        photo = resize_portrait(self.frame, self.portraits, (self.profile,), image, target,
                                self.list_box.winfo_height() - 2)
        self.portrait.configure(image=photo, highlightbackground=(
            "#80536c" if self.profile == "personal" else self.colors["border"]))
        self.portrait.grid(row=2, column=1, sticky="ne", padx=(12, 0))
        self.list_box.grid_configure(columnspan=1)

    def selected_game(self):
        return self.selected

    def choose(self, key):
        self.selected = next((game for game in self.game_shelf.games if game_key(game) == key), None)
        if self.selected:
            self.status.set("")
        self.update_buttons()

    def filter_library(self):
        self.render()
        if self.loaded:
            self.status.set("Select a cover for launch options." if self.game_shelf.games else
                            "No games match this search." if self.library else
                            "No games detected. Use Add game to pick a local executable.")

    def render(self, select=None):
        if select is None and self.selected:
            select = game_key(self.selected)
        query = self.search.get().strip().casefold()
        platform = self.filter.get()
        items = tuple(game for game in self.library if (platform == PLATFORMS[0] or game.platform == platform)
                      and query in game.title.casefold())
        self.selected = next((game for game in items if game_key(game) == select), None)
        self.game_shelf.show(items, self.covers)
        count = len(items)
        self.count.set(f"{count} game{'s' if count != 1 else ''}")
        self.update_buttons()

    def update_buttons(self):
        game = self.selected_game()
        self.game_shelf.highlight(game_key(game) if game else None)
        if game:
            title = game.title if len(game.title) <= 70 else game.title[:69].rstrip() + "…"
            self.game_title.set(title)
            self.game_platform.set(game.platform)
            if not self.launch_panel.winfo_manager():
                self.launch_panel.pack(fill="x")
        else:
            self.game_title.set("")
            self.launch_panel.pack_forget()
        self.play_button.configure(state="normal" if game and not self.busy else "disabled")
        self.folder_button.configure(state="normal" if game and not self.busy else "disabled")
        if game and game.platform == "Manual":
            self.remove_button.pack(side="right", padx=(0, 6))
            self.remove_button.configure(state="disabled" if self.busy else "normal")
        else:
            self.remove_button.pack_forget()
        for action in (self.refresh_button, self.add_button):
            action.configure(state="disabled" if self.busy else "normal")

    def focus_play(self):
        if self.selected and not self.busy:
            self.play_button.focus_set()
            return True
        return False

    def run(self, operation, completed, pending):
        if self.busy:
            return
        self.busy = True
        self.status.set(pending)
        self.update_buttons()

        def work():
            try:
                result = operation()
            except (OSError, RuntimeError, ValueError) as error:
                self.events.put((None, str(error) or "The game library action failed."))
            else:
                self.events.put((completed, result))

        Thread(target=work, name="Hub games", daemon=True).start()

    def poll(self):
        try:
            completed, result = self.events.get_nowait()
        except Empty:
            return
        self.busy = False
        if completed is None:
            self.status.set(result)
        else:
            completed(result)
        self.update_buttons()

    def refresh(self):
        self.run(self.scan, self.show_library, "Looking for installed games…")

    @staticmethod
    def scan():
        library = games.list_games()
        covers = {game_key(game): games.cover_path(game) for game in library}
        return library, covers

    def show_library(self, result, *, select=None):
        self.loaded = True
        self.library, self.covers = result
        self.render(select=select)
        self.status.set("Select a cover for launch options." if self.library else
                        "No games detected. Use Add game to pick a local executable.")

    def add_game(self):
        if self.busy:
            return
        owner = self.frame.winfo_toplevel()
        path = filedialog.askopenfilename(title="Choose an installed game", filetypes=(("Windows application", "*.exe"),),
                                         parent=owner)
        if not path:
            return
        title = simpledialog.askstring("Add game", "Name in your game library", initialvalue=Path(path).stem, parent=owner)
        if title is None:
            return

        def add():
            game = games.add_manual(path, title)
            return game, self.scan()

        def added(result):
            game, library = result
            self.search.set("")
            self.filter.set(PLATFORMS[0])
            self.show_library(library, select=(game.platform, game.id))
            self.status.set(f"Added {game.title}.")

        self.run(add, added, "Adding game…")

    def remove_game(self):
        game = self.selected_game()
        if self.busy or game is None or game.platform != "Manual":
            return
        if not messagebox.askyesno("Remove manual entry", f"Remove {game.title} from this library?",
                                   parent=self.frame.winfo_toplevel()):
            return

        def remove():
            games.remove_manual(game)
            return self.scan()

        self.run(remove, self.show_library, "Removing library entry…")

    def play(self):
        if game := self.selected_game():
            self.run(lambda: games.launch(game), lambda _: self.status.set(f"Launch requested for {game.title}."),
                     f"Opening {game.title}…")

    def open_folder(self):
        if not (game := self.selected_game()):
            return

        def reveal():
            folder = games.installation_folder(game)
            if folder is None:
                raise RuntimeError("Couldn’t locate this game’s installation folder. Try Scan again.")
            os.startfile(str(folder))

        self.run(reveal, lambda _: self.status.set(f"Opened the folder for {game.title}."), "Opening game folder…")
