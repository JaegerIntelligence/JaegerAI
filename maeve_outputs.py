"""Where Maeve saves what she makes: pictures, videos, 3D models and sounds.

The user can send each kind to a folder of his choice (another drive, a USB stick, a NAS share). Maeve keeps her own
named subfolders inside the chosen folder, so chats, profiles and Studio tabs never mix:

    pictures  ->  <folder>\\Maeve Pictures, <folder>\\Maeve Pictures (Professional), <folder>\\Maeve Studio Pictures
    videos    ->  <folder>\\Maeve Videos, <folder>\\Maeve Videos (Professional)
    models    ->  <folder>\\Maeve 3D Models, <folder>\\Maeve Animations
    sounds    ->  <folder>\\Maeve Sounds          (Studio sounds and music)

Nothing chosen means the usual places under MaeveAI\\outputs. The choice is per PC (data/output-folders.json), so the
laptop keeps its own. When the chosen drive is missing (an unplugged USB stick, the laptop away from home) new files go
to outputs\\ instead and Maeve says so once.

Galleries read every folder a kind has ever used (the current one, earlier choices and outputs\\), so nothing goes
missing when the choice changes. "Move" copies old files into the current folder, checks every copy byte for byte,
and only then removes the original; a record of each move lets saved chats still find their pictures.
"""
import jaeger_brand as _jaeger_brand; _jaeger_brand.install()  # JaegerAI: her name and colors

import hashlib
import json
import os
from pathlib import Path
import shutil
import threading
import time

ROOT = Path(__file__).resolve().parent
SETTINGS = ROOT / "data" / "output-folders.json"

KINDS = {
    "pictures": {"label": "Pictures", "parts": {
        "personal": ("outputs/maeve-images", "Maeve Pictures"),
        "professional": ("outputs/professional/maeve-images", "Maeve Pictures (Professional)"),
        "studio": ("outputs/picture-studio", "Maeve Studio Pictures"),
    }},
    "videos": {"label": "Videos", "parts": {
        "personal": ("outputs/maeve-videos", "Maeve Videos"),
        "professional": ("outputs/professional/maeve-videos", "Maeve Videos (Professional)"),
    }},
    "models": {"label": "3D models", "parts": {
        "studio": ("outputs/3d-studio", "Maeve 3D Models"),
        "animations": ("outputs/animation-studio", "Maeve Animations"),
    }},
    "sounds": {"label": "Sounds and music", "parts": {
        "studio": ("outputs/sound-studio", "Maeve Sounds"),
    }},
}
ALIASES = {"picture": "pictures", "pics": "pictures", "images": "pictures", "image": "pictures", "photos": "pictures",
           "photo": "pictures", "art": "pictures", "video": "videos", "clips": "videos", "clip": "videos",
           "model": "models", "3d": "models", "3d models": "models", "3d-models": "models", "animations": "models",
           "sound": "sounds", "music": "sounds", "audio": "sounds", "songs": "sounds", "sounds and music": "sounds"}
# MaeveAI folders a save folder may never be in: her code, references, engines and settings.
_FORBIDDEN_IN_ROOT = ("References", "ai-toolkit", "runtime", "custom", "data", "assets", "tools", "tests", ".git",
                      "projects", "templates", "backups")

_lock = threading.RLock()
_cache = {"stamp": None, "data": None}
_available = {}        # base folder -> (checked at, available)
_warned = set()        # kinds whose missing folder was already announced this run
_listeners = []        # callables(text) told when a chosen folder is missing (the chat app shows a toast)


class OutputFolderError(ValueError):
    pass


# ----- saved choices -----

def _store(path):
    """A path as saved in the settings: relative to MaeveAI when inside it, so a copy on the laptop still works."""
    path = Path(path)
    try:
        return path.resolve().relative_to(ROOT.resolve()).as_posix()
    except (OSError, ValueError):
        return str(path)


def _load_path(text):
    path = Path(text)
    return path if path.is_absolute() else ROOT / path


