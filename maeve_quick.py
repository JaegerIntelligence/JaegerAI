"""Quick, keyboard-friendly conveniences for Maeve's chat window, in the spirit of Claude's app.

- HoverActions: a small action bar that appears over a message while the mouse is on it
  (Copy, Edit, Try again, Pin), so the chat itself stays uncluttered.
- PinStore and PinStrip: pin messages to the top of a chat. Pins are saved next to each profile's database,
  so Private Maeve's pins stay with her.
- CommandPalette: Ctrl+K. One box for every command, every chat by title, and the words inside old messages.
- GlobalHotkey: Ctrl+Alt+M from any app brings Maeve forward (and tucks her away again).
- run_health_checks and HealthCard: are her models, GPU, picture and voice tools, internet, disk, database
  and backups OK?

Nothing here changes Maeve's personality, models or pictures: these are window conveniences only.
"""
import jaeger_brand as _jaeger_brand; _jaeger_brand.install()  # JaegerAI: her name and colors

from contextlib import closing
import json
import os
from pathlib import Path
import shutil
import socket
import sqlite3
import sys
from threading import Event, Thread
import time


# ---------------------------------------------------------------------------------------------------------------
# Pinned messages


class PinStore:
    """Pinned messages per chat, saved as <database>-pins.json beside the profile's database.

    Each pin is {"turn": turn id, "role": "you" or "maeve", "text": a short excerpt, "pinned": unix time}.
    """

    def __init__(self, database):
        database = Path(database)
        self.path = database.with_name(database.stem + "-pins.json")
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            self.pins = {str(chat): [pin for pin in pins if isinstance(pin, dict) and "turn" in pin]
                         for chat, pins in raw.items() if isinstance(pins, list)}
        except (OSError, ValueError, AttributeError):
            self.pins = {}

    def for_chat(self, conversation_id):
        return list(self.pins.get(str(conversation_id), [])) if conversation_id is not None else []

    def is_pinned(self, conversation_id, turn, role):
        return any(pin["turn"] == turn and pin.get("role") == role for pin in self.for_chat(conversation_id))

    def toggle(self, conversation_id, turn, role, text):
        """Pin or unpin one message. Returns True when it is now pinned."""
        key = str(conversation_id)
        pins = self.pins.setdefault(key, [])
        kept = [pin for pin in pins if not (pin["turn"] == turn and pin.get("role") == role)]
        pinned = len(kept) == len(pins)
        if pinned:
            kept.append({"turn": turn, "role": role, "text": excerpt(text, 160), "pinned": int(time.time())})
        if kept:
            self.pins[key] = kept
        else:
            self.pins.pop(key, None)
        self.save()
        return pinned

    def clear(self, conversation_id):
        if self.pins.pop(str(conversation_id), None) is not None:
            self.save()

    def save(self):
        try:
            temporary = self.path.with_suffix(".tmp")
            temporary.write_text(json.dumps(self.pins, ensure_ascii=False, indent=1), encoding="utf-8")
            os.replace(temporary, self.path)
        except OSError as error:
            print(f"Could not save pinned messages: {error}", file=sys.stderr)


def excerpt(text, width=90):
    flat = " ".join(str(text or "").split())
    return flat if len(flat) <= width else flat[:width - 1].rstrip() + "…"


