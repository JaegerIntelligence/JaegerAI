"""JaegerAI's guides and her "Make her yours" window: a tutorial for every feature, her name, personality, look,
voice and colors, adding features later, and updates. Opened from View > Make her yours / Tutorials (F1).
"""

import json
import shutil
import subprocess
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

import jaeger_brand as brand

ROOT = Path(__file__).resolve().parent
BG, PANEL, TEXT, MUTED, ACCENT = "#12071a", "#1d0b24", "#fdeefa", "#c99fc3", "#ff6fd8"

# (id, title, feature that must be installed or None, paragraphs). "{name}" is her name, "{you}" the user's.
TUTORIALS = [
    ("start", "Welcome: make her yours", None, [
        "{name} starts blank: no memories, no face, nothing from anyone else. Everything about her is yours to "
        "shape, and all of it runs on this PC.",
        "Her name and personality: View > Make her yours. Pick one of the personalities or write your own in plain "
        "words (\"You are {name}, a sarcastic space pirate who...\"). It takes effect on your next message.",
        "Your own instructions: Customize > Instructions. Anything you write there is added to every chat, like "
        "\"keep answers short\" or \"call me Captain\". Skills (Customize > Skills) teach her longer procedures.",
        "Her look: in Make her yours, describe her in words (hair, eyes, style). Every picture of her uses it. For a "
        "face that stays the same in every picture, train her look (see the Giving her a face tutorial).",
        "Her voice: install Voice, then pick one of the voices in the Voice menu. With a big enough graphics card you "
        "can give her her own voice from a short clip (see Her own voice).",
        "Her colors: Make her yours > Colors. The whole app, her core and every window follow the scheme.",
    ]),
    ("chat", "Chatting with her", "chat", [
        "Type in the box and press Enter (Shift+Enter for a new line). She remembers the conversation, and the Chats "
        "list on the left keeps every chat. Right-click a chat to pin, hide or delete it.",
        "Length ▾ sets short, normal or detailed answers. Ctrl+K opens the command palette with everything she can do.",
        "Drop files or folders anywhere on the window to ask about them: documents, code, pictures.",
        "She can work on your PC when you ask (read and organize files, run commands, search the web). Anything "
        "that changes something asks you first with Allow / Don't buttons.",
    ]),
    ("memory", "Her memory", "chat", [
        "She keeps short notes about you and what you do together, and reads the newest ones before every reply.",
        "Tell her \"remember that...\" to save something, or \"forget...\" to remove it. The Memory button shows "
        "every note, and you can edit or delete them there.",
        "Projects (\"start a project called...\") give a big piece of work its own folder, notes and memory.",
    ]),
    ("voice", "Talking out loud", "voice", [
        "Talk sends one spoken message: speak, and it's typed for you. Start Voice opens a hands-free conversation; "
        "she listens, answers out loud, and listens again.",
        "Read aloud makes her speak every reply. Voice ▾ picks her voice and lets you hear each one first.",
        "Listening uses Whisper and speaking uses Pocket TTS, both on this PC, both offline.",
    ]),
    ("gpuvoice", "Her own voice", "gpuvoice", [
        "Her own voice is cloned from a clip you give her. Record or find 10 to 20 seconds of clear speech, with "
        "no music or other voices, saved as a WAV file.",
        "View > Make her yours > Her voice: pick the clip and type exactly what is said in it. Then choose her own "
        "voice in the Voice menu. It needs about 3 GB of graphics memory beside her chat model; on smaller cards she "
        "falls back to a Pocket voice by herself.",
    ]),
    ("pictures", "Pictures", "pictures", [
        "Ask in chat: \"send me a photo of you at the beach\", \"draw a castle at sunset\". Pictures of her use her "
        "look; pictures of anything else don't. \"In the Harbor Print style\" (or the Style ▾ pill) picks a style.",
        "Exact sizes: \"a 4K wallpaper\", \"2500 x 625\", \"in 21:9\".",
        "Studio > Pictures gives you every control: text-to-image, picture-to-picture, inpainting, sizes, seeds, "
        "LoRA stacks, presets and Edit mode (\"make her hair red\", \"put her in this room\").",
        "Every picture lands in the Gallery, where you can favorite, rename, multi-select, set as wallpaper or "
        "delete them.",
    ]),
    ("edits", "Photo edits", "pictures", [
        "Send or pick a picture and say what to change: \"make it darker\", \"remove the background\", \"upscale 2x\", "
        "\"black and white\", \"remove the man on the left\". The original is never changed; the edit is a new picture.",
        "\"Generate prompt\" on a dropped picture writes a detailed prompt describing it, to remake or vary it.",
    ]),
    ("face", "Giving her a face", "training", [
        "Words alone give her a similar look each time. For the same face in every picture, train her look:",
        "1. Gather 15 to 40 pictures of the face you want (different angles, lighting and outfits, one person each). "
        "Put them in one folder.",
        "2. Open Studio > Train, drop the folder, name it after her, and choose Character. Normal takes about 35 "
        "minutes on a 16 GB card. She captions the pictures and trains by herself, offline.",
        "3. When it's done, Studio shows two test pictures. If they look right, open View > Make her yours > Her look "
        "and pick the new LoRA as her identity. From then on every picture of her uses that face.",
        "Styles work the same way: choose Style instead of Character and it appears in every style picker.",
        "You can also add LoRAs you download: Studio > Pictures > Add a LoRA, or say \"/lora add\" in chat.",
    ]),
    ("video", "Video", "video", [
        "\"/video she turns and smiles\" animates your latest picture. Add a length (\"10 seconds\", up to a minute) "
        "and \"fast\" or \"quality\". Fast takes a few minutes; quality takes longer and looks better.",
        "Studio > Video gives every control: start picture, motion, length, seed and Keep face.",
        "Video uses the whole graphics card, so chat waits while a clip renders.",
    ]),
    ("studio3d", "3D Studio", "studio3d", [
        "Studio > 3D turns a picture into a textured 3D model. Pick a picture, choose Fast or Detailed, and open the "
        "result in the built-in viewer or in Blender.",
        "Characters can be auto-rigged so they can be posed and animated (experimental on RTX 50-series cards).",
    ]),
    ("sound", "Music and sound effects", "sound", [
        "Studio > Sound: describe a song (genre, mood, instruments, lyrics) and she composes it with ACE-Step. "
        "Sound effects (\"rain on a tin roof\") use AudioLDM 2.",
        "Finished songs can go straight into her Music player.",
    ]),
    ("music", "Music", "core", [
        "The Music button opens her music player. Point it at your music folder; it shows albums, artists and "
        "playlists, with synced lyrics when the song has them.",
        "Ask her to play, pause, skip or find a song in chat. With Pictures installed she can redraw album covers "
        "with herself in them (album ⋯ menu).",
    ]),
    ("tales", "Tales", "core", [
        "Tales is a solo story RPG where she is the storyteller and (with Pictures installed) draws every scene.",
        "Pick or create a hero, pick a genre and a mode (Story, Game or Challenge) and play by typing what your "
        "hero does. Put notes to the storyteller in (brackets). Finished tales become comic books.",
    ]),
    ("books", "Books", "core", [
        "Books writes light novels and draws manga with you: give her a premise and characters, then write chapter "
        "by chapter with notes for each. Export to PDF or EPUB.",
    ]),
    ("hub", "The Hub", "core", [
        "The Hub is her tool center: system and GPU meters, Windows and app updates, audio and display settings, "
        "games library, news, backups and the phone app. It opens from the Start menu or her tray icon.",
        "Backups: Hub > Settings > Backups, or \"/backup\" in chat. \"/restore\" brings an older one back.",
    ]),
    ("phone", "On your phone", "core", [
        "She can run as a private web app on your phone. In the Hub, open Phone and follow the steps: it uses "
        "Tailscale (free) so only your own devices can reach her.",
        "Sign in on the phone with the code the PC page shows, then add it to your home screen.",
    ]),
    ("wallpaper", "Wallpaper mode", "core", [
        "Right-click any picture > Set as wallpaper. Favorites can rotate as your desktop wallpaper on a timer "
        "(Gallery > Wallpaper). She makes each picture fit your screen exactly.",
    ]),
    ("coding", "Coding and building things", "coding", [
        "Ask her to build something real (\"make a snake game in C:\\Games\\snake\") or fix code. She switches to her "
        "coding model, writes the files, tests them, and shows you what changed.",
        "She can also improve herself: tell her what's wrong with one of her own features. Every change is saved "
        "first, and \"/undo\" puts it back.",
    ]),
    ("features", "Adding features and updates", None, [
        "View > Features shows what's installed and adds anything else; it downloads only what that feature needs, "
        "from where its makers publish it.",
        "View > Check for updates gets new versions of the app when they come out. Updates never touch your chats, "
        "memories, pictures or settings.",
    ]),
]


