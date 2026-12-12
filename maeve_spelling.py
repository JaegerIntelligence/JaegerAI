"""Spell checking for Maeve's message box, with Windows' own spell checker (no download, no extra package).

Misspelled words get a red underline as you type. Right-click one for suggestions (pick one to replace the word),
Add to dictionary or Ignore; right-click anywhere for Cut, Copy, Paste and Select all. Words added here go into
Windows' user dictionary, so other Windows apps learn them too.
"""
import jaeger_brand as _jaeger_brand; _jaeger_brand.install()  # JaegerAI: her name and colors

import ctypes
from ctypes import wintypes
import re
import sys
import tkinter as tk

_ole = ctypes.WinDLL("ole32") if sys.platform == "win32" else None
HRESULT = ctypes.c_long
S_OK, S_FALSE = 0, 1
CLSCTX_INPROC_SERVER = 1
COINIT_APARTMENTTHREADED = 2
RPC_E_CHANGED_MODE = -2147417850 & 0xFFFFFFFF


class GUID(ctypes.Structure):
    _fields_ = [("a", ctypes.c_uint32), ("b", ctypes.c_uint16), ("c", ctypes.c_uint16), ("d", ctypes.c_ubyte * 8)]

    @classmethod
    def parse(cls, text):
        hexes = text.strip("{}").replace("-", "")
        value = bytes.fromhex(hexes)
        return cls(int(hexes[:8], 16), int(hexes[8:12], 16), int(hexes[12:16], 16),
                   (ctypes.c_ubyte * 8)(*value[8:]))


CLSID_SpellCheckerFactory = GUID.parse("7AB36653-1796-484B-BDFA-E74F1DB7C1DC")
IID_ISpellCheckerFactory = GUID.parse("8E018A9D-2415-4677-BF08-794EA61F94BB")


def _method(pointer, index, *argtypes):
    """Method number `index` of the COM object at `pointer` (its vtable), callable with the given arguments."""
    vtable = ctypes.cast(ctypes.cast(pointer, ctypes.POINTER(ctypes.c_void_p))[0], ctypes.POINTER(ctypes.c_void_p))
    prototype = ctypes.WINFUNCTYPE(HRESULT, ctypes.c_void_p, *argtypes)
    function = prototype(vtable[index])
    return lambda *args: function(pointer, *args)


def _release(pointer):
    if pointer:
        ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(
            ctypes.cast(ctypes.cast(pointer, ctypes.POINTER(ctypes.c_void_p))[0], ctypes.POINTER(ctypes.c_void_p))[2]
        )(pointer)


def _check(result, what):
    if result < 0:
        raise OSError(f"{what} failed (HRESULT 0x{result & 0xFFFFFFFF:08X})")
    return result