class PinStrip:
    """A slim bar above the chat: the pinned message's first words (click to jump there; each click moves to the
    next pin), a 1/3 counter, and ▾ for the full list with Unpin."""

    def __init__(self, chat, parent):
        import tkinter as tk

        self.tk = tk
        self.chat = chat
        WINDOW, RAIL, SURFACE, INPUT, BORDER, GOLD, TEXT, MUTED, ACCENT = chat.colors
        self.frame = tk.Frame(parent, bg=INPUT, highlightthickness=0)
        self.icon = tk.Label(self.frame, text="📌", bg=INPUT, fg=GOLD, font=(chat.family, 10), padx=10, pady=5)
        self.icon.pack(side="left")
        self.label = tk.Label(self.frame, bg=INPUT, fg=TEXT, anchor="w", font=(chat.family, 10), cursor="hand2")
        self.label.pack(side="left", fill="x", expand=True)
        self.more = tk.Label(self.frame, text="▾", bg=INPUT, fg=MUTED, font=(chat.family, 11), padx=12,
                             cursor="hand2")
        self.more.pack(side="right")
        self.count = tk.Label(self.frame, bg=INPUT, fg=MUTED, font=(chat.family, 9))
        self.count.pack(side="right")
        for widget in (self.label, self.icon):
            widget.bind("<Button-1>", lambda _e: self.jump_next())
        self.more.bind("<Button-1>", self.show_menu)
        for widget in (self.label, self.more):
            widget.bind("<Enter>", lambda e: e.widget.configure(fg=ACCENT))
        self.label.bind("<Leave>", lambda e: e.widget.configure(fg=TEXT))
        self.more.bind("<Leave>", lambda e: e.widget.configure(fg=MUTED))
        self.pins = []
        self.position = 0
        self.shown = False

    def refresh(self):
        """Show the pins of the open chat that are in the transcript (hide the bar when there are none)."""
        chat = self.chat
        present = {(info["turn"], info["role"]) for info in chat.message_info.values() if info.get("turn") is not None}
        self.pins = [pin for pin in chat.pin_store.for_chat(chat.conversation_id)
                     if (pin["turn"], pin.get("role")) in present]
        if not self.pins or chat.workspace == "home":
            if self.shown:
                self.frame.pack_forget()
                self.shown = False
            return
        self.position = min(self.position, len(self.pins) - 1)
        self.show_current()
        if not self.shown:
            slaves = self.frame.master.pack_slaves()
            self.frame.pack(side="top", fill="x", before=slaves[0] if slaves else None)
            self.shown = True

    def show_current(self):
        pin = self.pins[self.position]
        who = "You" if pin.get("role") == "you" else "Maeve"
        self.label.configure(text=f"{who}: {excerpt(pin.get('text', ''), 110)}")
        self.count.configure(text=f"{self.position + 1}/{len(self.pins)}" if len(self.pins) > 1 else "")

    def jump_next(self):
        if not self.pins:
            return
        self.chat.jump_to_message(self.pins[self.position]["turn"], self.pins[self.position].get("role"))
        if len(self.pins) > 1:
            self.position = (self.position + 1) % len(self.pins)
            self.show_current()

    def show_menu(self, event):
        tk = self.tk
        chat = self.chat
        menu = tk.Menu(self.frame, **chat.menu_options())
        for pin in self.pins:
            who = "You" if pin.get("role") == "you" else "Maeve"
            text = excerpt(pin.get("text", ""), 60)
            menu.add_command(label=f"{who}: {text}",
                             command=lambda p=pin: chat.jump_to_message(p["turn"], p.get("role")))
        menu.add_separator()
        unpin = tk.Menu(menu, **chat.menu_options())
        for pin in self.pins:
            text = excerpt(pin.get("text", ""), 60)
            unpin.add_command(label=text, command=lambda p=pin: chat.toggle_pin(p["turn"], p.get("role"),
                                                                                  p.get("text", "")))
        menu.add_cascade(label="Unpin", menu=unpin)
        menu.add_command(label="Unpin all in this chat", command=chat.unpin_all)
        chat.popup(menu, event.x_root, event.y_root)


# ---------------------------------------------------------------------------------------------------------------
# Hover actions on messages


