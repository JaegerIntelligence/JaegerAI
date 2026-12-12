"""Read the bundled King James Version without a connection."""
import jaeger_brand as _jaeger_brand; _jaeger_brand.install()  # JaegerAI: her name and colors

from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from time import monotonic
import tkinter as tk
from tkinter import ttk
from zipfile import BadZipFile, ZipFile
from zlib import error as CompressionError

from maeve_bible import BOOKS, CHAPTERS, parse_reference


ARCHIVE = Path(__file__).resolve().parent / "data/kjv-source.zip"
TEXT_MEMBER = "eng-kjv2006_vpl.txt"
MAX_TEXT_BYTES = 6 * 1024 * 1024
BOOK_NAMES = {code: name for code, name, _ in BOOKS}
BOOK_CODES = {name: code for code, name in BOOK_NAMES.items()}
CHAPTER_ORDER = tuple((code, chapter) for code in BOOK_NAMES for chapter in range(1, CHAPTERS[code] + 1))
CHAPTER_NUMBER = {chapter: offset for offset, chapter in enumerate(CHAPTER_ORDER)}
STARTING_REFERENCE = "John 3:16–17"


@dataclass(frozen=True)
class Passage:
    reference: str
    chapter: tuple[str, int]
    verses: tuple[tuple[int, str], ...]


@lru_cache(maxsize=1)
def load_kjv(archive_path):
    """Load numbered verses from the existing project archive."""
    try:
        with ZipFile(archive_path) as archive, archive.open(TEXT_MEMBER) as source:
            text = source.read(MAX_TEXT_BYTES + 1)
        if len(text) > MAX_TEXT_BYTES:
            raise ValueError("Unexpected verse file size.")
        chapters = {}
        for line in text.decode("utf-8-sig").splitlines():
            if not line:
                continue
            code, position, verse = line.split(" ", 2)
            chapter, number = map(int, position.split(":"))
            key = (code, chapter)
            if key not in CHAPTER_NUMBER or not verse.strip():
                raise ValueError("Unexpected verse reference.")
            current = chapters.setdefault(key, [])
            if number != len(current) + 1:
                raise ValueError("Unexpected verse order.")
            current.append(verse)
        if chapters.keys() != CHAPTER_NUMBER.keys() or sum(map(len, chapters.values())) != 31_102:
            raise ValueError("Unexpected number of chapters or verses.")
    except (OSError, ValueError, KeyError, RuntimeError, BadZipFile, CompressionError) as error:
        raise RuntimeError("The bundled KJV text is unavailable. Check data/kjv-source.zip.") from error
    return {chapter: tuple(verses) for chapter, verses in chapters.items()}


def read_passage(text):
    reference = parse_reference(text).reference
    chapter_text, _, verses = reference.partition(":")
    name, chapter = chapter_text.rsplit(" ", 1)
    key = (BOOK_CODES[name], int(chapter))
    chapter_verses = load_kjv(ARCHIVE)[key]
    first, final = 1, len(chapter_verses)
    if verses:
        start, _, end = verses.partition("-")
        first, final = int(start), int(end or start)
        if final > len(chapter_verses):
            noun = "verse" if len(chapter_verses) == 1 else "verses"
            raise ValueError(f"{chapter_text} has {len(chapter_verses)} {noun} in the KJV.")
    rows = tuple(enumerate(chapter_verses[first - 1:final], start=first))
    return Passage(reference, key, rows)