def _installed():
    try:
        data = json.loads((ROOT / "custom/jaeger-features.json").read_text(encoding="utf-8"))
        return set(data.get("installed", {})) | {"core"}
    except (OSError, ValueError):
        return {"core", "chat"}


def _fill(text):
    return text.replace("{name}", brand.name()).replace("{you}", brand.partner() or "you")


def _window(master, title, size="760x620"):
    top = tk.Toplevel(master, bg=BG)
    top.title(title)
    top.geometry(size)
    top.transient(master)
    try:
        top.iconbitmap(str(ROOT / "assets/maeve.ico"))
    except tk.TclError:
        pass
    return top


def _label(parent, text, size=11, bold=False, color=TEXT, wrap=640):
    return tk.Label(parent, text=text, bg=parent["bg"], fg=color, justify="left", anchor="w", wraplength=wrap,
                    font=("Segoe UI", size, "bold" if bold else "normal"))


def _button(parent, text, command, primary=False):
    return tk.Button(parent, text=text, command=command, relief="flat", cursor="hand2", padx=14, pady=6,
                     bg=ACCENT if primary else PANEL, fg=BG if primary else TEXT, activebackground=ACCENT,
                     activeforeground=BG, font=("Segoe UI", 10, "bold"), bd=0, highlightthickness=1,
                     highlightbackground=ACCENT)