class HoverActions:
    """While the mouse is over a message, small muted icons and the time appear in the quiet strip just under it
    (never over the text): Copy, Edit and Pin under yours; Pin beside her reply's own icon row."""

    HIDE_DELAY_MS = 220

    def __init__(self, chat):
        import tkinter as tk

        self.tk = tk
        self.chat = chat
        self.view = view = chat.transcript
        SURFACE = chat.colors[2]
        self.bar = tk.Frame(view, bg=SURFACE, highlightthickness=0, borderwidth=0, cursor="arrow")
        self.current = None
        self.hide_job = None
        view.bind("<Motion>", self.motion, add=True)
        view.bind("<Leave>", lambda _e: self.schedule_hide(), add=True)
        view.bind("<MouseWheel>", lambda _e: view.after(30, self.follow_pointer), add=True)
        view.bind("<Configure>", lambda _e: self.hide(), add=True)
        self.bar.bind("<Enter>", lambda _e: self.cancel_hide())
        self.bar.bind("<Leave>", lambda _e: self.schedule_hide())

    def message_tag_at(self, x, y):
        view = self.view
        try:
            index = view.index(f"@{x},{y}")
        except self.tk.TclError:
            return None
        # Beyond the last line of the chat, nothing is under the pointer.
        line_box = view.dlineinfo(index)
        if line_box is None or y > line_box[1] + line_box[3] + 24:
            return None
        return next((tag for tag in view.tag_names(index) if tag.startswith("msg-")), None)

    def motion(self, event):
        tag = self.message_tag_at(event.x, event.y)
        if tag is None or tag not in self.chat.message_info:
            self.schedule_hide()
            return
        self.cancel_hide()
        if tag != self.current or not self.bar.winfo_ismapped():
            self.show(tag)

    def follow_pointer(self):
        try:
            x = self.view.winfo_pointerx() - self.view.winfo_rootx()
            y = self.view.winfo_pointery() - self.view.winfo_rooty()
        except self.tk.TclError:
            return
        if 0 <= x < self.view.winfo_width() and 0 <= y < self.view.winfo_height():
            tag = self.message_tag_at(x, y)
            if tag in self.chat.message_info:
                self.show(tag)
                return
        self.hide()

    def actions_for(self, tag, info):
        chat = self.chat
        ready = chat.file_actions_available() and chat.workspace != "home"
        actions = []
        if info["role"] == "you":
            actions.append(("⧉", "Copy", lambda: chat.copy_plain(info["text"], "Copied.")))
            if ready:
                last = tag == chat.last_message_tag.get("you")
                actions.append(("✎", "Edit", lambda: chat.edit_message(info["text"], last)))
        elif not info.get("links"):
            # Her reply row normally has Copy and Try again; only add them when that row is missing.
            actions.append(("⧉", "Copy", lambda: chat.copy_plain(info["text"], "Copied.")))
            if ready and tag == chat.last_message_tag.get("maeve") and chat.conversation_id is not None:
                actions.append(("↻", "Try again", chat.try_again))
        turn = chat.turn_of(tag)
        if turn is not None and chat.conversation_id is not None:
            pinned = chat.pin_store.is_pinned(chat.conversation_id, turn, info["role"])
            actions.append(("📌", "Unpin" if pinned else "Pin",
                            lambda: chat.toggle_pin(turn, info["role"], info["text"])))
        return actions

    def anchor(self, tag, info):
        """Where the strip goes: (x, y) for the bar, or None when that spot is scrolled out of view."""
        view = self.view
        ranges = view.tag_ranges(tag)
        width = self.bar.winfo_reqwidth()
        height = self.bar.winfo_reqheight()
        pad = int(view.cget("padx"))
        if info["role"] == "maeve" and info.get("links") and view.tag_ranges(info["links"]):
            row = view.tag_ranges(info["links"])
            line = view.dlineinfo(f"{row[0]} linestart")
            last = view.bbox(f"{row[-1]} -1c")
            if line is None:
                return None
            x = (last[0] + last[2] + 12) if last else pad + 200
            x = min(x, view.winfo_width() - width - pad)
            return x, line[1] + max(0, (line[3] - height) // 2)
        # Yours: the empty strip under your bubble, lined up with its right edge.
        line = view.dlineinfo(f"{ranges[-1]} -1c linestart")
        if line is None:
            return None
        x = max(pad, view.winfo_width() - width - pad)
        return x, line[1] + max(0, (line[3] - height) // 2)

    def show(self, tag):
        tk = self.tk
        info = self.chat.message_info.get(tag)
        ranges = self.view.tag_ranges(tag)
        if info is None or not ranges:
            self.hide()
            return
        WINDOW, RAIL, SURFACE, INPUT, BORDER, GOLD, TEXT, MUTED, ACCENT = self.chat.colors
        self.bar.configure(bg=SURFACE)
        for child in self.bar.winfo_children():
            child.destroy()
        family = self.chat.family
        when = self.chat.format_when(info["when"]) if info.get("when") else None
        quiet = mix_hex(MUTED, SURFACE, 0.35)

        def stamp():
            if when:
                tk.Label(self.bar, text=when, bg=SURFACE, fg=quiet, padx=6, pady=0,
                         font=(family, 9)).pack(side="left")

        if info["role"] == "you":
            stamp()
        for icon, label, command in self.actions_for(tag, info):
            button = tk.Label(self.bar, text=icon, bg=SURFACE, fg=MUTED, padx=6, pady=0,
                              font=(family, 10), cursor="hand2")
            button.pack(side="left")
            button.bind("<Enter>", lambda e: e.widget.configure(fg=ACCENT))
            button.bind("<Leave>", lambda e: e.widget.configure(fg=MUTED))
            button.bind("<Button-1>", lambda _e, run=command: (self.hide(), run()))
        if info["role"] != "you":
            stamp()
        self.current = tag
        if hasattr(self.chat, "reveal_links"):
            self.chat.reveal_links(tag)
        if not self.bar.winfo_children():
            self.bar.place_forget()
            return
        self.bar.update_idletasks()
        spot = self.anchor(tag, info)
        if spot is None:
            self.bar.place_forget()
            return
        # Text widgets count place() from inside their padding; outside = the coordinates bbox() gives.
        self.bar.place(x=spot[0], y=spot[1], bordermode="outside")
        self.bar.lift()

    def schedule_hide(self):
        self.cancel_hide()
        self.hide_job = self.view.after(self.HIDE_DELAY_MS, self.hide)

    def cancel_hide(self):
        if self.hide_job is not None:
            self.view.after_cancel(self.hide_job)
            self.hide_job = None

    def hide(self):
        self.cancel_hide()
        self.current = None
        try:
            self.bar.place_forget()
            if hasattr(self.chat, "reveal_links"):
                self.chat.reveal_links(None)
        except self.tk.TclError:
            pass


def mix_hex(first, second, amount):
    """Blend two #rrggbb colors: amount 0 gives first, 1 gives second. Anything else returns first."""
    try:
        a = [int(first[i:i + 2], 16) for i in (1, 3, 5)]
        b = [int(second[i:i + 2], 16) for i in (1, 3, 5)]
    except (TypeError, ValueError, IndexError):
        return first
    return "#" + "".join(f"{round(x + (y - x) * amount):02x}" for x, y in zip(a, b))


# ---------------------------------------------------------------------------------------------------------------
# Ctrl+K command palette


def match_score(term, text):
    """How well term matches text: higher is better, None for no match. Prefix > word start > inside > letters
    in order."""
    term, text = term.casefold().strip(), text.casefold()
    if not term:
        return 1
    if text.startswith(term):
        return 100 - min(len(text), 40) / 100
    words = text.replace("…", " ").replace("/", " ").split()
    if any(word.startswith(term) for word in words):
        return 80
    if all(any(word.startswith(part) for word in words) for part in term.split()):
        return 70
    if term in text:
        return 60
    position = 0
    for letter in term:
        position = text.find(letter, position)
        if position < 0:
            return None
        position += 1
    return 30


class CommandPalette:
    """Ctrl+K: a box at the top of the window. Type to find a command, a chat by its title, or words inside your
    old messages; ↑ ↓ to choose, Enter to run, Esc to close."""

    MAX_ROWS = 11

    def __init__(self, chat):
        import tkinter as tk

        self.tk = tk
        self.chat = chat
        WINDOW, RAIL, SURFACE, INPUT, BORDER, GOLD, TEXT, MUTED, ACCENT = chat.colors
        self.colors = chat.colors
        root = chat.root
        # A child of the window's shell, so it goes away with it when Maeve switches profile.
        self.frame = tk.Frame(chat.shell, bg=RAIL, highlightthickness=1, highlightbackground=ACCENT)
        top = tk.Frame(self.frame, bg=RAIL)
        top.pack(fill="x", padx=12, pady=(10, 6))
        tk.Label(top, text="⌕", bg=RAIL, fg=GOLD, font=(chat.family, 14)).pack(side="left", padx=(2, 6))
        self.term = tk.StringVar(master=root)
        self.entry = tk.Entry(top, textvariable=self.term, bg=RAIL, fg=TEXT, insertbackground=TEXT, relief="flat",
                              font=(chat.family, 13), highlightthickness=0, borderwidth=0)
        self.entry.pack(side="left", fill="x", expand=True, ipady=4)
        tk.Label(top, text="Esc", bg=RAIL, fg=MUTED, font=(chat.family, 8)).pack(side="right")
        tk.Frame(self.frame, bg=BORDER, height=1).pack(fill="x")
        self.list = tk.Text(self.frame, bg=RAIL, fg=TEXT, relief="flat", borderwidth=0, highlightthickness=0,
                            cursor="arrow", font=(chat.family, 11), padx=8, pady=6, height=self.MAX_ROWS,
                            wrap="none", spacing1=3, spacing3=3)
        self.list.pack(fill="both", expand=True)
        self.list.tag_configure("selected", background=INPUT, foreground=ACCENT)
        self.list.tag_configure("hint", foreground=MUTED, font=(chat.family, 9))
        self.list.tag_configure("kind", foreground=GOLD)
        self.list.tag_configure("section", foreground=MUTED, font=(chat.family, 8, "bold"), spacing1=6)
        self.list.tag_configure("off", foreground=MUTED)
        self.footer = tk.Label(self.frame, bg=RAIL, fg=MUTED, anchor="w", font=(chat.family, 8),
                               text="↑ ↓ choose · Enter run · Ctrl+K or Esc close")
        self.footer.pack(fill="x", padx=14, pady=(2, 8))
        self.rows = []
        self.selected = 0
        self.message_hits = []
        self.search_job = None
        self.searched_term = None
        self.term.trace_add("write", lambda *_: self.changed())
        self.entry.bind("<Down>", lambda _e: self.move(1))
        self.entry.bind("<Up>", lambda _e: self.move(-1))
        self.entry.bind("<Tab>", lambda _e: self.move(1))
        self.entry.bind("<Shift-Tab>", lambda _e: self.move(-1))
        self.entry.bind("<Return>", lambda _e: self.run_selected())
        self.entry.bind("<Escape>", lambda _e: self.close())
        for sequence in ("<Control-k>", "<Control-K>"):
            self.entry.bind(sequence, lambda _e: self.close())
        self.entry.bind("<FocusOut>", lambda _e: root.after(120, self.close_if_unfocused))
        self.list.bind("<Button-1>", self.click)
        self.list.bind("<Motion>", self.hover)
        self.list.configure(state="disabled")

    def is_open(self):
        try:
            return bool(self.frame.winfo_ismapped())
        except self.tk.TclError:
            return False

    def open(self):
        root = self.chat.root
        self.width = width = max(420, min(660, root.winfo_width() - 80))
        self.frame.place(relx=0.5, y=72, anchor="n", width=width)
        self.frame.lift()
        self.term.set("")
        self.message_hits = []
        self.searched_term = None
        self.refresh()
        self.entry.focus_force()

    def close(self):
        if self.search_job is not None:
            self.frame.after_cancel(self.search_job)
            self.search_job = None
        try:
            self.frame.place_forget()
        except self.tk.TclError:
            return "break"
        self.chat.focus_composer()
        return "break"

    def close_if_unfocused(self):
        try:
            focus = self.chat.root.focus_get()
        except (self.tk.TclError, KeyError):
            focus = None
        if focus is None or not str(focus).startswith(str(self.frame)):
            if self.is_open():
                self.frame.place_forget()

    def changed(self):
        self.selected = 0
        term = self.term.get().strip()
        if self.search_job is not None:
            self.frame.after_cancel(self.search_job)
            self.search_job = None
        if len(term) >= 3:
            self.search_job = self.frame.after(220, self.search_messages)
        else:
            self.message_hits = []
        self.refresh()

    def search_messages(self):
        self.search_job = None
        term = self.term.get().strip()
        if term == self.searched_term:
            return
        self.searched_term = term
        from maeve_qol import search_chats

        try:
            self.message_hits = search_chats(self.chat.databases[self.chat.profile], term, limit=6)
        except (sqlite3.Error, OSError):
            self.message_hits = []
        self.refresh()

    def candidates(self):
        """(section, label, hint, action, enabled, score) for what's typed."""
        term = self.term.get().strip()
        found = []
        for label, hint, action, enabled, keywords in self.chat.palette_commands():
            score = max((s for s in (match_score(term, label), match_score(term, keywords)) if s is not None),
                        default=None)
            if score is not None:
                found.append(("Commands", "›", label, hint, action, enabled, score))
        chats = self.chat.palette_chats()
        chat_rows = []
        for conversation_id, title in chats:
            score = match_score(term, title) if term else 1
            if score is not None:
                chat_rows.append(("Chats", "💬", title, "Open",
                                  lambda c=conversation_id: self.chat.open_chat(c), True, score))
        found.sort(key=lambda row: -row[-1])
        chat_rows.sort(key=lambda row: -row[-1])
        found, chat_rows = found[:7], chat_rows[:5]
        hits = [("In your messages", "🔎", f"{hit.title}: {hit.snippet}", hit.who,
                 lambda h=hit, t=term: self.chat.open_search_result_with_notice(h, t), True, 0)
                for hit in self.message_hits[:5]]
        rows = found + chat_rows + hits
        if term and len(term) >= 2:
            rows.append(("In your messages", "🔎", f"Search all chats for “{term}”…", "Ctrl+F",
                         lambda t=term: self.chat.open_chat_search_for(t), True, 0))
        return rows

    def refresh(self):
        view = self.list
        self.rows = self.candidates()
        if self.selected >= len(self.rows):
            self.selected = max(0, len(self.rows) - 1)
        while self.selected < len(self.rows) and not self.rows[self.selected][5]:
            self.selected += 1
        view.configure(state="normal")
        view.delete("1.0", "end")
        view.configure(tabs=(max(200, getattr(self, "width", 600) - 40), "right"))
        section = None
        for number, (heading, kind, label, hint, _action, enabled, _score) in enumerate(self.rows):
            if heading != section:
                section = heading
                view.insert("end", heading.upper() + "\n", "section")
            tag = f"row-{number}"
            text = label if len(label) <= 70 else label[:69] + "…"
            view.insert("end", f" {kind}  ", ("kind", tag))
            view.insert("end", text, (tag,) if enabled else (tag, "off"))
            view.insert("end", f"\t{hint}\n", ("hint", tag))
        if not self.rows:
            view.insert("end", "  Nothing matches. Keep typing to search inside your messages.\n", "hint")
        lines = int(view.index("end-1c").split(".")[0])
        view.configure(height=max(2, min(self.MAX_ROWS + 3, lines)))
        self.highlight()
        view.configure(state="disabled")

    def highlight(self):
        view = self.list
        view.tag_remove("selected", "1.0", "end")
        ranges = view.tag_ranges(f"row-{self.selected}")
        if ranges:
            view.tag_add("selected", ranges[0], ranges[-1])
            view.see(ranges[0])

    def move(self, step):
        if not self.rows:
            return "break"
        position = self.selected
        for _ in range(len(self.rows)):
            position = (position + step) % len(self.rows)
            if self.rows[position][5]:
                break
        self.selected = position
        self.highlight()
        return "break"

    def row_at(self, event):
        index = self.list.index(f"@{event.x},{event.y}")
        for tag in self.list.tag_names(index):
            if tag.startswith("row-"):
                return int(tag[4:])
        return None

    def hover(self, event):
        number = self.row_at(event)
        if number is not None and number != self.selected and self.rows[number][5]:
            self.selected = number
            self.highlight()

    def click(self, event):
        number = self.row_at(event)
        if number is not None:
            self.selected = number
            self.run_selected()
        return "break"

    def run_selected(self):
        if not self.rows or not self.rows[self.selected][5]:
            return "break"
        action = self.rows[self.selected][4]
        self.close()
        self.chat.root.after_idle(action)
        return "break"


# ---------------------------------------------------------------------------------------------------------------
# Ctrl+Alt+M from anywhere


class GlobalHotkey:
    """A Windows-wide hotkey (RegisterHotKey on its own thread). on_press runs on that thread, so it must only hand
    the work to Tk (put an event on the chat's queue)."""

    MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_NOREPEAT = 0x1, 0x2, 0x4, 0x4000
    WM_HOTKEY, WM_QUIT = 0x0312, 0x0012
    LABEL = "Ctrl+Alt+M"

    def __init__(self, on_press, *, modifiers=MOD_CONTROL | MOD_ALT, key="M"):
        self.on_press = on_press
        self.modifiers = modifiers | self.MOD_NOREPEAT
        self.key = ord(key.upper())
        self.thread_id = None
        self.registered = False
        self.error = ""
        self.ready = Event()
        self.thread = None

    def start(self):
        if os.name != "nt":
            self.error = "only on Windows"
            return False
        self.thread = Thread(target=self._run, name="Maeve summon hotkey", daemon=True)
        self.thread.start()
        self.ready.wait(2)
        return self.registered

    def _run(self):
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32")
        self.thread_id = kernel32.GetCurrentThreadId()
        if not user32.RegisterHotKey(None, 1, self.modifiers, self.key):
            self.error = f"{self.LABEL} is already used by another app"
            self.ready.set()
            return
        self.registered = True
        self.ready.set()
        message = wintypes.MSG()
        try:
            while user32.GetMessageW(ctypes.byref(message), None, 0, 0) > 0:
                if message.message == self.WM_HOTKEY:
                    try:
                        self.on_press()
                    except Exception as error:  # noqa: BLE001 - a hotkey must never kill its thread
                        print(f"Summon hotkey: {error}", file=sys.stderr)
        finally:
            user32.UnregisterHotKey(None, 1)
            self.registered = False

    def stop(self):
        if self.thread_id and os.name == "nt":
            import ctypes

            ctypes.WinDLL("user32").PostThreadMessageW(self.thread_id, self.WM_QUIT, 0, 0)
        self.thread_id = None


def summon_window(root, focus):
    """Bring root to the front from another app (or tuck it away when it already is in front)."""
    hwnd = None
    if os.name == "nt":
        import ctypes

        user32 = ctypes.WinDLL("user32")
        try:
            hwnd = int(root.wm_frame(), 16)
        except (ValueError, TypeError):
            hwnd = None
        if hwnd and user32.GetForegroundWindow() == hwnd and root.state() not in ("iconic", "withdrawn"):
            root.iconify()
            return "hidden"
    if root.state() in ("iconic", "withdrawn"):
        root.deiconify()
    root.lift()
    root.attributes("-topmost", True)
    root.after(120, lambda: root.attributes("-topmost", False))
    if hwnd:
        import ctypes

        ctypes.WinDLL("user32").SetForegroundWindow(hwnd)
    root.focus_force()
    root.after(60, focus)
    return "shown"


# ---------------------------------------------------------------------------------------------------------------
# Health check


OK, WARN, BAD, INFO = "ok", "warn", "bad", "info"


def _fetch_json(url, timeout=2.0):
    from urllib.request import ProxyHandler, build_opener

    with build_opener(ProxyHandler({})).open(url, timeout=timeout) as response:
        return json.loads(response.read())


def _size(number):
    return f"{number / 1024 ** 3:.1f} GB"


def run_health_checks(backend, recognizer=None, database=None, *, thorough=True):
    """[(area, state, detail)] for the things Maeve depends on. Never raises; slow parts time out in seconds."""
    results = []

    def check(area, function):
        try:
            state, detail = function()
        except Exception as error:  # noqa: BLE001 - one broken check must not hide the others
            state, detail = WARN, f"Couldn't check: {error}"
        results.append((area, state, detail))

    url = getattr(backend, "OLLAMA_URL", "http://127.0.0.1:11434")
    model = getattr(backend, "MODEL", "")
    ollama = {}

    def ollama_check():
        try:
            ollama["version"] = _fetch_json(url + "/api/version").get("version", "?")
        except (OSError, ValueError):
            import maeve_ollama

            if maeve_ollama.executable() is None:
                return BAD, "Ollama isn't installed or can't be found, so she can't chat."
            return INFO, "Not running right now. It starts by itself with your next message."
        return OK, f"Running (Ollama {ollama['version']})."

    def model_check():
        if "version" not in ollama:
            import maeve_ollama

            store = maeve_ollama.model_store()
            name = model.split(":")[0].replace("hf.co/", "")
            manifests = store / "manifests"
            found = manifests.is_dir() and any(name.split("/")[-1].casefold() in str(path).casefold()
                                               for path in manifests.rglob("*"))
            return (OK, "Installed (checked on disk).") if found else (
                WARN, f"Couldn't confirm her chat model is installed in {store}.")
        tags = _fetch_json(url + "/api/tags").get("models", [])
        installed = next((m for m in tags if m.get("name") == model or m.get("model") == model), None)
        if installed is None:
            return BAD, f"Her chat model ({model.split('/')[-1]}) isn't installed in Ollama."
        loaded = next((m for m in _fetch_json(url + "/api/ps").get("models", [])
                       if m.get("name") == model or m.get("model") == model), None)
        if loaded is None:
            return OK, f"Installed ({_size(installed.get('size', 0))}). Loads with your next message."
        total, vram = loaded.get("size", 0), loaded.get("size_vram", 0)
        spill = total - vram
        detail = f"Loaded: {_size(vram)} on the GPU" + (f", {_size(spill)} in system memory" if spill > 2 ** 28 else "")
        return OK, detail + "."

    def gpu_check():
        from maeve_hub_gpu_metrics import read_gpu_metrics

        gpus = read_gpu_metrics()
        if not gpus:
            return BAD, "No NVIDIA GPU answered (driver missing or busy). Pictures and fast chat need it."
        gpu = gpus[0]
        parts = [gpu.name]
        state = OK
        if gpu.vram_used_bytes is not None and gpu.vram_total_bytes:
            share = gpu.vram_used_bytes / gpu.vram_total_bytes
            parts.append(f"{_size(gpu.vram_used_bytes)} of {_size(gpu.vram_total_bytes)} memory used")
            if share > 0.95:
                state = WARN
        if gpu.temperature_c is not None:
            parts.append(f"{gpu.temperature_c:.0f}°C")
            if gpu.temperature_c >= 85:
                state = WARN
        if gpu.usage_percent is not None:
            parts.append(f"{gpu.usage_percent:.0f}% busy")
        return state, ", ".join(parts) + "."

    def pictures_check():
        krea = getattr(backend, "krea", None)
        portable = getattr(krea, "PORTABLE", None)
        if portable is None or not (Path(portable) / "ComfyUI").is_dir():
            return BAD, "The picture engine (ComfyUI) folder is missing."
        adapter = Path(portable) / "ComfyUI/models/loras" / getattr(backend, "IMAGE_ADAPTER", "")
        if not adapter.is_file():
            return WARN, "The picture engine is there, but her look (LoRA) file is missing."
        with socket.socket() as probe:
            probe.settimeout(0.4)
            busy = probe.connect_ex(("127.0.0.1", 8190)) == 0
        return OK, "Making a picture right now." if busy else "Ready. It starts for each picture."

    def voice_check():
        import importlib.util

        from tools import maeve_stt

        if not all((maeve_stt.MODEL / name).is_file() for name in ("model.bin", "config.json", "tokenizer.json")):
            return WARN, "The Whisper listening model files are missing, so Talk won't work."
        if importlib.util.find_spec("faster_whisper") is None:
            return WARN, "The listening library (faster-whisper) isn't installed."
        loaded = getattr(recognizer, "model", None) is not None
        return OK, "Listening is loaded." if loaded else "Ready. Listening loads when you talk."

    def tools_check():
        mode = backend.agent_mode() if hasattr(backend, "agent_mode") else "auto"
        if mode == "off":
            return WARN, "Her tools are off: she can chat, but can't open files, search the web or act."
        return OK, f"On ({mode})."

    def internet_check():
        try:
            with socket.create_connection(("1.1.1.1", 443), timeout=2):
                pass
        except OSError:
            return INFO, "Offline. Everything local works; web search and online look-ups don't."
        return OK, "Online."

    def disk_check():
        usage = shutil.disk_usage(getattr(backend, "ROOT", Path(__file__).resolve().parent))
        free = usage.free
        state = BAD if free < 5 * 1024 ** 3 else WARN if free < 25 * 1024 ** 3 else OK
        return state, f"{_size(free)} free on Maeve's drive."

    def database_check():
        if database is None:
            return INFO, "Not checked."
        uri = Path(database).resolve().as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True, timeout=3)) as db:
            answer = db.execute("PRAGMA quick_check(1)").fetchone()[0]
            chats = db.execute("SELECT COUNT(*) FROM conversations").fetchone()[0]
        if answer != "ok":
            return BAD, f"Problem found: {answer}. Restore from a backup (/restore)."
        return OK, f"Healthy ({chats} chats)."

    def backup_check():
        import maeve_backup

        backups = maeve_backup.list_backups()
        if not backups:
            return WARN, "No backups yet. Type /backup to make one."
        age = time.time() - backups[0]["created"].timestamp()
        days = age / 86400
        when = "today" if days < 1 else "yesterday" if days < 2 else f"{days:.0f} days ago"
        return (OK if days < 7 else WARN), f"Newest backup {when} ({len(backups)} kept)."

    checks = [("Chat engine", ollama_check), ("Chat model", model_check), ("GPU", gpu_check),
              ("Pictures", pictures_check), ("Voice", voice_check), ("Tools", tools_check),
              ("Internet", internet_check), ("Disk space", disk_check)]
    if thorough:
        checks += [("Chats database", database_check), ("Backups", backup_check)]
    for area, function in checks:
        check(area, function)
    return results


