"""The Hub's local Archives conversation view."""
import jaeger_brand as _jaeger_brand; _jaeger_brand.install()  # JaegerAI: her name and colors

from queue import Empty, SimpleQueue
from threading import Event, Thread
from time import monotonic
import tkinter as tk
from tkinter import messagebox, ttk

from maeve_hub_archive_history import ArchiveHistory, HistoryTurn
from maeve_hub_archives_chat import ArchivesActivity, HubArchiveCancelled, MAX_QUESTION_LENGTH, answer_question


class ArchivesConversation:
    def __init__(self, parent, index, *, palette, family, button, open_citation=None):
        c = palette
        self.index = index
        self.history = ArchiveHistory()
        self.profile = "professional"
        self.threads = ()
        self.thread_id = None
        self.turns = []
        self.pending = None
        self._phase = None
        self._look_up_until = 0
        self.open_citation = open_citation
        self.source_buttons = []
        self.source_button_style = {
            "bg": c["surface"], "fg": c["accent"], "activebackground": c.get("hover", c["surface"]),
            "activeforeground": c["ink"], "highlightbackground": c["surface"], "highlightcolor": c["accent"],
            "font": (family, 9, "underline"), "relief": "flat", "borderwidth": 0,
            "highlightthickness": 1, "padx": 4, "pady": 2, "anchor": "w", "justify": "left", "takefocus": True,
        }
        self.events = SimpleQueue()
        self.frame = tk.Frame(parent, bg=c["background"])
        self.status = tk.StringVar(master=self.frame)

        toolbar = tk.Frame(self.frame, bg=c["background"])
        toolbar.pack(fill="x", pady=(0, 8))
        self.new_button = button(toolbar, "New chat", self.new_chat)
        self.new_button.pack(side="left", padx=(0, 7))
        self.delete_button = button(toolbar, "Delete chat", self.delete_chat)
        self.delete_button.pack(side="right", padx=(7, 0))
        self.thread_picker = ttk.Combobox(toolbar, state="readonly", width=12, takefocus=True)
        self.thread_picker.pack(side="left", fill="x", expand=True)
        self.thread_picker.bind("<<ComboboxSelected>>", self.choose_thread)

        footer = tk.Label(self.frame, textvariable=self.status, bg=c["background"], fg=c["muted"],
                          anchor="w", justify="left", font=(family, 9))
        footer.pack(side="bottom", fill="x")
        footer.bind("<Configure>", lambda event: footer.configure(wraplength=max(120, event.width)))
        entry = tk.Frame(self.frame, bg=c["surface"], padx=6, pady=5, highlightthickness=1,
                         highlightbackground=c["border"])
        entry.pack(side="bottom", fill="x", pady=(7, 5))
        self.send_button = button(entry, "Send", self.send, primary=True)
        self.send_button.pack(side="right", padx=(6, 0))
        self.stop_button = button(entry, "Stop", self.stop)
        self.composer = tk.Text(entry, height=2, width=1, wrap="word", bg=c["surface"], fg=c["ink"],
                                insertbackground=c["ink"], selectbackground=c["border"], relief="flat",
                                borderwidth=0, padx=5, pady=4, font=(family, 11))
        self.composer.pack(side="left", fill="both", expand=True)
        self.composer.bind("<Return>", self.press_send)
        self.composer.bind("<Shift-Return>", self.newline)
        self.composer.bind("<Tab>", lambda _event: self.focus_send())

        box = tk.Frame(self.frame, bg=c["surface"], highlightthickness=1, highlightbackground=c["border"])
        box.pack(fill="both", expand=True)
        self.transcript = tk.Text(box, width=1, height=4, wrap="word", bg=c["surface"], fg=c["ink"],
                                  selectbackground=c["border"], relief="flat", borderwidth=0,
                                  padx=14, pady=10, font=(family, 11), state="disabled", takefocus=True)
        bar = ttk.Scrollbar(box, orient="vertical", command=self.transcript.yview)
        self.transcript.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        self.transcript.pack(side="left", fill="both", expand=True)
        self.transcript.tag_configure("speaker", foreground=c["accent"], font=(family, 10, "bold"), spacing1=4)
        self.transcript.tag_configure("message", spacing3=9)
        self.transcript.tag_configure("source", foreground=c["muted"], lmargin1=10, lmargin2=10,
                                      font=(family, 9), spacing3=4)
        self.transcript.tag_configure("intro", foreground=c["muted"], spacing3=8)
        self.transcript.bind("<Configure>", self.resize_sources, add=True)
        self.new_chat()

    @property
    def activity(self):
        if self.pending is not None and self.pending.is_set():
            return None
        if monotonic() < self._look_up_until:
            return ArchivesActivity.LOOK_UP
        return self._phase

    def press_send(self, _event):
        self.send()
        return "break"

    def newline(self, _event):
        self.composer.insert("insert", "\n")
        return "break"

    def focus_send(self):
        if self.pending is not None:
            self.stop_button.focus_set()
        else:
            self.send_button.focus_set()
        return "break"

    def open(self):
        self.load_threads()
        self.update_buttons()

    def set_profile(self, profile):
        if profile == self.profile:
            return
        if self.pending is not None:
            self.pending.set()
        self.profile = profile
        self._look_up_until = 0
        self.threads = ()
        self.thread_id = None
        self.turns.clear()
        self.composer.delete("1.0", "end")
        self.status.set("")
        self.render()
        if self.frame.winfo_ismapped():
            self.open()
        else:
            self.sync_picker()

    def sync_picker(self):
        self.thread_picker.configure(values=tuple(thread.title for thread in self.threads))
        index = next((i for i, saved in enumerate(self.threads) if saved.id == self.thread_id), None)
        if index is None:
            self.thread_picker.set("Saved chats")
        else:
            self.thread_picker.current(index)

    def load_threads(self):
        try:
            self.threads = self.history.list_threads(self.profile)
        except (RuntimeError, ValueError) as error:
            self.status.set(str(error))
        self.sync_picker()

    def new_chat(self):
        if self.pending is not None:
            return
        self.thread_id = None
        self.turns.clear()
        self.composer.delete("1.0", "end")
        self.status.set("")
        self.sync_picker()
        self.render()
        self.update_buttons()
        if self.frame.winfo_ismapped():
            self.composer.focus_set()

    def choose_thread(self, _event=None):
        selected = self.thread_picker.current()
        if self.pending is not None or not 0 <= selected < len(self.threads):
            return
        thread = self.threads[selected]
        try:
            turns = self.history.load_turns(self.profile, thread.id)
        except (RuntimeError, ValueError) as error:
            self.status.set(str(error))
            self.sync_picker()
            return
        self.thread_id = thread.id
        self.turns = list(turns)
        self.composer.delete("1.0", "end")
        self.status.set("")
        self.render()
        self.update_buttons()

    def delete_chat(self):
        if self.pending is not None or self.thread_id is None:
            return
        if not messagebox.askyesno("Delete Archives chat", "Delete this saved conversation?",
                                   parent=self.frame.winfo_toplevel()):
            return
        try:
            self.history.delete_thread(self.profile, self.thread_id)
        except (RuntimeError, ValueError) as error:
            self.status.set(str(error))
            return
        self.new_chat()
        self.load_threads()
        self.update_buttons()

    def send(self):
        if self.pending is not None:
            return
        question = self.composer.get("1.0", "end-1c").strip()
        if not question:
            self.status.set("Enter a question about your files.")
            return
        if len(question) > MAX_QUESTION_LENGTH:
            self.status.set(f"Keep your question to {MAX_QUESTION_LENGTH:,} characters.")
            return
        self.pending = cancel = Event()
        self._look_up_until = monotonic() + .280
        self._phase = ArchivesActivity.SEARCHING
        profile = self.profile
        thread_id = self.thread_id
        earlier = tuple(turn.question for turn in self.turns[-3:])
        self.composer.delete("1.0", "end")
        self.status.set("Searching your files…")
        self.render(current=question)
        self.update_buttons()

        def work():
            try:
                answer = answer_question(
                    question, index=self.index, profile=profile, earlier_questions=earlier,
                    cancelled=cancel.is_set, progress=lambda message: self.events.put(("progress", cancel, message)),
                    activity=lambda phase: self.events.put(("activity", cancel, phase)),
                )
            except HubArchiveCancelled:
                self.events.put(("cancelled", cancel, None))
            except (OSError, RuntimeError, ValueError):
                self.events.put(("error", cancel, question))
            else:
                self.events.put(("answer", cancel, (profile, thread_id, question, answer)))

        Thread(target=work, name="Maeve Archive chat", daemon=True).start()

    def stop(self):
        if self.pending is not None:
            self.pending.set()
            self._look_up_until = 0
            self.status.set("Stopping reply…")
            self.update_buttons()

    def poll(self):
        while True:
            try:
                kind, cancel, payload = self.events.get_nowait()
            except Empty:
                return
            if cancel is not self.pending:
                continue
            if kind == "progress":
                if not cancel.is_set():
                    self.status.set(payload)
                continue
            if kind == "activity":
                if not cancel.is_set():
                    self._phase = payload
                continue
            self.pending = None
            self._phase = None
            if cancel.is_set() or kind == "cancelled":
                self._look_up_until = 0
                if self.status.get() == "Stopping reply…":
                    self.status.set("Reply stopped.")
            elif kind == "error":
                self._look_up_until = 0
                self.status.set("Couldn’t finish the reply. Check the library and try again.")
                self.composer.insert("1.0", payload)
            else:
                profile, thread_id, question, answer = payload
                sources = tuple(f"[{source.number}] {source.label}" if source.number is not None else
                                f"{source.label} · Filename match" for source in answer.sources)
                self.turns.append(HistoryTurn(question, answer.text, sources, ""))
                self.status.set("")
                try:
                    saved = self.history.save_turn(profile, thread_id, question, answer.text, sources)
                except (RuntimeError, ValueError):
                    self.status.set("The reply is visible here, but this turn couldn’t be saved.")
                else:
                    self.thread_id = saved.id
                    self.load_threads()
            self.render()
            self.update_buttons()

    def render(self, *, current=None):
        output = self.transcript
        for control in self.source_buttons:
            control.destroy()
        self.source_buttons.clear()
        output.configure(state="normal")
        output.delete("1.0", "end")
        if not self.turns and not current:
            output.insert("end", "Maeve\n", "speaker")
            greeting = ("Ask me about the files in your selected folders. I’ll show you the sources I used."
                        if self.profile == "professional" else
                        "What are we looking for, love? Ask me about your selected folders and I’ll show you my sources.")
            output.insert("end", greeting + "\n", "intro")
        for turn in self.turns:
            output.insert("end", "You\n", "speaker")
            output.insert("end", turn.question + "\n", "message")
            output.insert("end", "Maeve\n", "speaker")
            output.insert("end", turn.answer + "\n", "message")
            if turn.sources:
                self.render_sources(turn.sources)
        if current:
            output.insert("end", "You\n", "speaker")
            output.insert("end", current + "\n", "message")
        output.configure(state="disabled")
        output.see("end")

    def render_sources(self, labels):
        output = self.transcript
        if self.open_citation is None:
            output.insert("end", "Sources\n" + "\n".join(labels) + "\n\n", "source")
            return
        output.insert("end", "Sources\n", "source")
        for label in labels:
            control = tk.Button(output, text=label, command=lambda value=label: self.open_citation(value),
                                wraplength=max(40, output.winfo_width() - 60), **self.source_button_style)
            control.bind("<Return>", self.activate_source)
            position = output.index("end-1c")
            control.bind("<FocusIn>", lambda _event, at=position: output.see(at))
            output.window_create("end", window=control, padx=10)
            output.insert("end", "\n", "source")
            self.source_buttons.append(control)
        output.insert("end", "\n", "source")

    def activate_source(self, event):
        event.widget.invoke()
        return "break"

    def resize_sources(self, event):
        wraplength = max(40, event.width - 60)
        for control in self.source_buttons:
            control.configure(wraplength=wraplength)

    def update_buttons(self):
        busy = self.pending is not None
        self.new_button.configure(state="disabled" if busy else "normal")
        self.send_button.configure(state="disabled" if busy else "normal")
        self.delete_button.configure(state="normal" if not busy and self.thread_id is not None else "disabled")
        self.thread_picker.configure(state="readonly" if self.threads and not busy else "disabled")
        if busy:
            self.stop_button.pack(side="right", padx=(6, 0), before=self.send_button)
            self.stop_button.configure(state="disabled" if self.pending.is_set() else "normal")
        else:
            self.stop_button.pack_forget()