# ---------------------------------------------------------------- tutorials

def open_tutorials(master, start="start"):
    top = _window(master, "Tutorials")
    installed = _installed()
    shown = [item for item in TUTORIALS if item[2] is None or item[2] in installed]
    side = tk.Frame(top, bg=PANEL, width=220)
    side.pack(side="left", fill="y")
    body = tk.Frame(top, bg=BG)
    body.pack(side="left", fill="both", expand=True, padx=22, pady=18)

    def show(index):
        for child in body.winfo_children():
            child.destroy()
        key, title, _, paragraphs = shown[index]
        _label(body, _fill(title), 17, True, ACCENT).pack(anchor="w", pady=(0, 12))
        for paragraph in paragraphs:
            _label(body, _fill(paragraph), 11, wrap=470).pack(anchor="w", pady=(0, 10))
        row = tk.Frame(body, bg=BG)
        row.pack(side="bottom", fill="x")
        if index > 0:
            _button(row, "‹ Back", lambda: show(index - 1)).pack(side="left")
        if index < len(shown) - 1:
            _button(row, "Next ›", lambda: show(index + 1), primary=True).pack(side="right")
        seen = brand.settings().get("tutorials_seen") or []
        if key not in seen:
            brand.save(tutorials_seen=seen + [key])

    for number, (key, title, _, _) in enumerate(shown):
        tk.Button(side, text=_fill(title), anchor="w", relief="flat", bg=PANEL, fg=TEXT, activebackground=BG,
                  activeforeground=ACCENT, font=("Segoe UI", 10), padx=12, pady=5, bd=0, cursor="hand2",
                  highlightthickness=0,
                  command=lambda n=number: show(n)).pack(fill="x")
    show(next((n for n, item in enumerate(shown) if item[0] == start), 0))
    return top


