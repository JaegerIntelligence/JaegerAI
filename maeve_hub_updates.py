"""Update review and installation controls for the standalone Maeve Hub."""
import jaeger_brand as _jaeger_brand; _jaeger_brand.install()  # JaegerAI: her name and colors

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from queue import Empty, SimpleQueue
from threading import Thread
from time import monotonic
import tkinter as tk
from tkinter import ttk

from maeve_hub_portraits import fit_portrait as resize_portrait, portrait_budget


CATEGORIES = {"windows": "Windows", "drivers": "Drivers", "apps": "Apps", "maeve": "Maeve"}
UPDATES_ART = Path(__file__).resolve().parent / "assets" / "hub-art"
UPDATES_PORTRAITS = {profile: UPDATES_ART / f"{profile}-updates.png" for profile in ("professional", "personal")}


@dataclass(frozen=True)
class UpdateChoice:
    category: str
    title: str
    source: str
    version: str
    details: tuple[str, ...]
    terms: tuple[str, ...]
    can_install: bool
    package: object


def size_description(byte_count):
    return (f"Download: up to {byte_count / 2**20:,.1f} MiB" if byte_count
            else "Download size: unavailable")


def scan_maeve_updates():
    from maeve_hub_model_updates import list_maeve_model_updates
    from maeve_hub_software_updates import list_maeve_software_updates

    candidates = []
    unavailable = []
    scans = (
        ("Software", list_maeve_software_updates),
        ("Models", list_maeve_model_updates),
    )
    for name, scan in scans:
        try:
            packages = scan()
        except (OSError, RuntimeError, ValueError) as error:
            unavailable.append(f"{name} check unavailable. {error}")
            continue
        for package in packages:
            candidates.append(UpdateChoice(
                "maeve", package.title, package.source, package.version, package.details,
                getattr(package, "terms", ()), package.can_install, package,
            ))
    if not candidates and unavailable:
        raise RuntimeError("\n".join(unavailable))
    count = sum(choice.can_install for choice in candidates)
    headline = f"{count} Maeve update{'s' if count != 1 else ''} available to install."
    return sorted(candidates, key=lambda choice: not choice.can_install), "\n".join((headline, *unavailable))


def scan_updates(category):
    if category == "windows":
        from maeve_hub_windows_updates import list_windows_updates

        scan = list_windows_updates()
        candidates = [
            UpdateChoice(category, item.title, "Windows Update", f"Rev. {item.revision}", (
                f"Classification: {', '.join(item.classifications) or 'Unavailable'}",
                *((f"KB: {', '.join(item.kb_articles)}",) if item.kb_articles else ()),
                *((f"Includes {len(item.bundle_titles)} bundled components.",) if item.bundle_titles else ()),
                "Download already cached by Windows." if item.already_downloaded else size_description(item.download_bytes),
                *(("This update may show a Windows installer prompt.",) if item.may_request_input else ()),
                *((item.blocked_reason,) if not item.can_install and item.blocked_reason else ()),
            ), item.terms, item.can_install, item)
            for item in scan.updates
        ]
    elif category == "drivers":
        from maeve_driver_actions import list_driver_updates

        scan = list_driver_updates()
        candidates = [
            UpdateChoice(category, item.title, "Windows Update", item.driver_date or f"Rev. {item.revision}", (
                f"Publisher: {item.provider or 'Unavailable'}",
                f"Hardware: {item.driver_class or 'Device'} · {item.hardware_id or 'ID unavailable'}",
                f"Package revision: {item.revision}", size_description(item.download_bytes),
                *(("This driver may show a Windows installer prompt.",) if item.may_request_input else ()),
                *(("This package is bundled or its license could not be reviewed.",) if not item.can_install else ()),
            ), (item.eula_text,) if item.eula_text is not None else (), item.can_install, item)
            for item in scan.updates
        ]
    elif category == "apps":
        from maeve_hub_app_updates import list_app_updates

        scan = list_app_updates()
        candidates = [
            UpdateChoice(category, item.title, item.source, f"{item.installed_version} → {item.available_version}", (
                f"App ID: {item.package_id}", f"Installed: {item.installed_version}",
                f"Available: {item.available_version}",
                "Close the app before updating. Its installer may prompt you or update dependencies.",
            ), (), item.can_install, item)
            for item in scan.updates
        ]
    elif category == "maeve":
        return scan_maeve_updates()
    else:
        raise ValueError("Unknown update category.")
    # The table already shows package titles. Keep the per-source status to its count and caveats.
    summary = "\n".join(line for line in scan.summary().splitlines() if not line.lstrip().startswith("•"))
    return candidates, summary


