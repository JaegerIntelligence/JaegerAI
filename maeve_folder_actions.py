"""Preview and apply narrowly scoped file moves for Maeve's desktop tools."""
import jaeger_brand as _jaeger_brand; _jaeger_brand.install()  # JaegerAI: her name and colors

from dataclasses import dataclass, field
from pathlib import Path
import ctypes
from ctypes import wintypes
import os
import stat
from uuid import UUID


KNOWN_FOLDERS = {
    "desktop": "B4BFCC3A-DB2C-424C-B029-7FE99A87C641",
    "downloads": "374DE290-123F-4565-9164-39C4925E467B",
    "documents": "FDD39AD0-238F-46AF-ADB4-6C85480369C7",
    "pictures": "33E28130-4E1E-4676-835A-98395C3BC3BB",
    "music": "4BD8D571-6D19-48D3-BE97-422220080E43",
    "videos": "18989B1D-99B5-455B-841C-AB7C74E4DDFC",
}

CATEGORIES = {
    "Documents": ".pdf .txt .doc .docx .odt .rtf .md .epub",
    "Spreadsheets": ".csv .tsv .xls .xlsx .ods",
    "Presentations": ".ppt .pptx .odp",
    "Images": ".png .jpg .jpeg .webp .avif .gif .bmp .tif .tiff .heic .dng .raw .cr2 .nef .arw",
    "Videos": ".mp4 .mov .mkv .avi .webm .m4v .wmv .mpeg .mpg",
    "Audio": ".mp3 .wav .m4a .flac .ogg .opus .aac .wma",
    "Archives": ".zip .7z .rar .tar .gz .bz2 .xz",
}
FILE_CATEGORIES = {
    extension: category
    for category, extensions in CATEGORIES.items()
    for extension in extensions.split()
}

MAX_ENTRIES = 5000
MAX_MOVES = 200
MAX_LISTING = 40
UNSAFE_ATTRIBUTES = stat.FILE_ATTRIBUTE_HIDDEN | stat.FILE_ATTRIBUTE_SYSTEM | stat.FILE_ATTRIBUTE_REPARSE_POINT
FileStamp = tuple[int, int, int, int, int]
DirectoryStamp = tuple[int, int]


@dataclass(frozen=True)
class FolderPlan:
    root: Path
    moves: tuple[tuple[Path, Path], ...]
    skipped: int
    root_stamp: DirectoryStamp = field(repr=False)
    source_stamps: tuple[FileStamp, ...] = field(repr=False)
    target_stamps: tuple[tuple[Path, DirectoryStamp | None], ...] = field(repr=False)

    def preview(self):
        if not self.moves:
            return f"No eligible files to move in {self.root}. Left {self.skipped} entries in place."
        lines = [
            f"Organize {len(self.moves)} files in {self.root}",
            "",
            *(f"{source.name} → {target.relative_to(self.root)}" for source, target in self.moves),
        ]
        if self.skipped:
            lines.extend(("", f"Leave {self.skipped} other entries in place."))
        return "\n".join(lines)


def known_folder(name):
    identifier = (ctypes.c_ubyte * 16).from_buffer_copy(UUID(KNOWN_FOLDERS[name]).bytes_le)
    value = ctypes.c_void_p()
    get_path = ctypes.windll.shell32.SHGetKnownFolderPath
    get_path.argtypes = (ctypes.c_void_p, wintypes.DWORD, wintypes.HANDLE, ctypes.POINTER(ctypes.c_void_p))
    get_path.restype = ctypes.c_long
    free_path = ctypes.windll.ole32.CoTaskMemFree
    free_path.argtypes = (ctypes.c_void_p,)
    free_path.restype = None
    try:
        if get_path(ctypes.byref(identifier), 0, None, ctypes.byref(value)) != 0:
            raise ValueError(f"Windows couldn't find your {name.title()} folder. Choose its location directly.")
        return Path(ctypes.wstring_at(value.value))
    finally:
        if value.value:
            free_path(value)


