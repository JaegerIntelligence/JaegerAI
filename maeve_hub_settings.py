"""Audio, display, power and backup controls for the standalone Hub."""
import jaeger_brand as _jaeger_brand; _jaeger_brand.install()  # JaegerAI: her name and colors

from dataclasses import dataclass
from importlib import import_module
from math import ceil
from pathlib import Path
from queue import Empty, SimpleQueue
from threading import Thread
from time import monotonic
import tkinter as tk
from tkinter import ttk

from maeve_hub_portraits import fit_portrait as resize_portrait, portrait_budget


SECTIONS = {"audio": "Audio", "display": "Display", "power": "Power", "backup": "Backups"}
PREVIEW_SECONDS = 15
SETTINGS_ART = Path(__file__).resolve().parent / "assets/hub-art"
SETTINGS_PORTRAITS = {
    profile: SETTINGS_ART / f"{profile}-settings.png" for profile in ("professional", "personal")
}


@dataclass
class SettingsSave:
    started_at: float
    finished_at: float | None = None
    saved: bool = False


class SettingsPage:
    def __init__(self, parent, *, palette, family, display, button):
        self.colors = palette
        self.family = family
        self.display_font = display
        self.button = button
        self.section = "audio"
        self.operations = SimpleQueue()
        self.busy = False
        self.loaded = False
        self.preview = None
        self.preview_dialog = None
        self.preview_timer = None
        self.save_activity = None
        self.profile = "professional"
        self.portraits = {}
        self.illustrated = False
        self.frame = tk.Frame(parent, bg=palette["background"])
        self.status = tk.StringVar(master=self.frame)
        self.build()

    def label(self, parent, text, *, size=10, bold=False, background=None, muted=False, **kwargs):
        c = self.colors
        return tk.Label(parent, text=text, font=(self.family, size, "bold" if bold else "normal"),
                        bg=background or c["background"], fg=c["muted" if muted else "ink"],
                        anchor="w", justify="left", **kwargs)

    def build(self):
        c = self.colors
        self.frame.columnconfigure(0, weight=1)
        self.frame.rowconfigure(1, weight=1)
        masthead = tk.Frame(self.frame, bg=c["background"])
        masthead.grid(row=0, column=0, sticky="nsew")
        header = tk.Frame(masthead, bg=c["background"])
        header.pack(fill="x", pady=(0, 6))
        tk.Label(header, text="Settings", bg=c["background"], fg=c["ink"],
                 font=(self.display_font, 26)).pack(side="left")
        self.refresh_button = self.button(header, "Refresh", self.refresh)
        self.refresh_button.pack(side="right")
        tabs = tk.Frame(masthead, bg=c["background"])
        tabs.pack(fill="x", pady=(0, 7))
        self.tabs = {}
        for key, title in SECTIONS.items():
            button = self.button(tabs, title, lambda key=key: self.open(key))
            button.pack(side="left", padx=(0, 6))
            self.tabs[key] = button
        self.portrait = tk.Label(self.frame, bg=c["surface"], borderwidth=0, padx=0, pady=0,
                                 highlightthickness=1, highlightbackground=c["border"])
        self.body = tk.Frame(self.frame, bg=c["background"])
        self.body.grid(row=1, column=0, columnspan=2, sticky="nsew")
        status = self.label(self.frame, "", textvariable=self.status, muted=True, wraplength=510)
        status.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(9, 0))

        def fit(event):
            status.configure(wraplength=max(220, event.width - 5))
            self.fit_portrait(event.width, event.height)

        self.frame.bind("<Configure>", fit)
        style = ttk.Style(self.frame)
        style.configure("HubSettings.TCombobox", fieldbackground=c["surface"], foreground=c["ink"],
                        background=c["surface"], padding=(6, 4), arrowcolor=c["accent"])
        style.map("HubSettings.TCombobox", fieldbackground=[("readonly", c["surface"])],
                  foreground=[("readonly", c["ink"])], selectbackground=[("readonly", c["surface"])],
                  selectforeground=[("readonly", c["ink"])])
        self.update_buttons()

    def set_profile(self, profile):
        if profile not in SETTINGS_PORTRAITS:
            raise ValueError(f"Unknown Settings profile: {profile}")
        if profile != self.profile:
            self.save_activity = None
            self.profile = profile
            self.fit_portrait(self.frame.winfo_width(), self.frame.winfo_height())

    def fit_portrait(self, width, height):
        if self.illustrated or width < 400:
            return
        profile = self.profile
        image = self.portraits.get((profile, 1))
        if image is None:
            try:
                image = tk.PhotoImage(master=self.frame, file=SETTINGS_PORTRAITS[profile])
            except (OSError, tk.TclError):
                self.portrait.grid_remove()
                self.body.grid_configure(columnspan=2)
                return
            self.portraits[(profile, 1)] = image
        wide = width >= 900
        target = portrait_budget(width, 565, 120) if wide else 120
        photo = resize_portrait(self.frame, self.portraits, (profile,), image, target, height - 58 if wide else 92)
        self.portrait.configure(image=photo,
                                highlightbackground="#80536c" if profile == "personal" else self.colors["border"])
        self.portrait.grid(row=0, column=1, rowspan=2 if wide else 1, sticky="ne",
                           padx=(14, 0), pady=(0, 8))
        self.body.grid_configure(columnspan=1 if wide else 2)

    def open(self, section=None):
        if self.busy or self.preview:
            return
        if section is not None and section != self.section:
            self.section = section
            self.loaded = False
        if not self.loaded:
            self.refresh()

    def update_buttons(self):
        c = self.colors
        state = "disabled" if self.busy or self.preview else "normal"
        for key, tab in self.tabs.items():
            selected = key == self.section
            tab.configure(state=state, bg=c["accent"] if selected else c["surface"],
                          fg=c["button_ink"] if selected else c["ink"])
        self.refresh_button.configure(state=state)

    def queue(self, operation, callback, message):
        self.busy = True
        self.status.set(message)
        self.update_buttons()

        def work():
            try:
                value = operation()
            except Exception as error:
                self.operations.put((callback, None, str(error) or "Windows could not complete the operation."))
            else:
                self.operations.put((callback, value, None))

        Thread(target=work, daemon=True, name=f"Hub {self.section} settings").start()

    def poll(self):
        try:
            callback, result, error = self.operations.get_nowait()
        except Empty:
            return
        self.busy = False
        self.update_buttons()
        callback(result, error)

    def clear(self, container):
        for child in container.winfo_children():
            child.destroy()

    def refresh(self, notice=""):
        if self.busy or self.preview:
            return
        self.clear(self.body)
        self.loaded = False
        loaders = {"audio": "list_audio_devices", "display": "list_displays", "power": "read_power_state",
                   "backup": "list_backups"}
        section = self.section

        def read():
            module = import_module("maeve_backup" if section == "backup" else f"maeve_hub_{section}")
            return getattr(module, loaders[section])()

        def report(value, error):
            if error:
                self.status.set(error)
                title = "Backups unavailable" if section == "backup" else "Windows settings unavailable"
                self.label(self.body, title, size=12, bold=True).pack(anchor="w", pady=8)
                return
            self.loaded = True
            self.status.set(notice)
            {"audio": self.show_audio, "display": self.show_display, "power": self.show_power,
             "backup": self.show_backup}[section](value)

        self.queue(read, report, "Reading backups…" if section == "backup" else "Reading Windows settings…")

    def begin_save(self):
        self.save_activity = SettingsSave(monotonic())
        return self.save_activity

    def finish_save(self, save, saved):
        if self.save_activity is save:
            save.saved = saved
            save.finished_at = monotonic()

    def leave(self):
        self.save_activity = None

    def run_change(self, operation, message):
        if self.busy or self.preview:
            return
        save = self.begin_save()
        self.clear(self.body)

        def report(result, error):
            notice, saved = result if error is None else (error, False)
            self.finish_save(save, saved)
            self.refresh(notice or "Windows settings updated.")

        self.queue(operation, report, message)

    def card(self, parent, title, description=""):
        c = self.colors
        tile = tk.Frame(parent, bg=c["surface"], highlightbackground=c["border"],
                        highlightthickness=1, padx=14, pady=6)
        tile.pack(fill="x", pady=(0, 6))
        tile.columnconfigure(0, weight=1)
        self.label(tile, title, background=c["surface"], size=12, bold=True).grid(row=0, column=0, sticky="w")
        if description:
            self.label(tile, description, background=c["surface"], muted=True,
                       wraplength=495).grid(row=1, column=0, columnspan=2, sticky="w", pady=(2, 0))
        return tile

    def dropdown(self, parent, labels, index):
        widget = ttk.Combobox(parent, values=labels, state="readonly" if labels else "disabled",
                              style="HubSettings.TCombobox", width=28, font=(self.family, 10))
        if labels and index is not None:
            widget.current(index)
        return widget

    def show_audio(self, devices):
        from maeve_hub_audio import set_default_audio_device

        for kind, title, options in (("input", "Microphone", devices.inputs), ("output", "Speakers", devices.outputs)):
            current = next((index for index, option in enumerate(options) if option.is_default), None)
            communication = next((option.name for option in options if option.is_communications_default), None)
            multimedia = next((option.name for option in options if option.is_multimedia_default), None)
            current_name = options[current].name if current is not None else "None"
            text = f"Current default: {current_name}"
            if multimedia and multimedia != current_name:
                text += f"  ·  Media: {multimedia}"
            if communication and communication != current_name:
                text += f"  ·  Calls: {communication}"
            tile = self.card(self.body, title, text if options else "No active devices found.")
            labels = [f"{option.name}  ·  {index + 1}" if sum(device.name == option.name for device in options) > 1
                      else option.name for index, option in enumerate(options)]
            choice = self.dropdown(tile, labels, current)
            choice.grid(row=2, column=0, sticky="ew", pady=(5, 1), padx=(0, 9))

            def apply(kind=kind, options=options, choice=choice):
                index = choice.current()
                if index >= 0:
                    identifier = options[index].id
                    self.run_change(lambda: set_default_audio_device(kind, identifier, report_change=True),
                                    "Changing Windows default…")

            button = self.button(tile, "Set default", apply, primary=True)
            button.grid(row=2, column=1, sticky="e", pady=(5, 1))
            button.configure(state="normal" if current is not None else "disabled")
            choice.bind("<<ComboboxSelected>>", lambda _event, button=button: button.configure(state="normal"))
        self.label(self.body, "Changes the Windows default for desktop audio and calls. Apps with their own device "
                   "selection may need to be switched separately.", muted=True, wraplength=520).pack(anchor="w", pady=4)

    def show_display(self, devices):
        if not devices:
            self.label(self.body, "No adjustable active displays were found.", bold=True).pack(anchor="w", pady=8)
            return
        tile = self.card(self.body, "Monitor")
        labels = tuple(device.label for device in devices)
        pick = self.dropdown(tile, labels, next((i for i, device in enumerate(devices) if device.primary), 0))
        pick.grid(row=2, column=0, sticky="ew", pady=(7, 1))
        display_row = tk.Frame(self.body, bg=self.colors["background"])
        display_row.pack(fill="x")
        pick.bind("<<ComboboxSelected>>", lambda _event: self.show_modes(display_row, devices[pick.current()]))
        self.show_modes(display_row, devices[pick.current()])

    def show_modes(self, display_row, device):
        self.clear(display_row)
        current = device.current
        tile = self.card(display_row, "Resolution and refresh rate",
                         f"Current: {current.width} × {current.height} at {current.refresh_hz:g} Hz")
        resolutions = sorted({(item.width, item.height) for item in device.modes}, reverse=True)
        index = next((i for i, dimensions in enumerate(resolutions) if dimensions == (current.width, current.height)), 0)
        if not resolutions:
            return
        controls = tk.Frame(tile, bg=self.colors["surface"])
        controls.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(7, 1))
        controls.columnconfigure(0, weight=2)
        controls.columnconfigure(1, weight=1)
        resolution = self.dropdown(controls, [f"{w} × {h}" for w, h in resolutions], index)
        resolution.grid(row=0, column=0, sticky="ew", padx=(0, 7))
        refresh = self.dropdown(controls, (), None)
        refresh.configure(width=12)
        refresh.grid(row=0, column=1, sticky="ew", padx=(0, 7))
        matching = []

        def preview():
            index = refresh.current()
            if index >= 0 and not self.busy and not self.preview:
                self.start_preview(device, matching[index])

        apply = self.button(controls, "Preview", preview, primary=True)
        apply.grid(row=0, column=2, sticky="e")

        def update_preview(_event=None):
            selected = refresh.current()
            unchanged = selected < 0 or matching[selected] == current
            apply.configure(state="disabled" if unchanged else "normal")

        def fill_rates(_event=None):
            dimensions = resolutions[resolution.current()]
            matching[:] = sorted((mode for mode in device.modes if (mode.width, mode.height) == dimensions),
                                 key=lambda mode: mode.refresh_hz, reverse=True)
            refresh.configure(values=[f"{mode.refresh_hz:g} Hz" for mode in matching], state="readonly")
            refresh.current(next((i for i, mode in enumerate(matching) if mode.refresh_hz == current.refresh_hz), 0))
            update_preview()

        resolution.bind("<<ComboboxSelected>>", fill_rates)
        refresh.bind("<<ComboboxSelected>>", update_preview)
        fill_rates()
        self.label(display_row, f"Preview applies the mode for up to {PREVIEW_SECONDS} seconds. Choose Keep "
                   "changes to save it.", muted=True, wraplength=520).pack(anchor="w", pady=4)

    def start_preview(self, device, mode):
        from maeve_hub_display import preview_display_mode

        self.save_activity = None
        self.clear(self.body)

        def report(preview, error):
            if error:
                self.refresh(error)
            else:
                self.preview = preview
                self.update_buttons()
                self.confirm_preview()

        self.queue(lambda: preview_display_mode(device, mode), report, "Applying the temporary display mode…")

    def confirm_preview(self):
        c = self.colors
        dialog = tk.Toplevel(self.frame)
        self.preview_dialog = dialog
        dialog.title("Keep display changes?")
        dialog.transient(self.frame.winfo_toplevel())
        dialog.configure(bg=c["background"])
        content = tk.Frame(dialog, bg=c["background"], padx=20, pady=15)
        content.pack(fill="both", expand=True)
        self.label(content, "Keep display changes?", size=15, bold=True).pack(anchor="w", pady=(0, 7))
        countdown = tk.StringVar(master=dialog)
        self.label(content, "", textvariable=countdown, muted=True).pack(anchor="w", pady=(0, 13))
        actions = tk.Frame(content, bg=c["background"])
        actions.pack(fill="x")
        self.button(actions, "Keep changes", lambda: self.finish_preview(True), primary=True).pack(side="right")
        revert = self.button(actions, "Revert", lambda: self.finish_preview(False))
        revert.pack(side="right", padx=(0, 7))
        dialog.protocol("WM_DELETE_WINDOW", lambda: self.finish_preview(False))
        dialog.bind("<Escape>", lambda _event: self.finish_preview(False))
        dialog.grab_set()
        revert.focus_set()
        deadline = monotonic() + PREVIEW_SECONDS

        def tick():
            remaining = ceil(deadline - monotonic())
            if remaining <= 0:
                self.preview_timer = None
                self.finish_preview(False)
            else:
                countdown.set(f"Reverting automatically in {remaining} seconds.")
                self.preview_timer = self.frame.after(200, tick)

        tick()

    def finish_preview(self, keep):
        from maeve_hub_display import confirm_display_mode, revert_display_mode

        if not self.preview or self.busy:
            return
        if self.preview_timer is not None:
            self.frame.after_cancel(self.preview_timer)
            self.preview_timer = None
        if self.preview_dialog:
            self.preview_dialog.destroy()
            self.preview_dialog = None
        preview = self.preview
        self.preview = None
        operation = confirm_display_mode if keep else revert_display_mode
        save = self.begin_save() if keep else None

        def report(result, error):
            if keep:
                saved = error is None and result == "kept"
                self.finish_save(save, saved)
                notice = "Display mode saved." if saved else "Windows did not confirm the display save."
            else:
                notice = "Previous display mode restored."
            self.refresh(error or notice)

        self.queue(lambda: operation(preview), report, "Saving display mode…" if keep else "Restoring display mode…")

    def show_power(self, state):
        from maeve_hub_power import set_power_mode

        current = next((i for i, mode in enumerate(state.modes) if mode.id == state.current_id), None)
        current_name = state.modes[current].label if current is not None else "Unavailable"
        tile = self.card(self.body, f"Power mode · {state.source_label}", f"Current: {current_name}")
        if state.note:
            self.label(self.body, state.note, muted=True, wraplength=520).pack(anchor="w", pady=4)
        if not state.modes:
            return
        selection = self.dropdown(tile, [mode.label for mode in state.modes], current)
        selection.grid(row=2, column=0, sticky="ew", pady=(7, 1), padx=(0, 9))
        description = self.label(tile, "", background=self.colors["surface"], muted=True, wraplength=490)
        description.grid(row=3, column=0, columnspan=2, sticky="w", pady=(4, 0))

        def apply():
            index = selection.current()
            if index < 0 or index == current:
                return
            mode = state.modes[index]

            def change():
                _, changed = set_power_mode(mode.id, expected_source=state.source_label, report_change=True)
                return f"Power mode set to {mode.label}.", changed

            self.run_change(change, "Changing Windows power mode…")

        button = self.button(tile, "Apply power mode", apply, primary=True)
        button.grid(row=2, column=1, sticky="e")

        def update_selection(_event=None):
            index = selection.current()
            description.configure(text=state.modes[index].description if index >= 0 else "")
            button.configure(state="normal" if index >= 0 and index != current else "disabled")

        selection.bind("<<ComboboxSelected>>", update_selection)
        update_selection()

    def show_backup(self, backups):
        import maeve_backup

        tile = self.card(self.body, "Back up Maeve",
                         "Saves her memory and chats, settings, instructions, skills, projects and app code to "
                         f"{maeve_backup.BACKUPS}. Models and art are left out, so it takes a second. The newest "
                         f"{maeve_backup.keep_count()} backups are kept.")

        def make():
            self.run_change(lambda: (maeve_backup.describe_created(maeve_backup.create()), True),
                            "Making a backup…")

        self.button(tile, "Back up now", make, primary=True).grid(row=0, column=1, rowspan=2, sticky="e")
        if not backups:
            self.label(self.body, "No backups yet.", muted=True).pack(anchor="w", pady=4)
            return
        tile = self.card(self.body, "Restore a backup",
                         "Puts Maeve back the way she was then. A safety backup of right now is made first, and "
                         "nothing that isn't in the backup is deleted. Restart Maeve and the Hub afterward.")
        labels = [f"{maeve_backup.when_text(info)}  ·  {maeve_backup.size_text(info['size'])}"
                  + (f"  ·  {info['label']}" if info["label"] and not info["safety"] else "")
                  + ("  ·  safety copy before a restore" if info["safety"] else "") for info in backups]
        choice = self.dropdown(tile, labels, 0)
        choice.configure(width=48)
        choice.grid(row=2, column=0, sticky="ew", pady=(7, 1), padx=(0, 9))

        def restore():
            from tkinter import messagebox

            index = choice.current()
            if index < 0:
                return
            info = backups[index]
            if not messagebox.askyesno("Restore Maeve?", f"Restore the backup from {maeve_backup.when_text(info)}?\n\n"
                                       "Her memory, chats, settings and code go back to how they were then. Your "
                                       "current state is saved as a safety backup first.", parent=self.frame):
                return
            self.run_change(lambda: (maeve_backup.describe_restored(maeve_backup.restore(info["name"])), True),
                            "Restoring Maeve…")

        self.button(tile, "Restore", restore, primary=True).grid(row=2, column=1, sticky="e")

        def open_folder():
            import os

            try:
                os.startfile(maeve_backup.BACKUPS)
            except (AttributeError, OSError) as error:
                self.status.set(f"Could not open {maeve_backup.BACKUPS}. {error}")

        self.label(self.body, f"{len(backups)} backup(s) saved.", muted=True).pack(anchor="w", pady=(4, 0))
        self.button(self.body, "Open backups folder", open_folder).pack(anchor="w", pady=(4, 0))
