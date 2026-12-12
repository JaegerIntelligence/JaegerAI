"""One-click backups of Maeve: her memory, settings, projects and app code, so a bad change can be rolled back.

Each backup is one zip in C:\\MaeveAI\\backups named maeve-backup-<date>-<time>[-label].zip. It holds:
  db/...     consistent copies of the chat databases (her memories, chats and settings) made with SQLite's own backup
  files/...  app code and config, custom/ (instructions, skills, settings, schedules), projects/ and the source files
             of each project's own folder
Model weights, pictures, video, audio, archives and other large files are left out, so backups stay small and never
hold art. Restoring first makes a safety backup of how things are now, then puts the backup's files back. Files that
are not in the backup are never deleted. Pruning only removes old backup zips from the backups folder.
"""
import jaeger_brand as _jaeger_brand; _jaeger_brand.install()  # JaegerAI: her name and colors

from datetime import datetime
import io
import json
import os
from pathlib import Path, PureWindowsPath
import re
import shutil
import sqlite3
import subprocess
import tempfile
import threading
import zipfile

ROOT = Path(__file__).resolve().parent
BACKUPS = ROOT / "backups"
PREFIX = "maeve-backup-"
NAME = re.compile(r"^maeve-backup-(\d{8}-\d{6})(?:-([a-z0-9-]{1,40}))?\.zip$")
SAFETY_LABEL = "before-restore"
KEEP_DEFAULT = 20
KEEP_SAFETY = 5
MAX_FILE = 20 * 1024 * 1024
FORMAT = 1

# Where Maeve's own things live. Folders are walked recursively; files are taken from the top of ROOT.
FOLDERS = ("custom", "projects", "tools", "templates", "assets/studio3d", "assets/music")
TOP_LEVEL = {".py", ".md", ".cmd", ".ps1", ".json", ".txt", ".gitignore", ".toml", ".cfg", ".ini"}
DATABASES = ("data/maeve.sqlite3", "data/maeve-professional.sqlite3", "data/maeve-archives.sqlite3",
             "data/music/library.sqlite3")
DATA_FILES = {".json", ".txt"}  # small settings files at the top of data/
SKIP_DIRS = {".git", "__pycache__", "node_modules", ".venv", "venv", ".uv", "site-packages", "Library", "Temp",
             "Logs", "obj", "Build", "Builds", "UserSettings", ".vs", ".idea", "backups"}
# Models, media, art and bundles: never copied into a backup.
SKIP_EXT = {
    ".safetensors", ".gguf", ".ckpt", ".pt", ".pth", ".bin", ".onnx", ".pkl", ".npz", ".npy", ".h5",
    ".glb", ".gltf", ".fbx", ".obj", ".blend", ".blend1", ".usd", ".usdz", ".uasset", ".umap", ".vrm",
    ".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".tga", ".tif", ".tiff", ".exr", ".hdr", ".psd", ".ico",
    ".svg", ".mp4", ".mov", ".webm", ".mkv", ".avi", ".wav", ".mp3", ".flac", ".ogg", ".m4a", ".aac",
    ".zip", ".7z", ".rar", ".tar", ".gz", ".exe", ".dll", ".pyd", ".so", ".pdb", ".lnk", ".log", ".lock",
    ".sqlite3-wal", ".sqlite3-shm", ".sqlite3", ".db", ".pyc",
}
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_lock = threading.Lock()


class BackupError(RuntimeError):
    pass


def keep_count():
    try:
        import maeve_config

        value = int(maeve_config.get("backups_to_keep"))
    except Exception:
        value = KEEP_DEFAULT
    return max(3, min(value, 500))


def _label(text):
    return re.sub(r"[^a-z0-9]+", "-", str(text or "").lower()).strip("-")[:40]


def _wanted(path):
    if path.suffix.lower() in SKIP_EXT or path.name.lower() in {"desktop.ini", "thumbs.db"}:
        return False
    try:
        return path.is_file() and path.stat().st_size <= MAX_FILE
    except OSError:
        return False