class OfflineBible:
    def __init__(self, parent, *, palette, family, button):
        c = palette
        self.frame = tk.Frame(parent, bg=c["background"])
        self.reference = tk.StringVar(master=self.frame, value=STARTING_REFERENCE)
        self.status = tk.StringVar(master=self.frame, value="Enter a chapter or verse range.")
        self.chapter = None
        self.loaded = False
        self.page_turned_at = None

        search = tk.Frame(self.frame, bg=c["background"])
        search.pack(fill="x", pady=(0, 8))
        self.read_button = button(search, "Read", self.read, primary=True)
        self.read_button.pack(side="right")
        entry = tk.Entry(search, textvariable=self.reference, bg=c["surface"], fg=c["ink"], width=8,
                         selectbackground=c["accent"], selectforeground=c["button_ink"],
                         insertbackground=c["ink"], borderwidth=0, highlightthickness=1,
                         highlightbackground=c["border"], highlightcolor=c["accent"], font=(family, 11))
        entry.pack(side="left", fill="both", expand=True, padx=(0, 8), ipady=4)
        entry.bind("<Return>", self.read_from_keyboard)

        footer = tk.Frame(self.frame, bg=c["background"])
        footer.pack(fill="x", side="bottom", pady=(8, 0))
        self.previous_button = button(footer, "Previous chapter", lambda: self.step(-1))
        self.previous_button.pack(side="left")
        self.next_button = button(footer, "Next chapter", lambda: self.step(1))
        self.next_button.pack(side="left", padx=(7, 0))
        notice = tk.Label(self.frame, textvariable=self.status, bg=c["background"], fg=c["muted"],
                          font=(family, 9), justify="left", anchor="w", wraplength=350)
        notice.pack(fill="x", side="bottom", pady=(6, 0))
        self.frame.bind("<Configure>", lambda event: notice.configure(wraplength=max(120, event.width)))

        book = tk.Frame(self.frame, bg=c["surface"], highlightbackground=c["border"], highlightthickness=1)
        book.pack(fill="both", expand=True)
        scroll = ttk.Scrollbar(book, orient="vertical")
        scroll.pack(side="right", fill="y")
        self.passage = tk.Text(book, wrap="word", width=1, height=4, bg=c["surface"], fg=c["ink"],
                               selectbackground=c["accent"], selectforeground=c["button_ink"],
                               padx=10, pady=8, borderwidth=0, font=(family, 11), state="disabled",
                               yscrollcommand=scroll.set, takefocus=True)
        self.passage.pack(side="left", fill="both", expand=True)
        self.passage.tag_configure("heading", foreground=c["accent"], font=(family, 12, "bold"), spacing3=7)
        self.passage.tag_configure("number", foreground=c["muted"], font=(family, 10, "bold"))
        self.passage.tag_configure("verse", spacing3=6)
        scroll.configure(command=self.passage.yview)
        self.frame.bind("<Map>", self.first_open, add=True)
        self.update_navigation()

    def first_open(self, _event):
        if not self.loaded:
            self.frame.after_idle(self.load_initial)

    def load_initial(self):
        if not self.loaded:
            self.read(turn_page=False)

    def read_from_keyboard(self, _event):
        self.read()
        return "break"

    def read(self, *, turn_page=True):
        self.loaded = True
        if turn_page:
            self.page_turned_at = None
        try:
            passage = read_passage(self.reference.get())
        except (ValueError, RuntimeError) as error:
            self.status.set(str(error))
            return
        self.chapter = passage.chapter
        self.reference.set(passage.reference)
        self.passage.configure(state="normal")
        self.passage.delete("1.0", "end")
        self.passage.insert("end", f"{passage.reference} · KJV\n", "heading")
        for number, verse in passage.verses:
            self.passage.insert("end", f"{number}  ", "number")
            self.passage.insert("end", f"{verse}\n", "verse")
        self.passage.configure(state="disabled")
        self.passage.yview_moveto(0)
        self.status.set("King James Version · eBible.org local edition")
        self.update_navigation()
        if turn_page:
            self.page_turned_at = monotonic()

    def update_navigation(self):
        chapter = CHAPTER_NUMBER.get(self.chapter)
        self.previous_button.configure(state="normal" if chapter is not None and chapter > 0 else "disabled")
        self.next_button.configure(state="normal" if chapter is not None and chapter < len(CHAPTER_ORDER) - 1
                                   else "disabled")

    def step(self, delta):
        index = CHAPTER_NUMBER.get(self.chapter)
        if index is None or not 0 <= index + delta < len(CHAPTER_ORDER):
            return
        code, chapter = CHAPTER_ORDER[index + delta]
        self.reference.set(f"{BOOK_NAMES[code]} {chapter}")
        self.read()