class WindowsSpellChecker:
    """ISpellChecker from Windows 8 and later, for one language (en-US unless Windows only has another)."""

    # A word is skipped when it looks like a command, path, address, file name or code, not prose.
    SKIP = re.compile(r"^/|[\\/@:_#<>{}\[\]=]|\.\w|\d|^[A-Z0-9]{2,}$|[a-z][A-Z]")

    def __init__(self, language="en-US"):
        if _ole is None:
            raise OSError("Windows' spell checker is only on Windows.")
        result = _ole.CoInitializeEx(None, COINIT_APARTMENTTHREADED)
        if result < 0 and (result & 0xFFFFFFFF) != RPC_E_CHANGED_MODE:
            _check(result, "CoInitializeEx")
        factory = ctypes.c_void_p()
        _check(_ole.CoCreateInstance(ctypes.byref(CLSID_SpellCheckerFactory), None, CLSCTX_INPROC_SERVER,
                                     ctypes.byref(IID_ISpellCheckerFactory), ctypes.byref(factory)),
               "Creating the spell checker")
        try:
            supported = wintypes.BOOL()
            _check(_method(factory, 4, wintypes.LPCWSTR, ctypes.POINTER(wintypes.BOOL))(
                language, ctypes.byref(supported)), "IsSupported")
            if not supported.value:
                raise OSError(f"Windows has no {language} spelling dictionary.")
            checker = ctypes.c_void_p()
            _check(_method(factory, 5, wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_void_p))(
                language, ctypes.byref(checker)), "CreateSpellChecker")
            self._checker = checker
        finally:
            _release(factory)
        self.language = language

    def close(self):
        _release(self._checker)
        self._checker = None

    def errors(self, text):
        """(start, end) character positions in text of each misspelled word."""
        if not text.strip():
            return []
        found = []
        errors = ctypes.c_void_p()
        _check(_method(self._checker, 4, wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_void_p))(
            text, ctypes.byref(errors)), "Check")
        # Windows counts UTF-16 units; map them back to Python characters (emoji count as two there).
        units = [0]
        for character in text:
            units.append(units[-1] + (2 if ord(character) > 0xFFFF else 1))
        position = {unit: index for index, unit in enumerate(units)}
        try:
            following = _method(errors, 3, ctypes.POINTER(ctypes.c_void_p))
            while True:
                error = ctypes.c_void_p()
                if _check(following(ctypes.byref(error)), "Next error") == S_FALSE or not error:
                    break
                try:
                    start, length = wintypes.ULONG(), wintypes.ULONG()
                    _method(error, 3, ctypes.POINTER(wintypes.ULONG))(ctypes.byref(start))
                    _method(error, 4, ctypes.POINTER(wintypes.ULONG))(ctypes.byref(length))
                finally:
                    _release(error)
                begin, end = position.get(start.value), position.get(start.value + length.value)
                if begin is None or end is None:
                    continue
                word = self._token(text, begin, end)
                if word and not self.SKIP.search(word):
                    found.append((begin, end))
        finally:
            _release(errors)
        return found

    @staticmethod
    def _token(text, begin, end):
        """The whole whitespace-separated token around a flagged word, to skip paths, commands and links."""
        while begin > 0 and not text[begin - 1].isspace():
            begin -= 1
        while end < len(text) and not text[end].isspace():
            end += 1
        return text[begin:end].strip(".,!?;\"'()")

    def suggestions(self, word, limit=6):
        strings = ctypes.c_void_p()
        _check(_method(self._checker, 5, wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_void_p))(
            word, ctypes.byref(strings)), "Suggest")
        found = []
        try:
            following = _method(strings, 3, wintypes.ULONG, ctypes.POINTER(ctypes.c_wchar_p), ctypes.POINTER(wintypes.ULONG))
            while len(found) < limit:
                item, count = ctypes.c_wchar_p(), wintypes.ULONG()
                if following(1, ctypes.byref(item), ctypes.byref(count)) != S_OK or not count.value:
                    break
                found.append(item.value)
                _ole.CoTaskMemFree(ctypes.cast(item, ctypes.c_void_p))
        finally:
            _release(strings)
        return [suggestion for suggestion in found if suggestion != word]

    def add(self, word):
        _check(_method(self._checker, 6, wintypes.LPCWSTR)(word), "Add")

    def ignore(self, word):
        _check(_method(self._checker, 7, wintypes.LPCWSTR)(word), "Ignore")


