"""Compare and choose the local Maeve voice presets."""
import jaeger_brand as _jaeger_brand; _jaeger_brand.install()  # JaegerAI: her name and colors

import tkinter as tk
from tkinter import ttk

from tools import maeve_voice_playback
from tools.maeve_voice_profiles import VOICE_PROFILES


DEFAULT_MICROPHONE = "System default"
DEFAULT_OUTPUT = "System default"
BALANCED_ENDPOINT = "Balanced · 0.9 s"
ENDPOINT_CHOICES = {"Fast · 0.65 s": 650, BALANCED_ENDPOINT: 900, "Patient · 1.3 s": 1300}


class VoicePanel:
    def __init__(self, chat):
        window_color, _, surface, _, border, gold, ink, muted, accent = chat.colors
        self.chat = chat
        self.preset = chat.preset
        self.disabled = chat.busy
        self.audition_buttons = {}
        self.select_buttons = {}
        self.cards = {}
        self.window = window = tk.Toplevel(chat.root, bg=window_color)
        window.withdraw()
        window.title("Maeve · Voice")
        window.transient(chat.root)
        window.geometry("550x450")
        window.minsize(450, 425)
        window.protocol("WM_DELETE_WINDOW", self.close)
        window.bind("<Escape>", self.close)
        chat.bind_switch(window)

        body = tk.Frame(window, bg=window_color, padx=18, pady=14)
        body.pack(fill="both", expand=True)
        tk.Label(body, text="Maeve’s voice", bg=window_color, fg=gold, font=(chat.display_family, 20),
                 anchor="w").pack(fill="x")
        self.current = tk.StringVar(master=window)
        tk.Label(body, textvariable=self.current, bg=window_color, fg=muted, font=(chat.family, 10),
                 anchor="w").pack(fill="x", pady=(1, 10))
        footer = tk.Frame(body, bg=window_color)
        footer.pack(side="bottom", fill="x", pady=(10, 0))
        self.status = tk.StringVar(master=window, value="Audition a voice before choosing it.")
        close = chat.button(footer, "Close", self.close, pad=10)
        close.pack(side="right", padx=(6, 0))
        self.stop_button = chat.button(footer, "Stop", chat.stop_voice_audition, pad=10)
        self.stop_button.pack(side="right")
        self.set_playing(False)
        notice = tk.Label(footer, textvariable=self.status, bg=window_color, fg=muted, font=(chat.family, 9),
                          anchor="w", justify="left")
        notice.pack(side="left", fill="x", expand=True)
        footer.bind("<Configure>", lambda event: notice.configure(
            wraplength=max(100, event.width - close.winfo_reqwidth() - self.stop_button.winfo_reqwidth() - 16)))

        for preset, (title, description) in VOICE_PROFILES.items():
            card = self.cards[preset] = tk.Frame(
                body, bg=surface, padx=11, pady=7, highlightthickness=1, highlightbackground=border,
            )
            card.pack(fill="both", expand=True, pady=(0, 6))
            card.columnconfigure(0, weight=1)
            tk.Label(card, text=title, bg=surface, fg=ink, font=(chat.family, 11, "bold"),
                     anchor="w").grid(row=0, column=0, sticky="ew")
            caption = tk.Label(card, text=description, bg=surface, fg=muted, font=(chat.family, 9),
                               anchor="w", justify="left", wraplength=240)
            caption.grid(row=1, column=0, sticky="ew")
            choose = self.select_buttons[preset] = chat.button(
                card, "Choose", lambda preset=preset: self.submit("voice_select", preset), primary=True, pad=8,
            )
            audition = self.audition_buttons[preset] = chat.button(
                card, "Audition", lambda preset=preset: self.submit("voice_audition", preset), pad=8,
            )
            choose.grid(row=0, column=2, rowspan=2, sticky="e")
            audition.grid(row=0, column=1, rowspan=2, sticky="e", padx=6)
            for action in (audition, choose):
                action.bind("<Return>", lambda _event, action=action: action.invoke())
            card.bind("<Configure>", lambda event, caption=caption, choose=choose, audition=audition: caption.configure(
                wraplength=max(100, event.width - choose.winfo_reqwidth() - audition.winfo_reqwidth() - 44)))
        self.border, self.accent = border, accent
        self.show_preset(self.preset)
        window.deiconify()
        next(iter(self.audition_buttons.values())).focus_set()

    def submit(self, action, preset):
        if self.disabled:
            return
        if self.chat.submit(action, preset):
            title = VOICE_PROFILES[preset][0]
            self.status.set(f"Preparing {title} sample…" if action == "voice_audition" else f"Choosing {title}…")

    def show_preset(self, preset):
        self.preset = preset
        default_title = preset.replace("_", " ").title() if preset else "Default"
        title = VOICE_PROFILES[preset][0] if preset in VOICE_PROFILES else default_title
        self.current.set(f"Current voice · {title}")
        self.set_busy(self.disabled)

    def set_busy(self, disabled):
        self.disabled = disabled
        for preset, card in self.cards.items():
            current = preset == self.preset
            card.configure(highlightbackground=self.accent if current else self.border)
            self.audition_buttons[preset].configure(state="disabled" if disabled else "normal")
            self.select_buttons[preset].configure(text="Selected" if current else "Choose",
                                                  state="disabled" if disabled or current else "normal")

    def set_playing(self, playing):
        self.stop_button.configure(state="normal" if playing else "disabled")

    def close(self, _event=None):
        self.window.destroy()
        return "break"


