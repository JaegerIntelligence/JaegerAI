"""Local folder inventory and full-text search for The Archives."""
import jaeger_brand as _jaeger_brand; _jaeger_brand.install()  # JaegerAI: her name and colors

from collections import deque
from contextlib import closing, contextmanager
import ctypes
from dataclasses import dataclass, field
import os
from pathlib import Path
import re
import sqlite3
import stat
from time import monotonic

from maeve_archives_readers import MAX_TEXT_CHARS, READABLE_EXTENSIONS, read_text


DATABASE = Path(__file__).resolve().parent / "data" / "maeve-archives.sqlite3"
MAX_FILES = 50_000
MAX_FOLDERS = 20_000
MAX_INDEXED_CHARS = 40_000_000
MAX_QUERY_TERMS = 16
MAX_RESULTS = 100
INDEX_REVISION = 1
_UNAVAILABLE_ATTRIBUTES = (
    stat.FILE_ATTRIBUTE_REPARSE_POINT | stat.FILE_ATTRIBUTE_OFFLINE
    | 0x40000 | 0x400000
)
_HIDDEN_ATTRIBUTES = stat.FILE_ATTRIBUTE_HIDDEN | stat.FILE_ATTRIBUTE_SYSTEM
_PRIVATE_NAMES = {"desktop.ini", "thumbs.db"} | {
    name + suffix
    for name in ("maeve.sqlite3", "maeve-professional.sqlite3", "maeve-archives.sqlite3",
                 "maeve-archives-history.sqlite3")
    for suffix in ("", "-wal", "-shm", "-journal")
}
_CITATION_NUMBER = re.compile(r"^\[[0-9]+\] ")
_CITATION_FILENAME = " · Filename match"
_STOP_WORDS = frozenset({
    "a", "about", "an", "and", "are", "can", "could", "did", "do", "does", "for", "from", "have", "how", "i",
    "in", "is", "it", "me", "my", "of", "on", "or", "please", "show", "tell", "that", "the", "to", "was",
    "were", "what", "when", "where", "which", "who", "why", "with", "would", "you",
})
_SCHEMA = """
CREATE TABLE IF NOT EXISTS archive_roots (
    id INTEGER PRIMARY KEY, path TEXT NOT NULL, path_key TEXT NOT NULL UNIQUE
);
CREATE TABLE IF NOT EXISTS archive_files (
    id INTEGER PRIMARY KEY,
    root_id INTEGER NOT NULL REFERENCES archive_roots(id) ON DELETE CASCADE,
    path TEXT NOT NULL, path_key TEXT NOT NULL UNIQUE, kind TEXT NOT NULL,
    size INTEGER NOT NULL, modified INTEGER NOT NULL, changed INTEGER NOT NULL,
    device INTEGER NOT NULL, inode TEXT NOT NULL, text_length INTEGER NOT NULL, revision INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS archive_root_files ON archive_files(root_id);
CREATE VIRTUAL TABLE IF NOT EXISTS archive_search USING fts5(
    name, location, body, tokenize='unicode61 remove_diacritics 2'
);
"""


class ArchiveScanCancelled(RuntimeError):
    """The previous committed index remains available."""


@dataclass(frozen=True)
class ArchiveHit:
    path: Path
    name: str
    kind: str
    snippet: str
    size: int
    has_text: bool
    _stamp: tuple = field(repr=False)


@dataclass(frozen=True)
class ScanReport:
    files: int
    readable: int
    skipped: int
    limited: bool = False


def _absolute(value):
    return Path(os.path.abspath(os.fspath(value)))


def _key(path):
    return os.path.normcase(str(path))


def _local_drive(path):
    if os.name == "nt":
        anchor = path.anchor
        if not re.fullmatch(r"[a-zA-Z]:\\", anchor):
            return False
        # DRIVE_REMOVABLE, DRIVE_FIXED, DRIVE_CDROM and DRIVE_RAMDISK. Exclude mapped network drives.
        get_drive_type = ctypes.windll.kernel32.GetDriveTypeW
        get_drive_type.argtypes = (ctypes.c_wchar_p,)
        get_drive_type.restype = ctypes.c_uint
        return get_drive_type(anchor) in (2, 3, 5, 6)
    return True


def _visible(name):
    return not name.startswith(".") and name.casefold() not in _PRIVATE_NAMES


def _checked_stat(path, *, directory):
    info = path.lstat()
    expected = stat.S_ISDIR if directory else stat.S_ISREG
    blocked = _UNAVAILABLE_ATTRIBUTES | (0 if path == Path(path.anchor) else _HIDDEN_ATTRIBUTES)
    if not expected(info.st_mode) or getattr(info, "st_file_attributes", 0) & blocked:
        raise ValueError("Choose an available local item. Hidden files, links and online-only items are skipped.")
    return info


