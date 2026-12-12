"""Offline tools in the Hub, with local readiness and Bible reading."""
import jaeger_brand as _jaeger_brand; _jaeger_brand.install()  # JaegerAI: her name and colors

from dataclasses import dataclass
from pathlib import Path
from queue import Empty, SimpleQueue
from threading import Thread
from time import monotonic
import tkinter as tk
from tkinter import ttk

from maeve_hub_offline_bible import OfflineBible
from maeve_hub_offline_status import read_status
from maeve_hub_portraits import fit_portrait as resize_portrait, portrait_budget


ART = Path(__file__).resolve().parent / "assets/hub-art"


@dataclass
class ReadinessActivity:
    started_at: float
    finished_at: float | None = None
    succeeded: bool = False


class OfflinePage:
    def __init__(self, parent, *, palette, family, display, button):
        self.colors = palette
        self.section = "readiness"
        self.profile = "professional"
        self.snapshot = None
        self.checking = False
        self._readiness_activity = None
        self._checking_activity = None
        self.results = SimpleQueue()
        self.portraits = {}
        self.illustrated = False

        c = palette
        self.frame = tk.Frame(parent, bg=c["background"])
        self.frame.columnconfigure(0, weight=1)
        self.frame.rowconfigure(2, weight=1)
        tk.Label(self.frame, text="Offline", bg=c["background"], fg=c["ink"],
                 font=(display, 26)).grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 8))

        selector = tk.Frame(self.frame, bg=c["background"])
        selector.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(0, 10))
        self.section_buttons = {}
        for name, label in (("readiness", "Local Readiness"), ("bible", "Offline Bible")):
            action = button(selector, label, lambda name=name: self.show(name))
            action.pack(side="left", padx=(0, 8))
            self.section_buttons[name] = action

        self.readiness = tk.Frame(self.frame, bg=c["background"])
        actions = tk.Frame(self.readiness, bg=c["background"])
        actions.pack(fill="x", pady=(0, 8))
        self.refresh_button = button(actions, "Check again", self.refresh)
        self.refresh_button.pack(side="right", padx=(8, 0))
        self.notice = tk.StringVar(master=self.frame, value="Checking local files…")
        tk.Label(actions, textvariable=self.notice, bg=c["background"], fg=c["muted"], anchor="w",
                 font=(family, 9)).pack(side="left", fill="x", expand=True)
        tk.Label(self.readiness, text="Checks local files without starting models.", bg=c["background"],
                 fg=c["muted"], font=(family, 9), anchor="w").pack(side="bottom", fill="x", pady=(7, 0))

        sheet = tk.Frame(self.readiness, bg=c["surface"], highlightbackground=c["border"], highlightthickness=1)
        sheet.pack(fill="both", expand=True)
        scrollbar = ttk.Scrollbar(sheet, orient="vertical")
        scrollbar.pack(side="right", fill="y")
        self.status_view = tk.Text(sheet, wrap="word", width=1, height=4, bg=c["surface"], fg=c["ink"],
                                   borderwidth=0, padx=12, pady=8, font=(family, 10), state="disabled",
                                   yscrollcommand=scrollbar.set, takefocus=True)
        self.status_view.pack(side="left", fill="both", expand=True)
        scrollbar.configure(command=self.status_view.yview)
        self.status_view.tag_configure("label", font=(family, 10, "bold"))
        self.status_view.tag_configure("ready", foreground=c["accent"])
        self.status_view.tag_configure("other", foreground=c["pink"])
        self.status_view.tag_configure("detail", foreground=c["muted"], spacing3=8)

        self.bible = OfflineBible(self.frame, palette=palette, family=family, button=button)
        self.portrait = tk.Label(self.frame, bg=c["surface"], borderwidth=0, highlightthickness=1,
                                 highlightbackground=c["border"])
        self.frame.bind("<Configure>", lambda event: self.fit_portrait(event.width, event.height))
        self.show("readiness")

    def show(self, section):
        if section != self.section:
            self.leave()
        self.section = section
        c = self.colors
        active = self.readiness if section == "readiness" else self.bible.frame
        inactive = self.bible.frame if section == "readiness" else self.readiness
        inactive.grid_remove()
        active.grid(row=2, column=0, sticky="nsew")
        for name, button in self.section_buttons.items():
            button.configure(bg=c["accent"] if name == section else c["surface"],
                             fg=c["button_ink"] if name == section else c["ink"])
        self.fit_portrait(self.frame.winfo_width(), self.frame.winfo_height())

    def open(self):
        if self.snapshot is None and self.section == "readiness":
            self.refresh()
        self.frame.after_idle(lambda: self.fit_portrait(self.frame.winfo_width(), self.frame.winfo_height()))

    def set_profile(self, profile):
        if profile != self.profile:
            self.leave()
        self.profile = profile
        self.fit_portrait(self.frame.winfo_width(), self.frame.winfo_height())

    @property
    def readiness_activity(self):
        return self._readiness_activity if self.section == "readiness" else None

    @property
    def page_turned_at(self):
        return self.bible.page_turned_at if self.section == "bible" else None

    def leave(self):
        self._readiness_activity = None
        self.bible.page_turned_at = None

    def fit_portrait(self, width, height):
        if self.illustrated or width < 440 or height < 180:
            return
        art = (self.profile, self.section)
        key = (*art, 1)
        if key not in self.portraits:
            try:
                self.portraits[key] = tk.PhotoImage(master=self.frame,
                                                    file=ART / f"{self.profile}-offline-{self.section}.png")
            except tk.TclError:
                self.portraits[key] = None
        image = self.portraits[key]
        if image is None:
            self.portrait.grid_remove()
            self.portrait.configure(image="")
            return
        max_width = portrait_budget(width, 500, min(width // 3, 185))
        max_height = height - self.section_buttons[self.section].winfo_reqheight() - 70
        photo = resize_portrait(self.frame, self.portraits, art, image, max_width, max_height)
        self.portrait.configure(image=photo, highlightbackground=(
            "#80536c" if self.profile == "personal" else self.colors["border"]))
        self.portrait.grid(row=2, column=1, sticky="ne", padx=(14, 0))

    def refresh(self):
        if self.checking:
            return
        self.checking = True
        self._checking_activity = ReadinessActivity(monotonic()) if self.section == "readiness" else None
        self._readiness_activity = self._checking_activity
        self.notice.set("Checking local files…")
        self.refresh_button.configure(state="disabled")

        def check():
            try:
                self.results.put(read_status())
            except (OSError, RuntimeError, ValueError):
                self.results.put(None)

        Thread(target=check, daemon=True, name="Hub offline readiness").start()

    def poll(self):
        try:
            snapshot = self.results.get_nowait()
        except Empty:
            return
        self.checking = False
        self.refresh_button.configure(state="normal")
        if snapshot is None:
            self.notice.set("Couldn’t finish the local check.")
            self.finish_check_activity(False)
            return
        self.snapshot = snapshot
        self.notice.set(snapshot.checked_at.strftime("Checked %I:%M %p"))
        self.status_view.configure(state="normal")
        self.status_view.delete("1.0", "end")
        for row in snapshot.rows:
            self.status_view.insert("end", f"{row.title}  ", "label")
            self.status_view.insert("end", f"{row.status}\n", "ready" if row.status == "Ready" else "other")
            self.status_view.insert("end", f"{row.detail}\n", "detail")
        self.status_view.configure(state="disabled")
        self.finish_check_activity(True)

    def finish_check_activity(self, succeeded):
        activity = self._checking_activity
        self._checking_activity = None
        if activity is not None and activity is self.readiness_activity:
            activity.succeeded = succeeded
            activity.finished_at = monotonic()
