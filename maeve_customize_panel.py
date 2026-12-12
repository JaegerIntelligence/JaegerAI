"""Customize Maeve window: instructions, skills and settings without editing files by hand."""
import jaeger_brand as _jaeger_brand; _jaeger_brand.install()  # JaegerAI: her name and colors

import json
import os
import re
import shutil
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog

import maeve_config

APPROVABLE = (("write_file", "Write new files"), ("edit_file", "Edit files"), ("run_command", "Run commands"))
INSTRUCTION_FILES = (
    ("Both profiles", "instructions.md"),
    ("Personal only", "instructions-personal.md"),
    ("Professional only", "instructions-professional.md"),
)
TEMPLATE_NOTE = ("Text you write here is added to Maeve's instructions. Lines inside <!-- --> comments are ignored. "
                 "Changes apply to your next message.")


class CustomizePanel:
    def __init__(self, chat):
        self.chat = chat
        WINDOW, _, SURFACE, INPUT, BORDER, GOLD, TEXT, MUTED, ACCENT = chat.colors
        self.c = dict(window=WINDOW, surface=SURFACE, input=INPUT, border=BORDER, gold=GOLD, text=TEXT, muted=MUTED,
                      accent=ACCENT)
        self.window = tk.Toplevel(chat.root, bg=WINDOW)
        self.window.title("Customize Maeve")
        self.window.geometry("900x720")
        self.window.minsize(640, 480)
        self.window.transient(chat.root)
        family = chat.family
        self.family = family
        header = tk.Frame(self.window, bg=WINDOW, padx=18, pady=12)
        header.pack(fill="x")
        tk.Label(header, text="Customize Maeve", bg=WINDOW, fg=GOLD, font=(chat.display_family, 17, "bold")).pack(side="left")
        self.tabs = tk.Frame(header, bg=WINDOW)
        self.tabs.pack(side="right")
        footer = tk.Frame(self.window, bg=WINDOW, padx=18, pady=10)
        footer.pack(side="bottom", fill="x")
        self.body = tk.Frame(self.window, bg=SURFACE, highlightthickness=1, highlightbackground=BORDER)
        self.body.pack(fill="both", expand=True, padx=18)
        self.status = tk.StringVar(value=TEMPLATE_NOTE)
        tk.Label(footer, textvariable=self.status, bg=WINDOW, fg=MUTED, font=(family, 10), anchor="w",
                 wraplength=560, justify="left").pack(side="left", fill="x", expand=True)
        self.button(footer, "Open folder", lambda: os.startfile(maeve_config.CUSTOM)).pack(side="right")
        self.pages = {}
        self.tab_buttons = {}
        for name, builder in (("Instructions", self.build_instructions), ("Skills", self.build_skills),
                              ("Settings", self.build_settings), ("Save folders", self.build_save_folders)):
            frame = tk.Frame(self.body, bg=SURFACE, padx=16, pady=14)
            builder(frame)
            self.pages[name] = frame
            self.tab_buttons[name] = self.button(self.tabs, name, lambda name=name: self.show(name))
            self.tab_buttons[name].pack(side="left", padx=(6, 0))
        self.show("Instructions")
        self.window.update_idletasks()
        root = chat.root
        x = root.winfo_rootx() + max(0, (root.winfo_width() - self.window.winfo_width()) // 2)
        y = max(0, root.winfo_rooty() - 40)
        self.window.geometry(f"+{x}+{y}")

    # ----- helpers -----
    def button(self, parent, label, command, primary=False):
        c = self.c
        return tk.Button(parent, text=label, command=command, bg=c["accent"] if primary else c["input"],
                         fg=c["window"] if primary else c["text"], activebackground=c["accent"],
                         activeforeground=c["window"], relief="flat", padx=12, pady=4, cursor="hand2",
                         font=(self.family, 10, "bold"), highlightthickness=1, highlightbackground=c["border"])

    def label(self, parent, text, *, muted=False, bold=False, **pack):
        widget = tk.Label(parent, text=text, bg=self.c["surface"], fg=self.c["muted" if muted else "text"],
                          font=(self.family, 10 if muted else 11, "bold" if bold else "normal"), anchor="w",
                          justify="left", wraplength=760)
        widget.pack(fill="x", **pack)
        return widget

    def editor(self, parent):
        c = self.c
        frame = tk.Frame(parent, bg=c["surface"])
        frame.pack(fill="both", expand=True, pady=(8, 8))
        scroll = tk.Scrollbar(frame)
        scroll.pack(side="right", fill="y")
        text = tk.Text(frame, wrap="word", bg=c["input"], fg=c["text"], insertbackground=c["text"], relief="flat",
                       font=("Consolas", 11), padx=10, pady=8, undo=True, yscrollcommand=scroll.set,
                       highlightthickness=1, highlightbackground=c["border"], highlightcolor=c["accent"])
        text.pack(fill="both", expand=True)
        scroll.config(command=text.yview)
        return text

    def show(self, name):
        for key, frame in self.pages.items():
            frame.pack_forget()
            self.tab_buttons[key].configure(bg=self.c["accent"] if key == name else self.c["input"],
                                            fg=self.c["window"] if key == name else self.c["text"])
        self.pages[name].pack(fill="both", expand=True)

    # ----- save folders (maeve_outputs) -----
    def build_save_folders(self, frame):
        import maeve_outputs

        self.label(frame, "Where Maeve saves what she makes", bold=True)
        self.label(frame, "Pick a folder on any drive for each kind. Maeve keeps her own named folders inside it, so "
                   "profiles and Studio tabs never mix. If the drive is unplugged, new files go to MaeveAI\\outputs "
                   "and she tells you. Galleries, Studio and phone Maeve show files from every folder ever used. "
                   "This choice is for this PC only (the laptop keeps its own).", muted=True, pady=(2, 10))
        self.save_rows = tk.Frame(frame, bg=self.c["surface"])
        self.save_rows.pack(fill="x")
        self.refresh_save_folders()

    def refresh_save_folders(self):
        import maeve_outputs

        for child in self.save_rows.winfo_children():
            child.destroy()
        c = self.c
        for row in maeve_outputs.status():
            box = tk.Frame(self.save_rows, bg=c["surface"], pady=6, highlightthickness=1,
                           highlightbackground=c["border"], padx=10)
            box.pack(fill="x", pady=4)
            top = tk.Frame(box, bg=c["surface"])
            top.pack(fill="x")
            tk.Label(top, text=row["label"], bg=c["surface"], fg=c["gold"], font=(self.family, 11, "bold"),
                     anchor="w").pack(side="left")
            kind = row["kind"]
            if row["chosen"]:
                self.button(top, "Use MaeveAI\\outputs", lambda kind=kind: self.change_save_folder(kind, None)).pack(
                    side="right", padx=(6, 0))
            self.button(top, "Choose folder…", lambda kind=kind: self.change_save_folder(kind, "pick"),
                        primary=True).pack(side="right")
            if row["chosen"] and row["old_files"]:
                mover = self.button(top, f"Move {row['old_files']:,} older files here",
                                    lambda kind=kind, count=row["old_files"]: self.move_old_outputs(kind, count))
                if maeve_outputs.moving(kind):
                    mover.configure(text="Moving…", state="disabled")
                mover.pack(side="right", padx=(0, 6))
            if not row["chosen"]:
                where = "MaeveAI\\outputs (the usual place)"
            elif row["available"]:
                where = row["chosen"]
            else:
                where = f"{row['chosen']} isn't available now, so new files go to MaeveAI\\outputs until it's back."
            tk.Label(box, text=where, bg=c["surface"], fg=c["text"], font=(self.family, 10), anchor="w",
                     justify="left", wraplength=760).pack(fill="x", pady=(4, 0))
            detail = "   ".join(str(path) for path in row["saving_to"].values())
            tk.Label(box, text="New files: " + detail, bg=c["surface"], fg=c["muted"], font=(self.family, 9),
                     anchor="w", justify="left", wraplength=760).pack(fill="x")

    def change_save_folder(self, kind, choice):
        import maeve_outputs

        if choice == "pick":
            start = maeve_outputs.chosen(kind) or os.path.expanduser("~")
            choice = filedialog.askdirectory(parent=self.window, initialdir=str(start),
                                             title=f"Where should Maeve save {maeve_outputs.KINDS[kind]['label'].lower()}?")
            if not choice:
                return
        try:
            path = maeve_outputs.set_folder(kind, choice)
        except maeve_outputs.OutputFolderError as error:
            messagebox.showerror("Save folder", str(error), parent=self.window)
            return
        label = maeve_outputs.KINDS[kind]["label"]
        self.status.set(f"{label} now save in {path}." if path else f"{label} save in MaeveAI\\outputs again.")
        self.refresh_save_folders()

    def move_old_outputs(self, kind, count):
        import maeve_outputs

        label = maeve_outputs.KINDS[kind]["label"].lower()
        if not messagebox.askyesno(
                "Move older files",
                f"Move {count:,} older {label} files into {maeve_outputs.chosen(kind)}?\n\nEach file is copied and "
                "checked byte for byte before its original is removed. Anything still being made is left where it is. "
                "Saved chats keep finding their pictures.", parent=self.window):
            return
        try:
            maeve_outputs.move_in_background(kind, done=lambda text: self.window.after(0, self.moved, text))
        except maeve_outputs.OutputFolderError as error:
            messagebox.showerror("Move older files", str(error), parent=self.window)
            return
        self.status.set(f"Moving {label}… you can keep using Maeve meanwhile.")
        self.refresh_save_folders()

    def moved(self, text):
        try:
            self.status.set(text)
            self.refresh_save_folders()
        except tk.TclError:
            pass  # the window was closed meanwhile; the chat notice still says it

    # ----- instructions -----
    def build_instructions(self, frame):
        self.label(frame, "Your instructions", bold=True)
        self.label(frame, "Like custom instructions for Claude: preferences, context about you, how you want her to "
                          "work. Maeve's personality comes from her identity file and stays as it is.", muted=True)
        row = tk.Frame(frame, bg=self.c["surface"])
        row.pack(fill="x", pady=(8, 0))
        self.instruction_choice = tk.StringVar(value=INSTRUCTION_FILES[0][1])
        for label, file in INSTRUCTION_FILES:
            tk.Radiobutton(row, text=label, value=file, variable=self.instruction_choice, command=self.load_instructions,
                           bg=self.c["surface"], fg=self.c["text"], selectcolor=self.c["input"],
                           activebackground=self.c["surface"], activeforeground=self.c["gold"],
                           font=(self.family, 10)).pack(side="left", padx=(0, 12))
        self.button(frame, "Save instructions", self.save_instructions, primary=True).pack(side="bottom", anchor="e")
        self.instructions = self.editor(frame)
        self.load_instructions()

    def load_instructions(self):
        path = maeve_config.CUSTOM / self.instruction_choice.get()
        try:
            text = path.read_text(encoding="utf-8-sig")
        except OSError:
            text = ""
        visible = re.sub(r"<!--.*?-->\s*", "", text, flags=re.S).strip()
        self.instructions.delete("1.0", "end")
        self.instructions.insert("1.0", visible)
        self.instructions.edit_reset()

    def save_instructions(self):
        path = maeve_config.CUSTOM / self.instruction_choice.get()
        path.parent.mkdir(parents=True, exist_ok=True)
        text = self.instructions.get("1.0", "end-1c").strip()
        path.write_text((text + "\n") if text else "", encoding="utf-8")
        self.status.set(f"Saved {path.name}. Maeve uses it from your next message.")

    # ----- skills -----
    def build_skills(self, frame):
        self.label(frame, "Skills", bold=True)
        self.label(frame, "Know-how Maeve loads when a task fits: a workflow, a checklist, facts about a project. "
                          "The description tells her when to use it.", muted=True)
        split = tk.Frame(frame, bg=self.c["surface"])
        split.pack(fill="both", expand=True, pady=(8, 0))
        left = tk.Frame(split, bg=self.c["surface"])
        left.pack(side="left", fill="y", padx=(0, 12))
        self.skill_list = tk.Listbox(left, width=24, bg=self.c["input"], fg=self.c["text"], relief="flat",
                                     selectbackground=self.c["accent"], selectforeground=self.c["window"],
                                     font=(self.family, 11), highlightthickness=1,
                                     highlightbackground=self.c["border"], exportselection=False)
        self.skill_list.pack(fill="y", expand=True)
        self.skill_list.bind("<<ListboxSelect>>", lambda _event: self.load_skill())
        buttons = tk.Frame(left, bg=self.c["surface"])
        buttons.pack(fill="x", pady=(8, 0))
        self.button(buttons, "New", self.new_skill).pack(side="left")
        self.button(buttons, "Delete", self.delete_skill).pack(side="left", padx=(6, 0))
        right = tk.Frame(split, bg=self.c["surface"])
        right.pack(side="left", fill="both", expand=True)
        self.label(right, "Description (when should Maeve use this?)", muted=True)
        self.skill_description = tk.Entry(right, bg=self.c["input"], fg=self.c["text"], relief="flat",
                                          insertbackground=self.c["text"], font=(self.family, 11),
                                          highlightthickness=1, highlightbackground=self.c["border"])
        self.skill_description.pack(fill="x", pady=(4, 0), ipady=4)
        self.button(right, "Save skill", self.save_skill, primary=True).pack(side="bottom", anchor="e")
        self.skill_body = self.editor(right)
        self.refresh_skills()

    def refresh_skills(self, select=None):
        self.skill_names = list(maeve_config.skills())
        self.skill_list.delete(0, "end")
        for name in self.skill_names:
            self.skill_list.insert("end", name)
        if select in self.skill_names:
            index = self.skill_names.index(select)
            self.skill_list.selection_set(index)
            self.load_skill()
        elif not self.skill_names:
            self.skill_body.delete("1.0", "end")
            self.skill_body.insert("1.0", "No skills yet. Press New to write one.")

    def selected_skill(self):
        selection = self.skill_list.curselection()
        return self.skill_names[selection[0]] if selection else None

    def load_skill(self):
        name = self.selected_skill()
        if name is None:
            return
        description, _ = maeve_config.skills()[name]
        self.skill_description.delete(0, "end")
        self.skill_description.insert(0, description)
        self.skill_body.delete("1.0", "end")
        self.skill_body.insert("1.0", maeve_config.skill_text(name) or "")

    def new_skill(self):
        name = simpledialog.askstring("New skill", "Skill name (letters, numbers and dashes):", parent=self.window)
        if not name:
            return
        name = re.sub(r"[^a-z0-9-]+", "-", name.strip().casefold()).strip("-")
        if not name:
            return
        folder = maeve_config.SKILLS / name
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / "SKILL.md"
        if not path.exists():
            path.write_text(f"---\nname: {name}\ndescription: \n---\n", encoding="utf-8")
        self.refresh_skills(select=name)
        self.skill_description.focus_set()

    def save_skill(self):
        name = self.selected_skill()
        if name is None:
            self.status.set("Choose or create a skill first.")
            return
        _, path = maeve_config.skills()[name]
        description = " ".join(self.skill_description.get().split())
        body = self.skill_body.get("1.0", "end-1c").strip()
        path.write_text(f"---\nname: {name}\ndescription: {description}\n---\n{body}\n", encoding="utf-8")
        self.status.set(f"Saved the {name} skill.")
        self.refresh_skills(select=name)

    def delete_skill(self):
        name = self.selected_skill()
        if name is None:
            return
        _, path = maeve_config.skills()[name]
        if messagebox.askyesno("Delete skill", f"Delete the {name} skill?", parent=self.window):
            shutil.rmtree(path.parent, ignore_errors=True)
            self.status.set(f"Deleted {name}.")
            self.refresh_skills()

    # ----- settings -----
    def build_settings(self, frame):
        canvas = tk.Canvas(frame, bg=self.c["surface"], highlightthickness=0)
        scroll = tk.Scrollbar(frame, command=canvas.yview)
        inner = tk.Frame(canvas, bg=self.c["surface"])
        inner.bind("<Configure>", lambda _event: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.create_window((0, 0), window=inner, anchor="nw")
        canvas.configure(yscrollcommand=scroll.set)
        wheel = lambda event: canvas.yview_scroll(int(-event.delta / 120), "units")
        canvas.bind("<Enter>", lambda _event: canvas.bind_all("<MouseWheel>", wheel))
        canvas.bind("<Leave>", lambda _event: canvas.unbind_all("<MouseWheel>"))
        scroll.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)
        saved = maeve_config.settings()
        agent = saved["agent"]
        sampling = saved["chat_options"]
        self.fields = {}

        def section(title):
            tk.Label(inner, text=title, bg=self.c["surface"], fg=self.c["gold"], font=(self.family, 12, "bold"),
                     anchor="w").grid(column=0, columnspan=3, sticky="w", pady=(14, 4))

        def row(key, label, value, help_text="", kind="entry", choices=()):
            r = inner.grid_size()[1]
            tk.Label(inner, text=label, bg=self.c["surface"], fg=self.c["text"], font=(self.family, 10),
                     anchor="w").grid(row=r, column=0, sticky="w", padx=(0, 12), pady=3)
            if kind == "check":
                var = tk.BooleanVar(value=bool(value))
                widget = tk.Checkbutton(inner, variable=var, bg=self.c["surface"], selectcolor=self.c["input"],
                                        activebackground=self.c["surface"])
            elif kind == "choice":
                var = tk.StringVar(value=str(value))
                widget = tk.OptionMenu(inner, var, *choices)
                widget.configure(bg=self.c["input"], fg=self.c["text"], relief="flat", highlightthickness=0,
                                 activebackground=self.c["accent"], font=(self.family, 10))
            else:
                var = tk.StringVar(value="" if value is None else str(value))
                widget = tk.Entry(inner, textvariable=var, width=34, bg=self.c["input"], fg=self.c["text"],
                                  insertbackground=self.c["text"], relief="flat", font=(self.family, 10),
                                  highlightthickness=1, highlightbackground=self.c["border"])
            widget.grid(row=r, column=1, sticky="w", pady=3)
            tk.Label(inner, text=help_text, bg=self.c["surface"], fg=self.c["muted"], font=(self.family, 9),
                     anchor="w", wraplength=330, justify="left").grid(row=r, column=2, sticky="w", padx=(12, 0))
            self.fields[key] = (var, kind)

        section("Speed")
        row("keep_alive", "Keep model loaded", saved["keep_alive"], "How long after a reply, e.g. 20m, 1h, or -1 for always.")
        row("prewarm", "Preload when a chat opens", saved["prewarm"], "Avoids the 15-second cold start.", "check")
        row("stream_replies", "Show replies as she writes", saved["stream_replies"], "", "check")
        row("context_size", "Context size (tokens)", saved["context_size"], "32768 is a good balance. Applies after restart.")
        section("Memory")
        row("history_turns", "Exchanges of history", saved["history_turns"], "Recent back-and-forths sent with each message.")
        row("history_chars_per_message", "Characters per message", saved["history_chars_per_message"])
        row("memory_limit", "Saved memories per message", saved["memory_limit"])
        row("auto_memory_mode", "Save memories from", saved["auto_memory_mode"],
            "always: any message. phrases: only after 'remember that' and similar.", "choice", ("always", "phrases"))
        section("Writing style (sampling)")
        for key, label in (("temperature", "Temperature"), ("top_p", "Top p"), ("top_k", "Top k"),
                           ("presence_penalty", "Presence penalty")):
            row(f"chat_options.{key}", label, sampling.get(key), "Leave blank to use the model default.")
        section("Tools")
        row("agent.enabled", "Let Maeve use tools", agent["enabled"], "Files, commands, web, screen and her own code.", "check")
        row("agent.mode", "When to use tools", agent["mode"], "auto: she decides. command: only /agent.", "choice",
            ("auto", "command"))
        row("agent.think", "Think before acting", agent["think"], "Slower but sometimes better on hard tasks.", "check")
        row("agent.web_access", "Web access", agent["web_access"], "", "check")
        row("agent.working_directory", "Starting folder", agent["working_directory"])
        row("agent.max_steps", "Max steps per task", agent["max_steps"])
        row("agent.command_timeout_seconds", "Command time limit (s)", agent["command_timeout_seconds"])
        for tool, label in APPROVABLE:
            row(f"approve.{tool}", f"{label} without asking", tool in agent["auto_approve"],
                "Off means Maeve shows you the change first.", "check")
        import maeve_watermark

        mark = maeve_watermark.settings()
        section("Watermark")
        row("watermark.enabled", "Watermark pictures and videos", mark["enabled"],
            "Your mark, small, bottom-right, on everything she makes from now on. Clean originals are kept in "
            "outputs\\watermark-originals.", "check")
        row("watermark.text", "Watermark text", mark["text"])
        save = self.button(inner, "Save settings", self.save_settings, primary=True)
        save.grid(column=0, columnspan=3, sticky="e", pady=(16, 4))

    def save_settings(self):
        try:
            current = json.loads(maeve_config.SETTINGS_PATH.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            current = {}
        settings = maeve_config._merge(maeve_config.DEFAULTS, current)
        auto = [tool for tool in settings["agent"]["auto_approve"] if tool not in dict(APPROVABLE)]
        try:
            for key, (var, kind) in self.fields.items():
                value = var.get()
                if key.startswith("watermark."):
                    continue  # saved below in custom/watermark.json
                if key.startswith("approve."):
                    if value:
                        auto.append(key.split(".", 1)[1])
                    continue
                if kind == "entry":
                    value = value.strip()
                    if key.startswith("chat_options."):
                        value = None if value == "" else (int(value) if key.endswith("top_k") else float(value))
                    elif key in ("context_size", "history_turns", "history_chars_per_message", "memory_limit",
                                 "agent.max_steps", "agent.command_timeout_seconds"):
                        value = int(value)
                target = settings
                *parents, leaf = key.split(".")
                for parent in parents:
                    target = target[parent]
                if value is None:
                    target.pop(leaf, None)
                else:
                    target[leaf] = value
        except ValueError:
            self.status.set("Use numbers for the number fields, then save again.")
            return
        settings["agent"]["auto_approve"] = auto
        maeve_config.SETTINGS_PATH.write_text(json.dumps(settings, indent=2) + "\n", encoding="utf-8")
        if "watermark.enabled" in self.fields:
            import maeve_watermark

            maeve_watermark.save(enabled=self.fields["watermark.enabled"][0].get(),
                                 text=self.fields["watermark.text"][0].get())
        self.status.set("Settings saved. They apply to your next message (context size after a restart).")