def local_folder(folder, *, moving=False):
    text = os.fspath(folder).strip()
    if len(text) > 1 and text[0] == text[-1] and text[0] in "'\"":
        text = text[1:-1]
    if not text:
        raise ValueError("Choose a local Windows folder, such as Downloads, or give its full path.")
    alias = text.casefold().removeprefix("my ")
    path = known_folder(alias) if alias in KNOWN_FOLDERS else Path(os.path.expandvars(text)).expanduser()
    if (
        not path.is_absolute()
        or len(path.drive) != 2
        or not path.drive[0].isascii()
        or not path.drive[0].isalpha()
        or any(part == ".." or ":" in part or part.endswith((" ", ".")) for part in path.parts[1:])
        or ctypes.windll.kernel32.GetDriveTypeW(path.anchor) != 3
    ):
        raise ValueError("Choose a folder on a local fixed drive and use its full Windows path.")
    try:
        directory_stamp(path, check_ancestors=True, require=True)
        if moving:
            check_move_root(path.resolve(strict=True))
    except OSError as error:
        raise ValueError(f"Couldn't access the folder {path}. Check that it exists and you can open it.") from error
    return path


def check_move_root(path):
    if path == Path(path.anchor):
        raise ValueError("Choose a folder inside the drive.")
    project = Path(__file__).resolve().parent
    protected = [project / name for name in (
        "References", "ai-toolkit", "runtime", "Maeve-Dataset", "assets", "data", "tools",
    )]
    for name in ("SystemRoot", "ProgramFiles", "ProgramFiles(x86)", "ProgramData", "APPDATA", "LOCALAPPDATA"):
        if location := os.environ.get(name):
            protected.append(Path(location).resolve())
    if path == Path.home().resolve() or path == project or any(path.is_relative_to(root) for root in protected):
        raise ValueError("Choose a folder intended for personal files, such as Downloads or Documents.")