class VoiceSettings:
    def __init__(self, chat):
        window_color, _, _, _, _, gold, ink, muted, _ = chat.colors
        self.chat = chat
        self.window = window = tk.Toplevel(chat.root, bg=window_color)
        window.title("Maeve · Voice settings")
        window.transient(chat.root)
        window.geometry("540x475")
        window.minsize(430, 425)
        window.protocol("WM_DELETE_WINDOW", self.close)
        window.bind("<Escape>", self.close)
        chat.bind_switch(window)
        body = tk.Frame(window, bg=window_color, padx=18, pady=14)
        body.pack(fill="both", expand=True)
        tk.Label(body, text="Voice settings", bg=window_color, fg=gold,
                 font=(chat.display_family, 20), anchor="w").pack(fill="x", pady=(0, 12))
        self.devices = {DEFAULT_MICROPHONE: ""}
        self.outputs = {DEFAULT_OUTPUT: ""}
        self.unavailable_devices = set()
        notices = []
        try:
            self.devices.update({device.label: device.label for device in chat.recognizer.inputs()})
        except (ImportError, OSError, RuntimeError) as error:
            notices.append(f"Could not list microphones. {error}")
        try:
            self.outputs.update({device.label: device.id for device in maeve_voice_playback.outputs()})
        except (AttributeError, ImportError, OSError, RuntimeError) as error:
            notices.append(f"Could not list voice outputs. {error}")
        self.available_devices = dict(self.devices)
        self.available_outputs = dict(self.outputs)
        self.status = tk.StringVar(master=window, value=" ".join(notices))
        self.microphone = self.field(body, "Microphone", self.devices, window_color, ink)
        self.endpoint = self.field(body, "Pause length", ENDPOINT_CHOICES, window_color, ink)
        self.output = self.field(body, "Voice output", self.outputs, window_color, ink)
        self.volume = tk.IntVar(master=window, value=100)
        volume_label = tk.StringVar(master=window)
        self.volume.trace_add("write", lambda *_args: volume_label.set(f"Volume · {self.volume.get()}%"))
        tk.Label(body, textvariable=volume_label, bg=window_color, fg=ink, font=(chat.family, 10, "bold"),
                 anchor="w").pack(fill="x")
        self.volume_control = tk.Scale(body, variable=self.volume, from_=0, to=100, resolution=1,
                                       orient="horizontal", showvalue=False, bg=window_color, fg=ink,
                                       troughcolor=chat.colors[2], highlightthickness=0, borderwidth=0,
                                       activebackground=chat.colors[-1], cursor="hand2", takefocus=True)
        self.volume_control.pack(fill="x", pady=(2, 7))
        self.headphones = tk.BooleanVar(master=window)
        self.preview = tk.BooleanVar(master=window)
        self.headphones_control = self.checkbox(body, "Enable spoken interruptions while using headphones",
                                                self.headphones, window_color, ink)
        self.preview_control = self.checkbox(body, "Show voice transcript preview",
                                              self.preview, window_color, ink)

        footer = tk.Frame(body, bg=window_color)
        footer.pack(side="bottom", fill="x")
        self.save_button = chat.button(footer, "Save", self.save, primary=True, pad=9)
        self.save_button.pack(side="right")
        close_button = chat.button(footer, "Close", self.close, pad=9)
        close_button.pack(side="right", padx=(0, 7))
        help_label = tk.Label(body, textvariable=self.status, bg=window_color, fg=muted, anchor="w",
                              justify="left", wraplength=400, font=(chat.family, 9))
        help_label.pack(fill="x", pady=(8, 0))
        body.bind("<Configure>", lambda event: help_label.configure(wraplength=max(180, event.width - 36)))
        self.save_button.bind("<Return>", lambda _event: self.save_button.invoke())
        self.show_settings(chat.voice_device, chat.voice_endpoint_ms, chat.voice_output, chat.voice_volume,
                           chat.voice_headphones, chat.voice_preview)
        self.set_busy(chat.busy)
        self.microphone.focus_set()

    def field(self, parent, name, choices, background, foreground):
        tk.Label(parent, text=name, bg=background, fg=foreground, font=(self.chat.family, 10, "bold"),
                 anchor="w").pack(fill="x")
        controls = ttk.Combobox(parent, values=tuple(choices), state="readonly", font=(self.chat.family, 10))
        controls.pack(fill="x", pady=(3, 8))
        return controls

    def checkbox(self, parent, text, variable, background, foreground):
        button = tk.Checkbutton(parent, text=text, variable=variable, font=(self.chat.family, 10),
                                bg=background, fg=foreground, selectcolor=self.chat.colors[2],
                                activebackground=background, activeforeground=foreground,
                                highlightthickness=0, anchor="w", padx=0, pady=3, takefocus=True)
        button.pack(fill="x")
        return button

    def show_settings(self, device, endpoint_ms, output="", volume=100, headphones=False, preview=False):
        self.unavailable_devices.clear()
        self.devices = self.fill_devices(self.microphone, self.available_devices, device, DEFAULT_MICROPHONE,
                                         "Saved microphone · unavailable")
        self.outputs = self.fill_devices(self.output, self.available_outputs, output, DEFAULT_OUTPUT,
                                         "Saved voice output · unavailable")
        name = next((item for item, value in ENDPOINT_CHOICES.items() if value == endpoint_ms), BALANCED_ENDPOINT)
        self.endpoint.set(name)
        self.volume.set(volume)
        self.headphones.set(headphones)
        self.preview.set(preview)

    def fill_devices(self, box, available, saved, default, unavailable):
        result = dict(available)
        label = next((label for label, value in result.items() if value == saved), None)
        if label is None and saved:
            label = unavailable
            self.unavailable_devices.add(unavailable)
            result[label] = saved
        box.configure(values=tuple(result))
        box.set(label or default)
        return result

    def save(self):
        selected, output = self.microphone.get(), self.output.get()
        if self.unavailable_devices.intersection((selected, output)):
            self.status.set("Choose a connected device or System default.")
            return
        device = self.devices[selected]
        endpoint = ENDPOINT_CHOICES[self.endpoint.get()]
        preferences = (device, endpoint, self.outputs[output], self.volume.get(),
                       self.headphones.get(), self.preview.get())
        if self.chat.submit("voice_settings", preferences):
            self.status.set("Saving voice settings…")

    def set_busy(self, disabled):
        for control in (self.microphone, self.endpoint, self.output):
            control.configure(state="disabled" if disabled else "readonly")
        for control in (self.volume_control, self.headphones_control, self.preview_control, self.save_button):
            control.configure(state="disabled" if disabled else "normal")

    def close(self, _event=None):
        self.window.destroy()
        return "break"