def attach(master):
    """F1 opens the tutorials; the first launch opens the welcome guide (setup already asked her name and colors)."""
    master.bind_all("<F1>", lambda _event: open_tutorials(master))
    if "start" not in (brand.settings().get("tutorials_seen") or []):
        master.after(2500, lambda: open_tutorials(master))


# ---------------------------------------------------------------- make her yours

def open_make_her_yours(master):
    top = _window(master, "Make her yours", "720x700")
    data = brand.settings()
    style = ttk.Style(top)
    try:
        style.theme_use("clam")
    except tk.TclError:
        pass
    style.configure("Jaeger.TNotebook", background=BG, borderwidth=0, tabmargins=(0, 0, 0, 0))
    style.configure("Jaeger.TNotebook.Tab", background=PANEL, foreground=MUTED, padding=(14, 6),
                    borderwidth=0, font=("Segoe UI", 10, "bold"))
    style.map("Jaeger.TNotebook.Tab", background=[("selected", BG)], foreground=[("selected", ACCENT)])
    style.configure("Jaeger.TCombobox", fieldbackground=PANEL, background=PANEL, foreground=TEXT, arrowcolor=ACCENT)
    style.map("Jaeger.TCombobox", fieldbackground=[("readonly", PANEL)], foreground=[("readonly", TEXT)])
    notebook = ttk.Notebook(top, style="Jaeger.TNotebook")
    notebook.pack(fill="both", expand=True, padx=10, pady=10)

    # Who she is
    who = tk.Frame(notebook, bg=BG, padx=18, pady=14)
    notebook.add(who, text="Who she is")
    name_var = tk.StringVar(master=top, value=data["name"])
    you_var = tk.StringVar(master=top, value=data["partner"])
    _label(who, "Her name", 11, True).pack(anchor="w")
    tk.Entry(who, textvariable=name_var, font=("Segoe UI", 11), bg=PANEL, fg=TEXT, insertbackground=TEXT,
             relief="flat").pack(fill="x", pady=(2, 10))
    _label(who, "Your name (what she calls you)", 11, True).pack(anchor="w")
    tk.Entry(who, textvariable=you_var, font=("Segoe UI", 11), bg=PANEL, fg=TEXT, insertbackground=TEXT,
             relief="flat").pack(fill="x", pady=(2, 10))
    _label(who, "Personality", 11, True).pack(anchor="w")
    personality = tk.StringVar(master=top, value=data["personality"])
    for key, (title, blurb, _) in brand.ARCHETYPES.items():
        tk.Radiobutton(who, text=f"{title}: {blurb}", variable=personality, value=key, bg=BG, fg=TEXT, highlightthickness=0,
                       selectcolor=PANEL, activebackground=BG, activeforeground=ACCENT, anchor="w",
                       font=("Segoe UI", 10)).pack(fill="x")
    _label(who, "Your own personality for her (used when Custom is picked)", 10, color=MUTED).pack(anchor="w", pady=(8, 0))
    custom = tk.Text(who, height=5, wrap="word", font=("Segoe UI", 10), bg=PANEL, fg=TEXT, insertbackground=TEXT,
                     relief="flat")
    custom.insert("1.0", data.get("custom_personality") or "")
    custom.pack(fill="x")

    # Her look
    looks = tk.Frame(notebook, bg=BG, padx=18, pady=14)
    notebook.add(looks, text="Her look")
    _label(looks, "Describe her in words. Every picture of her uses this.", 11, True).pack(anchor="w")
    look = tk.Text(looks, height=5, wrap="word", font=("Segoe UI", 10), bg=PANEL, fg=TEXT, insertbackground=TEXT,
                   relief="flat")
    look.insert("1.0", data.get("look") or "")
    look.pack(fill="x", pady=(4, 14))
    _label(looks, "Her face (an identity LoRA you trained in Studio > Train or added yourself)", 11, True).pack(anchor="w")
    loras = ROOT / "runtime/krea2/ComfyUI_windows_portable/ComfyUI/models/loras"
    choices = ["(none: words only)"] + sorted(path.name for path in loras.glob("*.safetensors")
                                              if not path.name.startswith(("krea2_general_edit", "krea2_identity_edit",
                                                                           "krea2-depth")))
    lora_var = tk.StringVar(master=top, value=data.get("identity_lora") or choices[0])
    ttk.Combobox(looks, textvariable=lora_var, values=choices, state="readonly", style="Jaeger.TCombobox").pack(fill="x", pady=(4, 6))
    trigger_var = tk.StringVar(master=top, value=data.get("trigger") or "jaegerchar")
    _label(looks, "Its trigger word", 10, color=MUTED).pack(anchor="w")
    tk.Entry(looks, textvariable=trigger_var, font=("Segoe UI", 10), bg=PANEL, fg=TEXT, insertbackground=TEXT,
             relief="flat").pack(fill="x")
    _button(looks, "How to give her a face", lambda: open_tutorials(master, "face")).pack(anchor="w", pady=14)

    # Colors
    colors = tk.Frame(notebook, bg=BG, padx=18, pady=14)
    notebook.add(colors, text="Colors")
    theme = tk.StringVar(master=top, value=data["theme"])
    for key, (title, _, _, swatch) in brand.THEMES.items():
        row = tk.Frame(colors, bg=BG)
        row.pack(fill="x", pady=3)
        tk.Canvas(row, width=26, height=26, bg=swatch, highlightthickness=0).pack(side="left", padx=(0, 10))
        tk.Radiobutton(row, text=title, variable=theme, value=key, bg=BG, fg=TEXT, selectcolor=PANEL, highlightthickness=0,
                       activebackground=BG, font=("Segoe UI", 11)).pack(side="left")
    _label(colors, "Colors apply fully after she restarts.", 10, color=MUTED).pack(anchor="w", pady=10)

    # Her voice
    voice = tk.Frame(notebook, bg=BG, padx=18, pady=14)
    notebook.add(voice, text="Her voice")
    _label(voice, "Her own voice comes from a 10 to 20 second WAV clip of clear speech (needs the Her own voice "
                  "feature). Type exactly what is said in the clip.", 11).pack(anchor="w")
    clip_var = tk.StringVar(master=top, value="")
    words = tk.Text(voice, height=4, wrap="word", font=("Segoe UI", 10), bg=PANEL, fg=TEXT, insertbackground=TEXT,
                    relief="flat")

    def pick_clip():
        chosen = filedialog.askopenfilename(parent=top, filetypes=[("WAV audio", "*.wav")])
        if chosen:
            clip_var.set(chosen)

    _button(voice, "Choose clip…", pick_clip).pack(anchor="w", pady=8)
    tk.Label(voice, textvariable=clip_var, bg=BG, fg=MUTED, font=("Segoe UI", 9)).pack(anchor="w")
    _label(voice, "Words in the clip", 10, color=MUTED).pack(anchor="w", pady=(8, 0))
    words.pack(fill="x")

    def save_all():
        clip = clip_var.get().strip()
        if clip:
            spoken = words.get("1.0", "end").strip()
            if not spoken:
                messagebox.showinfo("Her voice", "Type the words spoken in the clip first.", parent=top)
                return
            folder = ROOT / "runtime/maeve-voice/maeve-voice"
            folder.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(clip, folder / "reference.wav")
            shutil.copyfile(clip, folder / "original-pick.wav")
            (folder / "reference.txt").write_text(spoken + "\n", encoding="utf-8")
            if not (folder / "voice.json").is_file():
                (folder / "voice.json").write_text(json.dumps({"min_vram_gb": 12}) + "\n", encoding="utf-8")
        chosen_lora = lora_var.get()
        brand.save(name=name_var.get().strip() or "JaegerAI", partner=you_var.get().strip(),
                   personality=personality.get(), custom_personality=custom.get("1.0", "end").strip(),
                   look=look.get("1.0", "end").strip(), theme=theme.get(),
                   identity_lora="" if chosen_lora.startswith("(") else chosen_lora,
                   trigger=trigger_var.get().strip() or "jaegerchar")
        messagebox.showinfo("Make her yours", "Saved. Restart her to see every change everywhere.", parent=top)
        top.destroy()

    row = tk.Frame(top, bg=BG)
    row.pack(fill="x", padx=12, pady=(0, 12))
    _button(row, "Save", save_all, primary=True).pack(side="right")
    _button(row, "Cancel", top.destroy).pack(side="right", padx=8)
    return top


