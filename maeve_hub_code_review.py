"""Owner review and approval for a proposed Maeve or Hub source patch."""
import jaeger_brand as _jaeger_brand; _jaeger_brand.install()  # JaegerAI: her name and colors

from dataclasses import dataclass
from pathlib import Path
from queue import Empty, SimpleQueue
from threading import Thread
from time import monotonic
import tkinter as tk
from tkinter import simpledialog, ttk

from maeve_hub_code_model import MAX_TASK_LENGTH, draft_code_change
from maeve_hub_code_patch import EDITABLE_FILES, apply_patch
from maeve_hub_owner import MAX_PASSPHRASE, MIN_PASSPHRASE, configure_owner, owner_configured, verify_owner
from maeve_hub_portraits import fit_portrait as resize_portrait, portrait_budget


LABELS = {
    "maeve_workspaces.py": "Maeve · workspace pages",
    "maeve_art.py": "Maeve · portrait and decorative artwork",
    "maeve_hub_news.py": "Hub · news",
    "maeve_hub_performance.py": "Hub · performance",
}
CODE_REVIEW_ART = Path(__file__).resolve().parent / "assets/hub-art"
CODE_REVIEW_PORTRAITS = {
    profile: CODE_REVIEW_ART / f"{profile}-code-review.png" for profile in ("professional", "personal")
}


@dataclass
class DraftActivity:
    started_at: float
    finished_at: float | None = None
    diff_ready: bool = False