def _walk(folder):
    if not folder.is_dir():
        return
    for current, dirs, files in os.walk(folder):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS and not d.startswith("."))
        for name in sorted(files):
            path = Path(current) / name
            if _wanted(path):
                yield path


def _inside_root(folder):
    """The project folder as a path inside ROOT, or None. Understands C:\\MaeveAI\\... paths on any system."""
    windows = PureWindowsPath(str(folder))
    if windows.drive and os.name != "nt":
        parts = windows.parts
        return ROOT.joinpath(*parts[2:]) if len(parts) > 2 and parts[1].lower() == ROOT.name.lower() else None
    path = Path(folder)
    if not path.is_absolute():
        path = ROOT / "projects" / path
    try:
        return ROOT / path.resolve().relative_to(ROOT.resolve())
    except (OSError, ValueError):
        return None


def project_folders():
    """Each project's own work folder (inside C:\\MaeveAI), so its source files are backed up too."""
    found, outside = [], []
    for info in sorted((ROOT / "projects").glob("*/project.json")):
        try:
            folder = json.loads(info.read_text(encoding="utf-8-sig")).get("folder")
        except (OSError, ValueError):
            continue
        if not folder:
            continue
        inside = _inside_root(folder)
        if inside is None:
            outside.append(str(folder))
        elif inside.is_dir() and inside not in found:
            found.append(inside)
    return found, outside


def collect():
    """Every file a backup copies, as relative paths (forward slashes), plus databases and skipped project folders."""
    files = set()
    for path in ROOT.iterdir():
        if path.is_file() and (path.suffix.lower() in TOP_LEVEL or path.name == ".gitignore") and _wanted(path):
            files.add(path)
    for folder in FOLDERS:
        files.update(_walk(ROOT / folder))
    data = ROOT / "data"
    if data.is_dir():
        for path in data.iterdir():
            if path.is_file() and path.suffix.lower() in DATA_FILES and _wanted(path):
                files.add(path)
    projects, outside = project_folders()
    for folder in projects:
        files.update(_walk(folder))
    rel = sorted({path.relative_to(ROOT).as_posix() for path in files})
    databases = [name for name in DATABASES if (ROOT / name).is_file()]
    return rel, databases, outside


def _copy_database(source, target):
    src = sqlite3.connect(f"file:{source}?mode=ro", uri=True, timeout=30)
    dst = sqlite3.connect(target)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()


def _git_commit():
    try:
        result = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True, text=True,
                                creationflags=NO_WINDOW, timeout=20)
        return result.stdout.strip() or None
    except (OSError, subprocess.SubprocessError):
        return None


def create(label="", *, prune_old=True):
    """Make a backup now. Returns a dict with name, path, size, files and databases."""
    with _lock:
        return _create(label, prune_old)