# ---------------------------------------------------------------- features and updates

def _python():
    found = sorted((ROOT / "ai-toolkit/.uv/python").glob("cpython-3.12.*-windows-x86_64-none/python.exe"))
    return found[-1] if found else Path(sys.executable)


def scroll_area(parent, bg=BG):
    """A vertically scrolling frame (mouse wheel too). Returns the inner frame."""
    outer = tk.Frame(parent, bg=bg)
    canvas = tk.Canvas(outer, bg=bg, highlightthickness=0, bd=0)
    bar = tk.Scrollbar(outer, orient="vertical", command=canvas.yview, bg=PANEL, troughcolor=bg,
                       activebackground=ACCENT, relief="flat", bd=0, highlightthickness=0)
    inner = tk.Frame(canvas, bg=bg)
    window = canvas.create_window(0, 0, window=inner, anchor="nw")
    inner.bind("<Configure>", lambda _e: canvas.configure(scrollregion=canvas.bbox("all")))
    canvas.bind("<Configure>", lambda e: canvas.itemconfigure(window, width=e.width))
    canvas.configure(yscrollcommand=bar.set)
    canvas.pack(side="left", fill="both", expand=True)
    bar.pack(side="right", fill="y")

    def wheel(event):
        if str(event.widget).startswith(str(outer)):
            canvas.yview_scroll(-1 if (event.delta > 0 or event.num == 4) else 1, "units")
    for sequence in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
        outer.bind_all(sequence, wheel, add="+")
    outer.inner = inner
    return outer