def _read():
    try:
        stamp = SETTINGS.stat().st_mtime_ns
    except OSError:
        stamp = None
    with _lock:
        if _cache["stamp"] == stamp and _cache["data"] is not None:
            return _cache["data"]
        data = {}
        if stamp is not None:
            try:
                data = json.loads(SETTINGS.read_text(encoding="utf-8-sig"))
            except (OSError, ValueError):
                data = {}
        data = data if isinstance(data, dict) else {}
        for key in ("folders", "history"):
            data[key] = data.get(key) if isinstance(data.get(key), dict) else {}
        data["moves"] = data.get("moves") if isinstance(data.get("moves"), list) else []
        _cache.update(stamp=stamp, data=data)
        return data


def _write(data):
    SETTINGS.parent.mkdir(parents=True, exist_ok=True)
    partial = SETTINGS.with_name(SETTINGS.name + ".partial")
    partial.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    os.replace(partial, SETTINGS)
    with _lock:
        _cache.update(stamp=None, data=None)
        _available.clear()


def kind_of(name):
    """'pictures', 'videos', 'models' or 'sounds' from a word such as 'images' or 'music', else None."""
    word = " ".join(str(name or "").casefold().split())
    return word if word in KINDS else ALIASES.get(word)


def chosen(kind):
    """The folder the user picked for this kind, or None for the usual outputs folder."""
    text = _read()["folders"].get(kind)
    return _load_path(text) if text else None


def default(kind, part):
    return ROOT / KINDS[kind]["parts"][part][0]


def _sub(kind, part, base):
    return Path(base) / KINDS[kind]["parts"][part][1]


def available(base):
    """True when the chosen folder's drive is there and the folder exists or can be made."""
    base = Path(base)
    key = os.path.normcase(str(base))
    now = time.monotonic()
    with _lock:
        cached = _available.get(key)
        if cached and now - cached[0] < 30:
            return cached[1]
    try:
        ok = Path(base.anchor).exists() and (base.is_dir() or not base.exists())
        if ok and not base.exists():
            base.mkdir(parents=True, exist_ok=True)
        ok = ok and base.is_dir()
    except OSError:
        ok = False
    with _lock:
        _available[key] = (now, ok)
    return ok


def on_notice(callback):
    """Call callback(text) for notices: the first time in a run that a chosen folder is missing (outputs\\ is used
    instead), and when a background move finishes. The chat app shows them as Windows notifications."""
    if callback not in _listeners:
        _listeners.append(callback)


def _notify(text):
    for callback in list(_listeners):
        try:
            callback(text)
        except Exception:  # noqa: BLE001  (a notice must never stop a save)
            pass


def _announce(kind, base):
    with _lock:
        if kind in _warned:
            return
        _warned.add(kind)
    text = (f"{base} isn't available right now, so Maeve is saving {KINDS[kind]['label'].lower()} in "
            f"MaeveAI\\outputs until it's back.")
    _notify(text)


def folder(kind, part):
    """Where a new file of this kind goes now. Falls back to outputs\\ when the chosen drive is missing."""
    base = chosen(kind)
    if base is not None:
        if available(base):
            return _sub(kind, part, base)
        _announce(kind, base)
    return default(kind, part)


def folders(kind, part):
    """Every folder this kind and part has used, current first: for galleries and lookups. Some may be missing."""
    data = _read()
    found = [folder(kind, part)]
    bases = [chosen(kind)] + [_load_path(text) for text in data["history"].get(kind, [])]
    found += [_sub(kind, part, base) for base in bases if base is not None]
    found.append(default(kind, part))
    unique, seen = [], set()
    for path in found:
        key = os.path.normcase(os.path.abspath(path))
        if key not in seen:
            seen.add(key)
            unique.append(Path(path))
    return unique


def existing(kind, part):
    """folders() that are there right now (a missing drive is skipped quickly)."""
    result = []
    for path in folders(kind, part):
        try:
            if Path(path.anchor).exists() and path.is_dir():
                result.append(path)
        except OSError:
            continue
    return result


