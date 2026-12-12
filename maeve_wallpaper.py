"""Wallpaper mode: put any of Maeve's pictures on the Windows desktop, made at each screen's exact size.

  * Gallery: the "Wallpaper" button (or right-click a picture > Set as wallpaper) sets it on every screen or one.
  * Chat: "set that as my wallpaper", "make the last picture my wallpaper on my second screen",
          "rotate my favorites as wallpaper every day", "next wallpaper", "stop rotating my wallpaper",
          "put my old wallpaper back".
  * Rotation: favorites (or a chosen set) change on a schedule. It runs while Maeve is open, and a small Windows
    scheduled task ("Maeve wallpaper rotation", every 30 minutes, current user only) keeps it going while she's closed.

Every picture is fitted to the screen's real pixel size (multi-monitor aware, each screen gets its own file):
"fill" crops to fill the screen, "fit" shows the whole picture over a blurred copy of itself, and "auto" (default)
crops when the shapes are close and fits when they aren't (a portrait picture on a wide screen). The originals are
never touched; the screen-sized copies go in outputs/wallpapers (the newest 24 are kept, they're only copies).

  python maeve_wallpaper.py screens          list the screens and their sizes
  python maeve_wallpaper.py set <picture>    set a picture on every screen
  python maeve_wallpaper.py rotate           change to the next picture if rotation is on and due (Task Scheduler)
  python maeve_wallpaper.py next             change to the next picture now
"""
import jaeger_brand as _jaeger_brand; _jaeger_brand.install()  # JaegerAI: her name and colors

from dataclasses import dataclass
import ctypes
import json
import os
from pathlib import Path
import random
import re
import sqlite3
import subprocess
import sys
import threading
import time
import uuid

ROOT = Path(__file__).resolve().parent
STATE = ROOT / "data/wallpaper.json"
LOG = ROOT / "data/wallpaper.log"
OUTPUT = ROOT / "outputs/wallpapers"
KEEP_COPIES = 24
TASK_NAME = "Maeve wallpaper rotation"
FITS = ("auto", "fill", "fit")
EVERY = {"hour": 3600, "day": 86400, "week": 7 * 86400}
EVERY_LABELS = {"hour": "every hour", "day": "every day", "week": "every week"}
PICTURE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}
_lock = threading.Lock()


class WallpaperError(RuntimeError):
    pass


@dataclass(frozen=True)
class Screen:
    number: int          # Windows' display number (Settings > Display), or the order found
    monitor_id: str      # IDesktopWallpaper monitor path ("" when only the old API is available)
    left: int
    top: int
    width: int           # real pixels, whatever the scaling (125%, 150%...)
    height: int
    primary: bool

    @property
    def label(self):
        return f"Screen {self.number}{' (main)' if self.primary else ''} · {self.width:,} × {self.height:,}"


# ---- Fitting a picture to a screen ---------------------------------------------------------------------------------

