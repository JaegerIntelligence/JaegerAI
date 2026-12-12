"""Manage and search the owner's offline libraries from Maeve Hub."""
import jaeger_brand as _jaeger_brand; _jaeger_brand.install()  # JaegerAI: her name and colors

import os
from pathlib import Path
from queue import Empty, SimpleQueue
import subprocess
from threading import Event, Thread
import tkinter as tk
from tkinter import filedialog, font, ttk

from maeve_archives import ArchiveIndex, ArchiveScanCancelled
from maeve_chat_room import RoomIllustration
from maeve_experiments import Experiment, enabled
from maeve_hub_archives_chat import ArchivesActivity
from maeve_hub_archives_conversation import ArchivesConversation
from maeve_hub_portraits import fit_portrait as resize_portrait, portrait_budget


ARCHIVES_ART = Path(__file__).resolve().parent / "assets/hub-art"
LIBRARY_ART = ARCHIVES_ART.parent / "living-room" / "archives-library.webp"
ARCHIVES_PORTRAITS = {
    profile: ARCHIVES_ART / f"{profile}-archives.png" for profile in ("professional", "personal")
}


class ArchivesPage:
    def __init__(self, parent, *, palette, family, display, button):
        self.colors = palette
        self.family = family
        self.display = display
        self.button = button
        self.frame = tk.Frame(parent, bg=palette["background"])
        self.workspace = tk.Frame(self.frame, bg=palette["background"])
        self.illustration = None
        if enabled(Experiment.ARCHIVES_LIBRARY) or enabled(Experiment.HUB_SCENES):
            face = "Cormorant Garamond" if "Cormorant Garamond" in font.families(self.frame) else "Georgia"
            self.illustration = RoomIllustration.load(
                self.workspace, face, artwork=LIBRARY_ART, title="The Library",
            )
            if self.illustration is not None:
                self.illustration.title_at_top = self.illustration.artwork != LIBRARY_ART
                self.display = face
                self.workspace.bind("<Configure>", self.layout_illustration, add=True)
        self.index = ArchiveIndex()
        self.events = SimpleQueue()
        self.cancel = Event()
        self.busy = False
        self.searching = False
        self.roots = ()
        self.hits = {}
        self.profile = "professional"
        self.view = "chat"
        self.portraits = {}
        self.query = tk.StringVar(master=self.frame)
        self.detail = tk.StringVar(master=self.frame)
        self.status = tk.StringVar(master=self.frame)
        self.build()

    def label(self, parent, text="", *, variable=None, muted=False, **options):
        c = self.colors
        return tk.Label(parent, text=text, textvariable=variable, bg=c["background"],
                        fg=c["muted" if muted else "ink"], font=(self.family, 10),
                        anchor="w", justify="left", **options)

    def build(self):
        c = self.colors
        self.frame.columnconfigure(0, weight=1)
        self.frame.rowconfigure(2, weight=1)
        self.workspace.grid(row=2, column=0, columnspan=2, sticky="nsew")
        masthead = tk.Frame(self.frame, bg=c["background"])
        masthead.grid(row=0, column=0, sticky="nsew")
        header = tk.Frame(masthead, bg=c["background"])
        header.pack(fill="x", pady=(0, 4))
        tk.Label(header, text="The Archives", bg=c["background"], fg=c["ink"],
                 font=(self.display, 26)).pack(side="left")
        views = tk.Frame(masthead, bg=c["background"])
        views.pack(fill="x", pady=(0, 9))
        self.chat_button = self.button(views, "Chat", lambda: self.show_view("chat"))
        self.chat_button.pack(side="left", padx=(0, 7))
        self.folders_button = self.button(views, "Library folders", lambda: self.show_view("folders"))
        self.folders_button.pack(side="left")
        self.scope = tk.StringVar(master=self.frame)
        self.label(views, variable=self.scope, muted=True).pack(side="right", padx=(8, 0))
        self.portrait = tk.Label(self.frame, bg=c["surface"], borderwidth=0, padx=0, pady=0,
                                 highlightthickness=1, highlightbackground=c["border"])
        self.search_row = search = tk.Frame(self.frame, bg=c["background"])
        search.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(0, 9))
        self.add_button = self.button(search, "Add folder", self.add_folder, primary=True)
        self.add_button.pack(side="right")
        self.refresh_button = self.button(search, "Refresh index", self.refresh)
        self.refresh_button.pack(side="right", padx=(0, 7))
        self.entry = tk.Entry(search, textvariable=self.query, bg=c["surface"], fg=c["ink"],
                              insertbackground=c["ink"], selectbackground=c["border"],
                              relief="flat", highlightthickness=1, highlightbackground=c["border"],
                              highlightcolor=c["accent"], font=(self.family, 11))
        self.entry.pack(side="left", fill="both", expand=True, padx=(0, 7), ipady=4)
        self.entry.bind("<Return>", lambda _event: self.search())
        self.search_button = self.button(search, "Search", self.search, primary=True)
        self.search_button.pack(side="right", padx=(0, 7))

        self.folder_footer = footer = tk.Frame(self.frame, bg=c["background"])
        footer.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(7, 0))
        self.cancel_button = self.button(footer, "Cancel scan", self.cancel_refresh)
        self.status_label = self.label(footer, variable=self.status, muted=True, wraplength=520)
        self.status_label.pack(side="left", fill="x", expand=True)

        self.body = body = tk.Frame(self.workspace, bg=c["background"])
        body.columnconfigure(0, weight=1, minsize=165)
        body.columnconfigure(1, weight=3, minsize=365)
        body.rowconfigure(0, weight=1)
        folders = tk.Frame(body, bg=c["background"])
        folders.grid(row=0, column=0, sticky="nsew", padx=(0, 12))
        self.label(folders, "Library folders").pack(fill="x", pady=(0, 5))
        self.remove_button = self.button(folders, "Remove folder", self.remove_folder)
        self.remove_button.pack(side="bottom", anchor="w", pady=(6, 0))
        root_box = tk.Frame(folders, bg=c["surface"], highlightthickness=1, highlightbackground=c["border"])
        root_box.pack(fill="both", expand=True)
        self.folder_list = tk.Listbox(root_box, bg=c["surface"], fg=c["ink"], selectbackground=c["accent"],
                                      selectforeground=c["button_ink"], exportselection=False, width=12, height=3,
                                      font=(self.family, 10), relief="flat", highlightthickness=0, activestyle="none")
        horizontal = ttk.Scrollbar(root_box, orient="horizontal", command=self.folder_list.xview)
        vertical = ttk.Scrollbar(root_box, orient="vertical", command=self.folder_list.yview)
        self.folder_list.configure(xscrollcommand=horizontal.set, yscrollcommand=vertical.set)
        horizontal.pack(side="bottom", fill="x")
        vertical.pack(side="right", fill="y")
        self.folder_list.pack(side="left", fill="both", expand=True)
        self.folder_list.bind("<<ListboxSelect>>", lambda _event: self.update_buttons())

        results = tk.Frame(body, bg=c["background"])
        results.grid(row=0, column=1, sticky="nsew")
        self.label(results, "Results").pack(fill="x", pady=(0, 5))
        self.detail_label = self.label(results, variable=self.detail, muted=True, wraplength=355)
        self.detail_font = font.Font(root=self.frame, font=self.detail_label.cget("font"))
        actions = tk.Frame(results, bg=c["background"])
        actions.pack(side="bottom", fill="x", pady=(5, 0))
        self.explorer_button = self.button(actions, "Show in Explorer", self.reveal_file)
        self.explorer_button.pack(side="right")
        self.detail_label.pack(side="bottom", fill="x", pady=(4, 0))
        result_box = tk.Frame(results, bg=c["surface"], highlightthickness=1, highlightbackground=c["border"])
        result_box.pack(fill="both", expand=True)
        style = ttk.Style(result_box)
        style.configure("Archives.Treeview", background=c["surface"], fieldbackground=c["surface"],
                        foreground=c["ink"], font=(self.family, 10), rowheight=25)
        style.map("Archives.Treeview", background=[("selected", c["accent"])],
                  foreground=[("selected", c["button_ink"])])
        style.configure("Archives.Treeview.Heading", background=c["background"], foreground=c["muted"],
                        font=(self.family, 9, "bold"))
        self.table = ttk.Treeview(result_box, columns=("name", "type", "access"), height=3,
                                  show="headings", style="Archives.Treeview", selectmode="browse")
        for column, title, width in (("name", "File", 150), ("type", "Type", 61), ("access", "Indexed", 112)):
            self.table.column(column, width=width, minwidth=48, stretch=column == "name")
            self.table.heading(column, text=title, anchor="w")
        bar = ttk.Scrollbar(result_box, orient="vertical", command=self.table.yview)
        self.table.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        self.table.pack(side="left", fill="both", expand=True)
        self.table.bind("<<TreeviewSelect>>", self.show_selection)
        self.table.bind("<Return>", lambda _event: self.reveal_file())
        self.table.bind("<Double-1>", lambda event: self.reveal_file() if self.table.identify_row(event.y) else None)
        results.bind("<Configure>", lambda _event: self.show_detail())

        def fit_message(event):
            self.status_label.configure(wraplength=max(300, event.width - 140))
            self.fit_portrait(event.width, event.height)
            self.show_detail()

        self.frame.bind("<Configure>", fit_message)
        self.chat = ArchivesConversation(
            self.workspace, self.index, palette=c, family=self.family, button=self.button,
            open_citation=self.open_citation if self.illustration is not None else None,
        )
        self.show_view("chat")
        self.update_buttons()

    def show_view(self, view):
        self.view = view
        chat = view == "chat"
        c = self.colors
        for action, active in ((self.chat_button, chat), (self.folders_button, not chat)):
            action.configure(bg=c["accent"] if active else c["surface"],
                             fg=c["button_ink"] if active else c["ink"])
        if chat:
            self.search_row.grid_remove()
            self.body.pack_forget()
            self.folder_footer.grid_remove()
            self.chat.frame.pack(fill="both", expand=True)
            if self.frame.winfo_ismapped():
                self.chat.open()
                self.chat.composer.focus_set()
        else:
            self.chat.frame.pack_forget()
            self.search_row.grid()
            self.body.pack(fill="both", expand=True)
            self.folder_footer.grid()
        self.fit_portrait(self.frame.winfo_width(), self.frame.winfo_height())

    @property
    def activity(self):
        if self.view == "chat":
            return self.chat.activity
        return ArchivesActivity.SEARCHING if self.searching else None

    def layout_illustration(self, _event=None):
        if self.illustration is None:
            return
        folders = self.view == "folders"
        self.illustration.arrange(
            self.workspace.winfo_width(), self.workspace.winfo_height(),
            self.body if folders else self.chat.frame,
            side_at=920 if folders else 740, min_height=335 if folders else 270,
        )

    def set_profile(self, profile):
        if profile not in ARCHIVES_PORTRAITS:
            raise ValueError(f"Unknown Archives profile: {profile}")
        if profile != self.profile:
            self.profile = profile
            self.chat.set_profile(profile)
            self.fit_portrait(self.frame.winfo_width(), self.frame.winfo_height())

    def fit_portrait(self, width, height):
        if self.illustration is not None:
            self.layout_illustration()
            return
        if width < 400:
            return
        profile = self.profile
        image = self.portraits.get((profile, 1))
        if image is None:
            try:
                image = tk.PhotoImage(master=self.frame, file=ARCHIVES_PORTRAITS[profile])
            except (OSError, tk.TclError):
                self.portrait.grid_remove()
                self.search_row.grid_configure(columnspan=2)
                self.workspace.grid_configure(columnspan=2)
                return
            self.portraits[(profile, 1)] = image
        wide = width >= 900
        target = portrait_budget(width, 560 if self.view == "folders" else 530, 110) if wide else 110
        photo = resize_portrait(self.frame, self.portraits, (profile,), image, target, height - 56 if wide else 82)
        self.portrait.configure(image=photo,
                                highlightbackground="#80536c" if profile == "personal" else self.colors["border"])
        self.portrait.grid(row=0, column=1, rowspan=3 if wide else 1, sticky="ne",
                           padx=(14, 0), pady=(0, 6))
        columns = 1 if wide else 2
        self.workspace.grid_configure(columnspan=columns)
        if self.view == "folders":
            self.search_row.grid_configure(columnspan=columns)

    def open(self):
        if self.view == "chat":
            self.chat.open()
        if not self.busy:
            self.run(self.index.roots, self.show_roots)

    def show_roots(self, roots):
        if roots != self.roots:
            self.roots = roots
            self.folder_list.delete(0, "end")
            for path in roots:
                self.folder_list.insert("end", f"{path.name} · {path.parent}" if path.name else str(path))
            self.render((), query="")
        count = len(roots)
        self.scope.set(f"{count} selected folder{'s' if count != 1 else ''}")
        if not roots:
            self.status.set("Add a folder to start your library.")
        elif not self.status.get():
            self.status.set("Search by filename or words inside a document.")
        self.update_buttons()

    def selected_hit(self):
        selection = self.table.selection()
        return self.hits.get(selection[0]) if selection else None

    def show_selection(self, _event=None):
        self.show_detail()
        self.update_buttons()

    def show_detail(self):
        hit = self.selected_hit()
        if hit is None:
            self.detail.set("")
            return
        width = max(48, self.detail_label.master.winfo_width() - 10)
        self.detail_label.configure(wraplength=width)
        root = next((folder for folder in self.roots if hit.path.is_relative_to(folder)), None)
        location = f"{root.name or root.anchor} / {hit.path.relative_to(root)}" if root else str(hit.path)
        snippet = " ".join(hit.snippet.split())[:150]
        if self.frame.winfo_height() < 440:
            # Leave room for results when a selected item has a long name or excerpt.
            location = self.compact_line(location, width)
            snippet = self.compact_line(snippet, width)
        text = f"{location}\n{snippet}".strip()
        if text != self.detail.get():
            self.detail.set(text)

    def compact_line(self, text, width):
        if self.detail_font.measure(text) <= width:
            return text
        low, high = 0, len(text)
        while low < high:
            mid = (low + high + 1) // 2
            if self.detail_font.measure(text[:mid] + "…") <= width:
                low = mid
            else:
                high = mid - 1
        return text[:low].rstrip() + "…"

    def update_buttons(self):
        for button, enabled in (
            (self.add_button, not self.busy),
            (self.refresh_button, self.roots and not self.busy),
            (self.remove_button, self.folder_list.curselection() and not self.busy),
            (self.search_button, self.roots and not self.busy),
            (self.explorer_button, self.selected_hit() and not self.busy),
        ):
            button.configure(state="normal" if enabled else "disabled")
        self.entry.configure(state="disabled" if self.busy else "normal")

    def run(self, operation, callback, *, status=None, indexing=False):
        if self.busy:
            return
        self.busy = True
        self.cancel.clear()
        if status:
            self.status.set(status)
        if indexing:
            self.cancel_button.configure(state="normal")
            self.cancel_button.pack(side="right", padx=(8, 0))
        self.update_buttons()

        def work():
            try:
                result = operation()
            except ArchiveScanCancelled:
                self.events.put(("cancelled", None))
            except Exception as error:
                self.events.put(("error", str(error) or "The Archives could not finish this action."))
            else:
                self.events.put(("result", (callback, result)))

        Thread(target=work, name="Maeve Archives", daemon=True).start()

    def poll(self):
        self.chat.poll()
        while True:
            try:
                kind, payload = self.events.get_nowait()
            except Empty:
                return
            if kind == "progress":
                if not self.cancel.is_set():
                    self.status.set(payload)
                continue
            self.busy = False
            self.searching = False
            self.cancel_button.pack_forget()
            if kind == "result":
                callback, result = payload
                callback(result)
            else:
                self.status.set("Scan canceled. The previous index is still available." if kind == "cancelled"
                                else payload)
            self.update_buttons()

    def add_folder(self):
        if self.busy:
            return
        path = filedialog.askdirectory(parent=self.frame.winfo_toplevel(), title="Add a folder to The Archives",
                                       mustexist=True)
        if path:
            def add():
                self.index.add_root(path)
                return self.index.roots()

            def added(roots):
                self.show_roots(roots)
                self.refresh()

            self.run(add, added, status="Adding library folder…")

    def remove_folder(self):
        selection = self.folder_list.curselection()
        if not selection or self.busy:
            return
        path = self.roots[selection[0]]

        def remove():
            self.index.remove_root(path)
            return self.index.roots()

        def removed(roots):
            self.show_roots(roots)
            self.status.set("Folder removed from The Archives. Its files are still on your PC.")

        self.run(remove, removed, status="Removing library folder…")

    def refresh(self):
        if not self.roots or self.busy:
            return

        def scan():
            return self.index.refresh(progress=lambda message: self.events.put(("progress", message)),
                                      cancel=self.cancel)

        def finished(report):
            self.render((), query="")
            message = f"Indexed {report.files:,} files, {report.readable:,} with searchable text."
            if report.skipped:
                message += f" Skipped {report.skipped:,} unavailable items."
            if report.limited:
                message += " Index limit reached. Try a smaller folder."
            self.status.set(message)

        self.run(scan, finished, status="Indexing library folders…", indexing=True)

    def cancel_refresh(self):
        self.cancel.set()
        self.cancel_button.configure(state="disabled")
        self.status.set("Canceling scan…")

    def search(self):
        query = self.query.get().strip()
        if self.busy or not self.roots:
            return
        if not query:
            self.status.set("Enter a filename or a few words to search.")
            return
        self.searching = True
        self.run(lambda: self.index.search(query, limit=60), lambda hits: self.render(hits, query=query),
                 status="Searching the local index…")

    def render(self, hits, *, query):
        self.table.delete(*self.table.get_children())
        self.hits.clear()
        for hit in hits:
            item = self.table.insert("", "end", values=(hit.name, hit.kind, "Searchable text" if hit.has_text
                                                        else "Filename only"))
            self.hits[item] = hit
        if query:
            self.status.set(f"{len(hits)} results shown." if hits else "No matches. Try fewer words or refresh the index.")
        self.show_selection()

    def open_citation(self, label):
        if self.busy:
            self.chat.status.set("The library is busy. Try the source again in a moment.")
            return

        chat = self.chat.profile, self.chat.thread_id
        message = "Finding the cited file…"

        def selected(hit):
            self.show_view("folders")
            self.query.set(hit.name)
            self.render((hit,), query=hit.name)
            item, = self.table.get_children()
            self.table.selection_set(item)
            self.table.focus(item)
            self.table.focus_set()
            self.show_selection()

        def resolve():
            try:
                return self.index.find_citation(label), None
            except (OSError, RuntimeError, ValueError) as error:
                return None, str(error)

        def finished(result):
            if self.chat.status.get() == message:
                self.chat.status.set("")
            if (not self.frame.winfo_ismapped() or self.view != "chat"
                    or chat != (self.chat.profile, self.chat.thread_id)):
                return
            hit, error = result
            if hit is None:
                self.chat.status.set(error)
            else:
                selected(hit)

        self.chat.status.set(message)
        self.run(resolve, finished)

    def reveal_file(self):
        hit = self.selected_hit()
        if hit is None or self.busy:
            return
        try:
            path = self.index.file_path(hit)
            explorer = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "explorer.exe"
            # Explorer expects quotes around the selected path, without quoting the /select switch.
            subprocess.Popen(f'"{explorer}" /select,"{path}"', executable=str(explorer))
        except (OSError, RuntimeError, ValueError) as error:
            self.status.set(f"Could not reveal this file. {error}")