class SpellCheckedText:
    """Red underlines and a right-click menu for a tk.Text. Does nothing if the spell checker isn't available."""

    TAG = "misspelled"

    def __init__(self, text, *, menu_options=None, delay_ms=350):
        self.text = text
        self.delay = delay_ms
        self.pending = None
        self.menu_options = menu_options or {}
        try:
            self.checker = WindowsSpellChecker()
        except OSError as error:
            print(f"Spell checking is off: {error}", file=sys.stderr)
            self.checker = None
        text.tag_configure(self.TAG, underline=True, underlinefg="#ff4d6a")
        text.bind("<KeyRelease>", self.schedule, add="+")
        text.bind("<<Paste>>", self.schedule, add="+")
        text.bind("<<Modified>>", self.schedule, add="+")
        text.bind("<Button-3>", self.open_menu, add="+")
        self.checked = None
        self.text.after(1000, self.poll)

    def poll(self):
        """Catch text the app puts in the box itself (a draft, a dropped folder's request), which fires no key event."""
        try:
            if self.pending is None and self.text.get("1.0", "end-1c") != self.checked:
                self.recheck()
            self.text.after(1000, self.poll)
        except tk.TclError:
            pass  # the window closed

    def schedule(self, _event=None):
        if self.pending is not None:
            self.text.after_cancel(self.pending)
        self.pending = self.text.after(self.delay, self.recheck)

    def recheck(self):
        self.pending = None
        self.text.tag_remove(self.TAG, "1.0", "end")
        if self.checker is None:
            return
        content = self.text.get("1.0", "end-1c")
        self.checked = content
        try:
            errors = self.checker.errors(content)
        except OSError as error:
            print(f"Spell check failed: {error}", file=sys.stderr)
            return
        cursor = self.text.index("insert")
        for begin, end in errors:
            start, stop = f"1.0 + {begin} chars", f"1.0 + {end} chars"
            # Don't mark the word still being typed; it's marked once the cursor leaves it.
            if self.text.compare(start, "<=", cursor) and self.text.compare(cursor, "<=", stop) \
                    and end == len(content.rstrip()) and not content.endswith((" ", "\n")):
                continue
            self.text.tag_add(self.TAG, start, stop)

    def _word_at(self, index):
        ranges = self.text.tag_prevrange(self.TAG, f"{index} + 1 chars")
        if ranges and self.text.compare(ranges[0], "<=", index) and self.text.compare(index, "<", ranges[1]):
            return ranges
        return None

    def open_menu(self, event):
        index = self.text.index(f"@{event.x},{event.y}")
        menu = tk.Menu(self.text, tearoff=False, **self.menu_options)
        word_range = self._word_at(index) if self.checker else None
        if word_range:
            word = self.text.get(*word_range)
            choices = self.checker.suggestions(word)
            for choice in choices:
                menu.add_command(label=choice, font=("Segoe UI", 10, "bold"),
                                 command=lambda c=choice, r=word_range: self.replace(r, c))
            if not choices:
                menu.add_command(label="No suggestions", state="disabled")
            menu.add_separator()
            menu.add_command(label="Add to dictionary", command=lambda w=word: self.remember(w))
            menu.add_command(label="Ignore", command=lambda w=word: self.skip(w))
            menu.add_separator()
        has_selection = bool(self.text.tag_ranges("sel"))
        menu.add_command(label="Cut", state="normal" if has_selection else "disabled",
                         command=lambda: self.text.event_generate("<<Cut>>"))
        menu.add_command(label="Copy", state="normal" if has_selection else "disabled",
                         command=lambda: self.text.event_generate("<<Copy>>"))
        menu.add_command(label="Paste", command=lambda: self.text.event_generate("<<Paste>>"))
        menu.add_command(label="Select all", command=lambda: self.text.tag_add("sel", "1.0", "end-1c"))
        menu.add_separator()
        menu.add_command(label="Undo", command=lambda: self._safe("edit_undo"))
        menu.add_command(label="Redo", command=lambda: self._safe("edit_redo"))
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()
        return "break"

    def _safe(self, action):
        try:
            getattr(self.text, action)()
        except tk.TclError:
            pass  # nothing to undo or redo
        self.schedule()

    def replace(self, word_range, choice):
        start, end = word_range
        self.text.edit_separator()
        self.text.delete(start, end)
        self.text.insert(start, choice)
        self.text.edit_separator()
        self.recheck()

    def remember(self, word):
        self.checker.add(word)
        self.recheck()

    def skip(self, word):
        self.checker.ignore(word)
        self.recheck()