def owner(path):
    """(kind, part) of the saved-output folder holding path, the most specific match, or None."""
    try:
        path = Path(path).resolve()
    except OSError:
        return None
    best, best_len = None, -1
    for kind, spec in KINDS.items():
        for part in spec["parts"]:
            for root in folders(kind, part):
                try:
                    root = root.resolve()
                except OSError:
                    continue
                if path.is_relative_to(root) and len(root.parts) > best_len:
                    best, best_len = (kind, part), len(root.parts)
    return best


def within(path, kind, part):
    """True when path is in one of this kind's folders for part, and no more specific saved-output folder."""
    return owner(path) == (kind, part)


def stored(path):
    """How to save a file's path in a chat: relative to MaeveAI when inside it, otherwise the full path."""
    return _store(path)


def locate(path):
    """The file's current place: itself when it's there, otherwise where a Move put it (or None)."""
    if path is None:
        return None
    path = Path(path)
    if not path.is_absolute():
        path = ROOT / path
    try:
        if path.exists():
            return path
    except OSError:
        pass
    moves = _read()["moves"]
    if not moves:
        return None
    table = {os.path.normcase(os.path.abspath(_load_path(item["from"]))): _load_path(item["to"])
             for item in moves if isinstance(item, dict) and item.get("from") and item.get("to")}
    probe = Path(os.path.abspath(path))
    for parent in (probe, *probe.parents):
        target = table.get(os.path.normcase(str(parent)))
        if target is not None:
            moved = target / probe.relative_to(parent)
            try:
                if moved.exists():
                    return moved
            except OSError:
                return None
    return None


# ----- changing the choice -----