def _create(label, prune_old):
    BACKUPS.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now()
    clean = _label(label)
    name = PREFIX + stamp.strftime("%Y%m%d-%H%M%S") + (f"-{clean}" if clean else "") + ".zip"
    target = BACKUPS / name
    n = 1
    while target.exists():
        n += 1
        name = f"{PREFIX}{stamp:%Y%m%d-%H%M%S}-{n}{'-' + clean if clean else ''}.zip"
        target = BACKUPS / name
    files, databases, outside = collect()
    partial = target.with_suffix(".zip.partial")
    copied, failed = [], []
    with tempfile.TemporaryDirectory(prefix="maeve-backup-") as scratch:
        with zipfile.ZipFile(partial, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
            for rel in databases:
                copy = Path(scratch) / Path(rel).name
                try:
                    _copy_database(ROOT / rel, copy)
                except sqlite3.Error as error:
                    failed.append(f"{rel}: {error}")
                    continue
                archive.write(copy, "db/" + rel)
                copied.append(rel)
            written = []
            for rel in files:
                try:
                    archive.write(ROOT / rel, "files/" + rel)
                    written.append(rel)
                except OSError as error:
                    failed.append(f"{rel}: {error}")
            manifest = {
                "format": FORMAT, "app": "Maeve", "created": stamp.isoformat(timespec="seconds"), "label": clean,
                "git_commit": _git_commit(), "databases": copied, "files": written, "skipped": failed,
                "projects_outside_maeve": outside,
            }
            archive.writestr("manifest.json", json.dumps(manifest, indent=1))
    os.replace(partial, target)
    removed = prune() if prune_old else []
    return {"name": name, "path": str(target), "size": target.stat().st_size, "files": len(written),
            "databases": copied, "skipped": failed, "pruned": removed, "outside": outside}


def _info(path):
    match = NAME.match(path.name)
    if not match:
        return None
    try:
        when = datetime.strptime(match.group(1), "%Y%m%d-%H%M%S")
        size = path.stat().st_size
    except (ValueError, OSError):
        return None
    label = match.group(2) or ""
    return {"name": path.name, "path": str(path), "created": when, "label": re.sub(r"^\d+-?", "", label),
            "safety": label.endswith(SAFETY_LABEL), "size": size}


def list_backups():
    """Backups newest first."""
    if not BACKUPS.is_dir():
        return []
    found = [info for path in BACKUPS.glob(PREFIX + "*.zip") if (info := _info(path))]
    return sorted(found, key=lambda info: (info["created"], info["name"]), reverse=True)


def prune(keep=None):
    """Remove the oldest backup zips beyond the limit. Touches nothing but maeve-backup-*.zip files in backups/."""
    keep = keep_count() if keep is None else keep
    removed = []
    backups = list_backups()
    regular = [info for info in backups if not info["safety"]]
    safety = [info for info in backups if info["safety"]]
    for info in regular[keep:] + safety[KEEP_SAFETY:]:
        path = Path(info["path"])
        if path.parent.resolve() != BACKUPS.resolve() or not NAME.match(path.name):
            continue
        try:
            path.unlink()
            removed.append(info["name"])
        except OSError:
            pass
    return removed


def find(name=None):
    """A backup by name (or the start of its date, like 20261207-0215), or the newest regular one."""
    backups = list_backups()
    if not backups:
        raise BackupError("There are no backups yet.")
    if not name:
        regular = [info for info in backups if not info["safety"]]
        return (regular or backups)[0]
    wanted = str(name).strip().lower().removeprefix(PREFIX).removesuffix(".zip")
    short = [(info, info["name"].lower().removeprefix(PREFIX).removesuffix(".zip")) for info in backups]
    for info, text in short:
        if text.startswith(wanted):
            return info
    for info, text in short:
        if wanted in text:
            return info
    raise BackupError(f"No backup matches {name}.")


def _member_target(member, prefix):
    rel = member[len(prefix):]
    pure = Path(*[part for part in rel.split("/") if part not in ("", ".")])
    if ".." in pure.parts or pure.is_absolute() or not str(pure):
        raise BackupError(f"Unsafe path in backup: {member}")
    target = (ROOT / pure)
    if not str(target.resolve()).startswith(str(ROOT.resolve())):
        raise BackupError(f"Unsafe path in backup: {member}")
    return rel, target


def restore(name=None):
    """Put a backup back. Makes a safety backup of the current state first. Never deletes files."""
    with _lock:
        info = find(name)
        source = Path(info["path"])
        try:
            archive = zipfile.ZipFile(source)
            manifest = json.loads(archive.read("manifest.json"))
        except (OSError, KeyError, ValueError, zipfile.BadZipFile) as error:
            raise BackupError(f"{info['name']} can't be read: {error}") from error
        if manifest.get("app") != "Maeve":
            raise BackupError(f"{info['name']} is not a Maeve backup.")
        bad = archive.testzip()
        if bad:
            raise BackupError(f"{info['name']} is damaged ({bad}). Nothing was changed.")
        members = archive.namelist()
        plan = [(m, *_member_target(m, "files/")) for m in members if m.startswith("files/") and not m.endswith("/")]
        dbs = [(m, *_member_target(m, "db/")) for m in members if m.startswith("db/") and not m.endswith("/")]
        safety = _create(SAFETY_LABEL, prune_old=False)
        changed, same, failed = [], 0, []
        with archive:
            for member, rel, target in plan:
                data = archive.read(member)
                try:
                    if target.is_file() and target.read_bytes() == data:
                        same += 1
                        continue
                    target.parent.mkdir(parents=True, exist_ok=True)
                    partial = target.with_name(target.name + ".restoring")
                    partial.write_bytes(data)
                    os.replace(partial, target)
                    changed.append(rel)
                except OSError as error:
                    failed.append(f"{rel}: {error}")
            restored_dbs = []
            with tempfile.TemporaryDirectory(prefix="maeve-restore-") as scratch:
                for member, rel, target in dbs:
                    copy = Path(scratch) / Path(rel).name
                    copy.write_bytes(archive.read(member))
                    try:
                        target.parent.mkdir(parents=True, exist_ok=True)
                        src = sqlite3.connect(copy)
                        dst = sqlite3.connect(target, timeout=30)
                        try:
                            src.backup(dst)  # safe while Maeve has the database open
                        finally:
                            dst.close()
                            src.close()
                        restored_dbs.append(rel)
                    except sqlite3.Error as error:
                        failed.append(f"{rel}: {error}")
        prune()
        _commit_restore(info["name"], changed)
        return {"name": info["name"], "safety": safety["name"], "changed": changed, "unchanged": same,
                "databases": restored_dbs, "failed": failed}


def _commit_restore(name, changed):
    """Record a restore in Maeve's git history so /changes shows it."""
    if not changed or not (ROOT / ".git").exists() or shutil.which("git") is None:
        return
    try:
        run = lambda *args: subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True,
                                           creationflags=NO_WINDOW, timeout=60)
        run("add", "-A")
        run("commit", "-q", "-m", f"Restored backup {name}")
    except (OSError, subprocess.SubprocessError):
        pass


