"""What Maeve is doing right now, shared between her apps and her tray icon (maeve_tray.py).

Each Maeve process (her chat window, the Hub, the phone server) leaves a small "app" file in data/activity while it
runs, and every job she works on (a reply, a picture, a video, an album cover, a Tales scene, a Books chapter) leaves
a "job" file for as long as it runs. The tray reads the folder once a second. Files left behind by a process that
crashed are ignored (the tray checks the process is still alive) and tidied away.

Nothing here may ever break the work it describes: every write is best effort.
"""
import jaeger_brand as _jaeger_brand; _jaeger_brand.install()  # JaegerAI: her name and colors

from contextlib import contextmanager
import atexit
import itertools
import json
import os
from pathlib import Path
import sys
import threading
import time

ROOT = Path(__file__).resolve().parent
FOLDER = ROOT / "data/activity"

# kind -> (icon colour group, default words). The tray shows the words; the group picks the icon's colour.
KINDS = {
    "chat": ("think", "Writing a reply"),
    "picture": ("draw", "Drawing a picture"),
    "edit": ("draw", "Editing a picture"),
    "video": ("animate", "Making a video"),
    "cover": ("draw", "Redrawing a Music album cover"),
    "books": ("think", "Working in Maeve Books"),
    "tales": ("think", "Running your Maeve Tales story"),
    "studio": ("animate", "Working in Studio"),
    "hub": ("think", "Working in the Hub"),
    "music": ("think", "Working in Maeve Music"),
    "gpu": ("think", "Thinking"),
}
APPS = {"chat": "Maeve", "hub": "Maeve Hub", "phone": "Phone Maeve", "tray": "Tray"}

_local = threading.local()
_counter = itertools.count(1)
_app = {"name": None}


def _write(path, data):
    try:
        FOLDER.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data), encoding="utf-8")
        os.replace(tmp, path)
        return True
    except OSError:
        return False


def _remove(path):
    try:
        path.unlink()
    except OSError:
        pass


def process_started(pid=None):
    """When a process started (seconds, Windows file time based), so a reused process id isn't mistaken for Maeve."""
    if sys.platform != "win32":
        return 0
    try:
        import ctypes
        from ctypes import wintypes

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        kernel.GetProcessTimes.argtypes = (wintypes.HANDLE,) + (ctypes.POINTER(wintypes.FILETIME),) * 4
        kernel.GetExitCodeProcess.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
        kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
        handle = kernel.OpenProcess(0x1000, False, pid or os.getpid())  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return None
        try:
            code = wintypes.DWORD()
            if kernel.GetExitCodeProcess(handle, ctypes.byref(code)) and code.value != 259:  # STILL_ACTIVE
                return None
            times = [wintypes.FILETIME() for _ in range(4)]
            if not kernel.GetProcessTimes(handle, *map(ctypes.byref, times)):
                return 0
            created = times[0]
            return ((created.dwHighDateTime << 32) | created.dwLowDateTime) // 10_000_000
        finally:
            kernel.CloseHandle(handle)
    except Exception:  # noqa: BLE001 - unknown means "assume alive"
        return 0


def alive(pid, started=0):
    if sys.platform != "win32":
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False
    now = process_started(pid)
    if now is None:
        return False
    return not (started and now and abs(now - started) > 2)


def register_app(name):
    """Mark this process as one of Maeve's apps ("chat", "hub", "phone") until it exits."""
    if _app["name"]:
        return
    _app["name"] = name
    path = FOLDER / f"app-{name}-{os.getpid()}.json"
    if _write(path, {"app": name, "pid": os.getpid(), "started": process_started() or 0, "since": time.time()}):
        atexit.register(_remove, path)


def current():
    """The innermost job this thread is doing, or None."""
    stack = getattr(_local, "stack", None)
    return stack[-1] if stack else None