def is_link(info):
    return stat.S_ISLNK(info.st_mode) or bool(info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def visible_file(info):
    return stat.S_ISREG(info.st_mode) and not (info.st_file_attributes & UNSAFE_ATTRIBUTES)


def directory_stamp(path, *, check_ancestors=False, require=False):
    if check_ancestors:
        for ancestor in reversed(path.parents):
            directory_stamp(ancestor, require=True)
    try:
        info = path.lstat()
    except FileNotFoundError:
        if not require:
            return None
        raise
    if not stat.S_ISDIR(info.st_mode) or is_link(info):
        raise ValueError(f"{path} must be a real folder. Choose a path without links or junctions.")
    return info.st_dev, info.st_ino


def file_stamp(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def entry_exists(path):
    try:
        path.lstat()
    except FileNotFoundError:
        return False
    return True


def inspect_folder(folder):
    root = local_folder(folder)
    files = directories = skipped = 0
    shown = []
    limited = False
    try:
        with os.scandir(root) as entries:
            for index, entry in enumerate(entries):
                if index >= MAX_ENTRIES:
                    limited = True
                    break
                info = entry.stat(follow_symlinks=False)
                if info.st_file_attributes & UNSAFE_ATTRIBUTES:
                    skipped += 1
                    continue
                if stat.S_ISDIR(info.st_mode):
                    directories += 1
                else:
                    files += 1
                if len(shown) < MAX_LISTING:
                    shown.append((entry.name, stat.S_ISDIR(info.st_mode)))
    except OSError as error:
        raise ValueError(f"Couldn't list {root}. Check that it is accessible and try again.") from error
    title = f"{root}\n{files} files, {directories} folders"
    if limited:
        title += f" in the first {MAX_ENTRIES:,} entries"
    if skipped:
        title += f". Skipped {skipped} hidden, system, or linked entries"
    if files + directories > len(shown):
        title += f". Showing {len(shown)}"
    items = [f"{name}{'/' if directory else ''}" for name, directory in sorted(shown, key=lambda item: item[0].casefold())]
    return "\n".join((title, "", *items)) if items else title


def plan_organization(folder):
    root = local_folder(folder, moving=True)
    moves = []
    target_stamps = {}
    unavailable = set()
    skipped = 0
    try:
        root_stamp = directory_stamp(root, check_ancestors=True, require=True)
        with os.scandir(root) as entries:
            for index, entry in enumerate(entries):
                if index >= MAX_ENTRIES:
                    raise ValueError(f"That folder has more than {MAX_ENTRIES:,} entries. Choose a smaller folder.")
                source = root / entry.name
                category = FILE_CATEGORIES.get(source.suffix.casefold())
                if category is None or category in unavailable:
                    skipped += 1
                    continue
                info = source.lstat()
                if not visible_file(info):
                    skipped += 1
                    continue
                directory = root / category
                if directory not in target_stamps:
                    try:
                        target_stamps[directory] = directory_stamp(directory)
                    except ValueError:
                        unavailable.add(category)
                        skipped += 1
                        continue
                target = directory / source.name
                if entry_exists(target):
                    skipped += 1
                    continue
                if len(moves) == MAX_MOVES:
                    raise ValueError(f"There are more than {MAX_MOVES} eligible files. Choose a smaller folder.")
                moves.append((source, target, file_stamp(info)))
    except OSError as error:
        raise ValueError(f"Couldn't inspect {root}. Check that it is accessible and try again.") from error
    moves.sort(key=lambda move: move[0].name.casefold())
    return FolderPlan(
        root, tuple((source, target) for source, target, _ in moves), skipped, root_stamp,
        tuple(stamp for _, _, stamp in moves),
        tuple((folder, target_stamps[folder]) for folder in sorted({target.parent for _, target, _ in moves})),
    )


def check_move(source, target, stamp):
    info = source.lstat()
    if not visible_file(info) or file_stamp(info) != stamp:
        raise ValueError(f"{source.name} changed after the preview.")
    if entry_exists(target):
        raise ValueError(f"{target.name} already exists in {target.parent.name}.")


def verify_directory(path, expected, *, ancestors=False):
    if directory_stamp(path, check_ancestors=ancestors) != expected:
        raise ValueError(f"The folder {path} changed after the preview.")


def rollback(moved, created, plan):
    remaining = []
    for source, target, moved_stamp, parent_stamp in reversed(moved):
        try:
            verify_directory(plan.root, plan.root_stamp, ancestors=True)
            verify_directory(target.parent, parent_stamp)
            check_move(target, source, moved_stamp)
            target.rename(source)
        except (OSError, ValueError):
            remaining.append(str(target))
    for directory, stamp in reversed(created):
        try:
            verify_directory(plan.root, plan.root_stamp, ancestors=True)
            verify_directory(directory, stamp)
            directory.rmdir()
        except (OSError, ValueError):
            pass
    return remaining


def apply_organization(plan):
    if not plan.moves:
        return plan.preview()
    move_items = tuple(zip(plan.moves, plan.source_stamps, strict=True))
    targets = dict(plan.target_stamps)
    try:
        local_folder(plan.root, moving=True)
        verify_directory(plan.root, plan.root_stamp, ancestors=True)
        for directory, expected in targets.items():
            verify_directory(directory, expected)
        for (source, target), stamp in move_items:
            if source.parent != plan.root or target.parent not in targets or target.parent.parent != plan.root:
                raise ValueError("The move plan contains a path outside the selected folder.")
            check_move(source, target, stamp)
    except FileNotFoundError as error:
        raise ValueError("A file or folder disappeared after the preview. Preview the folder again.") from error
    except OSError as error:
        raise ValueError(f"Couldn't verify the preview. {error.strerror or 'Choose the folder again.'}") from error

    moved, created = [], []
    try:
        for (source, target), stamp in move_items:
            verify_directory(plan.root, plan.root_stamp, ancestors=True)
            directory = target.parent
            verify_directory(directory, targets[directory])
            if targets[directory] is None:
                directory.mkdir()
                targets[directory] = directory_stamp(directory, require=True)
                created.append((directory, targets[directory]))
            check_move(source, target, stamp)
            source.rename(target)  # On Windows, this raises if the target exists and never copies across drives.
            moved.append((source, target, stamp, targets[directory]))
    except (OSError, ValueError) as error:
        remaining = rollback(moved, created, plan)
        if remaining:
            raise ValueError(
                "Organization stopped. These files remain at their new paths:\n"
                + "\n".join(remaining)
                + f"\n\nReason: {error}"
            ) from error
        raise ValueError(f"Organization stopped. No files were left moved. {error}") from error
    return f"Moved {len(moved)} files into {len(targets)} subfolders in {plan.root}. Left {plan.skipped} other entries in place."