def fitted_image(source, width, height, fit="auto"):
    """A PIL image exactly width × height made from the picture at source, without stretching it."""
    from PIL import Image, ImageEnhance, ImageFilter, ImageOps

    with Image.open(source) as opened:
        picture = ImageOps.exif_transpose(opened).convert("RGB")
    sw, sh = picture.size
    spread = (sw / sh) / (width / height)
    spread = max(spread, 1 / spread)
    if fit == "auto":
        fit = "fill" if spread <= 1.3 else "fit"

    def cover(image, w, h, bias):
        scale = max(w / image.width, h / image.height)
        size = (max(w, round(image.width * scale)), max(h, round(image.height * scale)))
        image = image.resize(size, Image.Resampling.LANCZOS)
        x = (image.width - w) // 2
        y = round((image.height - h) * bias)  # taller pictures keep more of the top, where faces usually are
        return image.crop((x, y, x + w, y + h))

    bias = 0.35 if sh / sw > height / width else 0.5
    if fit == "fill":
        return cover(picture, width, height, bias)
    # "fit": the whole picture, centred over a soft, darker, blurred copy of itself.
    small = cover(picture, max(16, width // 8), max(16, height // 8), 0.5)
    back = small.filter(ImageFilter.GaussianBlur(6)).resize((width, height), Image.Resampling.BICUBIC)
    back = ImageEnhance.Brightness(back).enhance(0.55)
    scale = min(width / sw, height / sh)
    front = picture.resize((max(1, round(sw * scale)), max(1, round(sh * scale))), Image.Resampling.LANCZOS)
    back.paste(front, ((width - front.width) // 2, (height - front.height) // 2))
    return back


def screen_copy(source, screen, fit="auto"):
    """Make (or reuse) the screen-sized copy of a picture and return its path."""
    source = Path(source).resolve()
    stamp = int(source.stat().st_mtime)
    safe = re.sub(r"[^\w\- ]+", "", source.stem)[:60].strip() or "picture"
    OUTPUT.mkdir(parents=True, exist_ok=True)
    key = uuid.uuid5(uuid.NAMESPACE_URL, f"{source}|{stamp}").hex[:8]
    target = OUTPUT / f"{safe}-{key}-{screen.width}x{screen.height}-{fit}.png"
    if not target.is_file():
        image = fitted_image(source, screen.width, screen.height, fit)
        partial = target.with_suffix(".part.png")
        image.save(partial, "PNG", compress_level=3)
        os.replace(partial, target)
    os.utime(target)  # keeps it among the newest copies
    return target


def _prune(keep=()):
    """Remove the oldest screen-sized copies (never the ones on screen now, never an original picture)."""
    keep = {str(Path(path).resolve()).casefold() for path in keep if path}
    try:
        copies = sorted((p for p in OUTPUT.glob("*.png") if p.is_file()), key=lambda p: p.stat().st_mtime, reverse=True)
    except OSError:
        return
    for old in copies[KEEP_COPIES:]:
        if str(old.resolve()).casefold() not in keep:
            try:
                old.unlink()
            except OSError:
                pass


# ---- Windows: screens and setting the wallpaper --------------------------------------------------------------------

class _GUID(ctypes.Structure):
    _fields_ = [("data1", ctypes.c_ulong), ("data2", ctypes.c_ushort), ("data3", ctypes.c_ushort),
                ("data4", ctypes.c_ubyte * 8)]

    @classmethod
    def parse(cls, text):
        return cls.from_buffer_copy(uuid.UUID(text).bytes_le)


class _RECT(ctypes.Structure):
    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long), ("right", ctypes.c_long), ("bottom", ctypes.c_long)]


class _DISPLAY_DEVICEW(ctypes.Structure):
    _fields_ = [("cb", ctypes.c_ulong), ("DeviceName", ctypes.c_wchar * 32), ("DeviceString", ctypes.c_wchar * 128),
                ("StateFlags", ctypes.c_ulong), ("DeviceID", ctypes.c_wchar * 128), ("DeviceKey", ctypes.c_wchar * 128)]


class _DEVMODEW(ctypes.Structure):
    _fields_ = [("dmDeviceName", ctypes.c_wchar * 32), ("dmSpecVersion", ctypes.c_ushort),
                ("dmDriverVersion", ctypes.c_ushort), ("dmSize", ctypes.c_ushort), ("dmDriverExtra", ctypes.c_ushort),
                ("dmFields", ctypes.c_ulong), ("dmPositionX", ctypes.c_long), ("dmPositionY", ctypes.c_long),
                ("dmDisplayOrientation", ctypes.c_ulong), ("dmDisplayFixedOutput", ctypes.c_ulong),
                ("dmColor", ctypes.c_short), ("dmDuplex", ctypes.c_short), ("dmYResolution", ctypes.c_short),
                ("dmTTOption", ctypes.c_short), ("dmCollate", ctypes.c_short), ("dmFormName", ctypes.c_wchar * 32),
                ("dmLogPixels", ctypes.c_ushort), ("dmBitsPerPel", ctypes.c_ulong), ("dmPelsWidth", ctypes.c_ulong),
                ("dmPelsHeight", ctypes.c_ulong), ("dmDisplayFlags", ctypes.c_ulong),
                ("dmDisplayFrequency", ctypes.c_ulong), ("dmICMMethod", ctypes.c_ulong),
                ("dmICMIntent", ctypes.c_ulong), ("dmMediaType", ctypes.c_ulong), ("dmDitherType", ctypes.c_ulong),
                ("dmReserved1", ctypes.c_ulong), ("dmReserved2", ctypes.c_ulong), ("dmPanningWidth", ctypes.c_ulong),
                ("dmPanningHeight", ctypes.c_ulong)]


CLSID_DesktopWallpaper = "C2CF3110-460E-4FC1-B9D0-8A1C0C9CC4BD"
IID_IDesktopWallpaper = "B92B56A9-8B55-4E14-9A89-0199BBB6F93B"
DWPOS_FILL = 4
ENUM_CURRENT_SETTINGS = -1


def _displays():
    """Attached displays with their real pixel size and position: {number, name, interface, left, top, w, h, primary}."""
    user32 = ctypes.windll.user32
    found = []
    index = 0
    while True:
        adapter = _DISPLAY_DEVICEW(cb=ctypes.sizeof(_DISPLAY_DEVICEW))
        if not user32.EnumDisplayDevicesW(None, index, ctypes.byref(adapter), 0):
            break
        index += 1
        if not adapter.StateFlags & 1:  # DISPLAY_DEVICE_ATTACHED_TO_DESKTOP
            continue
        mode = _DEVMODEW(dmSize=ctypes.sizeof(_DEVMODEW))
        if not user32.EnumDisplaySettingsW(adapter.DeviceName, ENUM_CURRENT_SETTINGS, ctypes.byref(mode)):
            continue
        interfaces = []
        number = 0
        while True:
            monitor = _DISPLAY_DEVICEW(cb=ctypes.sizeof(_DISPLAY_DEVICEW))
            if not user32.EnumDisplayDevicesW(adapter.DeviceName, number, ctypes.byref(monitor), 1):
                break  # 1 = EDD_GET_DEVICE_INTERFACE_NAME: DeviceID is the same path IDesktopWallpaper uses
            number += 1
            interfaces.append(monitor.DeviceID.casefold())
        digits = re.search(r"(\d+)$", adapter.DeviceName)
        found.append({"number": int(digits.group(1)) if digits else len(found) + 1, "interfaces": interfaces,
                      "left": mode.dmPositionX, "top": mode.dmPositionY,
                      "width": mode.dmPelsWidth, "height": mode.dmPelsHeight, "primary": bool(adapter.StateFlags & 4)})
    return found


def _check(result, what):
    if result < 0:
        raise WallpaperError(f"Windows refused to {what} (error 0x{result & 0xFFFFFFFF:08X}).")
    return result


class _DesktopWallpaper:
    """The IDesktopWallpaper COM object (Windows 8+): per-screen wallpapers. Use only inside _on_com_thread."""

    def __init__(self):
        ole32 = ctypes.windll.ole32
        self.free = ole32.CoTaskMemFree
        self.free.argtypes = [ctypes.c_void_p]
        pointer = ctypes.c_void_p()
        _check(ole32.CoCreateInstance(ctypes.byref(_GUID.parse(CLSID_DesktopWallpaper)), None, 0x17,
                                      ctypes.byref(_GUID.parse(IID_IDesktopWallpaper)), ctypes.byref(pointer)),
               "open the wallpaper settings")
        self.pointer = pointer

    def _method(self, index, *argtypes):
        vtable = ctypes.cast(ctypes.cast(self.pointer, ctypes.POINTER(ctypes.c_void_p))[0],
                             ctypes.POINTER(ctypes.c_void_p))
        function = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, *argtypes)(vtable[index])
        return lambda *args: function(self.pointer, *args)

    def _string(self, index, *args):
        out = ctypes.c_void_p()
        types = [type(a) if not isinstance(a, str) else ctypes.c_wchar_p for a in args]
        _check(self._method(index, *types, ctypes.POINTER(ctypes.c_void_p))(*args, ctypes.byref(out)), "read a screen")
        try:
            return ctypes.wstring_at(out.value) if out.value else ""
        finally:
            self.free(out)

    def monitors(self):
        count = ctypes.c_uint()
        _check(self._method(6, ctypes.POINTER(ctypes.c_uint))(ctypes.byref(count)), "count the screens")
        found = []
        for index in range(count.value):
            monitor_id = self._string(5, ctypes.c_uint(index))
            rect = _RECT()
            # Screens that are switched off or disconnected have no rectangle: skip them.
            if self._method(7, ctypes.c_wchar_p, ctypes.POINTER(_RECT))(monitor_id, ctypes.byref(rect)) != 0:
                continue
            if rect.right > rect.left and rect.bottom > rect.top:
                found.append((monitor_id, rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top))
        return found

    def get(self, monitor_id):
        return self._string(4, monitor_id)

    def set(self, monitor_id, path):
        _check(self._method(3, ctypes.c_wchar_p, ctypes.c_wchar_p)(monitor_id, str(path)), "set the wallpaper")

    def fill(self):
        _check(self._method(10, ctypes.c_int)(DWPOS_FILL), "set the wallpaper position")

    def close(self):
        self._method(2)()


def _on_com_thread(work):
    """Run work(desktop) on a fresh thread with COM started, so it never clashes with Tk's or another thread's COM."""
    box = {}

    def run():
        ole32 = ctypes.windll.ole32
        started = ole32.CoInitializeEx(None, 0x2) >= 0  # apartment-threaded
        desktop = None
        try:
            desktop = _DesktopWallpaper()
            box["value"] = work(desktop)
        except BaseException as error:  # handed back to the caller's thread
            box["error"] = error
        finally:
            if desktop is not None:
                desktop.close()
            if started:
                ole32.CoUninitialize()

    thread = threading.Thread(target=run, name="Maeve wallpaper", daemon=True)
    thread.start()
    thread.join(60)
    if "error" in box:
        raise box["error"]
    return box.get("value")


_cache = {"at": 0.0, "screens": None}


def screens(fresh=False):
    """The screens on this PC, left to right, with their real pixel sizes."""
    if sys.platform != "win32":
        raise WallpaperError("Wallpaper mode works on Windows only.")
    if not fresh and _cache["screens"] and time.monotonic() - _cache["at"] < 30:
        return _cache["screens"]
    displays = _displays()
    try:
        monitors = _on_com_thread(lambda desktop: desktop.monitors())
    except (OSError, WallpaperError):
        monitors = []
    found = []
    left_over = list(displays)
    for monitor_id, left, top, width, height in monitors:
        match = next((d for d in left_over if monitor_id.casefold() in d["interfaces"]), None) \
            or next((d for d in left_over if (d["left"], d["top"]) == (left, top)), None)
        if match is None and left_over:
            # Scaled coordinates: fall back to the same left-to-right order.
            ordered = sorted(left_over, key=lambda d: (d["left"], d["top"]))
            rank = sorted(monitors, key=lambda m: (m[1], m[2])).index((monitor_id, left, top, width, height))
            match = ordered[min(rank, len(ordered) - 1)]
        if match is not None:
            left_over.remove(match)
            found.append(Screen(match["number"], monitor_id, match["left"], match["top"], match["width"],
                                match["height"], match["primary"]))
        else:
            found.append(Screen(len(found) + 1, monitor_id, left, top, width, height, (left, top) == (0, 0)))
    if not found:  # no IDesktopWallpaper: the main screen only, through the old API
        main = next((d for d in displays if d["primary"]), displays[0] if displays else None)
        if main is None:
            user32 = ctypes.windll.user32
            main = {"number": 1, "left": 0, "top": 0, "width": user32.GetSystemMetrics(0),
                    "height": user32.GetSystemMetrics(1)}
        found.append(Screen(main["number"], "", 0, 0, main["width"], main["height"], True))
    found.sort(key=lambda s: (s.left, s.top))
    _cache.update(at=time.monotonic(), screens=found)
    return found


def main_screen_size():
    """(width, height) of the main screen in real pixels, or None off Windows (used for "a desktop wallpaper")."""
    if sys.platform != "win32":
        return None
    try:
        main = next((d for d in _displays() if d["primary"]), None)
    except OSError:
        return None
    return (main["width"], main["height"]) if main else None


def _set_old_way(path):
    import winreg

    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Control Panel\Desktop", 0, winreg.KEY_SET_VALUE) as key:
        winreg.SetValueEx(key, "WallpaperStyle", 0, winreg.REG_SZ, "10")  # fill
        winreg.SetValueEx(key, "TileWallpaper", 0, winreg.REG_SZ, "0")
    if not ctypes.windll.user32.SystemParametersInfoW(20, 0, str(path), 3):  # SPI_SETDESKWALLPAPER, save + broadcast
        raise WallpaperError("Windows didn't accept the wallpaper.")


def _current_old_way():
    buffer = ctypes.create_unicode_buffer(1024)
    ctypes.windll.user32.SystemParametersInfoW(0x73, 1024, buffer, 0)  # SPI_GETDESKWALLPAPER
    return buffer.value


def current():
    """{monitor_id: wallpaper file} right now."""
    found = screens()
    if found and found[0].monitor_id:
        return _on_com_thread(lambda desktop: {s.monitor_id: desktop.get(s.monitor_id) for s in found})
    return {"": _current_old_way()}


def _apply(assignments):
    """assignments: [(Screen, file)]. Sets them all, remembering what was there before."""
    state = load_state()
    before = current()
    state.setdefault("original", {})
    for screen, _file in assignments:
        old = before.get(screen.monitor_id)
        if old and not Path(old).resolve().is_relative_to(OUTPUT.resolve()):
            state["original"].setdefault(screen.monitor_id, old)  # what he had before Maeve ever changed it
    state["previous"] = before
    if assignments and assignments[0][0].monitor_id:
        def work(desktop):
            desktop.fill()  # the files are already the exact size, so "fill" shows them pixel for pixel
            for screen, file in assignments:
                desktop.set(screen.monitor_id, file)
        _on_com_thread(work)
    else:
        _set_old_way(assignments[0][1])
    save_state(state)
    _prune(keep=[file for _screen, file in assignments] + list(current().values()))


def _pick_screens(screen=None):
    found = screens(fresh=True)
    if screen in (None, "all", "every", "both", ""):
        return found
    if isinstance(screen, Screen):
        return [screen]
    text = str(screen).strip().casefold()
    if text in ("main", "primary"):
        return [next((s for s in found if s.primary), found[0])]
    if text == "left":
        return [found[0]]
    if text == "right":
        return [found[-1]]
    if text.isdecimal():
        number = int(text)
        match = next((s for s in found if s.number == number), None)
        if match is None and 1 <= number <= len(found):
            match = found[number - 1]  # "second screen" counted left to right
        if match is not None:
            return [match]
    raise WallpaperError(f"I can't find that screen. This PC has: " + "; ".join(s.label for s in found) + ".")


def set_wallpaper(picture, screen=None, fit="auto"):
    """Set one picture on every screen (or one screen). Returns a short sentence saying what happened."""
    picture = Path(picture)
    if not picture.is_file() or picture.suffix.casefold() not in PICTURE_SUFFIXES:
        raise WallpaperError(f"There's no picture at {picture}.")
    fit = fit if fit in FITS else "auto"
    with _lock:
        chosen = _pick_screens(screen)
        _apply([(s, screen_copy(picture, s, fit)) for s in chosen])
    sizes = ", ".join(f"{s.width:,} × {s.height:,}" for s in chosen)
    where = "your screen" if len(screens()) == 1 else \
        f"screen {chosen[0].number}" if len(chosen) == 1 else f"all {len(chosen)} screens"
    return f"Done, {picture.name} is your wallpaper on {where}, made at exactly {sizes}."


def set_each(pictures, fit="auto"):
    """One picture per screen, in left-to-right order (repeats when there are fewer pictures than screens)."""
    pictures = [Path(p) for p in pictures if Path(p).is_file()]
    if not pictures:
        raise WallpaperError("None of those pictures exist any more.")
    with _lock:
        found = screens(fresh=True)
        _apply([(s, screen_copy(pictures[i % len(pictures)], s, fit)) for i, s in enumerate(found)])
    return f"Done, one picture on each of your {len(found)} screens." if len(found) > 1 else \
        f"Done, {pictures[0].name} is your wallpaper."


def restore_previous(original=False):
    """Put back the wallpaper from before Maeve's last change (or from before she ever changed it)."""
    state = load_state()
    saved = state.get("original" if original else "previous") or {}
    if not saved:
        raise WallpaperError("I don't have an earlier wallpaper saved.")
    with _lock:
        found = {s.monitor_id: s for s in screens(fresh=True)}
        pairs = [(found[m], f) for m, f in saved.items() if m in found and f and Path(f).is_file()]
        if not pairs:
            raise WallpaperError("The earlier wallpaper file isn't there any more.")
        _apply(pairs)
    return "Your original wallpaper is back." if original else "Your previous wallpaper is back."


# ---- State and rotation -------------------------------------------------------------------------------------------

def load_state():
    try:
        return json.loads(STATE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_state(state):
    STATE.parent.mkdir(parents=True, exist_ok=True)
    partial = STATE.with_suffix(".tmp")
    partial.write_text(json.dumps(state, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(partial, STATE)


def rotation():
    return load_state().get("rotation") or {}


def favorite_pictures(database):
    uri = Path(database).resolve().as_uri() + "?mode=ro"
    try:
        with sqlite3.connect(uri, uri=True, timeout=2) as db:
            rows = db.execute("SELECT path FROM favorite_pictures ORDER BY added").fetchall()
    except sqlite3.Error:
        return []
    return [row[0] for row in rows if Path(row[0]).is_file()]


def _pool(settings):
    if settings.get("source") == "list":
        return [p for p in settings.get("paths", []) if Path(p).is_file()]
    return favorite_pictures(settings.get("database", ""))


def start_rotation(*, database=None, profile=None, paths=None, every="day", fit="auto", register=True):
    """Turn on rotation of favorites (database given) or of a chosen set of pictures (paths given)."""
    every = every if every in EVERY else "day"
    settings = {"on": True, "every": every, "fit": fit if fit in FITS else "auto", "deck": [], "last": 0}
    if paths:
        settings.update(source="list", paths=[str(Path(p).resolve()) for p in paths])
        what = f"these {len(settings['paths'])} pictures"
    else:
        settings.update(source="favorites", database=str(Path(database).resolve()), profile=profile or "")
        what = "your favorite pictures"
    pool = _pool(settings)
    if not pool:
        raise WallpaperError("You don't have any favorite pictures yet. Star some in the gallery first."
                             if not paths else "None of those pictures exist any more.")
    state = load_state()
    state["rotation"] = settings
    save_state(state)
    message = next_wallpaper(force=True)
    note = ""
    if register:
        try:
            register_task()
        except (OSError, WallpaperError, subprocess.SubprocessError):
            note = " (It'll change while I'm open; I couldn't add the background task for when I'm closed.)"
    return f"Wallpaper rotation is on: {what}, {EVERY_LABELS[every]}. {message}{note}"


def stop_rotation():
    state = load_state()
    if not (state.get("rotation") or {}).get("on"):
        unregister_task()
        return "Wallpaper rotation was already off."
    state["rotation"]["on"] = False
    save_state(state)
    unregister_task()
    return "Wallpaper rotation is off. Your current wallpaper stays."


def due(now=None):
    settings = rotation()
    if not settings.get("on"):
        return False
    return (now or time.time()) - settings.get("last", 0) >= EVERY.get(settings.get("every"), 86400) - 60


def next_wallpaper(force=False):
    """Change to the next picture(s) in the rotation: a shuffled deck, so nothing repeats until all have shown."""
    with _lock:
        state = load_state()
        settings = state.get("rotation") or {}
        if not settings.get("on"):
            raise WallpaperError("Wallpaper rotation is off. Ask me to rotate your favorites to turn it on.")
        if not force and not due():
            return ""
        pool = _pool(settings)
        if not pool:
            raise WallpaperError("There are no pictures to rotate (no favorites, or the files were moved).")
        found = screens(fresh=True)
        deck = [p for p in settings.get("deck", []) if p in pool]
        picked = []
        for _screen in found:
            if not deck:
                deck = random.sample(pool, len(pool))
                if picked and len(deck) > 1 and deck[0] in picked:
                    deck.append(deck.pop(0))
            picked.append(deck.pop(0))
        settings.update(deck=deck, last=time.time())
        state["rotation"] = settings
        save_state(state)  # save first so a second checker (app + Task Scheduler) doesn't change it twice
        _apply([(s, screen_copy(p, s, settings.get("fit", "auto"))) for s, p in zip(found, picked)])
    names = ", ".join(dict.fromkeys(Path(p).name for p in picked))
    return f"Now showing {names}."


def _pythonw():
    here = Path(sys.executable)
    candidate = here.with_name("pythonw.exe")
    return candidate if candidate.is_file() else here


def register_task():
    """A per-user scheduled task that checks every 30 minutes whether it's time for the next wallpaper."""
    if sys.platform != "win32":
        return
    command = f'"{_pythonw()}" -X utf8 -B "{Path(__file__).resolve()}" rotate'
    result = subprocess.run(["schtasks", "/Create", "/F", "/TN", TASK_NAME, "/SC", "MINUTE", "/MO", "30",
                             "/TR", command], capture_output=True, text=True, timeout=30,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if result.returncode:
        raise WallpaperError((result.stderr or result.stdout).strip() or "schtasks failed")


def unregister_task():
    if sys.platform != "win32":
        return
    subprocess.run(["schtasks", "/Delete", "/F", "/TN", TASK_NAME], capture_output=True, text=True, timeout=30,
                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def start_in_app(report=None, every=600):
    """While Maeve is open, check every 10 minutes whether the rotation is due."""
    def loop():
        while True:
            try:
                if due():
                    message = next_wallpaper()
                    if message and report is not None:
                        report(message)
            except Exception as error:  # never let the wallpaper break the chat window
                _log(f"in-app rotation: {error}")
            time.sleep(every)

    threading.Thread(target=loop, name="Maeve wallpaper rotation", daemon=True).start()


def _log(text):
    try:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        lines = LOG.read_text(encoding="utf-8").splitlines()[-200:] if LOG.is_file() else []
        lines.append(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {text}")
        LOG.write_text("\n".join(lines) + "\n", encoding="utf-8")
    except OSError:
        pass


# ---- Chat ---------------------------------------------------------------------------------------------------------

_WALL = r"(?:desktop |pc |computer |screen |monitor )?(?:wallpapers?|backgrounds?)"
_PICTURE = (r"(?:this|that|it|this one|that one|the (?:last|latest|newest|previous|recent|new) "
            r"(?:one|picture|pic|image|photo)|the one before(?: that)?|the (?:picture|pic|image|photo)"
            r"(?: you (?:just )?(?:made|drew|did))?)")
_SET = [re.compile(p, re.I) for p in (
    rf"\b(?:set|make|use|put|change|switch|apply)\b[^.!?\n]{{0,25}}\b{_PICTURE}\b[^.!?\n]{{0,20}}"
    rf"\b(?:as|into|for|to|on) (?:my |the |a )?{_WALL}\b",
    rf"\b(?:make|set) {_PICTURE} my {_WALL}\b",
    rf"\b(?:set|change|switch|update|make) my {_WALL} (?:to|with|as|into) {_PICTURE}\b",
)]
_ROTATE = re.compile(rf"\b(?:rotate|rotating|cycle|cycling|shuffle|shuffling)\b[^.!?\n]{{0,40}}\b{_WALL}\b|"
                     rf"\b{_WALL}\b[^.!?\n]{{0,30}}\b(?:rotat\w*|cycl\w*|shuffl\w*)\b|"
                     rf"\b(?:change|switch|swap)\b[^.!?\n]{{0,25}}\b{_WALL}\b[^.!?\n]{{0,30}}"
                     rf"\b(?:every|each|daily|hourly|weekly)\b", re.I)
_STOP = re.compile(r"\b(?:stop|turn off|disable|pause|end|cancel|no more)\b", re.I)
_NEXT = re.compile(rf"^\W*(?:(?:next|skip|shuffle|another|different)(?: the| my)? {_WALL}|"
                   rf"(?:change|switch|skip) (?:to )?(?:the )?next {_WALL}|"
                   rf"(?:give me |show me )?(?:the )?next {_WALL}(?: please)?)\W*$", re.I)
_UNDO = re.compile(rf"\b(?:put|change|set|switch|bring|restore|revert|go)\b[^.!?\n]{{0,25}}"
                   rf"\b(?:old|previous|original|last|back)\b[^.!?\n]{{0,20}}\b{_WALL}\b|"
                   rf"\bundo (?:the |my )?{_WALL}\b|\b{_WALL}\b[^.!?\n]{{0,12}}\bback\b", re.I)
_ORDINALS = {"first": 1, "1st": 1, "second": 2, "2nd": 2, "third": 3, "3rd": 3, "fourth": 4, "4th": 4,
             "one": 1, "two": 2, "three": 3, "four": 4}


def _screen_in(text):
    match = re.search(r"\b(?:on|for|to) (?:my |the )?(?:(left|right|main|primary|first|1st|second|2nd|third|3rd|"
                      r"fourth|4th)(?:[- ]hand)? (?:screen|monitor|display)|(?:screen|monitor|display) "
                      r"(\d|one|two|three|four))\b", text, re.I)
    if not match:
        return None
    word = (match.group(1) or match.group(2)).casefold()
    return str(_ORDINALS.get(word, word))


def chat_command(line):
    """What a chat message asks of the wallpaper, or None: {"action": set|rotate|stop|next|undo, ...}."""
    text = " ".join((line or "").split())
    if not text or len(text) > 300 or re.search(r"\b(?:phone|iphone|android|lock ?screen)\b", text, re.I):
        return None
    if _ROTATE.search(text):
        if _STOP.search(text):
            return {"action": "stop"}
        every = "hour" if re.search(r"\bhour(?:ly)?\b", text, re.I) else \
            "week" if re.search(r"\bweek(?:ly)?\b", text, re.I) else "day"
        return {"action": "rotate", "every": every}
    if _NEXT.search(text):
        return {"action": "next"}
    undo = {"action": "undo", "original": bool(re.search(r"\boriginal\b", text, re.I))}
    for pattern in _SET:
        match = pattern.search(text)
        if match:
            if re.search(r"\bback\b", text, re.I):
                return undo
            which = 1 if re.search(r"\bprevious\b|\bone before\b", match.group(0), re.I) else 0
            fit = "fit" if re.search(r"\b(?:whole|entire|full) (?:picture|image|thing)\b|\bdon'?t crop\b|"
                                     r"\bwithout cropping\b", text, re.I) else \
                "fill" if re.search(r"\b(?:crop|fill)\b", text, re.I) else "auto"
            return {"action": "set", "which": which, "screen": _screen_in(text), "fit": fit}
    if _UNDO.search(text):
        return undo
    return None


def run_chat_command(command, *, pictures=(), database=None, profile=None):
    """Carry out a chat_command result. pictures: newest-first candidates for "that picture"."""
    action = command["action"]
    if action == "set":
        pictures = [p for p in pictures if p and Path(p).is_file()]
        if len(pictures) <= command.get("which", 0):
            raise WallpaperError("I don't have a picture to use yet. Make one first, or pick one in the gallery.")
        return set_wallpaper(pictures[command.get("which", 0)], command.get("screen"), command.get("fit", "auto"))
    if action == "rotate":
        return start_rotation(database=database, profile=profile, every=command.get("every", "day"))
    if action == "stop":
        return stop_rotation()
    if action == "next":
        if not rotation().get("on"):
            raise WallpaperError("Wallpaper rotation is off. Ask me to rotate your favorites and I'll start it.")
        return next_wallpaper(force=True)
    if action == "undo":
        return restore_previous(original=command.get("original", False))
    raise WallpaperError("I didn't understand that wallpaper request.")


# ---- Menus (gallery and right-click) ------------------------------------------------------------------------------

def run_in_background(report, work):
    """Run work() off the Tk thread; report(text) gets its result or the error."""
    def run():
        try:
            report(work())
        except (OSError, WallpaperError, ValueError) as error:
            report(f"Couldn't change the wallpaper: {error}")

    threading.Thread(target=run, name="Maeve wallpaper", daemon=True).start()


def fill_menu(menu, tk, paths, *, report, database, profile, menu_options=None, extend=None):
    """Add the wallpaper choices for these pictures to a Tk menu."""
    paths = [Path(p) for p in paths]
    try:
        found = screens()
    except (OSError, WallpaperError) as error:
        menu.add_command(label=f"Wallpaper unavailable ({error})", state="disabled")
        return
    if len(paths) == 1:
        picture = paths[0]
        menu.add_command(label="Set on every screen" if len(found) > 1 else "Set as wallpaper",
                         command=lambda: run_in_background(report, lambda: set_wallpaper(picture)))
        if len(found) > 1:
            for screen in found:
                menu.add_command(label=f"Set on {screen.label}", command=lambda s=screen: run_in_background(
                    report, lambda: set_wallpaper(picture, s)))
        fits = tk.Menu(menu, **(menu_options or {}))
        fits.add_command(label="Whole picture (blurred edges, no cropping)",
                         command=lambda: run_in_background(report, lambda: set_wallpaper(picture, fit="fit")))
        fits.add_command(label="Fill the screen (crop the edges)",
                         command=lambda: run_in_background(report, lambda: set_wallpaper(picture, fit="fill")))
        menu.add_cascade(label="Set on every screen as…" if len(found) > 1 else "Set as…", menu=fits)
        if extend is not None:
            menu.add_separator()
            for screen in found:
                menu.add_command(label=f"Extend the scene to fit {screen.label.split(' · ')[0].lower()} "
                                       f"({screen.width}×{screen.height})…",
                                 command=lambda s=screen: extend(picture, s))
    else:
        if len(found) > 1:
            menu.add_command(label=f"One per screen ({min(len(paths), len(found))} of these)",
                             command=lambda: run_in_background(report, lambda: set_each(paths)))
        for every in ("hour", "day", "week"):
            menu.add_command(label=f"Rotate these {len(paths)} {EVERY_LABELS[every]}",
                             command=lambda e=every: run_in_background(report, lambda: start_rotation(
                                 paths=paths, every=e)))
    menu.add_separator()
    add_rotation_items(menu, report=report, database=database, profile=profile)


def add_rotation_items(menu, *, report, database, profile):
    settings = rotation()
    on = settings.get("on")
    favorites = on and settings.get("source") == "favorites"
    for every in ("hour", "day", "week"):
        mark = "● " if favorites and settings.get("every") == every else ""
        menu.add_command(label=f"{mark}Rotate favorites {EVERY_LABELS[every]}",
                         command=lambda e=every: run_in_background(report, lambda: start_rotation(
                             database=database, profile=profile, every=e)))
    menu.add_command(label="Next wallpaper now", state="normal" if on else "disabled",
                     command=lambda: run_in_background(report, lambda: next_wallpaper(force=True)))
    menu.add_command(label="Stop rotating", state="normal" if on else "disabled",
                     command=lambda: run_in_background(report, stop_rotation))
    state = load_state()
    menu.add_command(label="Put my previous wallpaper back", state="normal" if state.get("previous") else "disabled",
                     command=lambda: run_in_background(report, restore_previous))
    menu.add_command(label="Put my original wallpaper back", state="normal" if state.get("original") else "disabled",
                     command=lambda: run_in_background(report, lambda: restore_previous(original=True)))


# ---- Command line -------------------------------------------------------------------------------------------------

def main(argv):
    if not argv or argv[0] in ("-h", "--help", "help"):
        print(__doc__)
        return 0
    try:
        if argv[0] == "screens":
            for screen in screens(fresh=True):
                print(screen.label, f"at ({screen.left}, {screen.top})", screen.monitor_id[:60])
            print("Now:", json.dumps(current(), indent=2))
        elif argv[0] == "set" and len(argv) > 1:
            print(set_wallpaper(argv[1], argv[2] if len(argv) > 2 else None))
        elif argv[0] == "rotate":
            if due():
                message = next_wallpaper()
                _log(f"rotated: {message}")
        elif argv[0] == "next":
            print(next_wallpaper(force=True))
        elif argv[0] == "stop":
            print(stop_rotation())
        else:
            print(__doc__)
            return 2
    except (OSError, WallpaperError) as error:
        _log(f"{argv[0]}: {error}")
        print(error, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