def check_folder(text):
    """A usable folder from what the user typed or picked, or OutputFolderError saying why not."""
    text = str(text or "").strip().strip('"').strip("'").strip()
    if not text:
        raise OutputFolderError("Give a folder, for example D:\\Art.")
    path = Path(os.path.expandvars(os.path.expanduser(text)))
    if not path.is_absolute():
        raise OutputFolderError("Give the full folder path, starting with a drive letter, for example D:\\Art.")
    path = Path(os.path.abspath(path))
    root = ROOT.resolve()
    if path == root or root.is_relative_to(path) and path != Path(path.anchor):
        raise OutputFolderError("Choose a folder outside MaeveAI's own folder.")
    if path.is_relative_to(root):
        if path.relative_to(root).parts[0] in _FORBIDDEN_IN_ROOT:
            raise OutputFolderError("That folder holds Maeve's own files. Choose another one.")
    windows = Path(os.environ.get("SystemRoot", r"C:\Windows"))
    for system in (windows, Path(os.environ.get("ProgramFiles", r"C:\Program Files")),
                   Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"))):
        if os.path.normcase(str(path)).startswith(os.path.normcase(str(system))):
            raise OutputFolderError("Windows and program folders can't hold Maeve's files. Choose another folder.")
    if not Path(path.anchor).exists():
        raise OutputFolderError(f"The drive {path.anchor} isn't there right now. Plug it in and try again.")
    if path.exists() and not path.is_dir():
        raise OutputFolderError("That's a file, not a folder.")
    try:
        path.mkdir(parents=True, exist_ok=True)
        probe = path / f".maeve-write-test-{os.getpid()}"
        probe.write_bytes(b"ok")
        probe.unlink()
    except OSError as error:
        raise OutputFolderError(f"Maeve can't save in {path}: {error.strerror or error}") from error
    return path


def set_folder(kind, text):
    """Send this kind to a folder (None or '' for the usual outputs folder). Returns the folder or None."""
    if kind not in KINDS:
        raise OutputFolderError(f"Pick one of: {', '.join(KINDS)}.")
    path = check_folder(text) if text else None
    with _lock:
        data = json.loads(json.dumps(_read()))
        old = data["folders"].get(kind)
        history = [item for item in data["history"].get(kind, []) if item]
        if old and old not in history:
            history.insert(0, old)
        if path is None:
            data["folders"].pop(kind, None)
        else:
            data["folders"][kind] = _store(path)
            history = [item for item in history if os.path.normcase(str(_load_path(item))) != os.path.normcase(str(path))]
        data["history"][kind] = history[:20]
        _write(data)
        _warned.discard(kind)
    return path


def status():
    """For the settings page and /save: each kind's choice, where new files go, and the folders it reads."""
    rows = []
    for kind, spec in KINDS.items():
        base = chosen(kind)
        ok = base is None or available(base)
        rows.append({
            "kind": kind, "label": spec["label"], "chosen": str(base) if base else "",
            "available": ok,
            "saving_to": {part: str(folder(kind, part)) for part in spec["parts"]},
            "old_files": movable_count(kind),
        })
    return rows


def describe():
    """Plain text of status(), for chat."""
    lines = []
    for row in status():
        if not row["chosen"]:
            where = "MaeveAI\\outputs (the usual place)"
        elif row["available"]:
            where = row["chosen"]
        else:
            where = f"{row['chosen']} (not available now, so MaeveAI\\outputs)"
        extra = f"; {row['old_files']} older files elsewhere" if row["chosen"] and row["old_files"] else ""
        lines.append(f"{row['label']}: {where}{extra}")
    lines.append("Change one with /save pictures D:\\Art (or videos, models, sounds). /save pictures default puts it "
                 "back. /save move pictures moves older files into the chosen folder.")
    return "\n".join(lines)


# ----- moving older files -----

_BUSY_STATES = {"queued", "running", "working"}


def _sources(kind):
    """(old folder, new folder) pairs: every earlier folder of each part that isn't where new files go now."""
    pairs = []
    for part in KINDS[kind]["parts"]:
        target = folder(kind, part)
        for old in existing(kind, part):
            if os.path.normcase(os.path.abspath(old)) != os.path.normcase(os.path.abspath(target)):
                pairs.append((old, target))
    return pairs


def _busy(entry):
    """A Studio job or clip still being made, or anything written in the last ten minutes."""
    try:
        files = [entry] if entry.is_file() else [p for p in entry.rglob("*") if p.is_file()]
        if any(time.time() - p.stat().st_mtime < 600 for p in files):
            return True
        job = entry / "job.json"
        if job.is_file():
            return json.loads(job.read_text(encoding="utf-8")).get("state") in _BUSY_STATES
    except (OSError, ValueError):
        return True
    return False


def movable_count(kind):
    if chosen(kind) is None:
        return 0
    count = 0
    for old, _target in _sources(kind):
        try:
            count += sum(1 for p in old.rglob("*") if p.is_file())
        except OSError:
            continue
    return count


def _digest(path):
    hasher = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(4 * 1024 * 1024), b""):
            hasher.update(block)
    return hasher.hexdigest()


def _free_name(target):
    candidate, number = target, 2
    while candidate.exists():
        candidate = target.with_name(f"{target.name}-{number}")
        number += 1
    return candidate


def move(kind, progress=lambda text: None, cancelled=lambda: False):
    """Move older files of this kind into the chosen folder. Each top-level item (a picture folder, a Studio job) is
    copied, every file checked byte for byte, and only then the original removed. Returns a summary dict.
    Nothing is removed when a copy differs; items still being made are left for later."""
    if kind not in KINDS:
        raise OutputFolderError(f"Pick one of: {', '.join(KINDS)}.")
    if chosen(kind) is None:
        raise OutputFolderError(f"{KINDS[kind]['label']} already save in MaeveAI\\outputs. Choose a folder first.")
    if not available(chosen(kind)):
        raise OutputFolderError(f"{chosen(kind)} isn't available right now.")
    summary = {"moved": 0, "files": 0, "bytes": 0, "skipped": [], "failed": []}
    for old, target in _sources(kind):
        target.mkdir(parents=True, exist_ok=True)
        entries = sorted(p for p in old.iterdir() if not p.name.startswith(".maeve-move-"))
        for entry in entries:
            if cancelled():
                summary["skipped"].append("stopped before the rest")
                return summary
            if _busy(entry):
                summary["skipped"].append(str(entry))
                continue
            destination = _free_name(target / entry.name)
            try:
                files = _move_entry(entry, destination, progress)
            except (OSError, ValueError) as error:
                summary["failed"].append(f"{entry}: {error}")
                continue
            summary["moved"] += 1
            summary["files"] += files[0]
            summary["bytes"] += files[1]
        try:
            next(old.iterdir())
        except StopIteration:
            pass  # an empty outputs folder is left in place; Maeve may save there again when the drive is away
        except OSError:
            pass
    return summary