def feature_picker(parent, hardware, installed=(), preselect=None, on_change=None):
    """Checkboxes for every feature, greyed when this PC can't run it, with a Standard / Smaller choice where the
    original PC's models are too big for this one. Returns (chosen {id: BooleanVar}, variants {id: StringVar})."""
    import jaeger_catalog as catalog

    chosen, variants = {}, {}
    preselect = set(preselect or ())
    for key in catalog.ORDER:
        item = catalog.FEATURES[key]
        ok, note = catalog.check(key, hardware)
        forced = item.get("always") or key in installed
        row = tk.Frame(parent, bg=BG)
        row.pack(fill="x", padx=4, pady=3)
        var = tk.BooleanVar(master=parent, value=forced or (ok and key in preselect))
        chosen[key] = var
        text = f"{item['title']}  (about {item['size']:.0f} GB)"
        if key in installed:
            text += "  ✓ installed"
        elif item.get("always"):
            text += "  always included"
        box = tk.Checkbutton(row, text=text, variable=var, state="disabled" if forced or not ok else "normal",
                             bg=BG, fg=TEXT, selectcolor=PANEL, activebackground=BG, activeforeground=ACCENT,
                             disabledforeground=MUTED, font=("Segoe UI", 10, "bold"), anchor="w",
                             highlightthickness=0, bd=0, command=on_change)
        box.pack(fill="x")
        _label(row, item["blurb"] + (f"  {note}" if note else ""), 9, color=MUTED, wrap=600).pack(anchor="w", padx=24)
        options = catalog.variant_options(key, hardware) if ok and key not in installed else []
        if options:
            labels = dict(options)
            default = catalog.default_variant(key, hardware)
            choice = tk.StringVar(master=parent, value=default)
            variants[key] = choice
            line = tk.Frame(row, bg=BG)
            line.pack(anchor="w", padx=24, pady=(2, 0))
            tk.Label(line, text="Version:", bg=BG, fg=MUTED, font=("Segoe UI", 9)).pack(side="left")
            for value, label in options:
                suffix = "  (recommended)" if value == default else ""
                tk.Radiobutton(line, text=label + suffix, value=value, variable=choice, bg=BG, fg=TEXT,
                               selectcolor=PANEL, activebackground=BG, activeforeground=ACCENT,
                               font=("Segoe UI", 9), highlightthickness=0, bd=0,
                               command=on_change).pack(side="left", padx=(8, 0))
            if default == "small":
                _label(row, "The original PC's version would run slowly here, so the smaller one is picked. "
                            "It looks and acts the same, a little less sharp.", 9, color=ACCENT, wrap=600).pack(
                    anchor="w", padx=24)
            del labels
    return chosen, variants