def summarize_health(results):
    problems = [r for r in results if r[1] == BAD]
    warnings = [r for r in results if r[1] == WARN]
    if problems:
        return BAD, f"{len(problems)} problem{'s' * (len(problems) != 1)}"
    if warnings:
        return WARN, f"{len(warnings)} thing{'s' * (len(warnings) != 1)} to check"
    return OK, "All good"


STATE_COLORS = {OK: "#8fd19e", WARN: "#f2c46d", BAD: "#ff6b7d", INFO: "#9fb4ff"}


class HealthCard:
    """A small window with one line per check: a colored dot, the area, and what was found."""

    def __init__(self, chat):
        import tkinter as tk

        self.tk = tk
        self.chat = chat
        WINDOW, RAIL, SURFACE, INPUT, BORDER, GOLD, TEXT, MUTED, ACCENT = chat.colors
        self.window = window = tk.Toplevel(chat.root)
        window.title("Maeve health check")
        window.configure(bg=SURFACE)
        window.transient(chat.root)
        chat.root.update_idletasks()
        width, height = 560, 470
        x = chat.root.winfo_rootx() + max(0, chat.root.winfo_width() - width - 60)
        y = chat.root.winfo_rooty() + 90
        window.geometry(f"{width}x{height}+{x}+{y}")
        head = tk.Frame(window, bg=SURFACE)
        head.pack(fill="x", padx=18, pady=(14, 4))
        tk.Label(head, text="Health check", bg=SURFACE, fg=GOLD,
                 font=(chat.display_family, 15, "bold")).pack(side="left")
        self.summary = tk.Label(head, bg=SURFACE, fg=MUTED, font=(chat.family, 10))
        self.summary.pack(side="left", padx=12)
        self.copy_button = chat.button(head, "Copy", self.copy, pad=8)
        self.copy_button.pack(side="right")
        self.again_button = chat.button(head, "Check again", self.run, pad=8)
        self.again_button.pack(side="right", padx=(0, 6))
        self.body = tk.Text(window, bg=SURFACE, fg=TEXT, relief="flat", borderwidth=0, highlightthickness=0,
                            wrap="word", cursor="arrow", font=(chat.family, 10), padx=18, pady=6,
                            spacing1=4, spacing3=4, tabs=(150,))
        self.body.pack(fill="both", expand=True, padx=0, pady=(4, 14))
        self.body.tag_configure("area", font=(chat.family, 10, "bold"))
        self.body.tag_configure("detail", lmargin2=150, foreground=TEXT)
        for state, color in STATE_COLORS.items():
            self.body.tag_configure(state, foreground=color)
        window.bind("<Escape>", lambda _e: window.destroy())
        self.results = []
        self.run()

    def run(self):
        self.summary.configure(text="Checking…")
        self.body.configure(state="normal")
        self.body.delete("1.0", "end")
        self.body.insert("end", "Checking her models, GPU and tools…", "detail")
        self.body.configure(state="disabled")
        chat = self.chat
        database = chat.databases[chat.profile]

        def work():
            results = run_health_checks(chat.backend, chat.recognizer, database)
            chat.events.put(("health", (results, True)))

        Thread(target=work, name="Maeve health check", daemon=True).start()

    def show(self, results):
        if not self.window.winfo_exists():
            return
        self.results = results
        state, text = summarize_health(results)
        self.summary.configure(text=text, fg=STATE_COLORS[state])
        view = self.body
        view.configure(state="normal")
        view.delete("1.0", "end")
        for area, area_state, detail in results:
            view.insert("end", "● ", area_state)
            view.insert("end", area, "area")
            view.insert("end", "\t" + detail + "\n", "detail")
        view.configure(state="disabled")

    def copy(self):
        if self.results:
            text = "\n".join(f"[{state}] {area}: {detail}" for area, state, detail in self.results)
            self.chat.copy_plain(text, "Copied the health check.")

    def exists(self):
        try:
            return bool(self.window.winfo_exists())
        except self.tk.TclError:
            return False