def install_update(choice, *, accept_eula, progress=None):
    if choice.category == "windows":
        from maeve_hub_windows_updates import install_windows_update

        return install_windows_update(choice.package, accept_eula=accept_eula)
    if choice.category == "drivers":
        from maeve_driver_actions import install_driver

        return install_driver(choice.package, accept_eula=accept_eula)
    if choice.category == "apps":
        from maeve_hub_app_updates import install_app_update

        return install_app_update(choice.package)
    if choice.category == "maeve":
        from maeve_hub_model_updates import ModelUpdate, install_maeve_model_update
        from maeve_hub_software_updates import SoftwareUpdate, install_maeve_software_update

        if isinstance(choice.package, ModelUpdate):
            return install_maeve_model_update(choice.package, progress=progress)
        if isinstance(choice.package, SoftwareUpdate):
            return install_maeve_software_update(choice.package)
    raise ValueError("Unknown update category.")


class UpdatesPage:
    def __init__(self, parent, *, palette, family, display):
        self.colors = palette
        self.family = family
        self.display = display
        self.events = SimpleQueue()
        self.catalogs = {}
        self.summaries = {}
        self.checked = {}
        self.errors = set()
        self.scanning = set()
        self.check_categories = set()
        self.check_started_at = None
        self.check_finished_at = None
        self.installing = None
        self.category = "windows"
        self.review_window = None
        self.rows = {}
        self.profile = "professional"
        self.portraits = {}
        self.illustrated = False
        self.frame = tk.Frame(parent, bg=palette["background"])
        self.scan_status = tk.StringVar(master=self.frame)
        self.install_status = tk.StringVar(master=self.frame)
        self.build()

    def button(self, parent, label, command, *, primary=False):
        c = self.colors
        button = tk.Button(parent, text=label, command=command, padx=11, pady=7, relief="flat",
                           bg=c["accent"] if primary else c["surface"],
                           fg=c["button_ink"] if primary else c["ink"], activebackground=c["ink"],
                           activeforeground=c["button_ink"], disabledforeground=c["disabled"],
                           highlightbackground=c["border"], highlightcolor=c["accent"], highlightthickness=1,
                           font=(self.family, 10, "bold"), cursor="hand2", takefocus=True)
        button.bind("<Return>", lambda _event: button.invoke())
        return button

    def build(self):
        c = self.colors
        self.frame.columnconfigure(0, weight=1)
        self.frame.rowconfigure(1, weight=1)
        masthead = tk.Frame(self.frame, bg=c["background"])
        masthead.grid(row=0, column=0, sticky="nsew")
        header = tk.Frame(masthead, bg=c["background"])
        header.pack(fill="x", pady=(0, 10))
        tk.Label(header, text="Updates", bg=c["background"], fg=c["ink"],
                 font=(self.display, 26)).pack(side="left")
        self.refresh_button = self.button(header, "Check for updates", self.refresh)
        self.refresh_button.pack(side="right")
        tabs = tk.Frame(masthead, bg=c["background"])
        tabs.pack(fill="x", pady=(0, 8))
        self.tabs = {}
        for category, name in CATEGORIES.items():
            button = self.button(tabs, name, lambda category=category: self.show_category(category))
            button.pack(side="left", padx=(0, 6))
            self.tabs[category] = button

        self.portrait = tk.Label(self.frame, bg=c["surface"], borderwidth=0, padx=0, pady=0,
                                 highlightthickness=1, highlightbackground=c["border"])
        self.table_box = table = tk.Frame(self.frame, bg=c["surface"], highlightbackground=c["border"],
                                          highlightthickness=1)
        table.grid(row=1, column=0, columnspan=2, sticky="nsew")
        style = ttk.Style(table)
        style.theme_use("clam")
        style.configure("HubUpdates.Treeview", background=c["surface"], fieldbackground=c["surface"],
                        foreground=c["ink"], borderwidth=0, rowheight=28, font=(self.family, 10))
        style.map("HubUpdates.Treeview", background=[("selected", c["accent"])],
                  foreground=[("selected", c["button_ink"])])
        style.configure("HubUpdates.Treeview.Heading", background=c["background"], foreground=c["muted"],
                        font=(self.family, 9, "bold"))
        self.table = ttk.Treeview(table, columns=("update", "version", "source"), show="headings",
                                  selectmode="browse", style="HubUpdates.Treeview", height=4)
        for column, label, width in (("update", "Update", 260), ("version", "Version or date", 225),
                                      ("source", "Source", 95)):
            self.table.heading(column, text=label, anchor="w")
            self.table.column(column, width=width, minwidth=74, stretch=column == "update")
        scrollbar = ttk.Scrollbar(table, orient="vertical", command=self.table.yview)
        self.table.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y")
        self.table.pack(side="left", fill="both", expand=True)
        self.table.bind("<<TreeviewSelect>>", self.update_review_button)
        self.table.bind("<Double-1>", lambda event: self.review_selected() if self.table.identify_row(event.y) else None)
        self.table.bind("<Return>", lambda _event: self.review_selected())

        footer = tk.Frame(self.frame, bg=c["background"])
        footer.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(10, 0))
        self.review_button = self.button(footer, "Review selected", self.review_selected, primary=True)
        self.review_button.pack(side="right")
        self.status_label = tk.Label(footer, textvariable=self.scan_status, bg=c["background"], fg=c["muted"],
                                     font=(self.family, 9), wraplength=380, justify="left", anchor="w")
        self.status_label.pack(side="left", anchor="w", fill="x", expand=True)
        self.result_label = tk.Label(self.frame, textvariable=self.install_status, bg=c["background"], fg=c["accent"],
                                     font=(self.family, 10), wraplength=500, justify="left", anchor="w")
        self.frame.bind("<Configure>", self.fit_labels)
        self.render_catalog()

    def fit_labels(self, event):
        self.status_label.configure(wraplength=max(200, event.width - 175))
        self.result_label.configure(wraplength=max(260, event.width - 12))
        self.fit_portrait(event.width, event.height)

    def set_profile(self, profile):
        if profile not in UPDATES_PORTRAITS:
            raise ValueError(f"Unknown Updates profile: {profile}")
        if profile != self.profile:
            self.profile = profile
            self.fit_portrait(self.frame.winfo_width(), self.frame.winfo_height())

    def fit_portrait(self, width, height):
        if self.illustrated or width < 400:
            return
        profile = self.profile
        image = self.portraits.get((profile, 1))
        if image is None:
            try:
                image = tk.PhotoImage(master=self.frame, file=UPDATES_PORTRAITS[profile])
            except (OSError, tk.TclError):
                self.portrait.grid_remove()
                self.table_box.grid_configure(columnspan=2)
                return
            self.portraits[(profile, 1)] = image
        wide = width >= 820
        target = portrait_budget(width, 580, 144) if wide else min(width // 4, 144)
        photo = resize_portrait(self.frame, self.portraits, (profile,), image, target, height - 108 if wide else 106)
        self.portrait.configure(image=photo,
                                highlightbackground="#80536c" if profile == "personal" else self.colors["border"])
        self.portrait.grid(row=0, column=1, rowspan=2 if wide else 1, sticky="ne",
                           padx=(14, 0), pady=(0, 8))
        self.table_box.grid_configure(columnspan=1 if wide else 2)

    def show_install_status(self, message):
        self.install_status.set(message)
        if not self.result_label.winfo_manager():
            self.result_label.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(7, 0))

    def show_category(self, category):
        self.category = category
        maeve = category == "maeve"
        self.table.heading("update", text="Component" if maeve else "Update")
        self.table.heading("version", text="Version or status" if maeve else "Version or date")
        self.table.column("version", width=200 if maeve else 225)
        self.table.column("source", width=154 if maeve else 95)
        if category == "maeve" and not (category in self.summaries or category in self.scanning or self.installing):
            self.start_check((category,))
        self.render_catalog()

    def open(self):
        if not (self.catalogs or self.summaries or self.scanning or self.installing):
            self.refresh()

    def refresh(self):
        if not (self.scanning or self.installing or self.review_window):
            categories = ("maeve",) if self.category == "maeve" else ("windows", "drivers", "apps")
            self.start_check(categories)
            self.render_catalog()

    def start_check(self, categories):
        if not self.check_categories:
            self.check_started_at = monotonic()
            self.check_finished_at = None
        self.check_categories.update(categories)
        for category in categories:
            self.start_scan(category)

    def start_scan(self, category):
        self.scanning.add(category)
        self.catalogs.pop(category, None)
        self.summaries.pop(category, None)
        self.checked.pop(category, None)
        self.errors.discard(category)

        def work():
            try:
                payload = scan_updates(category)
            except Exception as error:
                payload = error
            self.events.put(("scan", category, payload))

        Thread(target=work, daemon=True, name=f"Hub scan {category}").start()

    def poll(self):
        while True:
            try:
                kind, category, payload = self.events.get_nowait()
            except Empty:
                return
            if kind == "scan":
                self.scanning.discard(category)
                if isinstance(payload, Exception):
                    self.errors.add(category)
                    self.summaries[category] = str(payload) or "The scan could not finish."
                else:
                    self.catalogs[category], self.summaries[category] = payload
                    self.checked[category] = datetime.now().strftime("%I:%M %p").lstrip("0")
                if category in self.check_categories:
                    self.check_categories.remove(category)
                    if not self.check_categories:
                        self.check_finished_at = monotonic()
            elif kind == "progress":
                if self.installing is not None and self.installing.category == category:
                    self.show_install_status(payload)
                continue
            else:
                self.installing = None
                self.show_install_status(payload)
                self.start_scan(category)
            self.render_catalog()

    def render_catalog(self):
        c = self.colors
        for category, button in self.tabs.items():
            choices = self.catalogs.get(category, ())
            count = sum(choice.can_install for choice in choices) if category == "maeve" else len(choices)
            suffix = " …" if category in self.scanning else " !" if category in self.errors else (
                f" ({count})" if category in self.catalogs else ""
            )
            selected = category == self.category
            button.configure(text=CATEGORIES[category] + suffix, bg=c["accent"] if selected else c["surface"],
                             fg=c["button_ink"] if selected else c["ink"])
        self.refresh_button.configure(state="disabled" if self.scanning or self.installing or self.review_window
                                      else "normal")
        choices = self.catalogs.get(self.category, ())
        if tuple(self.rows.values()) != tuple(choices):
            self.table.delete(*self.table.get_children())
            self.rows.clear()
            for choice in choices:
                key = self.table.insert("", "end", values=(choice.title, choice.version, choice.source))
                self.rows[key] = choice
        scanning = "Checking for updates…" if self.category in self.scanning else "Select a category or check for updates."
        stamp = self.checked.get(self.category)
        status = self.summaries.get(self.category, scanning)
        self.scan_status.set(f"{status}\nChecked at {stamp}" if stamp else status)
        self.update_review_button()

    def selected(self):
        selection = self.table.selection()
        return self.rows.get(selection[0]) if selection else None

    def update_review_button(self, _event=None):
        choice = self.selected()
        informational = self.category == "maeve" and (choice is None or not choice.can_install)
        self.review_button.configure(
            text="View details" if informational else "Review selected",
            state="normal" if choice and not (self.scanning or self.installing) else "disabled",
        )

    def review_selected(self):
        choice = self.selected()
        if not choice or self.scanning or self.installing or self.review_window:
            return
        c = self.colors
        dialog = tk.Toplevel(self.frame)
        self.review_window = dialog
        review_title = "Installed component" if choice.category == "maeve" and not choice.can_install else "Review update"
        dialog.title(review_title)
        dialog.configure(bg=c["background"])
        dialog.geometry("630x450")
        dialog.minsize(460, 340)
        dialog.transient(self.frame.winfo_toplevel())
        body = tk.Frame(dialog, bg=c["background"], padx=17, pady=14)
        body.pack(fill="both", expand=True)
        tk.Label(body, text=review_title, bg=c["background"], fg=c["ink"],
                 font=(self.display, 23)).pack(anchor="w")
        footer = tk.Frame(body, bg=c["background"])
        footer.pack(side="bottom", fill="x", pady=(9, 0))
        accepted = tk.BooleanVar(master=dialog)
        if choice.terms:
            tk.Checkbutton(body, text="I accept the license terms shown here.", variable=accepted,
                           bg=c["background"], fg=c["ink"], selectcolor=c["surface"],
                           activebackground=c["background"], activeforeground=c["ink"],
                           font=(self.family, 10)).pack(side="bottom", anchor="w", pady=(6, 0))
        details = tk.Frame(body, bg=c["surface"])
        details.pack(fill="both", expand=True, pady=(9, 0))
        preview = tk.Text(details, wrap="word", bg=c["surface"], fg=c["ink"], font=(self.family, 11),
                          padx=10, pady=10, height=4, highlightthickness=1, highlightbackground=c["border"])
        scrollbar = ttk.Scrollbar(details, orient="vertical", command=preview.yview)
        preview.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y")
        preview.pack(side="left", fill="both", expand=True)
        text = [choice.title, f"Source: {choice.source}", *choice.details]
        if source_url := getattr(choice.package, "source_url", ""):
            text.extend(("", source_url))
        if choice.can_install:
            if choice.category == "maeve":
                text.extend(("", "Confirm to download and install this version."))
            else:
                text.extend(("", "Install only this update. Windows may ask for administrator approval. "
                                  "Save your work before starting."))
        elif choice.category != "maeve":
            text.extend(("", "This update cannot be installed from the Hub."))
        if choice.terms:
            text.extend(("", "License terms", "", "\n\n".join(choice.terms)))
        preview.insert("1.0", "\n".join(text))
        preview.configure(state="disabled")

        def close():
            self.review_window = None
            dialog.destroy()
            self.render_catalog()

        def approve():
            if choice.can_install and (not choice.terms or accepted.get()):
                acceptance = accepted.get()
                close()
                self.start_install(choice, acceptance)

        install = self.button(footer, "Download and install", approve, primary=True)
        if choice.can_install or choice.category != "maeve":
            install.pack(side="right")
        cancel = self.button(footer, "Close" if choice.category == "maeve" and not choice.can_install else "Cancel",
                             close)
        cancel.pack(side="right", padx=(0, 7))

        def set_enabled(*_):
            install.configure(state="normal" if choice.can_install and (not choice.terms or accepted.get())
                              else "disabled")

        accepted.trace_add("write", set_enabled)
        set_enabled()
        dialog.protocol("WM_DELETE_WINDOW", close)
        dialog.bind("<Escape>", lambda _event: close())
        dialog.grab_set()
        cancel.focus_set()
        self.render_catalog()

    def start_install(self, choice, accept_eula):
        if self.scanning or self.installing or not choice.can_install or (choice.terms and not accept_eula):
            return
        if not any(candidate is choice for candidate in self.catalogs.get(choice.category, ())):
            return
        self.installing = choice
        self.show_install_status(
            f"Preparing {choice.title}…" if choice.category == "maeve"
            else f"Installing {choice.title}… Watch for a Windows or installer prompt."
        )
        self.render_catalog()

        def work():
            try:
                options = {"accept_eula": accept_eula}
                if choice.category == "maeve":
                    options["progress"] = lambda message: self.events.put(("progress", choice.category, message))
                result = install_update(choice, **options)
            except Exception as error:
                result = str(error) or "The update could not finish."
            self.events.put(("install", choice.category, result))

        Thread(target=work, name="Hub selected update", daemon=True).start()