def _checked_directory(path):
    if not _local_drive(path):
        raise ValueError("Choose a folder on a local drive.")
    for parent in reversed(path.parents):
        _checked_stat(parent, directory=True)
    _checked_stat(path, directory=True)


def _archive_root(path):
    for part in path.parts[1:]:
        if not _visible(part):
            raise ValueError("Choose a visible folder for The Archives.")
    _checked_directory(path)


def _stamp(info):
    return info.st_size, info.st_mtime_ns, info.st_ctime_ns, info.st_dev, str(info.st_ino)


def _kind(path):
    return path.suffix.casefold().lstrip(".").upper() or "File"


def citation_label(root, path):
    """Format the local root-relative label persisted by Archives chats."""
    return " ".join(" / ".join((root.name or "Drive", *path.relative_to(root).parts)).split())


def _terms(query):
    words = re.findall(r"[^\W_]+", query.casefold()[:3000], flags=re.UNICODE)
    meaningful = [word for word in words if word not in _STOP_WORDS and len(word) <= 80]
    words = meaningful or [word for word in words if len(word) <= 80]
    return tuple(dict.fromkeys(words))[:MAX_QUERY_TERMS]


def _passage(body, excerpt):
    if not body or not excerpt:
        return ""
    focus = excerpt.strip("… ")
    start = body.find(focus)
    if start >= 0 and focus:
        left = max(0, start - 370)
        right = min(len(body), max(start + len(focus) + 370, left + 1100))
        text = ("… " if left else "") + body[left:right] + (" …" if right < len(body) else "")
    else:
        text = excerpt
    return " ".join(text.split())[:1500]