def size_text(size):
    for unit in ("bytes", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{size:.0f} {unit}" if unit == "bytes" else f"{size:.1f} {unit}"
        size /= 1024


def when_text(info):
    return info["created"].strftime("%b %d, %Y at %I:%M %p").replace(" 0", " ")


def describe_created(result):
    text = (f"Backup saved: {result['name']} ({size_text(result['size'])}, {result['files']} files, "
            f"{len(result['databases'])} databases).")
    if result["skipped"]:
        text += f" Couldn't copy {len(result['skipped'])}: " + "; ".join(result["skipped"][:3])
    if result.get("outside"):
        text += " Project folders outside C:\\MaeveAI aren't included: " + ", ".join(result["outside"])
    if result["pruned"]:
        text += f" Removed {len(result['pruned'])} old backup(s) past the limit of {keep_count()}."
    return text


def describe_restored(result):
    text = (f"Restored {result['name']}: {len(result['changed'])} files put back, {result['unchanged']} already "
            f"matched, {len(result['databases'])} databases restored. Your state from just before is saved as "
            f"{result['safety']}, so this can be undone by restoring that. Restart Maeve and the Hub to load it.")
    if result["failed"]:
        text += f" {len(result['failed'])} item(s) failed: " + "; ".join(result["failed"][:3])
    return text


def describe_list(limit=10):
    rows = list_backups()[:limit]
    if not rows:
        return "No backups yet. Use /backup to make one."
    return "\n".join(f"{info['name'].removeprefix(PREFIX).removesuffix('.zip')}  {when_text(info)}  "
                     f"{size_text(info['size'])}{'  (safety copy before a restore)' if info['safety'] else ''}"
                     for info in rows)


def main(argv=None):
    import argparse

    parser = argparse.ArgumentParser(description="Back up or restore Maeve.")
    parser.add_argument("action", choices=("create", "list", "restore", "prune"), nargs="?", default="create")
    parser.add_argument("name", nargs="?", default="")
    args = parser.parse_args(argv)
    try:
        if args.action == "create":
            print(describe_created(create(args.name)))
        elif args.action == "list":
            print(describe_list(50))
        elif args.action == "restore":
            print(describe_restored(restore(args.name or None)))
        else:
            print(f"Removed: {', '.join(prune()) or 'nothing'}")
    except BackupError as error:
        print(error)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
