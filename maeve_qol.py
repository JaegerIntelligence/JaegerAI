"""Small conveniences for Maeve's chat window: drafts that survive restarts, searching old chats, and putting a
picture on the clipboard or showing it in File Explorer."""
import jaeger_brand as _jaeger_brand; _jaeger_brand.install()  # JaegerAI: her name and colors

from contextlib import closing
import ctypes
from ctypes import wintypes
import io
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import sys
from types import SimpleNamespace


class DraftStore:
    """Unsent text per chat, saved next to the profile's database (so the private profile's drafts stay with it).

    Keys are "<workspace>:<chat id>", or "<workspace>:new" for a chat that hasn't been sent yet.
    """

    def __init__(self, database):
        database = Path(database)
        self.path = database.with_name(database.stem + "-drafts.json")
        try:
            self.drafts = {key: value for key, value in json.loads(self.path.read_text(encoding="utf-8")).items()
                           if isinstance(key, str) and isinstance(value, str)}
        except (OSError, ValueError, AttributeError):
            self.drafts = {}

    @staticmethod
    def key(workspace, conversation_id):
        return f"{workspace}:{'new' if conversation_id is None else conversation_id}"

    def get(self, key):
        return self.drafts.get(key, "")

    def put(self, key, text):
        """Remember text for key (blank text forgets it). Returns True when the file changed."""
        if text.strip():
            if self.drafts.get(key) == text:
                return False
            self.drafts[key] = text
        elif self.drafts.pop(key, None) is None:
            return False
        self.save()
        return True

    def save(self):
        try:
            temporary = self.path.with_suffix(".tmp")
            temporary.write_text(json.dumps(self.drafts, ensure_ascii=False, indent=1), encoding="utf-8")
            os.replace(temporary, self.path)
        except OSError as error:
            print(f"Could not save the message draft: {error}", file=sys.stderr)


def _escape_like(term):
    return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def snippet(text, term, width=150):
    """A one-line piece of text around the first place term appears."""
    flat = " ".join(text.split())
    found = flat.casefold().find(term.casefold())
    if found < 0:
        return flat[:width] + ("…" if len(flat) > width else "")
    start = max(0, found - 45)
    if start:
        start = flat.rfind(" ", 0, start) + 1 or start
    piece = flat[start:start + width]
    return ("…" if start else "") + piece + ("…" if start + width < len(flat) else "")


SEARCH_ONLY = {"favorites": "turns.favorite = 1", "up": "turns.rating = 1", "down": "turns.rating = -1"}


def search_chats(database, term, *, limit=80, only=None):
    """Messages in this profile's chats that contain term (case-insensitive), newest first.

    only: "favorites", "up" or "down" keeps just those replies (then the term may be empty).
    Opens the database read-only on the calling thread, separate from the chat worker's connection.
    """
    term = term.strip()
    if len(term) < 2 and only not in SEARCH_ONLY:
        return []
    uri = Path(database).resolve().as_uri() + "?mode=ro"
    pattern = f"%{_escape_like(term)}%"
    with closing(sqlite3.connect(uri, uri=True, timeout=2)) as db:
        rows = db.execute(
            r"""SELECT turns.conversation_id,
                       COALESCE(NULLIF(conversations.custom_title, ''), conversations.summary, conversations.title),
                       conversations.last_active, conversations.hidden, turns.user, turns.assistant,
                       (SELECT COUNT(*) FROM turns AS earlier
                        WHERE earlier.conversation_id = turns.conversation_id AND earlier.id < turns.id
                          AND earlier.replaced = 0)
                FROM turns JOIN conversations ON conversations.id = turns.conversation_id
                WHERE turns.replaced = 0 AND (turns.user LIKE ? ESCAPE '\' OR turns.assistant LIKE ? ESCAPE '\')
                  AND {only}
                ORDER BY turns.id DESC LIMIT ?""".replace("{only}", SEARCH_ONLY.get(only, "1")),
            (pattern, pattern, limit)).fetchall()
    results = []
    folded = term.casefold()
    for conversation_id, title, last_active, hidden, user, assistant, index in rows:
        mine = bool(folded) and folded in (user or "").casefold() and only not in SEARCH_ONLY
        text = user if mine else assistant
        if not mine and text.startswith("Image saved to ") and only not in SEARCH_ONLY:
            continue
        results.append(SimpleNamespace(conversation_id=conversation_id, title=title or "Untitled chat",
                                       last_active=last_active, hidden=bool(hidden), index=index,
                                       who="You" if mine else "Maeve", snippet=snippet(text, term)))
    return results


def show_in_folder(path):
    """Open File Explorer with the file selected."""
    subprocess.Popen(["explorer", "/select,", str(Path(path).resolve())])


CF_DIB = 8
GMEM_MOVEABLE = 0x0002