class CodeReviewPage:
    def __init__(self, parent, *, palette, family, display, button):
        self.colors = palette
        self.family = family
        self.display = display
        self.button = button
        self.frame = tk.Frame(parent, bg=palette["background"])
        self.events = SimpleQueue()
        self.unlocked = False
        self.prompt_open = False
        self.busy = None
        self.candidate = None
        self.draft_activity = None
        self.profile = "professional"
        self.portraits = {}
        self.illustrated = False
        self.status = tk.StringVar(master=self.frame)
        self.build()

    def label(self, parent, text, *, muted=False, **options):
        c = self.colors
        return tk.Label(parent, text=text, bg=c["background"], fg=c["muted" if muted else "ink"],
                        font=(self.family, 10), anchor="w", justify="left", **options)

    def build(self):
        c = self.colors
        self.frame.columnconfigure(0, weight=1)
        self.frame.rowconfigure(1, weight=1)
        header = tk.Frame(self.frame, bg=c["background"])
        header.grid(row=0, column=0, sticky="new", pady=(0, 8))
        tk.Label(header, text="Code review", bg=c["background"], fg=c["ink"],
                 font=(self.display, 26)).pack(side="left")
        self.lock_button = self.button(header, "Lock", self.lock)
        self.lock_button.pack(side="right")
        self.portrait = tk.Label(self.frame, bg=c["surface"], borderwidth=0, padx=0, pady=0,
                                 highlightthickness=1, highlightbackground=c["border"])
        self.content = tk.Frame(self.frame, bg=c["background"])
        self.content.grid(row=1, column=0, columnspan=2, sticky="nsew")
        self.locked_panel = tk.Frame(self.content, bg=c["background"])
        self.label(self.locked_panel, "Unlock with your owner passphrase to review changes. First-time setup is here.",
                   muted=True, wraplength=490).pack(anchor="w", pady=(6, 12))
        self.unlock_button = self.button(self.locked_panel, "Unlock code review", self.unlock, primary=True)
        self.unlock_button.pack(anchor="w")

        self.workspace = tk.Frame(self.content, bg=c["background"])
        controls = tk.Frame(self.workspace, bg=c["background"])
        controls.pack(fill="x", pady=(0, 6))
        self.target = ttk.Combobox(controls, width=32, state="readonly",
                                   values=[LABELS.get(path, path) for path in EDITABLE_FILES])
        self.target.current(0)
        self.target.pack(side="left", fill="x", expand=True, padx=(0, 8))
        self.target.bind("<<ComboboxSelected>>", lambda _event: self.discard())
        self.draft_button = self.button(controls, "Draft patch", self.draft, primary=True)
        self.draft_button.pack(side="right")

        self.task = tk.Text(self.workspace, height=2, wrap="word", bg=c["surface"], fg=c["ink"],
                            insertbackground=c["ink"], selectbackground=c["border"], padx=8, pady=6,
                            font=(self.family, 10), highlightthickness=1, highlightbackground=c["border"])
        self.task.pack(fill="x", pady=(0, 8))
        self.task.bind("<<Modified>>", self.changed_task)
        self.label(self.workspace, "Describe one change to the selected area.", muted=True).pack(
            before=self.task, anchor="w", pady=(0, 2))

        patch_box = tk.Frame(self.workspace, bg=c["surface"], highlightthickness=1,
                             highlightbackground=c["border"])
        patch_box.pack(fill="both", expand=True)
        self.patch_view = tk.Text(patch_box, wrap="none", height=4, bg=c["surface"], fg=c["ink"],
                                  state="disabled", padx=7, pady=5, font=("Consolas", 10),
                                  relief="flat", borderwidth=0, selectbackground=c["border"])
        vertical = ttk.Scrollbar(patch_box, orient="vertical", command=self.patch_view.yview)
        horizontal = ttk.Scrollbar(patch_box, orient="horizontal", command=self.patch_view.xview)
        self.patch_view.configure(yscrollcommand=vertical.set, xscrollcommand=horizontal.set)
        patch_box.columnconfigure(0, weight=1)
        patch_box.rowconfigure(0, weight=1)
        self.patch_view.grid(row=0, column=0, sticky="nsew")
        vertical.grid(row=0, column=1, sticky="ns")
        horizontal.grid(row=1, column=0, sticky="ew")
        self.patch_view.tag_configure("added", foreground="#addec2")
        self.patch_view.tag_configure("removed", foreground="#eda8b6")
        self.patch_view.tag_configure("range", foreground="#b9b7ed")

        footer = tk.Frame(self.workspace, bg=c["background"])
        footer.pack(fill="x", pady=(8, 0))
        self.apply_button = self.button(footer, "Approve and apply", self.approve, primary=True)
        self.apply_button.pack(side="right")
        self.discard_button = self.button(footer, "Discard", self.discard)
        self.discard_button.pack(side="right", padx=(0, 7))
        self.checks = tk.StringVar(master=self.frame, value="Patch and static checks appear here after drafting.")
        self.label(footer, "", muted=True, textvariable=self.checks, wraplength=319,
                   ).pack(side="left", fill="x", expand=True)
        self.status_label = self.label(self.frame, "", muted=True, textvariable=self.status, wraplength=530)
        self.status_label.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(5, 0))
        self.frame.bind("<Configure>", self.fit_layout)
        self.render()

    def set_profile(self, profile):
        if profile not in CODE_REVIEW_PORTRAITS:
            raise ValueError(f"Unknown Code Review profile: {profile}")
        if profile != self.profile:
            self.draft_activity = None
            self.profile = profile
            self.fit_portrait(self.frame.winfo_width(), self.frame.winfo_height())

    def fit_layout(self, event):
        self.status_label.configure(wraplength=max(300, event.width - 10))
        self.fit_portrait(event.width, event.height)

    def fit_portrait(self, width, height):
        if self.illustrated or width < 400:
            return
        profile = self.profile
        image = self.portraits.get((profile, 1))
        if image is None:
            try:
                image = tk.PhotoImage(master=self.frame, file=CODE_REVIEW_PORTRAITS[profile])
            except (OSError, tk.TclError):
                self.portrait.grid_remove()
                self.content.grid_configure(columnspan=2)
                return
            self.portraits[(profile, 1)] = image
        wide = width >= 900
        target = portrait_budget(width, 545, 110) if wide else 110
        photo = resize_portrait(self.frame, self.portraits, (profile,), image, target, height - 86 if wide else 82)
        self.portrait.configure(image=photo,
                                highlightbackground="#80536c" if profile == "personal" else self.colors["border"])
        self.portrait.grid(row=0, column=1, rowspan=2 if wide else 1, sticky="ne", padx=(14, 0), pady=(0, 8))
        self.content.grid_configure(columnspan=1 if wide else 2)

    def render(self):
        visible = self.workspace if self.unlocked else self.locked_panel
        hidden = self.locked_panel if self.unlocked else self.workspace
        hidden.pack_forget()
        visible.pack(fill="both", expand=True)
        can_lock = self.unlocked and self.busy in (None, "draft")
        self.lock_button.configure(state="normal" if can_lock else "disabled")
        self.unlock_button.configure(state="disabled" if self.busy else "normal")
        self.target.configure(state="disabled" if self.busy else "readonly")
        self.task.configure(state="disabled" if self.busy else "normal")
        self.draft_button.configure(state="normal" if self.unlocked and not self.busy else "disabled")
        review_state = "normal" if self.unlocked and self.candidate is not None and not self.busy else "disabled"
        self.apply_button.configure(state=review_state)
        self.discard_button.configure(state=review_state)

    def ask_owner(self, prompt):
        if self.prompt_open:
            return None
        self.prompt_open = True
        try:
            return simpledialog.askstring("Maeve owner approval", prompt, show="•", parent=self.frame.winfo_toplevel())
        finally:
            self.prompt_open = False

    def unlock(self):
        if self.busy or self.unlocked or self.prompt_open:
            return
        try:
            configured = owner_configured()
        except RuntimeError as error:
            self.status.set(str(error))
            return
        prompt = "Enter your owner passphrase." if configured else (
            f"Set an owner passphrase of {MIN_PASSPHRASE} to {MAX_PASSPHRASE} characters for Code Review."
        )
        password = self.ask_owner(prompt)
        if password is None:
            return
        if not configured:
            if not MIN_PASSPHRASE <= len(password) <= MAX_PASSPHRASE:
                self.status.set(f"Choose an owner passphrase of {MIN_PASSPHRASE} to {MAX_PASSPHRASE} characters.")
                return
            confirmation = self.ask_owner("Confirm your new owner passphrase.")
            if confirmation != password:
                if confirmation is not None:
                    self.status.set("Those passphrases did not match.")
                return

        def report(valid, error):
            self.unlocked = bool(valid) and not error
            self.status.set(error or ("" if valid else "That passphrase did not match."))
            self.render()
            if self.unlocked:
                self.task.focus_set()

        credential_action = verify_owner if configured else configure_owner
        message = "Verifying owner access…" if configured else "Setting your owner passphrase…"
        self.run("unlock", lambda: credential_action(password), report, message)

    def lock(self):
        if self.busy in ("unlock", "apply") or self.prompt_open:
            return
        self.unlocked = False
        self.draft_activity = None
        if self.busy == "draft":
            self.status.set("The draft was discarded. Waiting for the local model to finish.")
            self.render()
            return
        self.discard()
        self.task.delete("1.0", "end")
        self.status.set("")
        self.render()

    def changed_task(self, _event=None):
        if self.task.edit_modified():
            self.task.edit_modified(False)
            if self.candidate is not None and not self.busy:
                self.discard()

    def show_patch(self, patch):
        view = self.patch_view
        view.configure(state="normal")
        view.delete("1.0", "end")
        for line in patch.splitlines(keepends=True):
            tag = {"-": "removed", "+": "added", "@": "range"}.get(line[:1], "")
            view.insert("end", line, tag)
        view.configure(state="disabled")
        view.yview_moveto(0)
        view.xview_moveto(0)

    def discard(self):
        if self.busy:
            return
        self.candidate = None
        self.draft_activity = None
        self.show_patch("")
        self.checks.set("Patch and static checks appear here after drafting.")
        self.status.set("")
        self.render()

    def draft(self):
        if self.busy or not self.unlocked:
            return
        instructions = self.task.get("1.0", "end-1c").strip()
        if not 1 <= len(instructions) <= MAX_TASK_LENGTH:
            self.status.set(f"Describe the change in up to {MAX_TASK_LENGTH:,} characters.")
            return
        target = EDITABLE_FILES[self.target.current()]
        self.discard()
        activity = DraftActivity(monotonic())
        self.draft_activity = activity

        def finish(diff_ready):
            if self.draft_activity is activity:
                activity.diff_ready = diff_ready
                activity.finished_at = monotonic()

        def report(result, error):
            if not self.unlocked:
                self.lock()
                return
            if error:
                self.status.set(error)
                finish(False)
                return
            summary, self.candidate = result
            self.show_patch(self.candidate.diff)
            self.checks.set("\n".join(self.candidate.checks))
            self.status.set(f"Maeve’s summary · {summary[:220]}" if summary else f"Review the change to {target}.")
            self.render()
            finish(True)

        self.run("draft", lambda: draft_code_change(target, instructions), report, "Maeve is drafting a local patch…")

    def approve(self):
        if not self.unlocked or self.busy or self.prompt_open or self.candidate is None:
            return
        reviewed = self.candidate
        password = self.ask_owner(f"Approve this reviewed patch to {reviewed.relative_path}?\n"
                                  f"Patch fingerprint {reviewed.sha256[:12]}\n"
                                  "The changed code will run with your account’s access after restart.\n"
                                  "Enter your owner passphrase to apply it.")
        if password is None or self.candidate is not reviewed:
            return

        def apply():
            if not verify_owner(password):
                raise ValueError("That passphrase did not match.")
            return apply_patch(reviewed)

        def report(result, error):
            if error:
                self.status.set(error)
                return
            self.discard()
            backup = Path(result).name
            self.status.set(f"Applied {reviewed.relative_path}. Backup saved in data/code-review/{backup}. "
                            "Restart the affected app to load the change.")

        self.run("apply", apply, report, "Verifying approval and applying the reviewed patch…")

    def run(self, action, operation, callback, message):
        self.busy = action
        self.status.set(message)
        self.render()

        def work():
            try:
                value = operation()
            except Exception as error:
                self.events.put((callback, None, str(error) or "Could not complete code review."))
            else:
                self.events.put((callback, value, None))

        Thread(target=work, name=f"Maeve code review {action}", daemon=True).start()

    def poll(self):
        try:
            callback, result, error = self.events.get_nowait()
        except Empty:
            return
        self.busy = None
        self.render()
        callback(result, error)