def open_features(master):
    import jaeger_setup as setup

    top = _window(master, "Features", "760x720")
    hardware = setup.hardware()
    _label(top, f"This PC: {hardware['gpu'] or 'no NVIDIA graphics card found'}, {hardware['vram']:.0f} GB graphics "
                f"memory, {hardware['ram']:.0f} GB RAM, {setup.disk_free_gb(ROOT):.0f} GB free", 10,
           color=MUTED).pack(anchor="w", padx=16, pady=(12, 6))
    installed = _installed()
    bottom = tk.Frame(top, bg=BG)
    bottom.pack(side="bottom", fill="x")
    area = scroll_area(top)
    area.pack(fill="both", expand=True, padx=12)
    chosen, variants = feature_picker(area.inner, hardware, installed)
    status = tk.StringVar(master=top, value="")
    tk.Label(bottom, textvariable=status, bg=BG, fg=ACCENT, font=("Segoe UI", 9), anchor="w",
             wraplength=520, justify="left").pack(side="left", fill="x", expand=True, padx=16)

    def add():
        wanted = [key for key, var in chosen.items() if var.get() and key not in installed]
        if not wanted:
            status.set("Tick a feature that isn't installed yet.")
            return
        args = [f"{key}:{variants[key].get()}" if key in variants else key for key in wanted]
        subprocess.Popen([str(_python()), "-X", "utf8", str(ROOT / "jaeger_setup.py"), *args],
                         cwd=str(ROOT), creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0))
        status.set(f"Installing in its own window. You can keep chatting; restart her when it finishes. "
                   f"Details go to {ROOT / 'data/install.log'}.")

    _button(bottom, "Install the checked features", add, primary=True).pack(side="right", padx=16, pady=12)
    return top


def check_updates(master):
    import jaeger_update

    def work():
        try:
            found = jaeger_update.check()
        except Exception as error:  # noqa: BLE001 - shown to the user
            master.after(0, lambda: messagebox.showinfo("Updates", f"Couldn't check for updates: {error}"))
            return
        if not found:
            master.after(0, lambda: messagebox.showinfo("Updates", f"{brand.name()} is up to date."))
            return

        def ask():
            if messagebox.askyesno("Update available", f"Version {found['version']} is out "
                                   f"(you have {jaeger_update.current_version()}).\n\n{found.get('notes', '')[:600]}"
                                   "\n\nUpdate now? Your chats, memories, pictures and settings stay as they are."):
                threading.Thread(target=lambda: _apply(found), daemon=True).start()

        master.after(0, ask)

    def _apply(found):
        try:
            jaeger_update.apply(found)
            master.after(0, lambda: messagebox.showinfo("Updates", "Updated. Restart her to use the new version."))
        except Exception as error:  # noqa: BLE001
            master.after(0, lambda: messagebox.showerror("Updates", f"The update failed: {error}"))

    threading.Thread(target=work, daemon=True).start()