def _move_entry(entry, destination, progress):
    staging = destination.with_name(f".maeve-move-{destination.name}")
    if staging.exists():
        shutil.rmtree(staging) if staging.is_dir() else staging.unlink()  # our own half-finished copy from before
    pairs = [(entry, staging)] if entry.is_file() else [
        (path, staging / path.relative_to(entry)) for path in sorted(entry.rglob("*")) if path.is_file()]
    if entry.is_dir():
        staging.mkdir(parents=True)
    count = size = 0
    try:
        for source, copy in pairs:
            copy.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, copy)
            if copy.stat().st_size != source.stat().st_size or _digest(copy) != _digest(source):
                raise ValueError(f"the copy of {source.name} didn't match, so nothing was removed")
            count += 1
            size += source.stat().st_size
        os.replace(staging, destination)
    except BaseException:
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True) if staging.is_dir() else staging.unlink()
        raise
    _record_move(entry, destination)
    # Every copy matched. Remove the originals, files first, then the emptied folders.
    if entry.is_file():
        entry.unlink()
    else:
        for source, _copy in pairs:
            source.unlink()
        for path in sorted((p for p in entry.rglob("*") if p.is_dir()), key=lambda p: len(p.parts), reverse=True):
            try:
                path.rmdir()
            except OSError:
                pass
        try:
            entry.rmdir()
        except OSError:
            pass
    progress(f"Moved {entry.name} ({count} files)")
    return count, size


def _record_move(old, new):
    with _lock:
        data = json.loads(json.dumps(_read()))
        data["moves"].append({"from": _store(old), "to": _store(new), "when": time.strftime("%Y-%m-%d %H:%M")})
        _write(data)


_moving = {}  # kind -> thread


def moving(kind):
    thread = _moving.get(kind)
    return bool(thread and thread.is_alive())


def move_in_background(kind, done=None):
    """Start move() on its own thread (it can take a while for many GB). done(text) and the notices hear the result."""
    if kind not in KINDS:
        raise OutputFolderError(f"Pick one of: {', '.join(KINDS)}.")
    if chosen(kind) is None:
        raise OutputFolderError(f"{KINDS[kind]['label']} already save in MaeveAI\\outputs. Choose a folder first.")
    if moving(kind):
        raise OutputFolderError(f"Maeve is already moving {KINDS[kind]['label'].lower()}.")

    def run():
        try:
            text = summary_text(kind, move(kind))
        except (OSError, OutputFolderError) as error:
            text = f"Moving {KINDS[kind]['label'].lower()} stopped: {error}"
        if done is not None:
            try:
                done(text)
            except Exception:  # noqa: BLE001
                pass
        _notify(text)

    thread = threading.Thread(target=run, name=f"maeve-move-{kind}", daemon=False)
    _moving[kind] = thread
    thread.start()
    return thread


def summary_text(kind, summary):
    label = KINDS[kind]["label"]
    text = (f"Moved {summary['files']:,} {label.lower()} files ({summary['bytes'] / 1024**3:.1f} GB) to "
            f"{chosen(kind)}. Every copy was checked before the original was removed.")
    if summary["skipped"]:
        text += f" {len(summary['skipped'])} item(s) still being made or just changed were left where they are."
    if summary["failed"]:
        text += f" {len(summary['failed'])} item(s) couldn't be moved and were left untouched: {summary['failed'][0]}"
    return text