class ArchiveIndex:
    """A private local index containing only explicitly added folders."""

    def __init__(self, database=None):
        self.database = Path(database) if database is not None else DATABASE
        base = _key(_absolute(self.database))
        self._excluded = {base, base + "-shm", base + "-wal", base + "-journal"}

    @contextmanager
    def _connect(self, *, write=False):
        self.database.parent.mkdir(parents=True, exist_ok=True)
        try:
            with closing(sqlite3.connect(self.database, timeout=3)) as db, db:
                db.execute("PRAGMA foreign_keys = ON")
                if write and not db.execute(
                    "SELECT 1 FROM sqlite_schema WHERE name = 'archive_search'",
                ).fetchone():
                    db.execute("PRAGMA journal_mode = WAL")
                    db.executescript(_SCHEMA)
                if write:
                    db.execute("PRAGMA secure_delete = ON")
                    db.execute("BEGIN IMMEDIATE")
                    db.execute("INSERT INTO archive_search(archive_search, rank) VALUES ('secure-delete', 1)")
                else:
                    db.execute("BEGIN")
                yield db
        except sqlite3.Error as error:
            raise RuntimeError(f"The Archives index could not be accessed. {error}") from error

    def roots(self):
        if not self.database.is_file():
            return ()
        with self._connect() as db:
            return tuple(Path(path) for path, in db.execute("SELECT path FROM archive_roots ORDER BY id"))

    def add_root(self, path):
        root = _absolute(path)
        try:
            _archive_root(root)
        except OSError as error:
            raise ValueError("Choose a folder that is available offline.") from error
        with self._connect(write=True) as db:
            for saved, saved_key in db.execute("SELECT path, path_key FROM archive_roots"):
                if _key(root) == saved_key:
                    return Path(saved)
                existing = Path(saved)
                if root.is_relative_to(existing) or existing.is_relative_to(root):
                    raise ValueError("That folder overlaps one already in The Archives.")
            db.execute("INSERT INTO archive_roots(path, path_key) VALUES (?, ?)", (str(root), _key(root)))
        return root

    def remove_root(self, path):
        if not self.database.is_file():
            return
        key = _key(_absolute(path))
        with self._connect(write=True) as db:
            root = db.execute("SELECT id FROM archive_roots WHERE path_key = ?", (key,)).fetchone()
            if root is not None:
                db.execute("DELETE FROM archive_search WHERE rowid IN (SELECT id FROM archive_files WHERE root_id = ?)",
                           root)
                db.execute("DELETE FROM archive_roots WHERE id = ?", root)

    def file_path(self, hit):
        path = _absolute(hit.path if isinstance(hit, ArchiveHit) else hit)
        return self._file_path(path, self.roots(), hit._stamp if isinstance(hit, ArchiveHit) else None)

    def _file_path(self, path, roots, stamp=None):
        if _key(path) in self._excluded:
            raise ValueError("That item is outside The Archives.")
        for root in roots:
            if path != root and path.is_relative_to(root):
                break
        else:
            raise ValueError("That item is outside The Archives.")
        if not all(_visible(part) for part in path.relative_to(root).parts):
            raise ValueError("That item is outside The Archives.")
        _checked_directory(path.parent)
        current = _checked_stat(path, directory=False)
        if stamp is not None and _stamp(current) != stamp:
            raise ValueError("That file changed since the last scan. Refresh The Archives.")
        return path

    def read(self, hit, *, limit=MAX_TEXT_CHARS):
        path = self.file_path(hit)
        text = read_text(path) or ""
        self.file_path(hit)
        return text[:max(0, min(limit, MAX_TEXT_CHARS))]

    def refresh(self, *, progress=None, cancel=None):
        if not self.database.is_file():
            return ScanReport(0, 0, 0)
        report = progress or (lambda _message: None)
        canceled = (cancel if callable(cancel) else cancel.is_set) if cancel is not None else (lambda: False)
        with self._connect(write=True) as db:
            counts = self._refresh(db, report, canceled)
            if canceled():
                raise ArchiveScanCancelled("Scan canceled. The previous index is still available.")
        return counts

    def _refresh(self, db, progress, canceled):
        roots = db.execute("SELECT id, path FROM archive_roots ORDER BY id").fetchall()
        old = {row[0]: row[1:] for row in db.execute(
            "SELECT path_key, id, size, modified, changed, device, inode, text_length, revision FROM archive_files"
        )}
        folders = deque((root_id, Path(path)) for root_id, path in roots)
        files = readable = skipped = indexed_chars = 0
        discovered_folders = len(folders)
        limited = False
        next_progress = 0
        while folders and files < MAX_FILES:
            root_id, directory = folders.popleft()
            if canceled():
                raise ArchiveScanCancelled("Scan canceled. The previous index is still available.")
            if monotonic() >= next_progress:
                progress(f"Indexed {files:,} files. Scanning {directory.name or directory.anchor}…")
                next_progress = monotonic() + 0.3
            try:
                _checked_directory(directory)
                contents = os.scandir(directory)
            except (OSError, ValueError):
                skipped += 1
                continue
            try:
                with contents:
                    for entry in contents:
                        if canceled():
                            raise ArchiveScanCancelled("Scan canceled. The previous index is still available.")
                        if not _visible(entry.name):
                            continue
                        path = directory / entry.name
                        key = _key(path)
                        if key in self._excluded:
                            continue
                        try:
                            info = entry.stat(follow_symlinks=False)
                            if (stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0)
                                    & (_UNAVAILABLE_ATTRIBUTES | _HIDDEN_ATTRIBUTES)):
                                skipped += 1
                                continue
                            if stat.S_ISDIR(info.st_mode):
                                if discovered_folders < MAX_FOLDERS:
                                    folders.append((root_id, path))
                                    discovered_folders += 1
                                else:
                                    limited = True
                                continue
                            if not stat.S_ISREG(info.st_mode):
                                skipped += 1
                                continue
                            text_length, truncated = self._index_file(
                                db, root_id, path, key, _stamp(_checked_stat(path, directory=False)),
                                old.get(key), MAX_INDEXED_CHARS - indexed_chars,
                            )
                        except (OSError, ValueError):
                            skipped += 1
                            continue
                        old.pop(key, None)
                        indexed_chars += text_length
                        readable += bool(text_length)
                        files += 1
                        limited = limited or truncated
                        if files >= MAX_FILES:
                            limited = True
                            break
            except OSError:
                skipped += 1
        stale = [(row[0],) for row in old.values()]
        db.executemany("DELETE FROM archive_search WHERE rowid = ?", stale)
        db.executemany("DELETE FROM archive_files WHERE id = ?", stale)
        return ScanReport(files, readable, skipped, limited)

    def _index_file(self, db, root_id, path, key, stamp, existing, remaining):
        if existing and existing[1:6] == stamp and existing[6] <= remaining and existing[7] == INDEX_REVISION:
            return existing[6], False
        supported = path.suffix.casefold() in READABLE_EXTENSIONS
        text = ""
        if supported and remaining:
            _checked_directory(path.parent)
            text = read_text(path) or ""
        truncated = supported and (not remaining or len(text) > remaining)
        text = text[:remaining]
        if _stamp(_checked_stat(path, directory=False)) != stamp:
            raise ValueError("The file changed while scanning.")
        if existing:
            db.execute("DELETE FROM archive_search WHERE rowid = ?", (existing[0],))
            db.execute("DELETE FROM archive_files WHERE id = ?", (existing[0],))
        row = db.execute(
            "INSERT INTO archive_files(root_id, path, path_key, kind, size, modified, changed, device, inode, "
            "text_length, revision) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (root_id, str(path), key, _kind(path), *stamp, len(text), 0 if truncated else INDEX_REVISION),
        )
        db.execute("INSERT INTO archive_search(rowid, name, location, body) VALUES (?, ?, ?, ?)",
                   (row.lastrowid, path.name, path.parent.name, text))
        return len(text), truncated

    def find_citation(self, label):
        """Resolve a saved source label against the current index and validate its file."""
        if not isinstance(label, str) or not self.database.is_file():
            raise ValueError("This citation is no longer available in The Archives.")

        display = " ".join(label.split())
        labels = {_CITATION_NUMBER.sub("", display, count=1)}
        if display.endswith(_CITATION_FILENAME):
            labels.add(display.removesuffix(_CITATION_FILENAME))
        root_names = {value.partition(" / ")[0] for value in labels}

        with self._connect() as db:
            match = None
            for root_id, directory in db.execute("SELECT id, path FROM archive_roots"):
                root = Path(directory)
                if " ".join((root.name or "Drive").split()) not in root_names:
                    continue
                for file_id, value, kind, size, modified, changed, device, inode, length in db.execute(
                    "SELECT id, path, kind, size, modified, changed, device, inode, text_length "
                    "FROM archive_files WHERE root_id = ?",
                    (root_id,),
                ):
                    path = Path(value)
                    if path == root or not path.is_relative_to(root) or citation_label(root, path) not in labels:
                        continue
                    if match is not None:
                        raise ValueError("More than one indexed file matches this citation.")
                    match = file_id, path, kind, size, length, (size, modified, changed, device, inode)
            if match is None:
                raise ValueError("This citation is no longer available in The Archives.")
            file_id, path, kind, size, length, stamp = match
            excerpt = ""
            if length:
                row = db.execute("SELECT substr(body, 1, 1500) FROM archive_search WHERE rowid = ?",
                                 (file_id,)).fetchone()
                if row and row[0]:
                    excerpt = " ".join(row[0].split())
        hit = ArchiveHit(path, path.name, kind, excerpt, size, bool(length), stamp)
        try:
            self.file_path(hit)
        except (OSError, ValueError) as error:
            raise ValueError("This citation's file is unavailable or changed. Refresh the index and try again.") from error
        return hit

    def search(self, query, *, limit=30):
        terms = _terms(query)
        limit = min(limit, MAX_RESULTS)
        if not terms or limit < 1 or not self.database.is_file():
            return ()
        hits = []
        # All words are preferred. A second pass lets natural-language queries find partial matches.
        for operator in (" AND ", " OR ") if len(terms) > 1 else (" AND ",):
            expression = operator.join(f'"{word}"*' for word in terms)
            with self._connect() as db:
                rows = db.execute(
                    "SELECT rowid, snippet(archive_search, 2, '', '', ' … ', 64) FROM archive_search "
                    "WHERE archive_search MATCH ? ORDER BY bm25(archive_search, 8, 2, 1) LIMIT ?",
                    (expression, min(MAX_RESULTS * 2, limit * 4)),
                ).fetchall()
                seen = {hit.path for hit in hits}
                for file_id, excerpt in rows:
                    saved = db.execute(
                        "SELECT f.path, f.kind, f.size, f.modified, f.changed, f.device, f.inode, f.text_length, r.path "
                        "FROM archive_files f JOIN archive_roots r ON r.id = f.root_id WHERE f.id = ?",
                        (file_id,),
                    ).fetchone()
                    if saved is None:
                        continue
                    value, kind, size, modified, changed, device, inode, length, root = saved
                    path = Path(value)
                    if path in seen:
                        continue
                    stamp = size, modified, changed, device, inode
                    try:
                        self._file_path(path, (Path(root),), stamp)
                    except (OSError, ValueError):
                        continue
                    body = ""
                    if length and excerpt:
                        body, = db.execute("SELECT body FROM archive_search WHERE rowid = ?", (file_id,)).fetchone()
                    hits.append(ArchiveHit(path, path.name, kind, _passage(body, excerpt), size, bool(length), stamp))
                    if len(hits) == limit:
                        break
            if len(hits) == limit:
                break
        roots = set(self.roots())
        return tuple(hit for hit in hits if any(hit.path.is_relative_to(root) for root in roots))