def copy_picture(path):
    """Put the picture on the Windows clipboard, ready to paste into Paint, Discord, Word and so on."""
    from maeve_pictures import _pillow

    Image, _ = _pillow()
    with Image.open(path) as source:
        picture = source.convert("RGBA")
        flat = Image.new("RGB", picture.size, (255, 255, 255))
        flat.paste(picture, mask=picture.getchannel("A"))
    buffer = io.BytesIO()
    flat.save(buffer, "BMP")
    data = buffer.getvalue()[14:]  # a DIB is a BMP file without its 14-byte file header
    user = ctypes.WinDLL("user32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.GlobalAlloc.restype = wintypes.HGLOBAL
    kernel.GlobalAlloc.argtypes = (wintypes.UINT, ctypes.c_size_t)
    kernel.GlobalLock.restype = ctypes.c_void_p
    kernel.GlobalLock.argtypes = (wintypes.HGLOBAL,)
    kernel.GlobalUnlock.argtypes = (wintypes.HGLOBAL,)
    kernel.GlobalFree.argtypes = (wintypes.HGLOBAL,)
    user.OpenClipboard.argtypes = (wintypes.HWND,)
    user.SetClipboardData.restype = wintypes.HANDLE
    user.SetClipboardData.argtypes = (wintypes.UINT, wintypes.HANDLE)
    handle = kernel.GlobalAlloc(GMEM_MOVEABLE, len(data))
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    pointer = kernel.GlobalLock(handle)
    ctypes.memmove(pointer, data, len(data))
    kernel.GlobalUnlock(handle)
    if not user.OpenClipboard(None):
        kernel.GlobalFree(handle)
        raise OSError("Another app is using the clipboard. Try again.")
    try:
        user.EmptyClipboard()
        if not user.SetClipboardData(CF_DIB, handle):
            kernel.GlobalFree(handle)
            raise ctypes.WinError(ctypes.get_last_error())
    finally:
        user.CloseClipboard()


def strip_attached(message):
    """A sent message without the "Attached files" list the app adds under it."""
    return re.split(r"\n\nAttached files\n", message, maxsplit=1)[0].strip()


ONLY_LABELS = {"All messages": None, "★ Favorites": "favorites", "👍 Thumbs up": "up", "👎 Thumbs down": "down"}


class ChatSearch:
    """Ctrl+F: a small window that searches every chat in the current profile and opens the one you pick."""

    def __init__(self, chat):
        import tkinter as tk

        self.tk = tk
        self.chat = chat
        WINDOW, RAIL, SURFACE, INPUT, BORDER, GOLD, TEXT, MUTED, ACCENT = chat.colors
        self.window = window = tk.Toplevel(chat.root)
        window.title("Search your chats")
        window.configure(bg=SURFACE)
        window.transient(chat.root)
        window.geometry(self._placement(620, 520))
        window.minsize(420, 280)
        tk.Label(window, text="Search your chats", bg=SURFACE, fg=GOLD,
                 font=(chat.display_family, 14, "bold")).pack(anchor="w", padx=18, pady=(14, 6))
        self.term = tk.StringVar()
        self.entry = tk.Entry(window, textvariable=self.term, bg=INPUT, fg=TEXT, insertbackground=TEXT,
                              relief="flat", font=(chat.family, 12), highlightthickness=1,
                              highlightbackground=BORDER, highlightcolor=ACCENT)
        self.entry.pack(fill="x", padx=18, ipady=6)
        self.only = tk.StringVar(value="All messages")
        filters = tk.OptionMenu(window, self.only, *ONLY_LABELS, command=lambda _v: self.search())
        filters.configure(bg=INPUT, fg=TEXT, activebackground=INPUT, activeforeground=TEXT, relief="flat",
                          highlightthickness=0, font=(chat.family, 9), borderwidth=0, padx=8)
        filters["menu"].configure(bg=RAIL, fg=TEXT, activebackground=INPUT, activeforeground=TEXT)
        filters.pack(anchor="e", padx=18, pady=(6, 0))
        self.status = tk.StringVar(value="Type a word or phrase. Enter opens the highlighted chat.")
        tk.Label(window, textvariable=self.status, bg=SURFACE, fg=MUTED, anchor="w",
                 font=(chat.family, 9)).pack(fill="x", padx=18, pady=(6, 4))
        frame = tk.Frame(window, bg=SURFACE)
        frame.pack(fill="both", expand=True, padx=18, pady=(0, 16))
        scroll = tk.Scrollbar(frame)
        scroll.pack(side="right", fill="y")
        self.results = tk.Text(frame, wrap="word", bg=SURFACE, fg=TEXT, relief="flat", borderwidth=0,
                               highlightthickness=0, cursor="arrow", font=(chat.family, 10), padx=4, pady=4,
                               yscrollcommand=scroll.set)
        self.results.pack(fill="both", expand=True)
        scroll.config(command=self.results.yview)
        self.results.tag_configure("title", font=(chat.family, 10, "bold"), foreground=TEXT, spacing1=8)
        self.results.tag_configure("meta", foreground=MUTED, font=(chat.family, 9))
        self.results.tag_configure("body", foreground=TEXT, lmargin1=10, lmargin2=10, spacing3=8)
        self.results.tag_configure("hit", foreground=GOLD, font=(chat.family, 10, "bold"))
        self.results.tag_configure("selected", background=INPUT)
        self.results.configure(state="disabled")
        self.found = []
        self.selected = None
        self.pending = None
        self.term.trace_add("write", lambda *_: self.schedule())
        self.entry.bind("<Return>", lambda _e: self.open_selected())
        self.entry.bind("<Down>", lambda _e: self.move(1))
        self.entry.bind("<Up>", lambda _e: self.move(-1))
        window.bind("<Escape>", lambda _e: self.close())
        window.protocol("WM_DELETE_WINDOW", self.close)
        self.focus()

    def _placement(self, width, height):
        root = self.chat.root
        root.update_idletasks()
        x = root.winfo_rootx() + max(0, (root.winfo_width() - width) // 2)
        y = root.winfo_rooty() + max(0, (root.winfo_height() - height) // 4)
        return f"{width}x{height}+{x}+{y}"

    def focus(self, term=None):
        if term:
            self.term.set(term)
        self.window.deiconify()
        self.window.lift()
        self.entry.focus_force()
        self.entry.select_range(0, "end")

    def schedule(self):
        if self.pending is not None:
            self.window.after_cancel(self.pending)
        self.pending = self.window.after(250, self.search)

    def search(self):
        self.pending = None
        term = self.term.get().strip()
        only = ONLY_LABELS.get(self.only.get())
        if len(term) < 2 and only is None:
            self.found = []
            self.show(term)
            self.status.set("Type at least 2 letters.")
            return
        try:
            self.found = search_chats(self.chat.databases[self.chat.profile], term, only=only)
        except sqlite3.Error as error:
            self.found = []
            self.status.set(f"Couldn't search right now: {error}")
            self.show(term)
            return
        count = len(self.found)
        self.status.set("No messages found." if not count else
                        f"{count}{'+' if count >= 80 else ''} message{'s' * (count != 1)} found. "
                        "Click one, or use ↑ ↓ and Enter.")
        self.show(term)

    def show(self, term):
        from datetime import datetime

        view = self.results
        view.configure(state="normal")
        view.delete("1.0", "end")
        self.selected = None
        for number, result in enumerate(self.found):
            tag = f"result-{number}"
            when = datetime.fromtimestamp(result.last_active).strftime("%b %d, %Y") if result.last_active else ""
            view.insert("end", result.title + "\n", ("title", tag))
            view.insert("end", f"{when}{' · hidden' if result.hidden else ''} · {result.who}\n", ("meta", tag))
            start = view.index("end-1c")
            view.insert("end", result.snippet + "\n", ("body", tag))
            lowered = result.snippet.casefold()
            position = lowered.find(term.casefold())
            while position >= 0 and term:
                view.tag_add("hit", f"{start}+{position}c", f"{start}+{position + len(term)}c")
                position = lowered.find(term.casefold(), position + len(term))
            view.tag_bind(tag, "<Button-1>", lambda _e, n=number: self.select(n))
            view.tag_bind(tag, "<Double-Button-1>", lambda _e, n=number: self.open(n))
        view.configure(state="disabled")
        if self.found:
            self.select(0, see=False)

    def select(self, number, *, see=True):
        view = self.results
        view.tag_remove("selected", "1.0", "end")
        self.selected = number
        ranges = view.tag_ranges(f"result-{number}")
        if ranges:
            view.tag_add("selected", ranges[0], ranges[-1])
            if see:
                view.see(ranges[0])
                view.see(ranges[-1])
        if see:
            self.open(number)

    def move(self, step):
        if self.found:
            number = 0 if self.selected is None else (self.selected + step) % len(self.found)
            self.select(number, see=False)
            ranges = self.results.tag_ranges(f"result-{number}")
            self.results.see(ranges[0])
        return "break"

    def open_selected(self):
        if self.selected is not None:
            self.open(self.selected)
        return "break"

    def open(self, number):
        result = self.found[number]
        message = self.chat.open_search_result(result, self.term.get().strip())
        if message:
            self.status.set(message)

    def close(self):
        if self.pending is not None:
            self.window.after_cancel(self.pending)
        self.window.destroy()
        try:
            self.chat.composer.focus_set()
        except self.tk.TclError:
            pass


def gallery_pictures(database, backend, profile, *, limit=600):
    """Every picture Maeve made in this profile's chats, newest first, with its chat and the style it asked for."""
    import maeve_styles

    names = sorted({" ".join(style["name"].split()) for style in maeve_styles.all_styles() if style.get("name")},
                   key=len, reverse=True)
    uri = Path(database).resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True, timeout=2)) as db:
        rows = db.execute(
            """SELECT turns.conversation_id,
                      COALESCE(NULLIF(conversations.custom_title, ''), conversations.summary, conversations.title),
                      turns.user, turns.assistant, turns.image_path, turns.created
               FROM turns JOIN conversations ON conversations.id = turns.conversation_id
               WHERE (turns.image_path IS NOT NULL OR turns.assistant LIKE 'Image saved to %')
                 AND turns.replaced = 0
               ORDER BY turns.id DESC LIMIT ?""", (limit,)).fetchall()
    pictures = []
    for conversation_id, title, user, assistant, image_path, created in rows:
        path = backend.photo_attachment(image_path, assistant, profile=profile)
        if not path or not path.is_file():
            continue
        words = " ".join((user or "").lower().split())
        style = next((name for name in names if re.search(rf"\b{re.escape(name.lower())}\b(?:\s+art)?\s+style", words)
                      or re.search(rf"style\s*(?::|called|named)?\s*\"?{re.escape(name.lower())}\b", words)), None)
        pictures.append(SimpleNamespace(path=path, conversation_id=conversation_id, title=title or "Untitled chat",
                                        created=created or path.stat().st_mtime, style=style))
    # Pictures she made outside a chat (the hub, her tools, scheduled jobs) are in the same folder.
    seen = {picture.path.resolve() for picture in pictures}
    import maeve_outputs

    for path in (path for root in maeve_outputs.existing("pictures", profile) for path in Path(root).rglob("*")):
        if (path.suffix.casefold() not in PICTURE_SUFFIXES or path.name.casefold() in HELPER_PICTURES
                or path.resolve() in seen or not path.is_file()):
            continue
        where = "Hub pictures" if "hub-random" in path.parts else "Made outside a chat"
        pictures.append(SimpleNamespace(path=path, conversation_id=None, title=where,
                                        created=path.stat().st_mtime, style=None))
    pictures.sort(key=lambda picture: picture.created or 0, reverse=True)
    return pictures[:limit]


PICTURE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp"}
# Working files that picture edits and restyles leave beside the result.
HELPER_PICTURES = {"depth.png", "depth-source.png", "source.png", "mask.png", "prefill.png", "flat.png", "poster.png"}


class PictureGallery:
    """Every picture Maeve made, as thumbnails. Click to open; right-click for the same menu as in the chat."""

    THUMB = 168
    COLUMNS = 5

    def __init__(self, chat):
        import tkinter as tk

        self.tk = tk
        self.chat = chat
        WINDOW, RAIL, SURFACE, INPUT, BORDER, GOLD, TEXT, MUTED, ACCENT = chat.colors
        self.colors = chat.colors
        self.window = window = tk.Toplevel(chat.root)
        window.title("Private Maeve's pictures" if chat.profile == "personal" else "Maeve's pictures")
        window.configure(bg=SURFACE)
        window.transient(chat.root)
        width = self.COLUMNS * (self.THUMB + 12) + 60
        chat.root.update_idletasks()
        x = chat.root.winfo_rootx() + max(0, (chat.root.winfo_width() - width) // 2)
        y = chat.root.winfo_rooty() + 40
        window.geometry(f"{width}x{min(760, chat.root.winfo_height() - 60)}+{x}+{y}")
        window.minsize(width, 360)
        top = tk.Frame(window, bg=SURFACE)
        top.pack(fill="x", padx=18, pady=(14, 8))
        tk.Label(top, text="Her pictures", bg=SURFACE, fg=GOLD,
                 font=(chat.display_family, 14, "bold")).pack(side="left")
        self.count = tk.StringVar()
        tk.Label(top, textvariable=self.count, bg=SURFACE, fg=MUTED, font=(chat.family, 9)).pack(side="left", padx=12)
        self.chat_filter, self.style_filter = tk.StringVar(value="All chats"), tk.StringVar(value="All styles")
        self.chat_menu = self._option(top, self.chat_filter)
        self.style_menu = self._option(top, self.style_filter)
        self.only_favorites = tk.BooleanVar(value=False)
        favorites = tk.Checkbutton(top, text="★ Favorites", variable=self.only_favorites, command=self.show,
                                   bg=SURFACE, fg=TEXT, selectcolor=INPUT, activebackground=SURFACE,
                                   activeforeground=GOLD, font=(chat.family, 9), highlightthickness=0, borderwidth=0)
        self.compare_button = tk.Button(top, text="Compare", command=self.compare, state="disabled", bg=INPUT, fg=TEXT,
                                        activebackground=ACCENT, activeforeground=WINDOW, relief="flat",
                                        font=(chat.family, 9, "bold"), padx=10, disabledforeground=MUTED)
        self.compare_button.pack(side="right")
        self.style_menu.pack(side="right", padx=(0, 8))
        self.chat_menu.pack(side="right", padx=(0, 8))
        favorites.pack(side="right", padx=(0, 8))
        self.select_mode = False
        self.select_button = tk.Button(top, text="Select", command=self.toggle_select_mode, bg=INPUT, fg=TEXT,
                                       activebackground=ACCENT, activeforeground=WINDOW, relief="flat",
                                       font=(chat.family, 9, "bold"), padx=10)
        self.select_button.pack(side="right", padx=(0, 8))
        self.rotation_button = tk.Button(top, text="Wallpaper ▾", bg=INPUT, fg=TEXT, activebackground=ACCENT,
                                         activeforeground=WINDOW, relief="flat", font=(chat.family, 9), padx=10)
        self.rotation_button.configure(command=lambda: self.rotation_menu(self.rotation_button))
        self.rotation_button.pack(side="right", padx=(0, 8))
        self.watermark_button = tk.Button(top, text="Watermark ▾", bg=INPUT, fg=TEXT, activebackground=ACCENT,
                                          activeforeground=WINDOW, relief="flat", font=(chat.family, 9), padx=10)
        self.watermark_button.configure(command=lambda: self.watermark_menu(self.watermark_button))
        self.watermark_button.pack(side="right", padx=(0, 8))
        self.hint = tk.StringVar()
        tk.Label(window, textvariable=self.hint, bg=SURFACE, fg=MUTED,
                 font=(chat.family, 8)).pack(anchor="w", padx=18, pady=(0, 6))
        # Shown while pictures are selected: what to do with all of them at once.
        self.bar = tk.Frame(window, bg=RAIL)
        self.picked = tk.StringVar()
        tk.Label(self.bar, textvariable=self.picked, bg=RAIL, fg=ACCENT,
                 font=(chat.family, 10, "bold")).pack(side="left", padx=(10, 12), pady=6)

        def bar_button(text, command, danger=False):
            button = tk.Button(self.bar, text=text, command=command, bg=INPUT, fg=ACCENT if danger else TEXT,
                               activebackground=ACCENT, activeforeground=WINDOW, relief="flat",
                               font=(chat.family, 9, "bold" if danger else "normal"), padx=8)
            button.pack(side="right" if danger else "left", padx=(0, 6), pady=6)
            return button

        bar_button("Delete for good…", self.delete_selected, danger=True)
        bar_button("Select all", self.select_all)
        bar_button("Clear", self.clear_selection)
        self.favorite_button = bar_button("☆ Favorite", self.favorite_selected)
        bar_button("Show in folder", self.reveal_selected)
        bar_button("Copy to folder…", self.copy_selected)
        self.wallpaper_button = bar_button("🖼 Wallpaper ▾", self.wallpaper_selected)
        self.quick_edit_button = bar_button("✎ Quick edit ▾", self.quick_edit_selected)  # maeve_photo_edit
        body = tk.Frame(window, bg=SURFACE)
        body.pack(fill="both", expand=True, padx=(18, 6), pady=(0, 14))
        self.body = body
        scroll = tk.Scrollbar(body)
        scroll.pack(side="right", fill="y")
        self.canvas = tk.Canvas(body, bg=SURFACE, highlightthickness=0, yscrollcommand=scroll.set)
        self.canvas.pack(fill="both", expand=True)
        scroll.config(command=self.canvas.yview)
        self.grid = tk.Frame(self.canvas, bg=SURFACE)
        self.canvas.create_window((0, 0), window=self.grid, anchor="nw")
        self.grid.bind("<Configure>", lambda _e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        for widget in (self.canvas, self.grid):
            widget.bind("<MouseWheel>", self.wheel)
        window.bind("<Escape>", self.escape)
        window.bind("<Control-a>", self.select_all)
        window.bind("<Control-A>", self.select_all)
        window.bind("<Delete>", self.delete_selected)
        window.protocol("WM_DELETE_WINDOW", self.close)
        self.photos = []
        self.loading = None
        self.pictures = []
        self.favorites = set()
        self.selected = []
        self.anchor = None  # where a Shift+click range starts
        self.drag = DragOut(window, lambda path: chat.open_attachment(path, "picture"))
        self.reload()

    def _option(self, parent, variable):
        WINDOW, RAIL, SURFACE, INPUT, BORDER, GOLD, TEXT, MUTED, ACCENT = self.colors
        menu = self.tk.OptionMenu(parent, variable, variable.get())
        menu.configure(bg=INPUT, fg=TEXT, activebackground=INPUT, activeforeground=TEXT, relief="flat",
                       highlightthickness=0, font=(self.chat.family, 9), borderwidth=0, padx=8)
        menu["menu"].configure(bg=RAIL, fg=TEXT, activebackground=INPUT, activeforeground=TEXT)
        return menu

    def _fill(self, option, variable, values):
        menu = option["menu"]
        menu.delete(0, "end")
        for value in values:
            menu.add_command(label=value, command=lambda v=value: (variable.set(v), self.show()))

    def reload(self):
        chat = self.chat
        try:
            self.favorites = picture_favorites(chat.databases[chat.profile])
            self.pictures = gallery_pictures(chat.databases[chat.profile], chat.backend, chat.profile)
        except (sqlite3.Error, OSError) as error:
            self.pictures = []
            self.count.set(f"Couldn't read the chats: {error}")
        titles = []
        for picture in self.pictures:
            if picture.title not in titles:
                titles.append(picture.title)
        styles = sorted({picture.style for picture in self.pictures if picture.style})
        self._fill(self.chat_menu, self.chat_filter, ["All chats", *titles])
        self._fill(self.style_menu, self.style_filter, ["All styles", *styles, "No style"])
        self.show()

    def shown(self):
        chosen_chat, chosen_style = self.chat_filter.get(), self.style_filter.get()
        return [picture for picture in self.pictures
                if (not self.only_favorites.get() or str(picture.path.resolve()) in self.favorites)
                and chosen_chat in ("All chats", picture.title)
                and (chosen_style == "All styles" or picture.style == chosen_style
                     or (chosen_style == "No style" and not picture.style))]

    def show(self):
        if self.loading is not None:
            self.window.after_cancel(self.loading)
        for child in self.grid.winfo_children():
            child.destroy()
        self.photos = []
        pictures = self.shown()
        self.count.set(f"{len(pictures)} picture{'s' * (len(pictures) != 1)}")
        SURFACE, INPUT = self.colors[2], self.colors[3]
        self.cells = []
        self.selected = [picture for picture in self.selected if picture in pictures]
        for number, picture in enumerate(pictures):
            cell = self.tk.Label(self.grid, bg=INPUT, width=self.THUMB, height=self.THUMB, cursor="hand2",
                                 image=self._blank(), highlightthickness=3)
            cell.grid(row=number // self.COLUMNS, column=number % self.COLUMNS, padx=4, pady=4)
            cell.bind("<Button-1>", lambda e, p=picture: self.press(e, p))
            cell.bind("<B1-Motion>", self.drag.motion)
            cell.bind("<ButtonRelease-1>", self.drag.release)
            cell.bind("<Button-3>", lambda e, p=picture: self.menu(e, p))
            cell.bind("<MouseWheel>", self.wheel)
            self.cells.append((cell, picture))
        if not pictures:
            self.tk.Label(self.grid, text="No pictures here yet.", bg=SURFACE, fg=self.colors[7],
                          font=(self.chat.family, 11)).grid(row=0, column=0, padx=12, pady=20)
        self.canvas.yview_moveto(0)
        self.refresh_marks()
        self.loading = self.window.after(10, self.load_some, 0)

    def refresh_marks(self, favorites=None):
        """Gold frame for favorites; the accent frame and a check mark for selected pictures."""
        if favorites is not None:
            self.favorites = favorites
        WINDOW, RAIL, SURFACE, INPUT, BORDER, GOLD, TEXT, MUTED, ACCENT = self.colors
        for cell, picture in getattr(self, "cells", []):
            if not cell.winfo_exists():
                continue
            chosen = picture in self.selected
            color = ACCENT if chosen else GOLD if str(picture.path.resolve()) in self.favorites else SURFACE
            cell.configure(highlightbackground=color, highlightcolor=color)
            tick = getattr(cell, "tick", None)
            if chosen and tick is None:
                cell.tick = self.tk.Label(cell, text="✓", bg=ACCENT, fg=WINDOW, font=(self.chat.family, 10, "bold"),
                                          padx=4, pady=0)
                cell.tick.bind("<Button-1>", lambda e, p=picture: self.press(e, p))
                cell.tick.bind("<Button-3>", lambda e, p=picture: self.menu(e, p))
                cell.tick.bind("<MouseWheel>", self.wheel)
                cell.tick.place(x=4, y=4)
            elif not chosen and tick is not None:
                tick.destroy()
                cell.tick = None
        count = len(self.selected)
        self.compare_button.configure(state="normal" if count == 2 else "disabled")
        if count:
            self.picked.set(f"{count} selected")
            everything_favorite = all(str(p.path.resolve()) in self.favorites for p in self.selected)
            self.favorite_button.configure(text="★ Unfavorite" if everything_favorite else "☆ Favorite")
            if not self.bar.winfo_ismapped():
                self.bar.pack(fill="x", padx=18, pady=(0, 8), before=self.body)
        elif self.bar.winfo_manager():
            self.bar.pack_forget()
        if self.select_mode or self.selected:
            self.hint.set("Click pictures to select them · Shift+click picks a range · Ctrl+A selects all · "
                          "Esc or Done to stop")
        else:
            self.hint.set("Click to open · drag into another app · Ctrl+click to select (Shift+click for a range) · "
                          "right-click for more")
        self.select_button.configure(text="Done" if self.select_mode else "Select",
                                     bg=ACCENT if self.select_mode else INPUT,
                                     fg=WINDOW if self.select_mode else TEXT)

    def press(self, event, picture):
        shift, ctrl = event.state & 0x1, event.state & 0x4
        if shift and self.anchor is not None:  # Shift+click: everything from the last one clicked to this one
            shown = [cell_picture for _cell, cell_picture in self.cells]
            if self.anchor in shown:
                first, last = sorted((shown.index(self.anchor), shown.index(picture)))
                span = shown[first:last + 1]
                base = self.selected if ctrl else []
                self.selected = base + [p for p in span if p not in base]
                self.refresh_marks()
                return "break"
        if ctrl or shift or self.select_mode or self.selected:
            # Once something is selected, a plain click adds or removes; Esc or Clear ends it.
            if picture in self.selected:
                self.selected.remove(picture)
            else:
                self.selected.append(picture)
            self.anchor = picture
            self.refresh_marks()
            return "break"
        self.anchor = picture
        self.drag.press(event, picture.path)
        return None

    def toggle_select_mode(self):
        self.select_mode = not self.select_mode
        if not self.select_mode:
            self.selected = []
        self.refresh_marks()

    def select_all(self, _event=None):
        self.selected = [picture for _cell, picture in getattr(self, "cells", [])]
        self.refresh_marks()
        return "break"

    def clear_selection(self):
        self.selected = []
        self.anchor = None
        self.select_mode = False
        self.refresh_marks()

    def escape(self, _event=None):
        if self.selected or self.select_mode:
            self.clear_selection()
        else:
            self.close()
        return "break"

    def _say(self, text):
        self.count.set(text)
        try:
            self.chat.status.set(text)
        except (AttributeError, self.tk.TclError):
            pass

    def favorite_selected(self):
        if not self.selected:
            return
        database = self.chat.databases[self.chat.profile]
        favorite = not all(str(p.path.resolve()) in self.favorites for p in self.selected)
        try:
            for picture in self.selected:
                set_picture_favorite(database, picture.path, favorite)
        except sqlite3.Error as error:
            self._say(f"Couldn't save that: {error}")
            return
        self.favorites = picture_favorites(database)
        if self.only_favorites.get() and not favorite:
            self.show()
        else:
            self.refresh_marks()
        count = len(self.selected)
        self._say(f"{'Added' if favorite else 'Removed'} {count} picture{'s' * (count != 1)} "
                  f"{'to' if favorite else 'from'} favorites.")

    def reveal_selected(self):
        """Open each folder the selected pictures are in (at most 5), with one of them highlighted."""
        folders = {}
        for picture in self.selected:
            folders.setdefault(picture.path.parent, picture.path)
        for path in list(folders.values())[:5]:
            try:
                show_in_folder(path)
            except OSError as error:
                self._say(f"Couldn't open the folder: {error}")
                return

    def copy_selected(self):
        """Copy the selected pictures into a folder you pick (the originals stay where they are)."""
        if not self.selected:
            return
        from tkinter import filedialog

        target = filedialog.askdirectory(parent=self.window, title=f"Copy {len(self.selected)} pictures to…",
                                         mustexist=True)
        if not target:
            return
        target, copied, failed = Path(target), 0, []
        for picture in self.selected:
            destination = target / picture.path.name
            number = 2
            while destination.exists():
                destination = target / f"{picture.path.stem} ({number}){picture.path.suffix}"
                number += 1
            try:
                shutil.copy2(picture.path, destination)
                copied += 1
            except OSError as error:
                failed.append(f"{picture.path.name}: {error}")
        message = f"Copied {copied} picture{'s' * (copied != 1)} to {target}."
        if failed:
            message += f" {len(failed)} couldn't be copied ({failed[0]})."
        self._say(message)

    def delete_selected(self, _event=None):
        """Delete the selected picture files for good (not to the Recycle Bin), after asking once."""
        if not self.selected:
            return "break"
        from tkinter import messagebox

        count = len(self.selected)
        noun = f"{count} picture{'s' * (count != 1)}"
        if not messagebox.askyesno(
                "Delete for good?",
                f"Delete {noun} permanently?\n\nThe file{'s' * (count != 1)} will be erased from your PC, not moved "
                "to the Recycle Bin. This can't be undone.", icon="warning", default="no", parent=self.window):
            return "break"
        database = self.chat.databases[self.chat.profile]
        removed, failed = [], []
        for picture in self.selected:
            try:
                import maeve_watermark

                maeve_watermark.forget(picture.path)  # its clean original goes too (erased for good)
                picture.path.unlink()
                removed.append(picture)
            except FileNotFoundError:
                removed.append(picture)
            except OSError as error:
                failed.append(f"{picture.path.name}: {error}")
                continue
            try:
                set_picture_favorite(database, picture.path, False)
            except sqlite3.Error:
                pass
        gone = {id(picture) for picture in removed}
        self.pictures = [picture for picture in self.pictures if id(picture) not in gone]
        self.selected = [picture for picture in self.selected if id(picture) not in gone]
        try:
            self.favorites = picture_favorites(database)
        except sqlite3.Error:
            pass
        if not self.selected:
            self.select_mode = False
        self.anchor = None
        self.show()
        message = f"Deleted {len(removed)} picture{'s' * (len(removed) != 1)} for good."
        if failed:
            message += f" {len(failed)} couldn't be deleted ({failed[0]})."
        self._say(message)
        return "break"

    def _popup_under(self, menu, widget):
        self.chat.popup(menu, widget.winfo_rootx(), widget.winfo_rooty() + widget.winfo_height())

    def wallpaper_selected(self):
        """The selected picture as wallpaper (every screen or one), or several: one per screen or rotate them."""
        if not self.selected:
            return
        menu = self.tk.Menu(self.window, **self.chat.menu_options())
        self.chat.wallpaper_items(menu, [picture.path for picture in self.selected])
        self._popup_under(menu, self.wallpaper_button)

    def quick_edit_selected(self):
        """Darker, brighter, remove background, upscale… for every selected picture (new copies, originals kept)."""
        if not self.selected:
            self.chat.status.set("Select pictures first (Ctrl+click), then Quick edit.")
            return
        menu = self.tk.Menu(self.window, **self.chat.menu_options())
        self.chat.quick_edit_items(menu, [picture.path for picture in self.selected])
        self._popup_under(menu, self.quick_edit_button)

    def rotation_menu(self, widget):
        """Rotate favorites as wallpaper (hourly, daily, weekly), next one now, stop, or put the old one back."""
        import maeve_wallpaper

        menu = self.tk.Menu(self.window, **self.chat.menu_options())
        try:
            maeve_wallpaper.add_rotation_items(menu, report=lambda text: self.chat.events.put(("status", text)),
                                               database=self.chat.databases[self.chat.profile],
                                               profile=self.chat.profile)
        except Exception as error:
            menu.add_command(label=f"Wallpaper unavailable ({error})", state="disabled")
        self._popup_under(menu, widget)

    def watermark_menu(self, widget):
        """The user's watermark (maeve_watermark, Dec 12): add it to or take it off the selected pictures or all of
        his existing art (clean originals are kept), and switch it on or off for new pictures."""
        import maeve_watermark

        menu = self.tk.Menu(self.window, **self.chat.menu_options())
        state = maeve_watermark.settings()
        busy = maeve_watermark.running()
        if busy:
            menu.add_command(label="Watermarking… (one job at a time)", state="disabled")
            menu.add_separator()
        paths = [picture.path for picture in self.selected]
        if paths:
            count = len(paths)
            noun = f"{count} selected picture{'s' * (count != 1)}"
            menu.add_command(label=f"Add watermark to {noun}", state="disabled" if busy else "normal",
                             command=lambda: self._watermark(paths, False))
            menu.add_command(label=f"Remove watermark from {noun}", state="disabled" if busy else "normal",
                             command=lambda: self._watermark(paths, True))
            menu.add_separator()
        menu.add_command(label=f'Add "{state["text"]}" to all my existing art…', state="disabled" if busy else "normal",
                         command=lambda: self._watermark(None, False))
        menu.add_command(label="Remove watermark from all my art…", state="disabled" if busy else "normal",
                         command=lambda: self._watermark(None, True))
        menu.add_separator()
        on = self.tk.BooleanVar(value=state["enabled"])
        self._watermark_var = on
        menu.add_checkbutton(label="Watermark new pictures and videos", variable=on,
                             command=lambda: maeve_watermark.save(enabled=on.get()))
        self._popup_under(menu, widget)

    def _watermark(self, paths, remove):
        import maeve_watermark
        from tkinter import messagebox

        if paths is None:
            question = ("Take the watermark off every picture and video it was added to? The clean originals are put "
                        "back." if remove else
                        "Add your watermark to every picture and video you've already made (chats, edits, Studio)? "
                        "Clean originals are kept in outputs\\watermark-originals, so it can be taken off later.")
            if not messagebox.askyesno("Watermark", question, parent=self.window):
                return
        events = self.chat.events
        say = lambda text: events.put(("status", text))
        if not maeve_watermark.run_in_background(paths, remove=remove, report=say, status=say):
            self._say("Already watermarking. One job at a time.")
            return
        self._say("Removing the watermark…" if remove else "Adding the watermark…")

        def check():
            try:
                if not self.window.winfo_exists():
                    return
            except self.tk.TclError:
                return
            if maeve_watermark.running():
                self.window.after(800, check)
            else:
                self.show()  # fresh thumbnails

        self.window.after(800, check)

    def compare(self):
        if len(self.selected) == 2:
            CompareWindow(self.chat, *(picture.path for picture in self.selected))

    def _blank(self):
        if not hasattr(self, "blank"):
            self.blank = self.tk.PhotoImage(width=self.THUMB, height=self.THUMB)
        return self.blank

    def load_some(self, start):
        from maeve_pictures import fitted

        self.loading = None
        for cell, picture in self.cells[start:start + 6]:
            photo = fitted(picture.path, self.THUMB, self.THUMB, self.window, upscale=False)
            if photo is not None and cell.winfo_exists():
                self.photos.append(photo)
                cell.configure(image=photo, width=self.THUMB, height=self.THUMB)
        if start + 6 < len(self.cells):
            self.loading = self.window.after(15, self.load_some, start + 6)

    def wheel(self, event):
        self.canvas.yview_scroll(int(-event.delta / 120) * 3, "units")
        return "break"

    def menu(self, event, picture):
        if len(self.selected) > 1 and picture in self.selected:
            menu = self.tk.Menu(self.window, **self.chat.menu_options())
            count = len(self.selected)
            menu.add_command(label=f"{count} selected", state="disabled")
            menu.add_separator()
            if count == 2:
                menu.add_command(label="Compare these two", command=self.compare)
            menu.add_command(label="Copy to folder…", command=self.copy_selected)
            menu.add_command(label="Show in folder", command=self.reveal_selected)
            menu.add_command(label=self.favorite_button.cget("text"), command=self.favorite_selected)
            wallpaper = self.tk.Menu(menu, **self.chat.menu_options())
            self.chat.wallpaper_items(wallpaper, [p.path for p in self.selected])
            menu.add_cascade(label="Wallpaper", menu=wallpaper)
            quick = self.tk.Menu(menu, **self.chat.menu_options())
            self.chat.quick_edit_items(quick, [p.path for p in self.selected])
            menu.add_cascade(label="Quick edit", menu=quick)
            menu.add_separator()
            menu.add_command(label="Select all", command=self.select_all)
            menu.add_command(label="Clear selection", command=self.clear_selection)
            menu.add_separator()
            menu.add_command(label=f"Delete {count} for good…", command=self.delete_selected)
            self.chat.popup(menu, event.x_root, event.y_root)
            return
        extra = [("Go to its chat", lambda: self.chat.open_chat(picture.conversation_id))] \
            if picture.conversation_id is not None else []
        if len(self.selected) == 1 and self.selected[0] is not picture:
            extra.append(("Compare with the picked one", lambda: CompareWindow(self.chat, self.selected[0].path,
                                                                              picture.path)))
        self.chat.picture_menu(event.x_root, event.y_root, picture.path, False, extra=extra)

    def close(self):
        if self.loading is not None:
            self.window.after_cancel(self.loading)
        self.window.destroy()


# ---- Dragging a picture out to other apps (Explorer, Discord, Paint...) -------------------------------------------

class _GUID(ctypes.Structure):
    _fields_ = [("a", ctypes.c_uint32), ("b", ctypes.c_uint16), ("c", ctypes.c_uint16), ("d", ctypes.c_ubyte * 8)]

    @classmethod
    def parse(cls, text):
        hexes = text.strip("{}").replace("-", "")
        raw = bytes.fromhex(hexes)
        return cls(int(hexes[:8], 16), int(hexes[8:12], 16), int(hexes[12:16], 16), (ctypes.c_ubyte * 8)(*raw[8:]))


IID_IShellItem = _GUID.parse("43826D1E-E718-42EE-BC55-A1E261C37BFE")
IID_IDataObject = _GUID.parse("0000010E-0000-0000-C000-000000000046")
BHID_DataObject = _GUID.parse("B8C0BD9F-ED24-455C-83E6-D5390C4FE8C4")
DROPEFFECT_COPY = 1


def _com_call(pointer, index, *argtypes):
    vtable = ctypes.cast(ctypes.cast(pointer, ctypes.POINTER(ctypes.c_void_p))[0], ctypes.POINTER(ctypes.c_void_p))
    function = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, *argtypes)(vtable[index])
    return lambda *args: function(pointer, *args)


def _com_release(pointer):
    if pointer:
        _com_call(pointer, 2)()


def drag_file_out(path, hwnd):
    """Start a Windows drag of one file, as if it were dragged from File Explorer (a copy, never a move).

    Call from a mouse-motion handler while the button is held; returns when the file is dropped or the drag ends.
    Returns True when another app accepted the drop.
    """
    ole, shell = ctypes.WinDLL("ole32"), ctypes.WinDLL("shell32")
    if not ctypes.WinDLL("user32").GetAsyncKeyState(0x01) & 0x8000:
        return False  # the mouse button is already up: Windows would wait for the next click and drop it there
    if not Path(path).is_file():
        raise OSError(f"{path} isn't a file.")
    ole.OleInitialize(None)
    shell.SHCreateItemFromParsingName.argtypes = (wintypes.LPCWSTR, ctypes.c_void_p, ctypes.c_void_p,
                                                  ctypes.POINTER(ctypes.c_void_p))
    shell.SHDoDragDrop.argtypes = (wintypes.HWND, ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD,
                                   ctypes.POINTER(wintypes.DWORD))
    item, data = ctypes.c_void_p(), ctypes.c_void_p()
    result = shell.SHCreateItemFromParsingName(str(Path(path).resolve()), None, ctypes.byref(IID_IShellItem),
                                               ctypes.byref(item))
    if result < 0:
        raise OSError(f"Couldn't start dragging that file (0x{result & 0xFFFFFFFF:08X}).")
    try:
        result = _com_call(item, 3, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                           ctypes.POINTER(ctypes.c_void_p))(None, ctypes.byref(BHID_DataObject),
                                                            ctypes.byref(IID_IDataObject), ctypes.byref(data))
        if result < 0:
            raise OSError(f"Couldn't start dragging that file (0x{result & 0xFFFFFFFF:08X}).")
        effect = wintypes.DWORD()
        result = shell.SHDoDragDrop(hwnd, data, None, DROPEFFECT_COPY, ctypes.byref(effect))
        return result == 0x00040100 and bool(effect.value)  # DRAGDROP_S_DROP
    finally:
        _com_release(data)
        _com_release(item)


class DragOut:
    """Click to open, or press and drag a picture out of Maeve's window into another app."""

    THRESHOLD = 8

    def __init__(self, root, open_file):
        self.root = root
        self.open_file = open_file
        self.start = None

    def press(self, event, path):
        self.start = (event.x_root, event.y_root, path)

    def motion(self, event):
        if self.start is None:
            return None
        x, y, path = self.start
        if abs(event.x_root - x) + abs(event.y_root - y) < self.THRESHOLD:
            return None
        self.start = None
        try:
            from maeve_notify import window_handle

            drag_file_out(path, window_handle(self.root))
        except OSError as error:
            print(f"Drag failed: {error}", file=sys.stderr)
        return "break"

    def release(self, _event):
        if self.start is not None:
            path = self.start[2]
            self.start = None
            self.open_file(path)



class CompareWindow:
    """Two pictures side by side (a before and after, two styles, two tries). Resizes with the window."""

    def __init__(self, chat, first, second):
        import tkinter as tk
        from maeve_pictures import fitted

        self.tk, self.fitted, self.paths = tk, fitted, (Path(first), Path(second))
        WINDOW, RAIL, SURFACE, INPUT, BORDER, GOLD, TEXT, MUTED, ACCENT = chat.colors
        self.window = window = tk.Toplevel(chat.root)
        window.title("Compare pictures")
        window.configure(bg=SURFACE)
        window.transient(chat.root)
        chat.root.update_idletasks()
        width, height = max(900, chat.root.winfo_width() - 120), max(560, chat.root.winfo_height() - 140)
        window.geometry(f"{width}x{height}+{chat.root.winfo_rootx() + 60}+{chat.root.winfo_rooty() + 50}")
        row = tk.Frame(window, bg=SURFACE)
        row.pack(fill="both", expand=True, padx=12, pady=12)
        self.labels, self.photos = [], [None, None]
        for column, path in enumerate(self.paths):
            frame = tk.Frame(row, bg=SURFACE)
            frame.grid(row=0, column=column, sticky="nsew", padx=6)
            row.columnconfigure(column, weight=1, uniform="half")
            picture = tk.Label(frame, bg=SURFACE, cursor="hand2")
            picture.pack(fill="both", expand=True)
            picture.bind("<Button-1>", lambda _e, p=path: chat.open_attachment(p, "picture"))
            tk.Label(frame, text=f"{path.parent.name}/{path.name}", bg=SURFACE, fg=MUTED,
                     font=(chat.family, 9)).pack(pady=(6, 0))
            self.labels.append(picture)
        row.rowconfigure(0, weight=1)
        window.bind("<Escape>", lambda _e: window.destroy())
        window.bind("<Configure>", self.schedule)
        self.pending = None
        window.after(80, self.draw)

    def schedule(self, _event=None):
        if self.pending is not None:
            self.window.after_cancel(self.pending)
        self.pending = self.window.after(150, self.draw)

    def draw(self):
        self.pending = None
        for index, (label, path) in enumerate(zip(self.labels, self.paths)):
            width, height = max(100, label.winfo_width() - 8), max(100, label.winfo_height() - 8)
            photo = self.fitted(path, width, height, self.window, upscale=True)
            if photo is not None:
                self.photos[index] = photo
                label.configure(image=photo)


# ---- Favorites and ratings (written right away from the window; each write is tiny) -----------------------------

def _connect(database):
    return closing(sqlite3.connect(Path(database), timeout=3))


def mark_turn(database, turn_id, **values):
    """Set favorite, rating (1, -1 or 0) and/or rating_note on one saved reply."""
    allowed = {key: value for key, value in values.items() if key in ("favorite", "rating", "rating_note")}
    if not allowed or turn_id is None:
        return
    with _connect(database) as db, db:
        db.execute(f"UPDATE turns SET {', '.join(f'{key} = ?' for key in allowed)} WHERE id = ?",
                   (*allowed.values(), turn_id))


def picture_favorites(database):
    try:
        with _connect(database) as db:
            return {row[0] for row in db.execute("SELECT path FROM favorite_pictures")}
    except sqlite3.OperationalError:
        return set()  # an older database that the app hasn't opened yet


def set_picture_favorite(database, path, favorite):
    key = str(Path(path).resolve())
    with _connect(database) as db, db:
        if favorite:
            db.execute("INSERT OR IGNORE INTO favorite_pictures (path, added) VALUES (?, strftime('%s','now'))", (key,))
        else:
            db.execute("DELETE FROM favorite_pictures WHERE path = ?", (key,))


# ---- Prompt snippets -------------------------------------------------------------------------------------------

class SnippetStore:
    """Saved prompts, per profile, next to that profile's database: {name: text}."""

    def __init__(self, database):
        database = Path(database)
        self.path = database.with_name(database.stem + "-snippets.json")
        try:
            loaded = json.loads(self.path.read_text(encoding="utf-8"))
            self.snippets = {str(k): str(v) for k, v in loaded.items()} if isinstance(loaded, dict) else {}
        except (OSError, ValueError):
            self.snippets = {}

    def names(self):
        return sorted(self.snippets, key=str.casefold)

    def matching(self, prefix):
        prefix = prefix.casefold()
        return [name for name in self.names() if name.casefold().startswith(prefix)] + \
            [name for name in self.names() if prefix and prefix in name.casefold()
             and not name.casefold().startswith(prefix)]

    def save_one(self, name, text):
        name = " ".join(name.split())[:60]
        if name and text.strip():
            self.snippets[name] = text
            self._write()
        return name

    def remove(self, name):
        if self.snippets.pop(name, None) is not None:
            self._write()

    def _write(self):
        temporary = self.path.with_suffix(".tmp")
        temporary.write_text(json.dumps(self.snippets, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(temporary, self.path)


# ---- The window remembers itself ---------------------------------------------------------------------------------

class WindowState:
    """Size, position, the open chat per profile and whether the chat list was open, in window-state.json beside
    the databases."""

    def __init__(self, folder):
        self.path = Path(folder) / "window-state.json"
        try:
            self.values = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(self.values, dict):
                self.values = {}
        except (OSError, ValueError):
            self.values = {}

    def get(self, key, default=None):
        return self.values.get(key, default)

    def update(self, **values):
        self.values.update(values)
        try:
            temporary = self.path.with_suffix(".tmp")
            temporary.write_text(json.dumps(self.values, indent=1), encoding="utf-8")
            os.replace(temporary, self.path)
        except OSError as error:
            print(f"Could not save the window's state: {error}", file=sys.stderr)


def fits_on_screen(geometry, screen_width, screen_height):
    """A saved "WxH+X+Y" that still fits this screen (monitors change), else None."""
    found = re.fullmatch(r"(\d+)x(\d+)\+(-?\d+)\+(-?\d+)", geometry or "")
    if not found:
        return None
    width, height, x, y = map(int, found.groups())
    if width < 560 or height < 460 or x < -40 or y < -10 or x + 120 > screen_width or y + 80 > screen_height:
        return None
    return f"{min(width, screen_width)}x{min(height, screen_height)}+{x}+{y}"


# ---- What's loaded right now -------------------------------------------------------------------------------------

def model_status(backend, recognizer):
    """Short words for the header: whether the chat model is loaded, a picture is being made, voice is loaded."""
    import socket
    from urllib.request import urlopen

    chat = "off"
    try:
        with urlopen(backend.OLLAMA_URL + "/api/ps", timeout=1.5) as response:
            loaded = [model.get("name", "") for model in json.loads(response.read()).get("models", [])]
        chat = "ready" if any(name.split(":")[0] == backend.MODEL.split(":")[0] for name in loaded) else "not loaded"
    except (OSError, ValueError):
        chat = "off"
    with socket.socket() as probe:
        probe.settimeout(0.5)
        pictures = "working" if probe.connect_ex(("127.0.0.1", 8190)) == 0 else "starts with each picture"
    voice = "ready" if getattr(recognizer, "model", None) is not None else "loads when you talk"
    return {"chat": chat, "pictures": pictures, "voice": voice}