@contextmanager
def doing(kind, words=None, *, where=None, background=False):
    """Record a job for the tray while the block runs. kind is a key of KINDS; words replace its default text."""
    stack = getattr(_local, "stack", None)
    if stack is None:
        stack = _local.stack = []
    outer = stack[-1] if stack else None
    job = {
        "kind": kind,
        "words": words or KINDS.get(kind, ("think", "Working"))[1],
        "where": where or (outer or {}).get("where") or _app["name"] or "",
        "background": bool(background or (outer or {}).get("background")),
        "pid": os.getpid(),
        "started": process_started() or 0,
        "thread": threading.get_ident(),
        "depth": len(stack),
        "since": time.time(),
    }
    path = FOLDER / f"job-{os.getpid()}-{next(_counter)}.json"
    written = _write(path, job)
    stack.append(job)
    try:
        yield job
    finally:
        # by identity: a slot entered on one thread and left on another still tidies the right list
        for index in range(len(stack) - 1, -1, -1):
            if stack[index] is job:
                del stack[index]
                break
        if written:
            _remove(path)


@contextmanager
def gpu_fallback(module_name, background=False):
    """inference_slot's record when its caller didn't say what the job is: guessed from the calling module."""
    if current() is not None:
        yield
        return
    name = (module_name or "").rpartition(".")[2]
    kind = ("books" if name.startswith("maeve_books") else "tales" if name.startswith("maeve_tales")
            else "studio" if name in ("maeve_studio3d", "maeve_video_studio", "maeve_picture_studio")
            else "cover" if name == "maeve_music" and background else "music" if name == "maeve_music"
            else "hub" if name.startswith("maeve_hub") else "gpu")
    with doing(kind, where=kind if kind in PLACES else None, background=background):
        yield


def snapshot(tidy=True):
    """(apps, jobs) from data/activity, only for processes that are still running. Stale files are removed."""
    apps, jobs = [], []
    try:
        entries = list(FOLDER.glob("*.json"))
    except OSError:
        return apps, jobs
    checked = {}
    for path in entries:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        pid = data.get("pid")
        if not isinstance(pid, int):
            continue
        key = (pid, data.get("started", 0))
        if key not in checked:
            checked[key] = alive(pid, data.get("started", 0))
        if not checked[key]:
            if tidy:
                _remove(path)
            continue
        (apps if path.name.startswith("app-") else jobs).append(data)
    return apps, jobs


def current_jobs(jobs):
    """One line per thread: the innermost job, with the app it runs in. Newest first, foreground before background."""
    by_thread = {}
    for job in jobs:
        key = (job.get("pid"), job.get("thread"))
        if key not in by_thread or job.get("depth", 0) >= by_thread[key].get("depth", 0):
            by_thread[key] = job
    picked = list(by_thread.values())
    picked.sort(key=lambda job: (bool(job.get("background")), -float(job.get("since", 0))))
    return picked


PLACES = {"books": "Books", "tales": "Tales", "studio": "Studio", "music": "Music", "hub": "Hub", "phone": "phone"}


def describe(job, now=None):
    """Plain words for one job, e.g. "Drawing a picture (Tales, 2 min)"."""
    words = job.get("words") or "Working"
    extras = []
    where = job.get("where")
    if where in PLACES and PLACES[where].lower() not in words.lower():
        extras.append(("on your " if where == "phone" else "in ") + PLACES[where])
    seconds = max(0, (now or time.time()) - float(job.get("since", 0)))
    if seconds >= 60:
        extras.append(f"{int(seconds // 60)} min")
    if job.get("background"):
        extras.append("in the background")
    return words + (f" ({', '.join(extras)})" if extras else "")


def colour(jobs):
    """The tray icon colour group for the most important current job (None when idle)."""
    picked = current_jobs(jobs)
    if not picked:
        return None, False
    job = picked[0]
    return KINDS.get(job.get("kind"), ("think", ""))[0], bool(job.get("background"))
